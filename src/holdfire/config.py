"""Settings from the environment. Secrets are never logged."""
import json
import os
from dataclasses import dataclass

from cryptography.fernet import Fernet


class Cipher:
    def __init__(self, key: str):
        self._f = Fernet(key.encode())

    def encrypt(self, data: dict) -> bytes:
        return self._f.encrypt(json.dumps(data).encode())

    def decrypt(self, blob: bytes) -> dict:
        return json.loads(self._f.decrypt(blob))


@dataclass
class Settings:
    database_url: str
    owner_database_url: str
    app_password: str
    gmail: str                  # "fake" or "real"
    fake_state: str
    allowed_recipients: tuple[str, ...]
    secret_key: str | None

    @classmethod
    def load(cls, env=os.environ) -> "Settings":
        password = env.get("HOLDFIRE_APP_PASSWORD", "holdfire_app")
        settings = cls(
            database_url=env.get("HOLDFIRE_DATABASE_URL",
                                 f"postgresql://holdfire_app:{password}@127.0.0.1:5432/holdfire"),
            owner_database_url=env.get("HOLDFIRE_OWNER_DATABASE_URL",
                                       "postgresql://postgres:postgres@127.0.0.1:5432/holdfire"),
            app_password=password, gmail=env.get("HOLDFIRE_GMAIL", "fake"),
            fake_state=env.get("HOLDFIRE_FAKE_STATE", ".holdfire-fake.pickle"),
            allowed_recipients=tuple(filter(None, env.get("HOLDFIRE_ALLOWED_RECIPIENTS", "").split(","))),
            secret_key=env.get("HOLDFIRE_SECRET_KEY") or None)
        if settings.gmail not in ("fake", "real"):
            raise SystemExit("HOLDFIRE_GMAIL must be 'fake' or 'real'.")
        return settings

    def build(self, **kwargs):
        from .app import Holdfire
        cipher = Cipher(self.secret_key) if self.secret_key else None
        if self.gmail == "real":
            if not cipher or not self.allowed_recipients:
                raise SystemExit("Real Gmail needs HOLDFIRE_SECRET_KEY and HOLDFIRE_ALLOWED_RECIPIENTS.")
            from .gmail.real import RealGmail
            gmail = RealGmail(self.allowed_recipients)
        else:
            from .gmail.fake import FakeGmail
            gmail = FakeGmail(persist_path=self.fake_state)
        return Holdfire(self.database_url, gmail, cipher=cipher, **kwargs)
