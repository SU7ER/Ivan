from functools import lru_cache
from pydantic import BaseModel, Field
from dotenv import load_dotenv
import os

load_dotenv()


class Settings(BaseModel):
    app_name: str = "Magnapak API"
    debug: bool = Field(default=False)
    secret_key: str = Field(default="change_me_in_env")
    access_token_expire_minutes: int = Field(default=60 * 24)
    algorithm: str = "HS256"
    database_url: str = Field(default="postgresql+psycopg://cloud_user:cloud_pass@127.0.0.1:5432/MagnaPak_Parsing")
    cors_origins: list[str] = Field(default_factory=lambda: ["*"])
    gsheet_enabled: bool = Field(default=False)
    gsheet_auto_export: bool = Field(default=False)
    gsheet_id: str = Field(default="")
    gsheet_tab_name: str = Field(default="сбор данных")
    gsheet_service_account_json: str = Field(default="")
    gsheet_service_account_file: str = Field(default="")
    news_scheduler_enabled: bool = Field(default=True)
    news_scheduler_timezone: str = Field(default="Europe/Moscow")
    openai_api_key: str = Field(default="")
    openai_base_url: str = Field(default="https://api.openai.com/v1")
    openai_model_default: str = Field(default="gpt-5.4-mini")
    openai_model_complex: str = Field(default="gpt-5.4")
    openai_timeout_sec: int = Field(default=45)
    openai_temperature: float = Field(default=0.1)
    parser_browser_enabled: bool = Field(default=True)
    parser_browser_timeout_sec: int = Field(default=35)
    parser_openclaw_enabled: bool = Field(default=False)
    parser_openclaw_endpoint: str = Field(default="")
    parser_openclaw_api_key: str = Field(default="")
    parser_openclaw_timeout_sec: int = Field(default=70)


@lru_cache
def get_settings() -> Settings:
    origins_raw = os.getenv("CORS_ORIGINS", "*")
    origins = [x.strip() for x in origins_raw.split(",") if x.strip()]
    return Settings(
        debug=os.getenv("DEBUG", "false").lower() == "true",
        secret_key=os.getenv("SECRET_KEY", "change_me_in_env"),
        access_token_expire_minutes=int(os.getenv("ACCESS_TOKEN_EXPIRE_MINUTES", "1440")),
        database_url=os.getenv("DATABASE_URL", "postgresql+psycopg://cloud_user:cloud_pass@127.0.0.1:5432/MagnaPak_Parsing"),
        cors_origins=origins or ["*"],
        gsheet_enabled=os.getenv("GSHEET_ENABLED", "false").lower() == "true",
        gsheet_auto_export=os.getenv("GSHEET_AUTO_EXPORT", "false").lower() == "true",
        gsheet_id=os.getenv("GSHEET_ID", ""),
        gsheet_tab_name=os.getenv("GSHEET_TAB_NAME", "сбор данных"),
        gsheet_service_account_json=os.getenv("GSHEET_SERVICE_ACCOUNT_JSON", ""),
        gsheet_service_account_file=os.getenv("GSHEET_SERVICE_ACCOUNT_FILE", ""),
        news_scheduler_enabled=os.getenv("NEWS_SCHEDULER_ENABLED", "true").lower() == "true",
        news_scheduler_timezone=os.getenv("NEWS_SCHEDULER_TIMEZONE", "Europe/Moscow"),
        openai_api_key=os.getenv("OPENAI_API_KEY", "").strip(),
        openai_base_url=os.getenv("OPENAI_BASE_URL", "https://api.openai.com/v1").rstrip("/"),
        openai_model_default=os.getenv("OPENAI_MODEL_DEFAULT", "gpt-5.4-mini").strip() or "gpt-5.4-mini",
        openai_model_complex=os.getenv("OPENAI_MODEL_COMPLEX", "gpt-5.4").strip() or "gpt-5.4",
        openai_timeout_sec=int(os.getenv("OPENAI_TIMEOUT_SEC", "45")),
        openai_temperature=float(os.getenv("OPENAI_TEMPERATURE", "0.1")),
        parser_browser_enabled=os.getenv("PARSER_BROWSER_ENABLED", "true").lower() == "true",
        parser_browser_timeout_sec=int(os.getenv("PARSER_BROWSER_TIMEOUT_SEC", "35")),
        parser_openclaw_enabled=os.getenv("PARSER_OPENCLAW_ENABLED", "false").lower() == "true",
        parser_openclaw_endpoint=os.getenv("PARSER_OPENCLAW_ENDPOINT", "").strip(),
        parser_openclaw_api_key=os.getenv("PARSER_OPENCLAW_API_KEY", "").strip(),
        parser_openclaw_timeout_sec=int(os.getenv("PARSER_OPENCLAW_TIMEOUT_SEC", "70")),
    )
