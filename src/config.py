"""Read the settings from environment variables."""

import os
from dataclasses import dataclass, field

DEFAULT_VECTOR_STORE_NAME = "magpie-articles"


class ConfigError(Exception):
    """A required setting is missing."""


@dataclass(frozen=True)
class Settings:
    api_key: str = field(repr=False)  # Never show the key in logs
    vector_store_name: str


def read_api_key() -> str:
    """Return the key, or an empty string: the log must redact it in any case."""
    return os.environ.get("API_KEY", "").strip()


def read_log_bucket() -> str:
    """Return the bucket, or an empty string; a run without a key also needs it."""
    return os.environ.get("LOG_BUCKET", "").strip()


def load_settings() -> Settings:
    """Return the settings; raise ConfigError if API_KEY is missing or blank."""
    api_key = read_api_key()
    if not api_key:
        raise ConfigError("The API_KEY environment variable is required")
    name = os.environ.get("VECTOR_STORE_NAME", "").strip()
    return Settings(
        api_key=api_key, vector_store_name=name or DEFAULT_VECTOR_STORE_NAME
    )
