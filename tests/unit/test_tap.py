"""TapHelperSource against a fake helper process (no Core Audio needed)."""

from __future__ import annotations

import json
import time
from pathlib import Path

import numpy as np
import pytest

from stenivo.audio.devices import list_devices
from stenivo.audio.sources import SourceUnavailableError
from stenivo.audio.tap import (
    START_HELP,
    THIS_MAC,
    TapHelperSource,
    macos_supports_tap,
    tap_available,
)
from tests.audio_fakes import FakeBackend, standard_devices


def collect(source: TapHelperSource, seconds: float) -> np.ndarray:
    parts: list[np.ndarray] = []
    deadline = time.monotonic() + 5
    while sum(len(p) for p in parts) < seconds * 16_000 and time.monotonic() < deadline:
        chunk = source.read(0.2)
        if chunk is not None:
            parts.append(chunk.samples)
    return np.concatenate(parts)


@pytest.mark.parametrize(
    ("release", "supported"),
    [
        ("14.4", True),
        ("14.4.1", True),
        ("15", True),
        ("26.6.2", True),
        ("14.3", False),
        ("13.6", False),
        ("", False),
    ],
)
def test_macos_version_gate(release: str, supported: bool) -> None:
    assert macos_supports_tap(release) is supported


def test_tap_needs_an_executable_helper(tmp_path: Path, fake_tap_helper: Path) -> None:
    assert tap_available(fake_tap_helper, release="15.0")
    assert not tap_available(tmp_path / "missing", release="15.0")
    assert not tap_available(fake_tap_helper, release="14.0")
    assert not tap_available(None, release="15.0")


def test_streams_audio_and_stops_the_helper(
    fake_tap_helper: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    args = tmp_path / "args.json"
    monkeypatch.setenv("STENIVO_FAKE_TAP_ARGS", str(args))
    monkeypatch.setenv("STENIVO_FAKE_TAP_SPEED", "8")
    source = TapHelperSource(fake_tap_helper, exclude_pids=[4242])
    source.start()
    try:
        assert source.device_name == THIS_MAC
        assert source.output_device == "Fake Speakers"
        samples = collect(source, 1.0)
        assert samples.dtype == np.float32
        assert 0.1 < float(np.sqrt(np.mean(samples[:16_000] ** 2))) < 0.2  # the 0.2 tone
        assert json.loads(args.read_text()) == ["--exclude-pid", "4242"]
        process = source._process  # pyright: ignore[reportPrivateUsage]
    finally:
        source.stop()
    assert process is not None
    assert process.poll() is not None
    assert not source.permission_suspect


def test_restart_runs_a_new_helper(fake_tap_helper: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("STENIVO_FAKE_TAP_SPEED", "8")
    source = TapHelperSource(fake_tap_helper)
    source.start()
    first = source._process  # pyright: ignore[reportPrivateUsage]
    source.restart()
    try:
        assert source._process is not first  # pyright: ignore[reportPrivateUsage]
        assert len(collect(source, 0.2)) > 0
    finally:
        source.stop()


def test_helper_error_is_a_clear_unavailable_error(
    fake_tap_helper: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("STENIVO_FAKE_TAP_MODE", "error")
    source = TapHelperSource(fake_tap_helper)
    with pytest.raises(SourceUnavailableError) as info:
        source.start()
    assert "Creating the tap failed" in str(info.value)
    assert START_HELP in str(info.value)


def test_helper_that_never_gets_ready_is_stopped(
    fake_tap_helper: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("STENIVO_FAKE_TAP_MODE", "hang")
    source = TapHelperSource(fake_tap_helper, ready_timeout=0.5)
    with pytest.raises(SourceUnavailableError, match="did not start in time"):
        source.start()
    assert source._process is None  # pyright: ignore[reportPrivateUsage]


def test_missing_helper(tmp_path: Path) -> None:
    with pytest.raises(SourceUnavailableError, match="Could not start"):
        TapHelperSource(tmp_path / "nope").start()


def test_silence_while_others_play_flags_the_permission(
    fake_tap_helper: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("STENIVO_FAKE_TAP_MODE", "silent")
    monkeypatch.setenv("STENIVO_FAKE_TAP_SPEED", "8")
    source = TapHelperSource(fake_tap_helper)
    source.start()
    try:
        assert not np.any(collect(source, 0.5))
        assert source.permission_suspect
    finally:
        source.stop()


def test_status_lines_update_state(tmp_path: Path) -> None:
    source = TapHelperSource(tmp_path / "unused")
    source._on_status({"event": "silent_while_playing"})  # pyright: ignore[reportPrivateUsage]
    assert source.permission_suspect
    source._on_status({"event": "hearing"})  # pyright: ignore[reportPrivateUsage]
    assert not source.permission_suspect
    source._on_status({"event": "device_changed", "device": "AirPods"})  # pyright: ignore[reportPrivateUsage]
    assert source.output_device == "AirPods"


def test_full_queue_drops_the_oldest_audio(tmp_path: Path) -> None:
    source = TapHelperSource(tmp_path / "unused", queue_seconds=0.1)
    for value in range(10):
        source._enqueue(np.full(4, value, dtype=np.float32))  # pyright: ignore[reportPrivateUsage]
    assert source.overruns == 6  # the queue holds at least 4 chunks
    first = source.read(0)
    assert first is not None
    assert first.samples[0] == 6


def test_device_list_puts_this_mac_first_when_the_tap_is_available() -> None:
    backend = FakeBackend(devices=standard_devices(), default_index=0)
    with_tap = list_devices(backend, "blackhole", tap=THIS_MAC)
    assert with_tap.suggested_system == THIS_MAC
    assert with_tap.system_tap == THIS_MAC
    without = list_devices(backend, "blackhole")
    assert without.suggested_system == "BlackHole 2ch"
    assert without.system_tap is None
