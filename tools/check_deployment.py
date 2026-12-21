"""Exercise the API against a locally running Docker Compose deployment."""
import json
from pathlib import Path


import os
import sys
from urllib.error import HTTPError
from urllib.parse import quote
from urllib.request import Request, urlopen
from uuid import uuid4

env_file = Path(__file__).resolve().parents[1] / ".env"
if env_file.exists():
    for line in env_file.read_text(encoding="utf-8-sig").splitlines():
        key, _, value = line.partition("=")
        if key in {"AIRPORT_ADMIN_PASSWORD", "AIRPORT_USER_PASSWORD", "AIRPORT_OPERATOR_PASSWORD"}:
            os.environ.setdefault(key, value)

BASE = os.environ.get("AIRPORT_TEST_URL", "http://127.0.0.1:18094")
PREFIX = "/api/v1"


def call(method, route, expected=200, payload=None, token=None):
    if route.startswith(PREFIX):
        url = BASE + route
    elif route in ("/health", "/swagger", "/openapi.yaml"):
        url = BASE + route
    else:
        url = BASE + PREFIX + route
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = "Bearer " + token
    data = None if payload is None else json.dumps(payload).encode()
    try:
        response = urlopen(Request(url, data, headers, method=method), timeout=12)
    except HTTPError as exc:
        response = exc
    with response:
        raw = response.read().decode()
        assert response.status == expected, (method, route, response.status, raw)
        assert expected != 429 or int(response.headers["Retry-After"]) > 0
        print(f"{method:6} {route.split('?')[0]:35} {response.status}")
        return json.loads(raw) if route != "/swagger" else raw


def login(address, password, expected=200):
    response = call("POST", "/auth/login", expected,
                    payload={"login": address, "password": password})
    return response["data"]["token"] if expected == 200 else response["error"]["code"]


def demo():
    assert call("GET", "/health")["data"]["status"] == "ok"
    assert "SwaggerUIBundle" in call("GET", "/swagger")
    spec = call("GET", "/openapi.yaml")
    print(f"OpenAPI: {sum(map(len, spec['paths'].values()))} operations")
    assert call("POST", "/vector/sort", payload={"numbers": [8, 3, 10, 1]})["sorted"] == [1, 3, 8, 10]
    assert len(call("GET", "/flights")["data"]) >= 3
    assert call("GET", "/flights/search?flightNumber=B2-101&date=2026-12-15"
                       "&direction=" + quote("Минск-Москва"))["data"][0]["flightNumber"] == "B2-101"
    call("GET", "/flights?date=2026-02-31", 400)
    call("GET", "/account", 401)

    admin = login("admin", os.environ.get("AIRPORT_ADMIN_PASSWORD", "AirportAdmin_Demo2026"))
    operator = login("operator", os.environ.get("AIRPORT_OPERATOR_PASSWORD", "AirportOperator_Demo2026"))
    user = login("user", os.environ.get("AIRPORT_USER_PASSWORD", "AirportUser_Demo2026"))
    call("POST", "/flights", 403, token=user, payload={})
    call("GET", "/airports", 403, token=operator)

    suffix = uuid4().hex[:8]
    airport = call("POST", "/airports", 201, token=admin,
                   payload={"name": "Demo " + suffix, "city": "Test", "country": "Belarus"})["data"]
    airport_path = "/airports/" + airport["id"]
    call("PATCH", airport_path, token=admin, payload={"city": "Brest"})
    flight = {
        "flightNumber": "DEMO-" + suffix,
        "departureAirportId": airport["id"],
        "arrivalAirportId": "00000000-0000-4000-8000-000000000001",
        "departureAt": "2026-12-20T08:30:00+03:00",
        "arrivalAt": "2026-12-20T10:15:00+03:00",
        "status": "SCHEDULED",
    }
    call("POST", "/flights", 404, token=operator,
         payload={**flight, "arrivalAirportId": str(uuid4())})
    created = call("POST", "/flights", 201, token=operator, payload=flight)["data"]
    flight_path = "/flights/" + created["id"]
    call("DELETE", airport_path, 409, token=admin)
    assert call("GET", flight_path)["data"]["status"] == "SCHEDULED"
    assert call("PATCH", flight_path, token=admin,
                payload={"status": "DELAYED"})["data"]["status"] == "DELAYED"
    call("DELETE", flight_path, token=operator)
    call("GET", flight_path, 404)
    call("DELETE", airport_path, token=admin)

    address = f"passenger-{suffix}"
    password = "Passenger_Demo2026"
    passenger = call("POST", "/auth/register", 201,
                     payload={"login": address, "password": password})["data"]
    assert passenger["role"] == "USER" and not passenger["emailConfirmed"]
    assert call("GET", "/account", token=passenger["token"])["data"]["login"] == address
    call("POST", "/flights", 403, token=passenger["token"], payload={})
    call("POST", "/auth/register", 409, payload={"login": address.upper(), "password": password})
    call("POST", "/auth/register", 400, payload={"login": "bad@example.com", "password": password})
    login(address, "wrong-password", 401)
    session = login(address.upper(), password)
    call("PATCH", "/account", token=session, payload={"fullName": "Пассажир"})
    call("PATCH", "/staff/users/" + passenger["id"], token=operator, payload={"fullName": "Проверка"})
    call("POST", "/auth/logout", token=session)
    call("GET", "/account", 401, token=session)

    call("GET", "/admin/operators", token=admin)
    address = f"operator-{suffix}"
    employee = call("POST", "/admin/operators", 201, payload={"login": address,
                    "password": password, "fullName": "Новый оператор"}, token=admin)["data"]
    employee_session = login(address, password)
    call("PATCH", "/admin/operators/" + employee["id"], token=admin, payload={"isBlocked": True})
    call("GET", "/account", 401, token=employee_session)
    assert login(address, password, 403) == "ACCOUNT_BLOCKED"


def rate_check():
    limit = int(os.environ.get("RATE_LIMIT", "120"))
    for _ in range(limit):
        call("GET", "/flights")
    call("GET", "/flights", 429)


if __name__ == "__main__":
    rate_check() if "--rate" in sys.argv else demo()


