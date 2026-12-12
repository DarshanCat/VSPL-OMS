import os
import re
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

_INSECURE_DEFAULT_SECRET_KEY = "vspl-smes-enterprise-production-secret-key-2026"

# Anchor .env and any relative sqlite:/// path to this file's own directory (backend/),
# never to the process's current working directory. Previously env_file=".env" and
# SQLAlchemy's own relative-path resolution were both silently cwd-relative: running
# from the wrong directory (e.g. the repo root instead of backend/) found no .env file
# there, fell back to this module's hardcoded default -- which happens to be byte-identical
# to the real .env value -- and created/opened a second, different SQLite file next to
# that wrong cwd instead of raising any visible error.
_BACKEND_ROOT = Path(__file__).resolve().parent.parent.parent
_DOTENV_PATH = _BACKEND_ROOT / ".env"
_DEFAULT_DATABASE_URL = "sqlite:///./vspl_smes.db"
_RELATIVE_SQLITE_PREFIX = "sqlite:///"  # exactly 3 slashes; sqlite:////... (4) is already absolute


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=str(_DOTENV_PATH), extra="ignore")

    DATABASE_URL: str = _DEFAULT_DATABASE_URL
    REDIS_URL: str = "redis://localhost:6379/0"
    SECRET_KEY: str = _INSECURE_DEFAULT_SECRET_KEY
    ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 480
    ENVIRONMENT: str = "development"
    CORS_ORIGINS: str = "http://localhost:3000,http://127.0.0.1:3000"
    # Read-only link to the DC (Delivery Challan) software for subcontracting. Both
    # empty = link disabled; OMS keeps working and says DC data is unavailable.
    DC_API_URL: str = ""        # e.g. https://dc.vijayspheroidals.in
    DC_API_TOKEN: str = ""      # must equal OMS_INTEGRATION_TOKEN in the DC app
    DC_API_TIMEOUT_SECONDS: float = 5.0
    # DC Software <-> OMS vendor dispatch sync (SCM plans a dispatch, DC creates / dispatches / receives it, OMS follows).
    # Off = today's behaviour: no screen, no outbound call, and the inbound endpoints answer 503.
    DC_INTEGRATION_ENABLED: bool = False
    # Dispatch needs an ISSUED tax invoice (docs/INVOICE_GENERATOR_ARCHITECTURE.md). Off = a typed invoice number is still accepted.
    INVOICE_REQUIRED_BEFORE_DISPATCH: bool = False
    DC_INBOUND_TOKEN: str = ""    # the x-dc-token header on every call DC Software makes into OMS
    # OMS -> MMS rejected-material notices (docs/oms-mms-contract.md). Off = nothing is queued or sent.
    # OMS signs in to MMS as its own Google service account (ID token for MMS_API_AUDIENCE); no shared passwords.
    MMS_INTEGRATION_ENABLED: bool = False
    MMS_API_URL: str = ""         # e.g. https://mms.vijayspheroidals.in
    MMS_API_AUDIENCE: str = ""    # token audience; defaults to MMS_API_URL
    MMS_API_TIMEOUT_SECONDS: float = 8.0
    # MMS -> OMS (rejection GRN status): MMS signs in as its own Google service account. OMS accepts the call only when the
    # token's audience is MMS_INBOUND_AUDIENCE (OMS's own public URL) and its verified e-mail is MMS_CALLER_EMAIL.
    MMS_CALLER_EMAIL: str = ""
    MMS_INBOUND_AUDIENCE: str = ""
    # Vendor trips (docs/vendor-trips-architecture.md). Off = today's behaviour for NEW vendor
    # entries; trips already created are always understood by the recompute either way.
    VENDOR_TRIPS_ENABLED: bool = False
    # Setup planning and scheduling (docs/setup-planning-architecture.md). Off = release works as today
    # and the planning module is hidden/refused. On = a setup number is mandatory at release.
    SETUP_PLANNING_ENABLED: bool = False
    SETUP_PLANNING_AT_RISK_DAYS: int = 2
    # Route card (read only printable card per work order). On by default; set false to hide/refuse it.
    ROUTE_CARD_ENABLED: bool = True
    # Lets a scheduler (for example Cloud Scheduler) call POST /api/v1/planning/digest/run with the header
    # X-Planning-Digest-Token. Empty = that trigger is disabled.
    PLANNING_DIGEST_TOKEN: str = ""
    # Email copy of the F1 outcome notices (PPC + Sales). Off: only the bell. Needs SMTP_PASSWORD on the server.
    F1_OUTCOME_EMAIL_ENABLED: bool = False
    PLANNING_WEEKLY_OFF: str = "6"          # weekdays the plant is closed (0=Mon .. 6=Sun), comma separated

    @property
    def cors_origins_list(self) -> list[str]:
        return [o.strip() for o in self.CORS_ORIGINS.split(",") if o.strip()]


def database_url_source(settings_obj: "Settings") -> str:
    """Where DATABASE_URL's value actually came from, in the same precedence order
    pydantic-settings itself applies: a real OS environment variable beats a value
    loaded from .env, which beats this module's hardcoded default. Both of the first
    two cases leave "DATABASE_URL" in `model_fields_set`, so distinguishing them requires
    checking os.environ directly rather than relying on model_fields_set alone."""
    if "DATABASE_URL" in os.environ:
        return "explicit_env_var"
    if "DATABASE_URL" in settings_obj.model_fields_set:
        return "dotenv_file"
    return "class_default"


def resolve_relative_sqlite_url(url: str, anchor: Path) -> str:
    """Rewrite a relative sqlite:///X URL to an absolute path anchored at `anchor`
    (backend/), instead of the process cwd. Any other URL -- a non-sqlite URL (e.g.
    Postgres), or an already-absolute sqlite:////X URL -- is returned unchanged: an
    operator who explicitly configured one of those is assumed to mean exactly what
    they wrote, and it must never be silently redirected."""
    if url.startswith(_RELATIVE_SQLITE_PREFIX) and not url[len(_RELATIVE_SQLITE_PREFIX):].startswith("/"):
        relative_path = url[len(_RELATIVE_SQLITE_PREFIX):]
        return _RELATIVE_SQLITE_PREFIX + str((anchor / relative_path).resolve())
    return url


def redact_database_url(url: str) -> str:
    """Strip userinfo (user:pass@) from a URL before it is ever logged."""
    return re.sub(r"://[^/@]+@", "://***:***@", url)


settings = Settings()
_database_url_source = database_url_source(settings)
settings.DATABASE_URL = resolve_relative_sqlite_url(settings.DATABASE_URL, _BACKEND_ROOT)

print(
    f"[config] DATABASE_URL resolved (source={_database_url_source}, "
    f"anchor={_BACKEND_ROOT}): {redact_database_url(settings.DATABASE_URL)}"
)

if settings.ENVIRONMENT.lower() == "production" and settings.SECRET_KEY == _INSECURE_DEFAULT_SECRET_KEY:
    raise RuntimeError(
        "SECRET_KEY must be set via environment variable to a unique secret before running with "
        "ENVIRONMENT=production. Refusing to start with the hardcoded development default."
    )
