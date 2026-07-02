"""应用配置:从环境变量加载,集中管理。"""
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # LLM (DeepSeek, OpenAI 兼容)
    deepseek_api_key: str = ""
    deepseek_base_url: str = "https://api.deepseek.com"
    deepseek_model: str = "deepseek-chat"

    # App
    log_level: str = "INFO"
    max_upload_mb: int = 10
    llm_max_retries: int = 2
    llm_timeout: int = 60
    app_api_key: str = ""
    report_store_dir: str = "data/reports"
    database_url: str = ""
    span_extraction_default_enabled: bool = True


settings = Settings()
