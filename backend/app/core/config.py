from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")
    DATABASE_URL: str = "sqlite:///./gridwise.db"
    SECRET_KEY: str = "dev-insecure-change-me"
    JWT_ALGORITHM: str = "HS256"
    ACCESS_TOKEN_MINUTES: int = 480
    FRONTEND_URL: str = "http://localhost:3000"
    EXTRA_CORS_ORIGINS: str = ""  # comma-separated extra allowed origins
    CORS_ORIGIN_REGEX: str = ""  # optional, e.g. https://my-project-[a-z0-9-]+\.vercel\.app for preview deployments
    DB_CONNECT_TIMEOUT: int = 10  # seconds; without it an unreachable PostgreSQL host can block start-up/health checks for minutes
    LOGIN_MAX_FAILURES: int = 5  # failed logins per (client IP, email) within LOGIN_WINDOW_SECONDS before HTTP 429
    LOGIN_WINDOW_SECONDS: int = 900
    MQTT_BROKER_URL: str = "mqtt://localhost:1883"
    MQTT_USERNAME: str = ""
    MQTT_PASSWORD: str = ""
    REDIS_URL: str = "redis://localhost:6379/0"
    GRID_EMISSIONS_FACTOR: float = 0.82  # kgCO2/kWh, ADJUSTABLE ASSUMPTION - verify against official data
    ELECTRICITY_TARIFF: float = 6.0  # INR/kWh flat default, ADJUSTABLE ASSUMPTION
    DEMO_MODE: bool = True
    ENVIRONMENT: str = "development"  # set to "production" on Render: forbids SQLite fallback
    GRIDWISE_ADMIN_EMAIL: str = ""  # first-admin bootstrap (env only; never committed)
    GRIDWISE_ADMIN_PASSWORD: str = ""
    SEED_DEMO_DATA: bool = False  # load the SIMULATED campus dataset on an empty database
    SEED_DEMO_USERS: bool = False  # demo accounts are never created unless explicitly requested


INSECURE_SECRETS = {"", "dev-insecure-change-me", "change-me", "change-me-in-real-deployments", "change-me-long-random-string"}


def production_config_errors(s: Settings) -> list[str]:
    """Unsafe settings that must stop a production start (values are never echoed)."""
    if s.ENVIRONMENT != "production":
        return []
    errs = []
    if s.DATABASE_URL.startswith("sqlite"):
        errs.append("ENVIRONMENT=production requires a PostgreSQL DATABASE_URL; refusing to fall back to SQLite.")
    if s.SECRET_KEY in INSECURE_SECRETS or len(s.SECRET_KEY) < 32:
        errs.append("ENVIRONMENT=production requires a random SECRET_KEY of at least 32 characters (it signs JWTs and device keys).")
    return errs


settings = Settings()
