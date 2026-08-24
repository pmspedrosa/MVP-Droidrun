"""Settings for the POC, read from the environment / .env file."""

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Every knob the POC needs. Field names map to upper-case env vars."""

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # API server
    api_host: str = "0.0.0.0"
    api_port: int = 8000

    # DroidRun CLI on this machine
    droidrun_cli_bin: str = "mobilerun"
    droidrun_runs_dir: str = "runs"

    # Target device
    droidrun_device_serial: str = ""
    droidrun_use_tcp: bool = False

    # Agent defaults
    droidrun_max_steps: int = 25
    droidrun_vision: bool = False
    droidrun_reasoning: bool = False
    droidrun_timeout_seconds: int = 900

    # LLM
    droidrun_llm_provider: str = "GoogleGenAI"
    droidrun_llm_model: str = "gemini-3.7-flash"
    google_api_key: str = ""


@lru_cache
def get_settings() -> Settings:
    return Settings()
