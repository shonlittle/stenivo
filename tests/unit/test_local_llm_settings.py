"""Local model settings (M22): loopback-only address and the model per provider."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from stenivo.domain.user_settings import DEFAULT_OLLAMA_URL, UserSettings, loopback_url


@pytest.mark.parametrize(
    ("given", "kept"),
    [
        ("http://127.0.0.1:11434", "http://127.0.0.1:11434"),
        ("http://127.0.0.1:11434/", "http://127.0.0.1:11434"),
        ("  http://localhost:11434 ", "http://localhost:11434"),
        ("http://[::1]:11434", "http://[::1]:11434"),
        ("http://127.0.0.2:8080", "http://127.0.0.2:8080"),
        ("https://localhost", "https://localhost"),
    ],
)
def test_loopback_addresses_are_kept(given: str, kept: str) -> None:
    assert loopback_url(given) == kept


@pytest.mark.parametrize(
    "bad",
    [
        "http://192.168.1.20:11434",
        "http://ollama.example.com",
        "http://localhost.example.com:11434",
        "http://0.0.0.0:11434",
        "ftp://127.0.0.1",
        "127.0.0.1:11434",
        "http://user:pw@127.0.0.1:11434",
        "http://127.0.0.1:11434/api",
        "http://127.0.0.1:11434?x=1",
        "http://127.0.0.1:99999",
        "",
    ],
)
def test_other_hosts_are_refused(bad: str) -> None:
    with pytest.raises(ValueError, match=r"address|Mac|path|user name"):
        loopback_url(bad)
    with pytest.raises(ValidationError):
        UserSettings(ollama_url=bad)


def test_defaults() -> None:
    s = UserSettings()
    assert s.ollama_url == DEFAULT_OLLAMA_URL
    assert s.ollama_incremental_model == ""
    assert s.ollama_final_model == ""


@pytest.mark.parametrize("name", ["llama3.2", "qwen3:8b", "hf.co/org/repo:Q4_K_M", "Mistral-7B"])
def test_local_model_names(name: str) -> None:
    assert UserSettings(ollama_final_model=name).ollama_final_model == name


@pytest.mark.parametrize("name", ["bad name", ":tag", "a" * 201, "x;rm"])
def test_bad_local_model_names(name: str) -> None:
    with pytest.raises(ValidationError):
        UserSettings(ollama_final_model=name)


def test_models_follow_the_provider() -> None:
    claude = UserSettings(incremental_model="claude-haiku-5-5", final_model="claude-opus-5-5")
    assert claude.live_model() == "claude-haiku-5-5"
    assert claude.summary_model() == "claude-opus-5-5"

    local = claude.model_copy(
        update={
            "llm_provider": "ollama",
            "ollama_incremental_model": "llama3.2",
            "ollama_final_model": "qwen3:8b",
        }
    )
    assert local.live_model() == "llama3.2"
    assert local.summary_model() == "qwen3:8b"


def test_one_local_model_serves_both() -> None:
    only_live = UserSettings(llm_provider="ollama", ollama_incremental_model="llama3.2")
    assert only_live.summary_model() == "llama3.2"
    only_final = UserSettings(llm_provider="ollama", ollama_final_model="qwen3:8b")
    assert only_final.live_model() == "qwen3:8b"
    assert UserSettings(llm_provider="ollama").live_model() == ""
