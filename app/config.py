import os
from functools import lru_cache
from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

_ALLOWED_ALGORITHMS = frozenset({"HS256", "HS384", "HS512"})


class Settings(BaseSettings):
    # ── App ───────────────────────────────────────────────────────────────────
    APP_NAME: str = "API Tester"
    DEBUG: bool = False

    # ── Database ──────────────────────────────────────────────────────────────
    DATABASE_URL: str   # postgresql+asyncpg://user:pass@host/db

    # ── Redis ─────────────────────────────────────────────────────────────────
    REDIS_URL: str = "redis://localhost:6379"

    # ── JWT ───────────────────────────────────────────────────────────────────
    JWT_SECRET: str
    JWT_ALGORITHM: str = "HS256"
    JWT_ISSUER: str = "api-tester"
    JWT_EXPIRE_MINUTES: int = 30
    JWT_REFRESH_EXPIRE_DAYS: int = 7

    # ── Password hashing ──────────────────────────────────────────────────────
    BCRYPT_ROUNDS: int = 12

    # ── CORS ──────────────────────────────────────────────────────────────────
    CORS_ORIGINS: list[str] = ["http://localhost:3000"]

    # ── Rate limiting ─────────────────────────────────────────────────────────
    RATE_LIMIT_ENABLED: bool = True

    # ── OpenAI ────────────────────────────────────────────────────────────────
    OPENAI_API_KEY: str = ""
    OPENAI_MODEL: str = "gpt-4o-mini"
    OPENAI_REQUEST_TIMEOUT: float = 60.0

    # ── HTTP runner ───────────────────────────────────────────────────────────
    RUNNER_DEFAULT_TIMEOUT_MS: int = 30_000   # per-request default
    RUNNER_MAX_TIMEOUT_MS: int = 120_000       # hard cap clients cannot exceed
    RUNNER_MAX_CONCURRENCY: int = 10           # max parallel requests in a run

    # ── Worker / queue ────────────────────────────────────────────────────────
    RUN_QUEUE_KEY: str = "runner:queue"
    RUN_MAX_RETRIES: int = 3
    RUN_RETRY_DELAYS: list[int] = [30, 120, 600]

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # ── Validators ────────────────────────────────────────────────────────────

    @field_validator("JWT_SECRET")
    @classmethod
    def jwt_secret_strength(cls, v: str) -> str:
        if len(v) < 32:
            raise ValueError(
                "JWT_SECRET must be at least 32 characters. "
                "Generate: python -c \"import secrets; print(secrets.token_hex(32))\""
            )
        return v

    @field_validator("JWT_ALGORITHM")
    @classmethod
    def jwt_algorithm_allowed(cls, v: str) -> str:
        if v not in _ALLOWED_ALGORITHMS:
            raise ValueError(f"JWT_ALGORITHM must be one of {sorted(_ALLOWED_ALGORITHMS)}")
        return v

    @field_validator("BCRYPT_ROUNDS")
    @classmethod
    def bcrypt_rounds_range(cls, v: int) -> int:
        if not (4 <= v <= 31):
            raise ValueError("BCRYPT_ROUNDS must be between 4 and 31")
        return v

    @field_validator("CORS_ORIGINS")
    @classmethod
    def cors_no_wildcard(cls, v: list[str]) -> list[str]:
        if "*" in v:
            raise ValueError("CORS_ORIGINS must not contain '*'")
        return v


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
