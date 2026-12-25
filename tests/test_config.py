"""Tests for src/config.py."""

import pytest

from src.config import ConfigError, load_settings, read_log_bucket


@pytest.fixture(autouse=True)
def clean_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("API_KEY", raising=False)
    monkeypatch.delenv("VECTOR_STORE_NAME", raising=False)


def test_missing_api_key_fails(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "other-key")  # Must not be used instead

    with pytest.raises(ConfigError, match="API_KEY"):
        load_settings()


@pytest.mark.parametrize("value", ["", "  \n"])
def test_blank_api_key_fails(monkeypatch: pytest.MonkeyPatch, value: str) -> None:
    monkeypatch.setenv("API_KEY", value)

    with pytest.raises(ConfigError):
        load_settings()


@pytest.mark.parametrize("value", [None, ""])
def test_only_api_key_is_required(
    monkeypatch: pytest.MonkeyPatch, value: str | None
) -> None:
    monkeypatch.setenv("API_KEY", "test-key")
    if value is not None:
        monkeypatch.setenv("VECTOR_STORE_NAME", value)

    settings = load_settings()

    assert settings.api_key == "test-key"
    assert settings.vector_store_name == "magpie-articles"


def test_custom_vector_store_name(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("API_KEY", "test-key")
    monkeypatch.setenv("VECTOR_STORE_NAME", "magpie-test")

    assert load_settings().vector_store_name == "magpie-test"


@pytest.mark.parametrize(("value", "bucket"), [(None, ""), (" ", ""), ("b", "b")])
def test_log_bucket_is_read_without_an_api_key(
    monkeypatch: pytest.MonkeyPatch, value: str | None, bucket: str
) -> None:
    monkeypatch.delenv("LOG_BUCKET", raising=False)
    if value is not None:
        monkeypatch.setenv("LOG_BUCKET", value)

    assert read_log_bucket() == bucket


def test_api_key_is_not_shown_when_settings_are_logged(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("API_KEY", "test-key")

    assert "test-key" not in repr(load_settings())
