"""Settings, read from environment variables (see .env.example)."""
import os
from dataclasses import dataclass
from typing import Mapping, Optional

MIN_SECRET_LENGTH = 32


class ConfigError(Exception):
    pass


def _int(env: Mapping[str, str], name: str, default: int) -> int:
    raw = env.get(name, "").strip()
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError:
        raise ConfigError(f"{name} must be a whole number, got {raw!r}")
    if value <= 0:
        raise ConfigError(f"{name} must be greater than 0")
    return value


@dataclass(frozen=True)
class Settings:
    db_path: str = "data/nmd.db"
    secret_key: str = ""
    token_minutes: int = 60
    check_interval: int = 15
    fail_threshold: int = 3
    ping_timeout: int = 2
    tcp_timeout: int = 3
    retention_days: int = 30
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_user: str = ""
    smtp_password: str = ""
    alert_from: str = ""
    alert_to: tuple = ()

    @property
    def email_enabled(self) -> bool:
        return bool(self.smtp_host and self.alert_from and self.alert_to)


def load_settings(env: Optional[Mapping[str, str]] = None, require_secret: bool = False) -> Settings:
    env = os.environ if env is None else env
    secret = env.get("NMD_SECRET_KEY", "").strip()
    if require_secret and len(secret) < MIN_SECRET_LENGTH:
        raise ConfigError(
            f"NMD_SECRET_KEY must be set and at least {MIN_SECRET_LENGTH} characters long. "
            'Generate one with: python -c "import secrets; print(secrets.token_urlsafe(48))"'
        )
    recipients = tuple(a.strip() for a in env.get("NMD_ALERT_TO", "").split(",") if a.strip())
    return Settings(
        db_path=env.get("NMD_DB_PATH", "").strip() or "data/nmd.db",
        secret_key=secret,
        token_minutes=_int(env, "NMD_TOKEN_MINUTES", 60),
        check_interval=_int(env, "NMD_CHECK_INTERVAL", 15),
        fail_threshold=_int(env, "NMD_FAIL_THRESHOLD", 3),
        ping_timeout=_int(env, "NMD_PING_TIMEOUT", 2),
        tcp_timeout=_int(env, "NMD_TCP_TIMEOUT", 3),
        retention_days=_int(env, "NMD_RETENTION_DAYS", 30),
        smtp_host=env.get("NMD_SMTP_HOST", "").strip(),
        smtp_port=_int(env, "NMD_SMTP_PORT", 587),
        smtp_user=env.get("NMD_SMTP_USER", "").strip(),
        smtp_password=env.get("NMD_SMTP_PASSWORD", ""),
        alert_from=env.get("NMD_ALERT_FROM", "").strip(),
        alert_to=recipients,
    )
