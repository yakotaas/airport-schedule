"""Generate OpenAPI in the JSON subset of YAML."""
import json
from pathlib import Path


def ref(name):
    return {"$ref": f"#/components/schemas/{name}"}


def field(description, type="string", **options):
    return {"type": type, "description": description, **options}


def obj(properties, required=()):
    return {"type": "object", "properties": properties, "required": list(required)}


def array(item):
    return {"type": "array", "items": item}


def content(schema):
    return {"application/json": {"schema": schema}}


ident = field("Идентификатор записи", format="uuid")
login = field("Логин", pattern="^[a-zA-Z0-9_][a-zA-Z0-9_.-]{2,31}$", example="teacher")
password = field("Пароль от 8 до 72 байт", format="password", minLength=8, maxLength=72)
token = field("64 шестнадцатеричных символа", pattern="^[0-9a-f]{64}$")
name = field("Фамилия, имя и отчество", maxLength=120)
time = field("Дата и время с часовым смещением", format="date-time")
status = field("Статус рейса", enum=["SCHEDULED", "DELAYED", "CANCELLED", "DEPARTED", "ARRIVED"])
blocked = field("Учётная запись заблокирована", "boolean")
credentials = {"login": login, "password": password, "fullName": name}
airport = {key: field(description, maxLength=120) for key, description in
           [("name", "Название аэропорта"), ("city", "Город"), ("country", "Страна")]}
flight = {
    "flightNumber": field("Опубликованный номер рейса", maxLength=20),
    "departureAirportId": ident, "arrivalAirportId": ident,
    "departureAt": time, "arrivalAt": time, "status": status,
}
account = {
    "id": ident, "login": login, "fullName": name,
    "role": field("Роль пользователя", enum=["USER", "OPERATOR", "ADMIN"]),
    "emailConfirmed": field("Электронная почта подтверждена", "boolean"),
    "isBlocked": blocked,
}
schemas = {
    "Account": obj(account, account),
    "Airport": obj({"id": ident, **airport}, ["id", *airport]),
    "Flight": obj({"id": ident, **flight, "departureAirport": ref("Airport"),
                   "arrivalAirport": ref("Airport")}, ["id", *flight, "departureAirport", "arrivalAirport"]),
    "Error": obj({"error": obj({
        "code": field("Стабильный код ошибки"),
        "message": field("Описание ошибки"),
    }, ["code", "message"])}, ["error"]),
}
spec = {
    "openapi": "3.0.3",
    "info": {"title": "Информационная система «Аэропорт»", "version": "1.1.0"},
    "servers": [{"url": "/"}],
    "components": {"schemas": schemas, "securitySchemes": {
        "bearerSession": {"type": "http", "scheme": "bearer",
                          "description": "Токен сессии из ответа POST /api/v1/auth/login"}
    }},
    "paths": {},
}
errors = {
    400: ("Некорректные данные", "VALIDATION_ERROR"),
    401: ("Требуется действующая сессия или правильный пароль", "UNAUTHORIZED"),
    403: ("Доступ запрещён", "FORBIDDEN"),
    404: ("Ресурс или токен не найден", "NOT_FOUND"),
    409: ("Дубликат или зависимая запись", "CONFLICT"),
    413: ("Тело запроса превышает 1 МиБ", "HTTP_ERROR"),
    429: ("Лимит запросов исчерпан", "RATE_LIMIT_EXCEEDED"),
    500: ("Сбой сервера", "INTERNAL_ERROR"),
    503: ("База данных или SMTP недоступны", "DATABASE_UNAVAILABLE"),
}


def operation(method, suffix, summary, result, *, roles=None, payload=None,
              code=200, failures=(), query=(), raw=False):
    path = "/api/v1" + suffix if suffix != "/health" else suffix
    statuses = set(failures)
    statuses.update((500, 503) if suffix != "/vector/sort" else ())
    if suffix != "/health":
        statuses.add(429)
    if roles:
        statuses.update((401, 403))
    if payload:
        statuses.add(413)
    parameters = [{"in": "query", "name": label, "schema": schema} for label, schema in query]
    if "{id}" in path:
        parameters.append({"in": "path", "name": "id", "required": True, "schema": ident})
    responses = {str(code): {"description": "Успешная операция",
                            "content": content(result if raw else obj({"data": result}, ["data"]))}}
    for status_code in sorted(statuses):
        description, value = errors[status_code]
        schema = obj({"error": field("Сообщение об ошибке")}, ["error"]) if raw and status_code == 400 else ref("Error")
        response = {"description": description, "content": content(schema)}
        if not (raw and status_code == 400):
            response["content"]["application/json"]["example"] = {"error": {"code": value, "message": description}}
        if status_code == 429:
            response["headers"] = {"Retry-After": {"description": "Секунд до повторного запроса",
                                                   "schema": {"type": "integer"}}}
        responses[str(status_code)] = response
    item = {
        "summary": summary,
        "description": f"Доступ: {roles}." if roles else "Публичная операция.",
        "responses": responses,
    }
    if parameters:
        item["parameters"] = parameters
    if roles:
        item["security"] = [{"bearerSession": []}]
    if payload:
        item["requestBody"] = {"required": True, "content": content(payload)}
    spec["paths"].setdefault(path, {})[method] = item


def flag(key, description):
    return obj({key: field(description, "boolean")}, [key])


account_roles = "USER, OPERATOR, ADMIN"
staff = "OPERATOR, ADMIN"
operation("get", "/health", "Проверка соединения с PostgreSQL", obj({"status": field("ok")}, ["status"]))
operation("post", "/auth/register", "Регистрация по логину и паролю с выдачей токена сессии",
          obj({**account, "token": token}, [*account, "token"]),
          payload=obj(credentials, ["login", "password"]), code=201, failures=(400, 409))
operation("post", "/auth/confirm-email", "Подтверждение электронной почты", flag("emailConfirmed", "Адрес подтверждён"),
          payload=obj({"token": token}, ["token"]), failures=(400, 404))
operation("post", "/auth/login", "Вход и получение токена сессии", obj({**account, "token": token}, [*account, "token"]),
          payload=obj({"login": login, "password": field("Пароль", format="password")}, ["login", "password"]),
          failures=(400, 401, 403))
operation("post", "/auth/password/request", "Запрос письма для аккаунтов с привязанной почтой", flag("accepted", "Запрос принят"),
          payload=obj({"login": login}, ["login"]), code=202, failures=(400,))
operation("post", "/auth/password/reset", "Установка нового пароля", flag("passwordReset", "Пароль изменён"),
          payload=obj({"login": login, "newPassword": password, "token": token}, ["login", "newPassword", "token"]),
          failures=(400, 404))
operation("post", "/auth/logout", "Завершение сессии", flag("loggedOut", "Сессия закрыта"), roles=account_roles)
operation("get", "/account", "Личный профиль", ref("Account"), roles=account_roles)
operation("patch", "/account", "Изменение ФИО в своём профиле", ref("Account"),
          roles=account_roles, payload=obj({"fullName": name}, ["fullName"]), failures=(400, 404))
query = [("date", field("Дата вылета по Минску", format="date")),
         ("flightNumber", flight["flightNumber"]),
         ("direction", field("Пара городов или названий аэропортов в формате Минск-Москва"))]
for suffix, title in [("/flights", "Расписание"), ("/flights/search", "Поиск рейсов")]:
    operation("get", suffix, title, array(ref("Flight")), query=query, failures=(400,))
operation("get", "/flights/{id}", "Карточка рейса", ref("Flight"), failures=(400, 404))
operation("post", "/flights", "Добавление рейса", ref("Flight"), roles=staff, payload=obj(flight, flight),
          code=201, failures=(400, 404, 409))
operation("patch", "/flights/{id}", "Изменение рейса", ref("Flight"), roles=staff, payload=obj(flight),
          failures=(400, 404, 409))
deleted = flag("deleted", "Запись удалена")
operation("delete", "/flights/{id}", "Удаление рейса", deleted, roles=staff, failures=(400, 404))
operation("get", "/airports", "Справочник аэропортов", array(ref("Airport")), roles="ADMIN")
operation("post", "/airports", "Добавление аэропорта", ref("Airport"), roles="ADMIN",
          payload=obj(airport, airport), code=201, failures=(400,))
operation("patch", "/airports/{id}", "Изменение аэропорта", ref("Airport"), roles="ADMIN",
          payload=obj(airport), failures=(400, 404))
operation("delete", "/airports/{id}", "Удаление аэропорта", deleted, roles="ADMIN", failures=(400, 404, 409))
operation("get", "/admin/operators", "Список операторов", array(ref("Account")), roles="ADMIN")
operation("post", "/admin/operators", "Создание подтверждённой учётной записи оператора", ref("Account"),
          roles="ADMIN", payload=obj(credentials, credentials), code=201, failures=(400, 409))
operation("patch", "/admin/operators/{id}", "Изменение ФИО или блокировка оператора", ref("Account"),
          roles="ADMIN", payload=obj({"fullName": name, "isBlocked": blocked}), failures=(400, 404))
operation("patch", "/staff/users/{id}", "Изменение ФИО пользователя сотрудником", ref("Account"),
          roles=staff, payload=obj({"fullName": name}, ["fullName"]), failures=(400, 404))
numbers = {"type": "array", "minItems": 1, "items": {"type": "integer", "format": "int32"}}
operation("post", "/vector/sort", "Сортировка целочисленного вектора из лабораторной №3",
          obj({"original": numbers, "sorted": numbers}, ["original", "sorted"]),
          payload=obj({"numbers": numbers}, ["numbers"]), failures=(400,), raw=True)

destination = Path(__file__).resolve().parents[1] / "openapi.yaml"
destination.write_text(json.dumps(spec, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
