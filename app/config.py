from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    app_env: str = "dev"
    database_url: str = "sqlite+aiosqlite:///./dev.db"
    sync_database_url: str = "sqlite:///./dev.db"
    redis_url: str = "redis://localhost:6379/0"

    secret_key: str = "dev-secret-key-do-not-use-in-production"
    access_token_expire_minutes: int = 60
    algorithm: str = "HS256"

    order_failure_rate: float = 0.0

    @field_validator("secret_key")
    @classmethod
    def secret_key_not_default_in_prod(cls, v: str, info) -> str:
        if info.data.get("app_env") != "dev" and v == "dev-secret-key-do-not-use-in-production":
            raise ValueError("SECRET_KEY must be set in non-dev environments")
        if len(v) < 32:
            raise ValueError("SECRET_KEY must be at least 32 characters")
        return v


settings = Settings()
