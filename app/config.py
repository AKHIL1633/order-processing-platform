from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = "sqlite+aiosqlite:///./dev.db"
    sync_database_url: str = "sqlite:///./dev.db"
    redis_url: str = "redis://localhost:6379/0"

    secret_key: str = "dev-secret-key-do-not-use-in-production"
    access_token_expire_minutes: int = 60
    algorithm: str = "HS256"

    order_failure_rate: float = 0.1


settings = Settings()
