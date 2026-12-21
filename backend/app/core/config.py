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

    ollama_url: str = "http://127.0.0.1:11434"
    jarvis_model: str = "qwen3:8b"
    jarvis_cloud_enabled: bool = False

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

    vision_enabled: bool = False
    vision_snapshots: bool = False
    vision_retention_hours: int = Field(default=24, ge=1, le=24 * 365)
    vision_min_confidence: float = Field(default=0.4, gt=0, lt=1)

    @field_validator("jarvis_mode", "stt_device", mode="before")
    @classmethod
    def _lowercase_choice(cls, v: object) -> object:
        # Accept "CPU", " Home " etc. from hand-edited .env files.
        return v.strip().lower() if isinstance(v, str) else v


@lru_cache
def get_settings() -> Settings:
    return Settings()
