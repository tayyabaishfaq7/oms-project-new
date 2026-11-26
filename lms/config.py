"""Application settings: every tunable value is read from environment variables (.env) once at import."""
import os
from dataclasses import dataclass, field

from dotenv import load_dotenv

# Load .env if present; real environment variables always win.
load_dotenv()


def _env(name: str, default: str) -> str:
    """Return an environment variable or its default."""
    return os.getenv(name, default)


def _int(name: str, default: int) -> int:
    """Return an integer environment variable."""
    return int(os.getenv(name, str(default)))


def _float(name: str, default: float) -> float:
    """Return a float environment variable."""
    return float(os.getenv(name, str(default)))


@dataclass
class Settings:
    """All runtime settings; tests may overwrite attributes on the shared instance."""

    # --- infrastructure ---
    database_url: str = field(default_factory=lambda: _env("DATABASE_URL", "postgresql+psycopg2://lms:lms@localhost:5432/lms"))
    jwt_secret: str = field(default_factory=lambda: _env(
        "JWT_SECRET", _env("SECRET_KEY", "change-me-in-production-please-32chars")
    ))
    jwt_expire_minutes: int = field(default_factory=lambda: _int("JWT_EXPIRE_MINUTES", 480))
    timezone: str = field(default_factory=lambda: _env("APP_TIMEZONE", "Asia/Karachi"))
    cors_origins: str = field(default_factory=lambda: _env("CORS_ORIGINS", "http://localhost:5173"))
    frontend_dist: str = field(default_factory=lambda: _env("FRONTEND_DIST", "frontend/dist"))

    # --- circulation rules (PKR, days) ---
    loan_days: int = field(default_factory=lambda: _int("LOAN_DAYS", 14))
    max_active_loans: int = field(default_factory=lambda: _int("MAX_ACTIVE_LOANS", 3))
    max_renewals: int = field(default_factory=lambda: _int("MAX_RENEWALS", 2))
    renew_days: int = field(default_factory=lambda: _int("RENEW_DAYS", 7))
    fine_per_day: int = field(default_factory=lambda: _int("FINE_PER_DAY", 10))
    lost_fee: int = field(default_factory=lambda: _int("LOST_FEE", 200))
    fine_block_limit: int = field(default_factory=lambda: _int("FINE_BLOCK_LIMIT", 500))
    reservation_hold_days: int = field(default_factory=lambda: _int("RESERVATION_HOLD_DAYS", 3))

    # --- login protection ---
    login_max_failures: int = field(default_factory=lambda: _int("LOGIN_MAX_FAILURES", 5))
    login_window_minutes: int = field(default_factory=lambda: _int("LOGIN_WINDOW_MINUTES", 15))
    min_password_length: int = field(default_factory=lambda: _int("MIN_PASSWORD_LENGTH", 12))

    # --- upload limits ---
    import_max_bytes: int = field(default_factory=lambda: _int("IMPORT_MAX_BYTES", 5 * 1024 * 1024))
    import_max_rows: int = field(default_factory=lambda: _int("IMPORT_MAX_ROWS", 5000))

    # --- RAG ---
    embedding_provider: str = field(default_factory=lambda: _env("EMBEDDING_PROVIDER", "local"))
    embedding_model: str = field(default_factory=lambda: _env("EMBEDDING_MODEL", "intfloat/multilingual-e5-small"))
    embedding_model_path: str = field(default_factory=lambda: _env("EMBEDDING_MODEL_PATH", ""))
    gemini_embedding_model: str = field(default_factory=lambda: _env("GEMINI_EMBEDDING_MODEL", "text-embedding-004"))
    chroma_path: str = field(default_factory=lambda: _env("CHROMA_PATH", "./data/chroma"))
    rag_top_k: int = field(default_factory=lambda: _int("RAG_TOP_K", 5))
    rag_candidates: int = field(default_factory=lambda: _int("RAG_CANDIDATES", 20))
    rag_min_score: float = field(default_factory=lambda: _float("RAG_MIN_SCORE", 0.80))
    rag_chunk_tokens: int = field(default_factory=lambda: _int("RAG_CHUNK_TOKENS", 300))
    rag_chunk_overlap: int = field(default_factory=lambda: _int("RAG_CHUNK_OVERLAP", 40))

    # --- LLM / agent ---
    llm_provider: str = field(default_factory=lambda: _env("LLM_PROVIDER", "auto"))
    anthropic_api_key: str = field(default_factory=lambda: _env("ANTHROPIC_API_KEY", ""))
    anthropic_model: str = field(default_factory=lambda: _env("ANTHROPIC_MODEL", "claude-sonnet-4-5"))
    gemini_api_key: str = field(default_factory=lambda: _env("GEMINI_API_KEY", ""))
    gemini_model: str = field(default_factory=lambda: _env("GEMINI_MODEL", "gemini-2.0-flash"))
    ollama_url: str = field(default_factory=lambda: _env("OLLAMA_URL", "http://localhost:11434"))
    ollama_model: str = field(default_factory=lambda: _env("OLLAMA_MODEL", "llama3.1"))
    agent_max_rows: int = field(default_factory=lambda: _int("AGENT_MAX_ROWS", 50))
    agent_model_rows: int = field(default_factory=lambda: _int("AGENT_MODEL_ROWS", 10))
    agent_max_steps: int = field(default_factory=lambda: _int("AGENT_MAX_STEPS", 6))


# Single shared settings instance used across the app.
settings = Settings()
