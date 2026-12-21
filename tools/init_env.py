"""Generate independent credentials once, before the first database start."""
from pathlib import Path
import secrets

path = Path(__file__).resolve().parents[1] / ".env"
with path.open("x", encoding="utf-8") as file:
    for name in ("POSTGRES_PASSWORD", "AIRPORT_ADMIN_PASSWORD",
                 "AIRPORT_OPERATOR_PASSWORD", "AIRPORT_USER_PASSWORD"):
        print(name, secrets.token_hex(16), sep="=", file=file)
print("Created .env")
