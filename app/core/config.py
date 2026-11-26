"""Config: secrets and settings are read from .env, never hardcoded."""
import os
from dotenv import load_dotenv

# Read the .env file (if it exists) into environment variables so the os.getenv() calls below can see the values.
load_dotenv()

# --- Database ---
# PostgreSQL connection string. The default only works for a local development database.
DATABASE_URL = os.getenv(
    "DATABASE_URL", "postgresql+psycopg2://postgres:password@localhost:5432/ems_db"
)

# --- Login tokens ---
# SECRET_KEY signs every JWT token. In real use it must be long, random and private (never commit it).
SECRET_KEY = os.getenv("SECRET_KEY", "change-me")
ALGORITHM = "HS256"
ACCESS_TOKEN_EXPIRE_MINUTES = int(os.getenv("ACCESS_TOKEN_EXPIRE_MINUTES", "30"))

# --- Optional first superadmin bootstrap (no public signup) ---
SUPERADMIN_NAME = os.getenv("SUPERADMIN_NAME", "Superadmin")
SUPERADMIN_USERNAME = os.getenv("SUPERADMIN_USERNAME", "superadmin")
SUPERADMIN_EMAIL = os.getenv("SUPERADMIN_EMAIL", "")
SUPERADMIN_PASSWORD = os.getenv("SUPERADMIN_PASSWORD", "")

# --- Attendance rules ---
TIMEZONE = os.getenv("TIMEZONE", "Asia/Karachi")              # used for "today" and for late detection
LATE_GRACE_MINUTES = int(os.getenv("LATE_GRACE_MINUTES", "15"))  # check-in later than shift start + grace = "late"

# --- Employee location tracking ---
TRACKING_REQUIRE_CONSENT = os.getenv("TRACKING_REQUIRE_CONSENT", "true").lower() == "true"  # reject events of employees who did not consent
TRACKING_MAX_GAP_MINUTES = int(os.getenv("TRACKING_MAX_GAP_MINUTES", "30"))    # no update for longer than this = tracking gap (not counted as time at a location)
TRACKING_CURRENT_MINUTES = int(os.getenv("TRACKING_CURRENT_MINUTES", "60"))    # last update older than this = "last seen", not "currently here"
TRACKING_MAX_BATCH = int(os.getenv("TRACKING_MAX_BATCH", "5000"))             # events accepted per API call

# Demo records are created only by an explicit local/test command, never at application startup. on startup

# --- AI agents (superadmin agent + organization-admin agent) ---
ANTHROPIC_API_KEY = os.getenv("ANTHROPIC_API_KEY", "")
LLM_MODEL = os.getenv("LLM_MODEL", "claude-sonnet-5-5")
# Optional: a separate READ-ONLY PostgreSQL user for the agents (see scripts/create_readonly_user.sql).
# Empty = agents use DATABASE_URL (they still run inside a READ ONLY transaction).
AGENT_DATABASE_URL = os.getenv("AGENT_DATABASE_URL", "")
AGENT_MAX_ROWS = int(os.getenv("AGENT_MAX_ROWS", "200"))          # hard cap per tool call
AGENT_MAX_STEPS = int(os.getenv("AGENT_MAX_STEPS", "6"))          # max tool-calling rounds per question

# --- Which LLM answers the agents ---
#   auto      = Claude if ANTHROPIC_API_KEY is set, else Gemini if GEMINI_API_KEY is set, else Ollama (local, free)
#   ollama    = always Ollama      anthropic = always Claude      gemini = always Gemini (Google AI Studio key)
LLM_PROVIDER = os.getenv("LLM_PROVIDER", "auto").lower()
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "")                      # from aistudio.google.com/api-keys
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite")     # check the exact name in Google AI Studio
OLLAMA_HOST = os.getenv("OLLAMA_HOST", "http://localhost:11434")      # in Docker: http://host.docker.internal:11434
OLLAMA_MODEL = os.getenv("OLLAMA_MODEL", "qwen2.5:7b")               # needs tool-calling support; qwen2.5:3b = lighter
OLLAMA_NUM_CTX = int(os.getenv("OLLAMA_NUM_CTX", "8192"))            # context window (tokens) requested from Ollama
OLLAMA_MODEL_ROWS = int(os.getenv("OLLAMA_MODEL_ROWS", "40"))        # rows of a tool result shown to a SMALL model

# Comma-separated browser origins allowed to call the API (Vite local dev by default).
CORS_ORIGINS = [
    origin.strip()
    for origin in os.getenv("CORS_ORIGINS", "http://localhost:5173,http://127.0.0.1:5173").split(",")
    if origin.strip()
]
