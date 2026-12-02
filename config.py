import os
from pathlib import Path

from dotenv import load_dotenv
from sqlalchemy.engine import URL

load_dotenv()


def _environment_flag(name: str, default: bool) -> bool:
    value = os.getenv(name)
    if value is None:
        return default
    normalized = value.strip().lower()
    if normalized in {"1", "true", "yes", "on"}:
        return True
    if normalized in {"0", "false", "no", "off"}:
        return False
    raise ValueError(f"{name} must be set to a boolean value.")


PROJECT_ROOT = Path(__file__).resolve().parent
RESUME_PATH = Path(os.getenv("RESUME_PATH", "resumes/resume.pdf"))
if not RESUME_PATH.is_absolute():
    RESUME_PATH = PROJECT_ROOT / RESUME_PATH

APP_ENV = os.getenv("APP_ENV", "development").strip().lower()
API_ACCESS_TOKEN = os.getenv("API_ACCESS_TOKEN")
if APP_ENV == "production" and not API_ACCESS_TOKEN:
    raise RuntimeError("API_ACCESS_TOKEN is required when APP_ENV=production.")

MATCH_THRESHOLD = float(os.getenv("MATCH_THRESHOLD", "0.4"))
POLL_INTERVAL_MINUTES = int(os.getenv("POLL_INTERVAL_MINUTES", "30"))
PUBLIC_SOURCES_ENABLED = _environment_flag("PUBLIC_SOURCES_ENABLED", True)
JOB_PROCESSING_ENABLED = _environment_flag("JOB_PROCESSING_ENABLED", True)
AIA_SUBMISSION_ENABLED = _environment_flag("AIA_SUBMISSION_ENABLED", True)
JOB_REGION = os.getenv("JOB_REGION", "Hong Kong").strip()
API_BASE_URL = os.getenv("API_BASE_URL", "http://127.0.0.1:8000").rstrip("/")
OLLAMA_MODEL = os.getenv("OLLAMA_MODEL", "llama3.1:8b")

DATABASE_URL = os.getenv("DATABASE_URL") or URL.create(
    "postgresql+psycopg2",
    username=os.getenv("DB_USER"),
    password=os.getenv("DB_PASSWORD"),
    host=os.getenv("DB_HOST"),
    port=int(os.getenv("DB_PORT", "5432")),
    database=os.getenv("DB_NAME"),
)