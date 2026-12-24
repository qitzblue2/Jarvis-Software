"""Typed settings loaded from environment variables and the .env file."""

from __future__ import annotations

from functools import lru_cache
from typing import Literal

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from . import paths


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=str(paths.env_file()), extra="ignore")

    jarvis_mode: Literal["development", "home", "headless", "demo"] = "home"
    jarvis_api_host: str = "127.0.0.1"
    jarvis_api_port: int = 8000
    jarvis_pc_access: bool = True  # allow the desktop app's "access to this computer" (the app asks too)
    jarvis_api_tls: bool = False  # HTTPS with the server's own certificate (for the desktop app)

    jarvis_secret_key: str = ""
    jarvis_user_name: str = ""  # how JARVIS addresses you, e.g. "Sam" (empty = no name)
    jarvis_location: str = ""  # city for weather, e.g. "Amsterdam,NL"

    ollama_url: str = "http://127.0.0.1:11434"
    jarvis_model: str = "granite4:7b-a1b-h"
    jarvis_cloud_enabled: bool = False
    llm_backend: Literal["ollama", "openai"] = "ollama"  # "openai" = any OpenAI-compatible server (llama.cpp)
    llm_base_url: str = ""  # for llm_backend=openai, e.g. http://127.0.0.1:8080/v1
    llm_api_key: str = ""
    llm_context: int = Field(default=4096, ge=1024, le=131072)
    llm_max_reply_tokens: int = Field(default=300, ge=16, le=4096)
    llm_keep_alive: str = "30m"
    llm_timeout_s: float = Field(default=120, gt=0, le=900)

    database_url: str = ""  # empty = SQLite file in data/
    postgres_password: str = ""
    postgres_port: int = 5432

    satellite_bind: str = "127.0.0.1"  # 0.0.0.0 to let Raspberry Pi satellites connect (TLS + token)
    satellite_port: int = Field(default=7443, ge=1, le=65535)

    mqtt_host: str = "127.0.0.1"
    mqtt_port: int = 1883
    mqtt_username: str = "jarvis-server"
    mqtt_password: str = ""
    device_command_timeout_s: float = Field(default=3.0, gt=0, le=30)

    voice_name: str = "en_GB-northern_english_male-medium"
    stt_model: str = "base.en"
    stt_device: Literal["auto", "cpu", "cuda"] = "auto"
    wakeword_threshold: float = Field(default=0.5, gt=0, lt=1)
    keep_raw_audio: bool = False

    openweather_api_key: str = ""

    vision_enabled: bool = False
    vision_snapshots: bool = False
    vision_retention_hours: int = Field(default=24, ge=1, le=24 * 365)
    vision_min_confidence: float = Field(default=0.4, gt=0, lt=1)

    @field_validator("jarvis_mode", "stt_device", "llm_backend", mode="before")
    @classmethod
    def _lowercase_choice(cls, v: object) -> object:
        # Accept "CPU", " Home " etc. from hand-edited .env files.
        return v.strip().lower() if isinstance(v, str) else v


def database_url(s: Settings) -> str:
    """The configured database, or a local SQLite file when none is set."""
    from . import paths

    if s.database_url:
        return s.database_url
    return f"sqlite:///{paths.ensure(paths.data_dir()) / 'jarvis.db'}"


@lru_cache
def get_settings() -> Settings:
    return Settings()
