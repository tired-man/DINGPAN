"""Application configuration loaded from environment variables / .env."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# Project root: .../DINGPAN (two levels above backend/app/config.py)
BACKEND_DIR = Path(__file__).resolve().parent.parent
PROJECT_ROOT = BACKEND_DIR.parent


def _resolve_env_files() -> tuple[str, ...]:
    candidates = [PROJECT_ROOT / ".env", BACKEND_DIR / ".env"]
    return tuple(str(p) for p in candidates if p.exists()) or (str(PROJECT_ROOT / ".env"),)


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=_resolve_env_files(),
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    # Timezone & Runtime
    tz: str = Field(default="Asia/Shanghai", alias="TZ")
    app_env: str = Field(default="development", alias="APP_ENV")
    log_level: str = Field(default="INFO", alias="LOG_LEVEL")

    # Database (SQLite default, full PostgreSQL compatibility)
    database_url: str = Field(default="sqlite:///./data/ashare.db", alias="DATABASE_URL")

    # Multi-device scheduler switch
    enable_scheduler: bool = Field(default=True, alias="ENABLE_SCHEDULER")

    # Data collection mode: auto | live | mock
    data_mode: str = Field(default="auto", alias="DATA_MODE")
    # Preferred market data provider: auto | tdx_direct | tdx | tencent | akshare | mock
    data_provider: str = Field(default="auto", alias="DATA_PROVIDER")
    tushare_token: str = Field(default="", alias="TUSHARE_TOKEN")

    # Built-in Tongdaxin TCP direct protocol client (no local TDX software required)
    tdx_direct_enabled: bool = Field(default=True, alias="TDX_DIRECT_ENABLED")
    tdx_direct_hosts: str = Field(default="", alias="TDX_DIRECT_HOSTS")

    # Optional Tongdaxin (通达信 / TDX) local data dir or remote HTTP bridge gateway
    tdx_data_dir: str = Field(default="", alias="TDX_DATA_DIR")
    tdx_gateway_url: str = Field(default="", alias="TDX_GATEWAY_URL")
    tdx_gateway_token: str = Field(default="", alias="TDX_GATEWAY_TOKEN")

    # Strictly decoupled proxies
    data_proxy_url: str = Field(default="", alias="DATA_PROXY_URL")
    llm_proxy_url: str = Field(default="", alias="LLM_PROXY_URL")

    # OpenAI-compatible dual-model routing
    llm_base_url: str = Field(
        default="https://generativelanguage.googleapis.com/v1beta/openai/",
        alias="LLM_BASE_URL",
    )
    llm_api_key: str = Field(default="", alias="LLM_API_KEY")
    llm_fast_model: str = Field(default="gemini-2.5-flash", alias="LLM_FAST_MODEL")
    llm_reasoning_model: str = Field(default="gemini-2.5-pro", alias="LLM_REASONING_MODEL")
    llm_fast_base_url: str = Field(default="", alias="LLM_FAST_BASE_URL")
    llm_fast_api_key: str = Field(default="", alias="LLM_FAST_API_KEY")

    # Lightweight access gate & Cloud Scheduler cron secret
    app_access_password: str = Field(default="", alias="APP_ACCESS_PASSWORD")
    app_secret_key: str = Field(
        default="dingpan-dev-secret-change-in-production",
        alias="APP_SECRET_KEY",
    )
    cron_secret: str = Field(default="", alias="CRON_SECRET")

    # Optional multi-channel intraday alert webhooks
    wechat_webhook_url: str = Field(default="", alias="WECHAT_WEBHOOK_URL")
    feishu_webhook_url: str = Field(default="", alias="FEISHU_WEBHOOK_URL")
    telegram_bot_token: str = Field(default="", alias="TELEGRAM_BOT_TOKEN")
    telegram_chat_id: str = Field(default="", alias="TELEGRAM_CHAT_ID")
    generic_webhook_url: str = Field(default="", alias="GENERIC_WEBHOOK_URL")

    # Quantitative defaults
    default_fee_rate: float = Field(default=0.0012, alias="DEFAULT_FEE_RATE")
    max_auction_core_stocks: int = Field(default=20, alias="MAX_AUCTION_CORE_STOCKS")

    # CORS
    cors_origins: str = Field(
        default="http://localhost:3000,http://127.0.0.1:3000",
        alias="CORS_ORIGINS",
    )

    @field_validator("data_mode")
    @classmethod
    def _validate_data_mode(cls, v: str) -> str:
        val = (v or "auto").strip().lower()
        return val if val in {"auto", "live", "mock"} else "auto"

    @field_validator("data_provider")
    @classmethod
    def _validate_data_provider(cls, v: str) -> str:
        val = (v or "auto").strip().lower()
        return val if val in {"auto", "tdx_direct", "tdx", "tencent", "akshare", "mock"} else "auto"

    @property
    def tdx_configured(self) -> bool:
        return bool(self.tdx_gateway_url.strip() or self.tdx_data_dir.strip() or self.tdx_direct_enabled)

    @property
    def tdx_mode(self) -> str:
        has_gw = bool(self.tdx_gateway_url.strip())
        has_dir = bool(self.tdx_data_dir.strip())
        if has_gw and has_dir:
            return "gateway+local_dir"
        if has_gw:
            return "gateway"
        if has_dir:
            return "local_dir"
        return "builtin_tcp" if self.tdx_direct_enabled else "disabled"

    @property
    def is_ephemeral_db(self) -> bool:
        u = self.normalized_database_url.lower()
        return u.startswith("sqlite:////tmp/") or "/tmp/" in u or ":memory:" in u

    @property
    def normalized_database_url(self) -> str:
        """Normalize SQLite relative paths to project root and PostgreSQL driver to psycopg."""
        url = self.database_url.strip()
        if url.startswith("postgres://"):
            url = "postgresql+psycopg://" + url[len("postgres://") :]
        elif url.startswith("postgresql://") and "+psycopg" not in url and "+psycopg2" not in url:
            url = "postgresql+psycopg://" + url[len("postgresql://") :]
        elif url.startswith("sqlite:///./"):
            rel = url[len("sqlite:///./") :]
            # Resolve relative to PROJECT_ROOT (or /app inside container where BACKEND_DIR == /app)
            base = BACKEND_DIR if (BACKEND_DIR / "data").exists() and not (PROJECT_ROOT / "data").exists() else PROJECT_ROOT
            abs_path = (base / rel).resolve()
            abs_path.parent.mkdir(parents=True, exist_ok=True)
            url = f"sqlite:///{abs_path}"
        elif url.startswith("sqlite:////"):
            abs_path = Path(url[len("sqlite:///") :])
            abs_path.parent.mkdir(parents=True, exist_ok=True)
        return url

    @property
    def db_dialect(self) -> str:
        url = self.normalized_database_url
        if url.startswith("sqlite"):
            return "sqlite"
        if url.startswith("postgresql"):
            return "postgresql"
        return url.split(":", 1)[0]

    @property
    def cors_origin_list(self) -> list[str]:
        return [x.strip() for x in self.cors_origins.split(",") if x.strip()]

    @property
    def auth_enabled(self) -> bool:
        return bool(self.app_access_password.strip())

    @property
    def llm_configured(self) -> bool:
        return bool(self.llm_api_key.strip())

    @property
    def effective_fast_api_key(self) -> str:
        return self.llm_fast_api_key.strip() or self.llm_api_key.strip()

    @property
    def effective_fast_base_url(self) -> str:
        return self.llm_fast_base_url.strip() or self.llm_base_url.strip()


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()


def reload_settings() -> Settings:
    get_settings.cache_clear()
    return get_settings()
