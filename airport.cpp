#include "airport.hpp"

#include <curl/curl.h>
#include <libpq-fe.h>
#include <nlohmann/json.hpp>

#include <algorithm>
#include <chrono>
#include <cctype>
#include <cstdlib>
#include <cstring>
#include <iostream>
#include <map>
#include <memory>
#include <mutex>
#include <regex>
#include <string>
#include <vector>

const char* setting(const char* name, const char* fallback) {
    const auto value = std::getenv(name);
    return value && *value ? value : fallback;
}

namespace {
using Json = nlohmann::json;
using Request = httplib::Request;
using Response = httplib::Response;
using Params = std::vector<std::string>;

struct ApiError {
    int status;
    const char* code;
    const char* message;
};

void send(Response& res, int status, const Json& value) {
    res.status = status;
    res.set_content(value.dump(), "application/json; charset=utf-8");
}

void success(Response& res, const Json& value, int status = 200) {
    send(res, status, {{"data", value}});
}

void error(Response& res, const ApiError& e) {
    send(res, e.status, {{"error", {{"code", e.code}, {"message", e.message}}}});
}

const ApiError invalid{400, "VALIDATION_ERROR", "Invalid request data"};
const ApiError missing{404, "NOT_FOUND", "Record or token not found"};
const ApiError unauthorized{401, "UNAUTHORIZED", "Valid bearer session required"};
const ApiError forbidden{403, "FORBIDDEN", "Insufficient permission"};

class Db {
    std::unique_ptr<PGconn, decltype(&PQfinish)> connection{
        PQconnectdb(setting("DATABASE_URL", "dbname=airport connect_timeout=3")), PQfinish
    };

public:
    Db() {
        if (PQstatus(connection.get()) != CONNECTION_OK) {
            throw ApiError{503, "DATABASE_UNAVAILABLE", "Database unavailable"};
        }
        run("SET search_path = airport, public; SET TIME ZONE 'UTC'");
    }

    Json run(const std::string& sql, const Params& params = {}) {
        std::vector<const char*> values;
        for (const auto& value : params) {
            values.push_back(value.c_str());
        }
        auto* raw = params.empty()
            ? PQexec(connection.get(), sql.c_str())
            : PQexecParams(connection.get(), sql.c_str(), static_cast<int>(values.size()),
                           nullptr, values.data(), nullptr, nullptr, 0);
        std::unique_ptr<PGresult, decltype(&PQclear)> result(raw, PQclear);
        const auto status = PQresultStatus(raw);
        if (status != PGRES_TUPLES_OK && status != PGRES_COMMAND_OK) {
            const char* state = raw ? PQresultErrorField(raw, PG_DIAG_SQLSTATE) : nullptr;
            const std::string code = state ? state : "";
            if (code == "23505" || code == "23503") {
                throw ApiError{409, "CONFLICT", "Duplicate record or related record prevents operation"};
            }
            if (code.substr(0, 2) == "22" || code == "23514" || code == "23502") {
                throw invalid;
            }
            if (raw) {
                std::cerr << "PostgreSQL operation failed, SQLSTATE " << code << '\n';
            }
            throw ApiError{500, "DATABASE_ERROR", "Database operation failed"};
        }
        auto rows = Json::array();
        for (int row = 0; row < PQntuples(raw); ++row) {
            rows.push_back(Json::parse(PQgetvalue(raw, row, 0)));
        }
        return rows;
    }
};

Json one(const Json& rows) {
    if (rows.empty()) {
        throw missing;
    }
    return rows.front();
}

Json body(const Request& req) {
    auto value = Json::parse(req.body, nullptr, false);
    if (!value.is_object()) {
        throw invalid;
    }
    return value;
}

std::string field(const Json& data, const char* name, size_t max = 120, size_t min = 1) {
    auto entry = data.find(name);
    if (entry == data.end() || !entry->is_string()) {
        throw invalid;
    }
    const auto value = entry->get<std::string>();
    if (value.size() < min || value.size() > max ||
        std::any_of(value.begin(), value.end(), [](unsigned char ch) { return ch < 32; })) {
        throw invalid;
    }
    return value;
}

std::string loginName(const Json& data) {
    auto value = field(data, "login", 32, 3);
    static const std::regex syntax("[A-Za-z0-9_][A-Za-z0-9_.-]{2,31}");
    if (!std::regex_match(value, syntax)) throw invalid;
    std::transform(value.begin(), value.end(), value.begin(),
                   [](unsigned char ch) { return static_cast<char>(std::tolower(ch)); });
    return value;
}

std::string optionalField(const Json& data, const char* name, size_t max = 120) {
    return data.contains(name) ? field(data, name, max) : "";
}

std::string booleanField(const Json& data, const char* name) {
    if (!data.contains(name)) {
        return "";
    }
    if (!data[name].is_boolean()) {
        throw invalid;
    }
    return data[name].get<bool>() ? "true" : "false";
}

std::string uuid(const std::string& value) {
    static const std::regex syntax("[0-9a-fA-F]{8}(-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}");
    if (!std::regex_match(value, syntax)) {
        throw invalid;
    }
    return value;
}

// Upgrade existing volumes without changing account IDs, passwords or sessions.
void migrateLogins() {
    Db db;
    db.run(R"(
        DO $migration$
        DECLARE item record; base text; candidate text; n integer;
        BEGIN
            LOCK TABLE accounts IN ACCESS EXCLUSIVE MODE;
            IF NOT EXISTS (SELECT 1 FROM information_schema.columns
                WHERE table_schema='airport' AND table_name='accounts' AND column_name='login') THEN
                ALTER TABLE accounts ADD COLUMN login varchar(32) UNIQUE;
                ALTER TABLE accounts ALTER COLUMN email DROP NOT NULL;
                FOR item IN SELECT id,email FROM accounts
                    ORDER BY CASE WHEN email IN ('admin@example.com','operator@example.com','user@example.com')
                        THEN 0 ELSE 1 END,id LOOP
                    base := left(regexp_replace(lower(split_part(item.email,'@',1)), '[^a-z0-9_.-]', '_', 'g'),32);
                    IF base !~ '^[a-z0-9_]' OR length(base)<3 THEN base := left('user_'||base,32); END IF;
                    candidate := base;
                    n := 1;
                    WHILE EXISTS (SELECT 1 FROM accounts WHERE login=candidate) LOOP
                        n := n+1;
                        candidate := left(base,31-length(n::text))||'_'||n;
                    END LOOP;
                    UPDATE accounts SET login=candidate WHERE id=item.id;
                END LOOP;
                ALTER TABLE accounts ALTER COLUMN login SET NOT NULL;
            END IF;
        END $migration$;
    )");
}

const std::string accountJson = R"(json_build_object(
    'id', id, 'login', login, 'fullName', full_name, 'role', role,
    'emailConfirmed', email_confirmed, 'isBlocked', is_blocked))";

const std::string airportJson = "json_build_object('id',id,'name',name,'city',city,'country',country)";

const std::string flightJson = R"(json_build_object(
    'id', f.id, 'flightNumber', f.flight_number, 'departureAirportId', f.departure_airport_id,
    'arrivalAirportId', f.arrival_airport_id, 'departureAt', f.departure_at,
    'arrivalAt', f.arrival_at, 'status', f.status,
    'departureAirport', json_build_object('id',d.id,'name',d.name,'city',d.city,'country',d.country),
    'arrivalAirport', json_build_object('id',a.id,'name',a.name,'city',a.city,'country',a.country)))";

const std::string flightsFrom = R"( FROM flights f
    JOIN airports d ON d.id=f.departure_airport_id
    JOIN airports a ON a.id=f.arrival_airport_id)";

std::string bearer(const Request& req) {
    const auto header = req.get_header_value("Authorization");
    if (header.size() != 71 || header.compare(0, 7, "Bearer ") != 0 ||
        header.find_first_not_of("0123456789abcdef", 7) != std::string::npos) {
        throw unauthorized;
    }
    return header.substr(7);
}

Json identity(Db& db, const Request& req) {
    const auto rows = db.run(
        "SELECT " + accountJson + " FROM accounts WHERE id IN (SELECT account_id "
        "FROM tokens WHERE token_hash=digest($1,'sha256') AND purpose='session' AND expires_at>now())",
        {bearer(req)});
    if (rows.empty()) {
        throw unauthorized;
    }
    auto account = rows.front();
    if (account.at("isBlocked") == true) {
        throw forbidden;
    }
    return account;
}

enum class Access { Public, Account, Staff, Admin };

Json authorize(Db& db, const Request& req, Access access) {
    if (access == Access::Public) {
        return nullptr;
    }
    auto account = identity(db, req);
    const auto role = account.at("role");
    if ((access == Access::Admin && role != "ADMIN") ||
        (access == Access::Staff && role != "ADMIN" && role != "OPERATOR")) {
        throw forbidden;
    }
    return account;
}

std::string issueToken(Db& db, const std::string& id, const char* purpose, const char* ttl) {
    return one(db.run(R"(
        WITH secret AS (SELECT encode(gen_random_bytes(32),'hex') AS value),
        saved AS (
            INSERT INTO tokens (token_hash,account_id,purpose,expires_at)
            SELECT digest(value,'sha256'), $1::uuid, $2, now()+$3::interval FROM secret
        )
        SELECT to_json(value) FROM secret)", {id, purpose, ttl})).get<std::string>();
}

struct MailData {
    std::string message;
    size_t read = 0;
};

size_t readMail(char* buffer, size_t size, size_t count, void* context) {
    auto& mail = *static_cast<MailData*>(context);
    const size_t length = std::min(size * count, mail.message.size() - mail.read);
    std::memcpy(buffer, mail.message.data() + mail.read, length);
    mail.read += length;
    return length;
}

void mailToken(const std::string& to, const char* action, const std::string& token) {
    const auto sender = setting("SMTP_FROM", "airport@example.com");
    MailData mail{"From: <" + std::string(sender) + ">\r\nTo: <" + to +
                  ">\r\nSubject: Airport account " + action +
                  "\r\nContent-Type: text/plain; charset=utf-8\r\n\r\nToken: " + token + "\r\n"};
    std::unique_ptr<CURL, decltype(&curl_easy_cleanup)> smtp(curl_easy_init(), curl_easy_cleanup);
    std::unique_ptr<curl_slist, decltype(&curl_slist_free_all)> recipients(
        curl_slist_append(nullptr, to.c_str()), curl_slist_free_all);
    if (!smtp || !recipients) {
        throw ApiError{503, "EMAIL_UNAVAILABLE", "Email service unavailable"};
    }
    curl_easy_setopt(smtp.get(), CURLOPT_URL, setting("SMTP_URL", "smtp://127.0.0.1:1025"));
    const std::string login = setting("SMTP_USER", "");
    if (!login.empty()) {
        curl_easy_setopt(smtp.get(), CURLOPT_USE_SSL, CURLUSESSL_ALL);
        curl_easy_setopt(smtp.get(), CURLOPT_USERNAME, login.c_str());
        curl_easy_setopt(smtp.get(), CURLOPT_PASSWORD, setting("SMTP_PASSWORD", ""));
    }
    curl_easy_setopt(smtp.get(), CURLOPT_MAIL_FROM, sender);
    curl_easy_setopt(smtp.get(), CURLOPT_MAIL_RCPT, recipients.get());
    curl_easy_setopt(smtp.get(), CURLOPT_READFUNCTION, readMail);
    curl_easy_setopt(smtp.get(), CURLOPT_READDATA, &mail);
    curl_easy_setopt(smtp.get(), CURLOPT_UPLOAD, 1L);
    curl_easy_setopt(smtp.get(), CURLOPT_TIMEOUT, 8L);
    if (curl_easy_perform(smtp.get()) != CURLE_OK) {
        throw ApiError{503, "EMAIL_UNAVAILABLE", "Email service unavailable"};
    }
}

using Handler = std::function<void(const Request&, Response&, Db&, const Json&)>;

auto secured(Access access, Handler handler) {
    return [access, handler](const Request& req, Response& res) {
        try {
            Db db;
            const auto account = authorize(db, req, access);
            handler(req, res, db, account);
        } catch (const ApiError& e) {
            error(res, e);
        } catch (const std::exception& e) {
            std::cerr << "Unexpected request failure: " << e.what() << '\n';
            error(res, {500, "INTERNAL_ERROR", "Internal server error"});
        }
    };
}

void authRoutes(httplib::Server& server) {
    server.Post("/api/v1/auth/register", secured(Access::Public,
        [](const Request& req, Response& res, Db& db, const Json&) {
            const auto data = body(req);
            const auto login = loginName(data);
            db.run("BEGIN");
            auto account = one(db.run("INSERT INTO accounts(login,password_hash,full_name,role) "
                "VALUES ($1,crypt($2,gen_salt('bf',11)),$3,'USER') RETURNING " + accountJson,
                {login, field(data, "password", 72, 8),
                 data.contains("fullName") ? field(data, "fullName") : login}));
            account["token"] = issueToken(db, account.at("id"), "session", "12 hours");
            db.run("COMMIT");
            success(res, account, 201);
        }));

    server.Post("/api/v1/auth/confirm-email", secured(Access::Public,
        [](const Request& req, Response& res, Db& db, const Json&) {
            one(db.run(R"(
                WITH consumed AS (
                    DELETE FROM tokens WHERE token_hash=digest($1,'sha256')
                    AND purpose='confirm' AND expires_at>now() RETURNING account_id
                )
                UPDATE accounts SET email_confirmed=true
                WHERE id IN (SELECT account_id FROM consumed) RETURNING 'true'::json)",
                {field(body(req), "token", 64, 64)}));
            success(res, {{"emailConfirmed", true}});
        }));

    server.Post("/api/v1/auth/login", secured(Access::Public,
        [](const Request& req, Response& res, Db& db, const Json&) {
            const auto data = body(req);
            const auto rows = db.run("SELECT " + accountJson + " FROM accounts "
                "WHERE login=$1 AND password_hash=crypt($2,password_hash)",
                {loginName(data), field(data, "password", 72)});
            if (rows.empty()) {
                throw ApiError{401, "INVALID_CREDENTIALS", "Invalid login or password"};
            }
            auto account = rows.front();
            if (account.at("isBlocked") == true) {
                throw ApiError{403, "ACCOUNT_BLOCKED", "Account is blocked"};
            }
            account["token"] = issueToken(db, account.at("id"), "session", "12 hours");
            success(res, account);
        }));

    server.Post("/api/v1/auth/password/request", secured(Access::Public,
        [](const Request& req, Response& res, Db& db, const Json&) {
            const auto rows = db.run(
                "SELECT json_build_object('id',id,'email',email) FROM accounts "
                "WHERE login=$1 AND email IS NOT NULL AND NOT is_blocked",
                {loginName(body(req))});
            if (!rows.empty()) {
                db.run("BEGIN");
                mailToken(rows.front().at("email"), "password reset",
                          issueToken(db, rows.front().at("id"), "reset", "30 minutes"));
                db.run("COMMIT");
            }
            success(res, {{"accepted", true}}, 202);
        }));

    server.Post("/api/v1/auth/password/reset", secured(Access::Public,
        [](const Request& req, Response& res, Db& db, const Json&) {
            const auto data = body(req);
            db.run("BEGIN");
            const auto id = one(db.run(R"(
                DELETE FROM tokens USING accounts WHERE tokens.account_id=accounts.id
                AND accounts.login=$1 AND NOT accounts.is_blocked AND token_hash=digest($2,'sha256')
                AND purpose='reset' AND expires_at>now() RETURNING to_json(account_id))",
                {loginName(data), field(data, "token", 64, 64)}));
            db.run("UPDATE accounts SET password_hash=crypt($2,gen_salt('bf',11)),email_confirmed=true WHERE id=$1::uuid",
                   {id, field(data, "newPassword", 72, 8)});
            db.run("DELETE FROM tokens WHERE account_id=$1::uuid", {id});
            db.run("COMMIT");
            success(res, {{"passwordReset", true}});
        }));

    server.Post("/api/v1/auth/logout", secured(Access::Account,
        [](const Request& req, Response& res, Db& db, const Json&) {
            db.run("DELETE FROM tokens WHERE token_hash=digest($1,'sha256') AND purpose='session'",
                   {bearer(req)});
            success(res, {{"loggedOut", true}});
        }));

    server.Get("/api/v1/account", secured(Access::Account,
        [](const Request&, Response& res, Db&, const Json& account) { success(res, account); }));

    server.Patch("/api/v1/account", secured(Access::Account,
        [](const Request& req, Response& res, Db& db, const Json& account) {
            const auto data = body(req);
            if (data.size() != 1 || !data.contains("fullName")) {
                throw invalid;
            }
            success(res, one(db.run("UPDATE accounts SET full_name=$2 WHERE id=$1::uuid RETURNING " +
                accountJson, {account.at("id"), field(data, "fullName")})));
        }));
}

Json flight(Db& db, const std::string& id) {
    return one(db.run("SELECT " + flightJson + flightsFrom + " WHERE f.id=$1::uuid", {id}));
}

Params flightParams(const Json& data, bool partial) {
    Params values;
    for (const auto name : {"flightNumber", "departureAirportId", "arrivalAirportId",
                            "departureAt", "arrivalAt", "status"}) {
        values.push_back(partial ? optionalField(data, name) : field(data, name));
    }
    for (const auto index : {1, 2}) {
        if (!values[index].empty()) {
            uuid(values[index]);
        }
    }
    if (partial && std::all_of(values.begin(), values.end(), [](const auto& value) { return value.empty(); })) {
        throw invalid;
    }
    return values;
}

void checkFlightAirports(Db& db, const Params& values) {
    for (const auto index : {1, 2}) {
        if (!values[index].empty()) {
            one(db.run("SELECT to_json(id) FROM airports WHERE id=$1::uuid FOR KEY SHARE", {values[index]}));
        }
    }
}

void flightRoutes(httplib::Server& server) {
    auto search = secured(Access::Public, [](const Request& req, Response& res, Db& db, const Json&) {
        const auto date = req.get_param_value("date");
        static const std::regex dateSyntax("[0-9]{4}-[0-9]{2}-[0-9]{2}");
        if (!date.empty() && !std::regex_match(date, dateSyntax)) {
            throw invalid;
        }
        success(res, db.run("SELECT " + flightJson + flightsFrom + R"(
            WHERE ($1='' OR lower(f.flight_number)=lower($1))
              AND ($2='' OR lower(d.city || '-' || a.city)=lower($2)
                   OR lower(d.name || '-' || a.name)=lower($2))
              AND ($3='' OR (f.departure_at AT TIME ZONE 'Europe/Minsk')::date=NULLIF($3,'')::date)
            ORDER BY f.departure_at, f.id)",
            {req.get_param_value("flightNumber"), req.get_param_value("direction"), date}));
    });
    server.Get("/api/v1/flights", search);
    server.Get("/api/v1/flights/search", search);
    const auto route = "/api/v1/flights/([^/]+)";
    server.Get(route, secured(Access::Public,
        [](const Request& req, Response& res, Db& db, const Json&) {
            success(res, flight(db, uuid(req.matches[1])));
        }));
    server.Post("/api/v1/flights", secured(Access::Staff,
        [](const Request& req, Response& res, Db& db, const Json&) {
            const auto values = flightParams(body(req), false);
            db.run("BEGIN");
            checkFlightAirports(db, values);
            const auto id = one(db.run(R"(
                INSERT INTO flights (flight_number,departure_airport_id,arrival_airport_id,
                    departure_at,arrival_at,status)
                VALUES ($1,$2::uuid,$3::uuid,$4::timestamptz,$5::timestamptz,$6) RETURNING to_json(id))", values));
            const auto result = flight(db, id);
            db.run("COMMIT");
            success(res, result, 201);
        }));
    server.Patch(route, secured(Access::Staff,
        [](const Request& req, Response& res, Db& db, const Json&) {
            auto values = flightParams(body(req), true);
            auto id = uuid(req.matches[1]);
            db.run("BEGIN");
            checkFlightAirports(db, values);
            values.push_back(id);
            one(db.run(R"(
                UPDATE flights SET flight_number=coalesce(nullif($1,''),flight_number),
                  departure_airport_id=coalesce(nullif($2,'')::uuid,departure_airport_id),
                  arrival_airport_id=coalesce(nullif($3,'')::uuid,arrival_airport_id),
                  departure_at=coalesce(nullif($4,'')::timestamptz,departure_at),
                  arrival_at=coalesce(nullif($5,'')::timestamptz,arrival_at),
                  status=coalesce(nullif($6,''),status) WHERE id=$7::uuid RETURNING to_json(id))", values));
            const auto result = flight(db, id);
            db.run("COMMIT");
            success(res, result);
        }));
    server.Delete(route, secured(Access::Staff,
        [](const Request& req, Response& res, Db& db, const Json&) {
            one(db.run("DELETE FROM flights WHERE id=$1::uuid RETURNING 'true'::json", {uuid(req.matches[1])}));
            success(res, {{"deleted", true}});
        }));
}

void adminRoutes(httplib::Server& server) {
    const auto airports = "/api/v1/airports";
    const auto airport = "/api/v1/airports/([^/]+)";
    server.Get(airports, secured(Access::Admin,
        [](const Request&, Response& res, Db& db, const Json&) {
            success(res, db.run("SELECT " + airportJson + " FROM airports ORDER BY name,id"));
        }));
    server.Post(airports, secured(Access::Admin,
        [](const Request& req, Response& res, Db& db, const Json&) {
            const auto data = body(req);
            success(res, one(db.run("INSERT INTO airports(name,city,country) VALUES ($1,$2,$3) RETURNING " +
                airportJson, {field(data, "name"), field(data, "city"), field(data, "country")})), 201);
        }));
    server.Patch(airport, secured(Access::Admin,
        [](const Request& req, Response& res, Db& db, const Json&) {
            const auto data = body(req);
            Params values{optionalField(data, "name"), optionalField(data, "city"), optionalField(data, "country")};
            if (values[0].empty() && values[1].empty() && values[2].empty()) {
                throw invalid;
            }
            values.push_back(uuid(req.matches[1]));
            success(res, one(db.run(R"(
                UPDATE airports SET name=coalesce(nullif($1,''),name),city=coalesce(nullif($2,''),city),
                country=coalesce(nullif($3,''),country) WHERE id=$4::uuid RETURNING )" + airportJson, values)));
        }));
    server.Delete(airport, secured(Access::Admin,
        [](const Request& req, Response& res, Db& db, const Json&) {
            one(db.run("DELETE FROM airports WHERE id=$1::uuid RETURNING 'true'::json", {uuid(req.matches[1])}));
            success(res, {{"deleted", true}});
        }));

    const auto operators = "/api/v1/admin/operators";
    server.Get(operators, secured(Access::Admin,
        [](const Request&, Response& res, Db& db, const Json&) {
            success(res, db.run("SELECT " + accountJson + " FROM accounts WHERE role='OPERATOR' ORDER BY login"));
        }));
    server.Post(operators, secured(Access::Admin,
        [](const Request& req, Response& res, Db& db, const Json&) {
            const auto data = body(req);
            success(res, one(db.run(R"(
                INSERT INTO accounts(login,password_hash,full_name,role)
                VALUES ($1,crypt($2,gen_salt('bf',11)),$3,'OPERATOR') RETURNING )" +
                accountJson, {loginName(data), field(data, "password", 72, 8), field(data, "fullName")})), 201);
        }));
    server.Patch("/api/v1/admin/operators/([^/]+)", secured(Access::Admin,
        [](const Request& req, Response& res, Db& db, const Json&) {
            const auto data = body(req);
            const auto name = optionalField(data, "fullName");
            const auto blocked = booleanField(data, "isBlocked");
            if (name.empty() && blocked.empty()) {
                throw invalid;
            }
            db.run("BEGIN");
            const auto id = uuid(req.matches[1]);
            const auto account = one(db.run(R"(
                UPDATE accounts SET full_name=coalesce(nullif($1,''),full_name),
                    is_blocked=coalesce(nullif($2,'')::boolean,is_blocked)
                WHERE id=$3::uuid AND role='OPERATOR' RETURNING )" + accountJson, {name, blocked, id}));
            if (blocked == "true") {
                db.run("DELETE FROM tokens WHERE account_id=$1::uuid", {id});
            }
            db.run("COMMIT");
            success(res, account);
        }));

    server.Patch("/api/v1/staff/users/([^/]+)", secured(Access::Staff,
        [](const Request& req, Response& res, Db& db, const Json&) {
            const auto data = body(req);
            if (data.size() != 1 || !data.contains("fullName")) {
                throw invalid;
            }
            success(res, one(db.run("UPDATE accounts SET full_name=$2 WHERE id=$1::uuid AND role='USER' "
                "RETURNING " + accountJson, {uuid(req.matches[1]), field(data, "fullName")})));
        }));
}

void rateLimit(httplib::Server& server) {
    using Clock = std::chrono::steady_clock;
    const unsigned limit = static_cast<unsigned>(std::max(1, std::stoi(setting("RATE_LIMIT", "120"))));
    auto mutex = std::make_shared<std::mutex>();
    auto state = std::make_shared<std::map<std::string, unsigned>>();
    auto reset = std::make_shared<Clock::time_point>(Clock::now() + std::chrono::minutes(1));
    server.set_pre_routing_handler([mutex, state, reset, limit](const Request& req, Response& res) {
        using Result = httplib::Server::HandlerResponse;
        if (req.path.compare(0, 8, "/api/v1/") != 0) {
            return Result::Unhandled;
        }
        std::lock_guard<std::mutex> lock(*mutex);
        const auto now = Clock::now();
        if (now >= *reset) {
            state->clear();
            *reset = now + std::chrono::minutes(1);
        }
        auto& hits = (*state)[req.remote_addr];
        if (hits >= limit) {
            res.set_header("Retry-After", std::to_string(std::chrono::ceil<std::chrono::seconds>(*reset - now).count()));
            error(res, {429, "RATE_LIMIT_EXCEEDED", "Too many requests"});
            return Result::Handled;
        }
        ++hits;
        return Result::Unhandled;
    });
}
} // namespace

void registerAirportRoutes(httplib::Server& server) {
    curl_global_init(CURL_GLOBAL_DEFAULT);
    migrateLogins();
    rateLimit(server);
    authRoutes(server);
    flightRoutes(server);
    adminRoutes(server);
    server.Get("/health", secured(Access::Public,
        [](const Request&, Response& res, Db&, const Json&) { success(res, {{"status", "ok"}}); }));
    server.set_mount_point("/", "./web");
    server.set_error_handler([](const Request&, Response& res) {
        if (res.body.empty()) {
            error(res, {res.status, "HTTP_ERROR", "Request could not be served"});
        }
    });
}


