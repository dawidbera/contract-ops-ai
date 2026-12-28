"""Application settings loaded from environment variables via pydantic-settings."""

from functools import lru_cache
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Runtime configuration for ContractOps AI API and background workers.

    Defaults target zero-cost local execution with Docker Compose, Azurite,
    and deterministic mock LLM routing.
    """

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "ContractOps AI"
    app_env: Literal["local", "test", "staging", "production"] = "local"
    log_level: str = "INFO"

    llm_provider: Literal["mock", "openai", "anthropic", "azure_openai"] = "mock"
    openai_api_key: str = ""
    openai_model: str = "gpt-4o-mini"
    anthropic_api_key: str = ""
    anthropic_model: str = "claude-3-5-sonnet-latest"
    azure_openai_endpoint: str = ""
    azure_openai_api_key: str = ""
    azure_openai_deployment: str = "gpt-4o-mini"
    azure_openai_api_version: str = "2024-08-01-preview"

    database_url: str = "postgresql+asyncpg://contractops:contractops@localhost:5432/contractops"
    sync_database_url: str = (
        "postgresql+psycopg://contractops:contractops@localhost:5432/contractops"
    )
    mongodb_uri: str = "mongodb://localhost:27017"
    mongodb_db: str = "contractops"

    rabbitmq_url: str = "amqp://guest:guest@localhost:5672//"
    redis_url: str = "redis://localhost:6379/0"

    azure_storage_connection_string: str = (
        "DefaultEndpointsProtocol=http;"
        "AccountName=devstoreaccount1;"
        "AccountKey=Eby8vdM02xNOcqFlqUwJPLlmEtlCDXJ1OUzFT50uSRZ6IFsuFq2UVErCz4I6tq/"
        "K1SZFPTOtr/KBHBeksoGMGw==;"
        "BlobEndpoint=http://127.0.0.1:10000/devstoreaccount1;"
    )
    azure_storage_account_url: str = ""
    azure_storage_container: str = "contract-documents"

    jwt_secret: str = Field(
        default="local-dev-secret-change-in-production-32chars",
        min_length=16,
    )
    jwt_algorithm: str = "HS256"

    embedding_dim: int = 384
    max_upload_bytes: int = 25 * 1024 * 1024
    probe_timeout_seconds: float = 1.5
    cors_origins: list[str] = Field(
        default_factory=lambda: ["http://localhost:3000", "http://127.0.0.1:3000"]
    )


@lru_cache
def get_settings() -> Settings:
    """Return the cached application settings singleton.

    Returns:
        Settings: Validated runtime settings instance.
    """
    return Settings()
