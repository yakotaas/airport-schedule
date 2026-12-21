import hashlib
import os
import re
import secrets
import uuid
from datetime import datetime, date, timedelta, timezone
from functools import wraps

from flask import (
    Flask,
    Response,
    flash,
    jsonify,
    redirect,
    render_template,
    request,
    session,
    url_for,
)
from flask_sqlalchemy import SQLAlchemy
from werkzeug.security import check_password_hash, generate_password_hash

app = Flask(__name__)
app.config["SECRET_KEY"] = os.environ.get("SECRET_KEY", "airport-demo-secret")

database_url = os.environ.get("DATABASE_URL", "sqlite:///airport.db")
if database_url.startswith("postgres://"):
    database_url = database_url.replace("postgres://", "postgresql://", 1)
app.config["SQLALCHEMY_DATABASE_URI"] = database_url
app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False

db = SQLAlchemy(app)

LOGIN_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.-]{2,31}$")
ALLOWED_STATUSES = {
    "По расписанию",
    "Регистрация",
    "Посадка",
    "Задержан",
    "Отменён",
    "Вылетел",
}


class Account(db.Model):
    id = db.Column(db.String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    login = db.Column(db.String(32), unique=True, nullable=False)
    password_hash = db.Column(db.String(256), nullable=False)
    full_name = db.Column(db.String(120), nullable=False)
    role = db.Column(db.String(20), nullable=False, default="USER")
    is_blocked = db.Column(db.Boolean, nullable=False, default=False)

    def to_dict(self):
        return {
            "id": self.id,
            "login": self.login,
            "fullName": self.full_name,
            "role": self.role,
            "isBlocked": self.is_blocked,
        }


class Token(db.Model):
    token_hash = db.Column(db.String(64), primary_key=True)
    account_id = db.Column(
        db.String(36), db.ForeignKey("account.id", ondelete="CASCADE"), nullable=False
    )
    purpose = db.Column(db.String(20), nullable=False, default="session")
    expires_at = db.Column(db.DateTime, nullable=False)


class Flight(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    flight_number = db.Column(db.String(12), nullable=False)
    destination = db.Column(db.String(80), nullable=False)
    flight_date = db.Column(db.Date, nullable=False)
    departure_time = db.Column(db.String(5), nullable=False)
    status = db.Column(db.String(30), nullable=False, default="По расписанию")

    def to_dict(self):
        return {
            "id": self.id,
            "flightNumber": self.flight_number,
            "destination": self.destination,
            "date": self.flight_date.isoformat(),
            "departureTime": self.departure_time,
            "status": self.status,
        }


def utcnow_naive():
    return datetime.now(timezone.utc).replace(tzinfo=None)


def normalize_login(value):
    if not isinstance(value, str) or not LOGIN_RE.match(value):
        return None
    return value.lower()


def is_valid_uuid(value):
    try:
        uuid.UUID(str(value))
        return True
    except ValueError:
        return False


def issue_token(account_id, hours=12):
    raw_token = secrets.token_hex(32)
    token_hash = hashlib.sha256(raw_token.encode("utf-8")).hexdigest()
    db.session.add(
        Token(
            token_hash=token_hash,
            account_id=account_id,
            purpose="session",
            expires_at=utcnow_naive() + timedelta(hours=hours),
        )
    )
    return raw_token


def api_success(data, status=200):
    return jsonify({"data": data}), status


def api_error(code, message, status):
    return jsonify({"error": {"code": code, "message": message}}), status


def seed_data():
    if Flight.query.count() == 0:
        examples = [
            Flight(
                flight_number="SU 120",
                destination="Москва",
                flight_date=date(2027, 1, 12),
                departure_time="08:30",
                status="По расписанию",
            ),
            Flight(
                flight_number="LH 204",
                destination="Берлин",
                flight_date=date(2027, 1, 12),
                departure_time="10:15",
                status="Регистрация",
            ),
            Flight(
                flight_number="TK 551",
                destination="Стамбул",
                flight_date=date(2027, 1, 13),
                departure_time="14:40",
                status="По расписанию",
            ),
            Flight(
                flight_number="AF 890",
                destination="Париж",
                flight_date=date(2027, 1, 14),
                departure_time="18:20",
                status="Задержан",
            ),
        ]
        db.session.add_all(examples)

    if Account.query.count() == 0:
        demo_accounts = [
            Account(
                login="admin",
                password_hash=generate_password_hash(
                    os.environ.get("AIRPORT_ADMIN_PASSWORD", "AdminPass123")
                ),
                full_name="Администратор",
                role="ADMIN",
            ),
            Account(
                login="operator",
                password_hash=generate_password_hash(
                    os.environ.get("AIRPORT_OPERATOR_PASSWORD", "OperatorPass123")
                ),
                full_name="Оператор расписания",
                role="OPERATOR",
            ),
            Account(
                login="user",
                password_hash=generate_password_hash(
                    os.environ.get("AIRPORT_USER_PASSWORD", "UserPass123")
                ),
                full_name="Пассажир",
                role="USER",
            ),
        ]
        db.session.add_all(demo_accounts)

    db.session.commit()


with app.app_context():
    db.create_all()
    seed_data()


def get_current_user():
    account_id = session.get("account_id")
    if not account_id:
        return None
    account = db.session.get(Account, account_id)
    if not account or account.is_blocked:
        session.pop("account_id", None)
        return None
    return account


@app.context_processor
def inject_user():
    return {"current_user": get_current_user()}


def web_roles_required(*roles):
    def decorator(fn):
        @wraps(fn)
        def wrapper(*args, **kwargs):
            user = get_current_user()
            if not user:
                flash("Для выполнения действия необходимо войти в систему.", "error")
                return redirect(url_for("index"))
            if roles and user.role not in roles:
                flash("Недостаточно прав для этого действия.", "error")
                return redirect(url_for("index"))
            return fn(*args, **kwargs)

        return wrapper

    return decorator


def require_api_auth(*roles):
    def decorator(fn):
        @wraps(fn)
        def wrapper(*args, **kwargs):
            header = request.headers.get("Authorization", "")
            if not header.startswith("Bearer "):
                return api_error("UNAUTHORIZED", "Valid bearer session required", 401)
            raw_token = header[7:].strip()
            if len(raw_token) != 64 or any(c not in "0123456789abcdef" for c in raw_token):
                return api_error("UNAUTHORIZED", "Valid bearer session required", 401)

            token_hash = hashlib.sha256(raw_token.encode("utf-8")).hexdigest()
            token = Token.query.filter(
                Token.token_hash == token_hash,
                Token.purpose == "session",
                Token.expires_at > utcnow_naive(),
            ).first()
            if not token:
                return api_error("UNAUTHORIZED", "Valid bearer session required", 401)

            account = db.session.get(Account, token.account_id)
            if not account:
                return api_error("UNAUTHORIZED", "Valid bearer session required", 401)
            if account.is_blocked:
                return api_error("FORBIDDEN", "Account is blocked", 403)
            if roles and account.role not in roles:
                return api_error("FORBIDDEN", "Insufficient permission", 403)

            request.api_account = account
            request.api_token_hash = token_hash
            return fn(*args, **kwargs)

        return wrapper

    return decorator


# ---------------- Веб-страницы и формы ----------------


@app.route("/")
def index():
    selected_date = request.args.get("date", "")
    query = Flight.query
    if selected_date:
        try:
            query = query.filter_by(
                flight_date=datetime.strptime(selected_date, "%Y-%m-%d").date()
            )
        except ValueError:
            flash("Некорректная дата.", "error")
    flights = query.order_by(Flight.flight_date, Flight.departure_time).all()
    return render_template("index.html", flights=flights, selected_date=selected_date)


@app.post("/login")
def web_login():
    login = normalize_login(request.form.get("login", "").strip())
    password = request.form.get("password", "")
    if not login or not password:
        flash("Укажите корректный логин и пароль.", "error")
        return redirect(url_for("index"))

    account = Account.query.filter_by(login=login).first()
    if not account or not check_password_hash(account.password_hash, password):
        flash("Неверный логин или пароль.", "error")
        return redirect(url_for("index"))
    if account.is_blocked:
        flash("Учётная запись заблокирована.", "error")
        return redirect(url_for("index"))

    session["account_id"] = account.id
    flash(f"Добро пожаловать, {account.full_name}!", "success")
    return redirect(url_for("index"))


@app.post("/register")
def web_register():
    login = normalize_login(request.form.get("login", "").strip())
    password = request.form.get("password", "")
    full_name = request.form.get("full_name", "").strip()

    if not login:
        flash("Логин: от 3 до 32 символов (латиница, цифры, _ . -).", "error")
        return redirect(url_for("index"))
    if len(password) < 8 or len(password.encode("utf-8")) > 72:
        flash("Пароль должен быть от 8 до 72 символов.", "error")
        return redirect(url_for("index"))
    if len(full_name) > 120:
        flash("Слишком длинное имя.", "error")
        return redirect(url_for("index"))
    if Account.query.filter_by(login=login).first():
        flash("Пользователь с таким логином уже существует.", "error")
        return redirect(url_for("index"))

    account = Account(
        login=login,
        password_hash=generate_password_hash(password),
        full_name=full_name or login,
        role="USER",
    )
    db.session.add(account)
    db.session.commit()
    session["account_id"] = account.id
    flash("Регистрация выполнена. Вы вошли как пассажир.", "success")
    return redirect(url_for("index"))


@app.post("/logout")
def web_logout():
    session.pop("account_id", None)
    flash("Вы вышли из системы.", "success")
    return redirect(url_for("index"))


@app.post("/profile")
@web_roles_required("USER", "OPERATOR", "ADMIN")
def web_profile():
    full_name = request.form.get("full_name", "").strip()
    if not full_name or len(full_name) > 120:
        flash("ФИО должно быть от 1 до 120 символов.", "error")
        return redirect(url_for("index"))
    user = get_current_user()
    user.full_name = full_name
    db.session.commit()
    flash("Профиль обновлён.", "success")
    return redirect(url_for("index"))


@app.post("/flights/add")
@web_roles_required("OPERATOR", "ADMIN")
def add_flight():
    flight_number = request.form.get("flight_number", "").strip()
    destination = request.form.get("destination", "").strip()
    flight_date = request.form.get("flight_date", "").strip()
    departure_time = request.form.get("departure_time", "").strip()
    status = request.form.get("status", "По расписанию").strip()

    if not all([flight_number, destination, flight_date, departure_time]):
        flash("Заполните все обязательные поля.", "error")
        return redirect(url_for("index"))

    try:
        parsed_date = datetime.strptime(flight_date, "%Y-%m-%d").date()
        datetime.strptime(departure_time, "%H:%M")
    except ValueError:
        flash("Проверьте формат даты или времени.", "error")
        return redirect(url_for("index"))

    if len(flight_number) > 12 or len(destination) > 80:
        flash("Слишком длинный номер рейса или город.", "error")
        return redirect(url_for("index"))
    if status not in ALLOWED_STATUSES:
        status = "По расписанию"

    db.session.add(
        Flight(
            flight_number=flight_number,
            destination=destination,
            flight_date=parsed_date,
            departure_time=departure_time,
            status=status,
        )
    )
    db.session.commit()
    flash("Рейс успешно добавлен.", "success")
    return redirect(url_for("index"))


@app.post("/flights/<int:flight_id>/status")
@web_roles_required("OPERATOR", "ADMIN")
def update_flight_status(flight_id):
    flight = db.session.get(Flight, flight_id)
    new_status = request.form.get("status", "").strip()
    if not flight:
        flash("Рейс не найден.", "error")
    elif new_status not in ALLOWED_STATUSES:
        flash("Некорректный статус рейса.", "error")
    else:
        flight.status = new_status
        db.session.commit()
        flash("Статус рейса обновлён.", "success")
    return redirect(url_for("index"))


@app.post("/flights/<int:flight_id>/delete")
@web_roles_required("OPERATOR", "ADMIN")
def delete_flight(flight_id):
    flight = db.session.get(Flight, flight_id)
    if flight:
        db.session.delete(flight)
        db.session.commit()
        flash("Рейс удалён.", "success")
    else:
        flash("Рейс не найден.", "error")
    return redirect(url_for("index"))


# ---------------- Swagger UI и OpenAPI ----------------


@app.get("/openapi.yaml")
def openapi_spec():
    spec_path = os.path.join(app.root_path, "openapi.yaml")
    try:
        with open(spec_path, "r", encoding="utf-8") as f:
            return Response(f.read(), mimetype="text/yaml; charset=utf-8")
    except OSError:
        return api_error("SPEC_UNAVAILABLE", "OpenAPI specification not found", 500)


@app.get("/swagger")
def swagger_ui():
    html = """<!DOCTYPE html>
<html lang="ru">
<head>
  <meta charset="UTF-8">
  <title>Swagger UI — SKYPORT API</title>
  <link rel="stylesheet" href="https://unpkg.com/swagger-ui-dist@5/swagger-ui.css">
</head>
<body>
  <div id="swagger-ui"></div>
  <script src="https://unpkg.com/swagger-ui-dist@5/swagger-ui-bundle.js"></script>
  <script>
    SwaggerUIBundle({
      url: "/openapi.yaml",
      dom_id: "#swagger-ui"
    });
  </script>
</body>
</html>"""
    return Response(html, mimetype="text/html; charset=utf-8")


# ---------------- REST API v1 ----------------


@app.post("/api/v1/auth/register")
def api_register():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return api_error("VALIDATION_ERROR", "Invalid JSON body", 400)

    login = normalize_login(data.get("login"))
    password = data.get("password")
    full_name = data.get("fullName")
    if not login or not isinstance(password, str):
        return api_error("VALIDATION_ERROR", "Invalid login or password", 400)
    if len(password) < 8 or len(password.encode("utf-8")) > 72:
        return api_error("VALIDATION_ERROR", "Password must be 8 to 72 bytes", 400)
    if full_name is not None and (not isinstance(full_name, str) or not 1 <= len(full_name.strip()) <= 120):
        return api_error("VALIDATION_ERROR", "Invalid fullName", 400)
    if Account.query.filter_by(login=login).first():
        return api_error("CONFLICT", "Login already exists", 409)

    account = Account(
        login=login,
        password_hash=generate_password_hash(password),
        full_name=full_name.strip() if full_name else login,
        role="USER",
    )
    db.session.add(account)
    db.session.flush()
    raw_token = issue_token(account.id)
    db.session.commit()

    payload = account.to_dict()
    payload["token"] = raw_token
    return api_success(payload, 201)


@app.post("/api/v1/auth/login")
def api_login():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return api_error("VALIDATION_ERROR", "Invalid JSON body", 400)

    login = normalize_login(data.get("login"))
    password = data.get("password")
    if not login or not isinstance(password, str) or not password:
        return api_error("VALIDATION_ERROR", "Invalid login or password", 400)

    account = Account.query.filter_by(login=login).first()
    if not account or not check_password_hash(account.password_hash, password):
        return api_error("INVALID_CREDENTIALS", "Invalid login or password", 401)
    if account.is_blocked:
        return api_error("ACCOUNT_BLOCKED", "Account is blocked", 403)

    raw_token = issue_token(account.id)
    db.session.commit()

    payload = account.to_dict()
    payload["token"] = raw_token
    return api_success(payload)


@app.post("/api/v1/auth/logout")
@require_api_auth()
def api_logout():
    Token.query.filter_by(token_hash=request.api_token_hash).delete()
    db.session.commit()
    return api_success({"loggedOut": True})


@app.get("/api/v1/account")
@require_api_auth()
def api_get_account():
    return api_success(request.api_account.to_dict())


@app.patch("/api/v1/account")
@require_api_auth()
def api_patch_account():
    data = request.get_json(silent=True)
    if not isinstance(data, dict) or set(data.keys()) != {"fullName"}:
        return api_error("VALIDATION_ERROR", "Expected only fullName", 400)
    full_name = data.get("fullName")
    if not isinstance(full_name, str) or not 1 <= len(full_name.strip()) <= 120:
        return api_error("VALIDATION_ERROR", "Invalid fullName", 400)

    request.api_account.full_name = full_name.strip()
    db.session.commit()
    return api_success(request.api_account.to_dict())


@app.get("/api/flights")
@app.get("/api/v1/flights")
def api_flights():
    selected_date = request.args.get("date")
    flight_number = request.args.get("flightNumber", "").strip()
    destination = request.args.get("destination", "").strip()

    query = Flight.query
    if selected_date:
        try:
            query = query.filter_by(
                flight_date=datetime.strptime(selected_date, "%Y-%m-%d").date()
            )
        except ValueError:
            return api_error("VALIDATION_ERROR", "Дата должна быть в формате YYYY-MM-DD", 400)
    if flight_number:
        query = query.filter(Flight.flight_number.ilike(f"%{flight_number}%"))
    if destination:
        query = query.filter(Flight.destination.ilike(f"%{destination}%"))

    flights = query.order_by(Flight.flight_date, Flight.departure_time).all()
    return api_success([f.to_dict() for f in flights])


@app.get("/api/v1/flights/<int:flight_id>")
def api_get_flight(flight_id):
    flight = db.session.get(Flight, flight_id)
    if not flight:
        return api_error("NOT_FOUND", "Flight not found", 404)
    return api_success(flight.to_dict())


@app.post("/api/v1/flights")
@require_api_auth("OPERATOR", "ADMIN")
def api_create_flight():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return api_error("VALIDATION_ERROR", "Invalid JSON body", 400)

    flight_number = str(data.get("flightNumber", "")).strip()
    destination = str(data.get("destination", "")).strip()
    flight_date = str(data.get("date", "")).strip()
    departure_time = str(data.get("departureTime", "")).strip()
    status = str(data.get("status", "По расписанию")).strip()

    if not all([flight_number, destination, flight_date, departure_time]):
        return api_error("VALIDATION_ERROR", "Missing required fields", 400)
    if len(flight_number) > 12 or len(destination) > 80 or status not in ALLOWED_STATUSES:
        return api_error("VALIDATION_ERROR", "Invalid field values", 400)

    try:
        parsed_date = datetime.strptime(flight_date, "%Y-%m-%d").date()
        datetime.strptime(departure_time, "%H:%M")
    except ValueError:
        return api_error("VALIDATION_ERROR", "Invalid date or departureTime format", 400)

    flight = Flight(
        flight_number=flight_number,
        destination=destination,
        flight_date=parsed_date,
        departure_time=departure_time,
        status=status,
    )
    db.session.add(flight)
    db.session.commit()
    return api_success(flight.to_dict(), 201)


@app.patch("/api/v1/flights/<int:flight_id>")
@require_api_auth("OPERATOR", "ADMIN")
def api_update_flight(flight_id):
    flight = db.session.get(Flight, flight_id)
    if not flight:
        return api_error("NOT_FOUND", "Flight not found", 404)

    data = request.get_json(silent=True)
    if not isinstance(data, dict) or not data:
        return api_error("VALIDATION_ERROR", "Invalid JSON body", 400)

    changed = False
    if "flightNumber" in data:
        val = str(data["flightNumber"]).strip()
        if not val or len(val) > 12:
            return api_error("VALIDATION_ERROR", "Invalid flightNumber", 400)
        flight.flight_number = val
        changed = True
    if "destination" in data:
        val = str(data["destination"]).strip()
        if not val or len(val) > 80:
            return api_error("VALIDATION_ERROR", "Invalid destination", 400)
        flight.destination = val
        changed = True
    if "date" in data:
        try:
            flight.flight_date = datetime.strptime(str(data["date"]).strip(), "%Y-%m-%d").date()
            changed = True
        except ValueError:
            return api_error("VALIDATION_ERROR", "Invalid date", 400)
    if "departureTime" in data:
        val = str(data["departureTime"]).strip()
        try:
            datetime.strptime(val, "%H:%M")
            flight.departure_time = val
            changed = True
        except ValueError:
            return api_error("VALIDATION_ERROR", "Invalid departureTime", 400)
    if "status" in data:
        val = str(data["status"]).strip()
        if val not in ALLOWED_STATUSES:
            return api_error("VALIDATION_ERROR", "Invalid status", 400)
        flight.status = val
        changed = True

    if not changed:
        return api_error("VALIDATION_ERROR", "No valid fields to update", 400)

    db.session.commit()
    return api_success(flight.to_dict())


@app.delete("/api/v1/flights/<int:flight_id>")
@require_api_auth("OPERATOR", "ADMIN")
def api_delete_flight(flight_id):
    flight = db.session.get(Flight, flight_id)
    if not flight:
        return api_error("NOT_FOUND", "Flight not found", 404)
    db.session.delete(flight)
    db.session.commit()
    return api_success({"deleted": True})


@app.get("/api/v1/admin/operators")
@require_api_auth("ADMIN")
def api_list_operators():
    operators = Account.query.filter_by(role="OPERATOR").order_by(Account.login).all()
    return api_success([op.to_dict() for op in operators])


@app.post("/api/v1/admin/operators")
@require_api_auth("ADMIN")
def api_create_operator():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return api_error("VALIDATION_ERROR", "Invalid JSON body", 400)

    login = normalize_login(data.get("login"))
    password = data.get("password")
    full_name = data.get("fullName")
    if (
        not login
        or not isinstance(password, str)
        or len(password) < 8
        or len(password.encode("utf-8")) > 72
        or not isinstance(full_name, str)
        or not 1 <= len(full_name.strip()) <= 120
    ):
        return api_error("VALIDATION_ERROR", "Invalid operator data", 400)

    if Account.query.filter_by(login=login).first():
        return api_error("CONFLICT", "Login already exists", 409)

    operator = Account(
        login=login,
        password_hash=generate_password_hash(password),
        full_name=full_name.strip(),
        role="OPERATOR",
    )
    db.session.add(operator)
    db.session.commit()
    return api_success(operator.to_dict(), 201)


@app.patch("/api/v1/admin/operators/<operator_id>")
@require_api_auth("ADMIN")
def api_update_operator(operator_id):
    if not is_valid_uuid(operator_id):
        return api_error("VALIDATION_ERROR", "Invalid operator id", 400)

    operator = Account.query.filter_by(id=operator_id, role="OPERATOR").first()
    if not operator:
        return api_error("NOT_FOUND", "Operator not found", 404)

    data = request.get_json(silent=True)
    if not isinstance(data, dict) or not data:
        return api_error("VALIDATION_ERROR", "Invalid JSON body", 400)

    changed = False
    if "fullName" in data:
        val = data["fullName"]
        if not isinstance(val, str) or not 1 <= len(val.strip()) <= 120:
            return api_error("VALIDATION_ERROR", "Invalid fullName", 400)
        operator.full_name = val.strip()
        changed = True
    if "isBlocked" in data:
        if not isinstance(data["isBlocked"], bool):
            return api_error("VALIDATION_ERROR", "Invalid isBlocked", 400)
        operator.is_blocked = data["isBlocked"]
        if operator.is_blocked:
            Token.query.filter_by(account_id=operator.id).delete()
        changed = True

    if not changed:
        return api_error("VALIDATION_ERROR", "No valid fields to update", 400)

    db.session.commit()
    return api_success(operator.to_dict())


@app.get("/health")
def health():
    try:
        db.session.execute(db.text("SELECT 1"))
        return api_success({"status": "ok"})
    except Exception:
        return api_error("DATABASE_UNAVAILABLE", "Database unavailable", 503)


if __name__ == "__main__":
    app.run(debug=True)