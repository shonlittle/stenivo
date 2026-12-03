"""Device listing, capture (callback → bounded queue) and device sources."""

from __future__ import annotations

import numpy as np
import pytest

from stenivo.audio.backend import BackendError, RawDevice
from stenivo.audio.capture import AudioCapture
from stenivo.audio.devices import find_device, list_devices
from stenivo.audio.sources import DeviceSource, SourceUnavailableError
from stenivo.domain.enums import AudioSource
from tests.audio_fakes import FakeBackend, FakeTime, standard_devices

MIC, BLACKHOLE, HEADSET = standard_devices()


def test_list_devices_flags_default_and_system_hint() -> None:
    backend = FakeBackend(devices=standard_devices(), default_index=0)
    listing = list_devices(backend, "blackhole")
    by_name = {d.name: d for d in listing.devices}
    assert by_name["Built-in Microphone"].is_default
    assert by_name["BlackHole 2ch"].suggested_for_system
    assert not by_name["USB Headset"].suggested_for_system
    assert listing.default_mic == "Built-in Microphone"
    assert listing.suggested_system == "BlackHole 2ch"


def test_loopback_default_input_is_not_offered_as_mic() -> None:
    backend = FakeBackend(devices=standard_devices(), default_index=3)
    assert list_devices(backend, "blackhole").default_mic == "Built-in Microphone"


def test_empty_hint_suggests_nothing() -> None:
    listing = list_devices(FakeBackend(devices=standard_devices()), "  ")
    assert listing.suggested_system is None


def test_find_device_prefers_exact_then_substring() -> None:
    devices = [*standard_devices(), RawDevice(9, "BlackHole 2ch (copy)", 2, 48000)]
    backend = FakeBackend(devices=devices)
    found = find_device(backend, "BlackHole 2ch")
    assert found is not None
    assert found.index == 3
    found = find_device(backend, "headset")
    assert found is not None
    assert found.name == "USB Headset"
    assert find_device(backend, "nope") is None


# -------------------------------------------------------------------- capture


def test_capture_downmixes_stereo_and_reads_in_order() -> None:
    backend = FakeBackend(devices=standard_devices())
    capture = AudioCapture(backend, BLACKHOLE, time_fn=FakeTime())
    capture.start()
    [stream] = backend.streams
    assert stream.channels == 2
    assert stream.samplerate == 16_000
    # Left-only signal (a meeting app playing on one side) still comes through.
    block = np.zeros((1024, 2), dtype=np.float32)
    block[:, 0] = 0.4
    stream.deliver(block)
    stream.deliver(np.full((1024, 2), 0.1, dtype=np.float32), status="input overflow")
    first = capture.read(0)
    second = capture.read(0)
    assert first is not None
    assert second is not None
    assert first.samples.shape == (1024,)
    assert np.allclose(first.samples, 0.2)
    assert np.allclose(second.samples, 0.1)
    assert capture.read(0) is None
    assert "input overflow" in capture.status_flags


def test_capture_queue_is_bounded_and_drops_oldest() -> None:
    backend = FakeBackend(devices=standard_devices())
    capture = AudioCapture(backend, MIC, queue_seconds=0.256, time_fn=FakeTime())  # 4 blocks
    capture.start()
    stream = backend.streams[0]
    for value in range(10):
        stream.deliver(np.full((1024, 1), value / 100, dtype=np.float32))
    assert capture.overruns == 6
    values = []
    while (chunk := capture.read(0)) is not None:
        values.append(round(float(chunk.samples[0]) * 100))
    assert values == [6, 7, 8, 9]


def test_capture_falls_back_to_native_rate_and_resamples() -> None:
    backend = FakeBackend(devices=standard_devices(), refuse_rates={16_000})
    capture = AudioCapture(backend, HEADSET, time_fn=FakeTime())
    capture.start()
    stream = backend.streams[-1]
    assert stream.samplerate == 44_100
    total = 0
    for _ in range(20):
        stream.deliver(np.full((2822, 1), 0.1, dtype=np.float32))
        chunk = capture.read(0)
        assert chunk is not None
        total += len(chunk.samples)
    # The resampler holds back a few hundred samples of filter delay.
    assert total == pytest.approx(20 * 2822 * 16_000 / 44_100, abs=1000)


def test_capture_start_failure_closes_stream() -> None:
    backend = FakeBackend(devices=standard_devices(), fail_start=True)
    capture = AudioCapture(backend, MIC, time_fn=FakeTime())
    with pytest.raises(BackendError):
        capture.start()
    assert backend.streams[0].closed
    assert not capture.running


def test_stop_keeps_queued_audio_readable() -> None:
    backend = FakeBackend(devices=standard_devices())
    capture = AudioCapture(backend, MIC, time_fn=FakeTime())
    capture.start()
    backend.streams[0].deliver(np.full((1024, 1), 0.3, dtype=np.float32))
    capture.stop()
    assert backend.streams[0].closed
    assert capture.read(0) is not None
    capture.stop()  # idempotent


# -------------------------------------------------------------- device source


def test_device_source_reports_missing_device() -> None:
    source = DeviceSource(FakeBackend(devices=[]), AudioSource.MIC, "Built-in Microphone")
    with pytest.raises(SourceUnavailableError):
        source.start()


def test_device_source_restart_rescans_and_reopens() -> None:
    backend = FakeBackend(devices=standard_devices())
    source = DeviceSource(backend, AudioSource.MIC, "USB Headset", time_fn=FakeTime())
    source.start()
    backend.devices = [MIC, BLACKHOLE]  # headset unplugged
    with pytest.raises(SourceUnavailableError):
        source.restart()
    assert backend.reinitialized == 1
    backend.devices = standard_devices()  # plugged back in
    source.restart()
    assert backend.reinitialized == 2
    assert source.device_name == "USB Headset"
    assert backend.streams[-1].started
    assert backend.streams[0].closed
