from pathlib import Path
from urllib.parse import urlsplit

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy import URL


class Settings(BaseSettings):
    model_config = SettingsConfigDict(hide_input_in_errors=True)

    postgres_host: str = "postgres"
    postgres_port: int = 5432
    postgres_db: str = "opspilot"
    postgres_user: str = "opspilot"
    postgres_password: SecretStr
    redis_host: str = "redis"
    redis_port: int = 6379
    public_origin: str = "https://localhost"
    connector_policy_file: Path | None = None
    connector_secrets_dir: Path | None = None
    connector_health_seconds: int = Field(default=60, ge=5, le=3600)
    agent_max_calls: int = Field(default=8, ge=1, le=8)
    agent_deadline_seconds: int = Field(default=90, ge=5, le=90)
    uit_models_enabled: bool = False
    uit_llm_api_key: SecretStr | None = None
    executor_policy_file: Path | None = None
    executor_secrets_dir: Path | None = None
    executor_secret_ref: str | None = None
    verification_interval_seconds: int = Field(default=15, ge=5, le=60)
    cache_analytics_enabled: bool = False
    security_center_enabled: bool = False
    runbooks_enabled: bool = False
    aws_read_enabled: bool = False
    github_read_enabled: bool = False
    performance_enabled: bool = False
    performance_socket: Path | None = None
    performance_policy_file: Path | None = None

    @field_validator("public_origin")
    @classmethod
    def validate_origin(cls, value: str) -> str:
        origin = urlsplit(value)
        if (
            not origin.hostname
            or origin.username is not None
            or origin.path
            or value != f"{origin.scheme}://{origin.netloc}"
        ):
            raise ValueError("PUBLIC_ORIGIN must be an origin without a path or credentials")
        if origin.scheme == "https" or (
            origin.scheme == "http" and origin.hostname in {"localhost", "127.0.0.1", "::1"}
        ):
            return value
        raise ValueError("PUBLIC_ORIGIN requires HTTPS outside loopback")

    @field_validator("postgres_password")
    @classmethod
    def validate_password(cls, value: SecretStr) -> SecretStr:
        if not value.get_secret_value().strip():
            raise ValueError("PostgreSQL password is required")
        return value

    @property
    def database_url(self) -> URL:
        return URL.create(
            "postgresql+psycopg",
            username=self.postgres_user,
            password=self.postgres_password.get_secret_value(),
            host=self.postgres_host,
            port=self.postgres_port,
            database=self.postgres_db,
        )
