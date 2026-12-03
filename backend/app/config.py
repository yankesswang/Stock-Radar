from datetime import date
from pathlib import Path
from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

_BACKEND_DIR = Path(__file__).resolve().parent.parent
_PROJECT_ROOT = _BACKEND_DIR.parent


class Settings(BaseSettings):
    # Load from backend/.env if present (never committed to git)
    model_config = SettingsConfigDict(
        env_file=str(_BACKEND_DIR / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    DATABASE_URL: str = f"sqlite:///{_BACKEND_DIR / 'stock_valuation.db'}"
    DATA_DIR: Path = _PROJECT_ROOT / "data"
    PROJECT_ROOT: Path = _PROJECT_ROOT
    CURRENT_FISCAL_YEAR: int = Field(default_factory=lambda: date.today().year)
    CORS_ORIGINS: list[str] = ["http://localhost:5000", "http://localhost:5173", "http://localhost:3000"]

    # Only one API process may own scheduled/notification jobs. Other workers
    # still serve HTTP, but become followers when this OS lock is held.
    BACKGROUND_JOBS_ENABLED: bool = True
    BACKGROUND_JOB_LOCK_FILE: Path = Path("/tmp/stock-radar-background-jobs.lock")

    # Mutation endpoints remain loopback-only when no token is configured.
    # Set this when the API is intentionally exposed through a remote gateway or tunnel.
    ADMIN_API_TOKEN: str = ""

    # Google Sheet IDs for portfolio sync (set in backend/.env)
    GSHEET_ID: str = ""
    GSHEET_MOM_ID: str = ""

    # Optional: write local portfolio.csv changes back to Google Sheets (bi-directional sync)
    GSHEET_WRITEBACK_ENABLED: bool = False
    GSHEET_WRITEBACK_SPREADSHEET_ID: str = ""   # default to GSHEET_ID when empty
    GSHEET_WRITEBACK_WORKSHEET: str = ""        # default to first worksheet when empty
    GSHEET_SERVICE_ACCOUNT_FILE: str = ""       # path to service-account json
    GSHEET_SERVICE_ACCOUNT_JSON: str = ""       # raw service-account json string

    # Telegram notification settings (optional external env file fallback)
    TELEGRAM_TOKEN: str = ""
    TELEGRAM_CHAT_ID: str = ""
    TELEGRAM_ADMIN_ID: str = ""
    TELEGRAM_ENV_FILE: str = ""

    # Claude API & optional local research note integrations
    ANTHROPIC_API_KEY: str = ""
    MIMI_DOC_PATH: str = ""
    OBSIDIAN_VAULT_DIR: str = ""
    EARNINGS_NOTES_DIR: str = ""


settings = Settings()
