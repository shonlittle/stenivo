"""Soak test: one long recording against a real server process.

    uv run stenivo-soak --hours 3 --report soak.md

Starts ``stenivo`` as a child process with synthetic audio (no microphone),
the chosen transcriber (``fake`` by default; ``local`` uses the downloaded
Whisper model) and the demo notes provider, in a throwaway data folder. It
records one meeting for the whole run while sampling the server's memory and
CPU and timing each transcript line (end of speech → line saved and
broadcast), then stops the meeting and times post-meeting processing.

The report checks the results against the Phase 1 budgets below. Nothing is
sent anywhere; the data folder is deleted afterwards unless ``--keep-data``.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import json
import os
import secrets
import shutil
import socket
import statistics
import subprocess
import sys
import tempfile
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

import httpx
import numpy as np
import soundfile  # pyright: ignore[reportMissingTypeStubs]
import websockets

from stenivo.audio.sources import load_samples
from stenivo.audio.types import SAMPLE_RATE
from stenivo.config import default_data_dir

# Scripted lines, spoken by macOS text-to-speech: never real meeting content.
SCRIPT = {
    "system": [
        "Let's start with the launch plan for the new onboarding flow.",
        "We agreed last week to ship the beta to ten customers first.",
        "Can you send the updated timeline to the team by Friday?",
        "One risk is that the payment provider changes its API next month.",
    ],
    "mic": [
        "Sounds good. I reviewed the design and it looks ready.",
        "Yes, I will send the timeline by Friday afternoon.",
        "We should also decide who owns the support documentation.",
        "I think we can test the new API in the staging environment.",
    ],
}

# Phase 1 budgets (docs/soak-test.md explains them). The workload is the worst
# case: someone is always speaking, on both sources, for the whole run.
WARMUP_S = 600.0  # memory growth is measured after the first 10 minutes
BUDGET_MEMORY_GROWTH_MB = 100.0
# Percent of one core. Local Whisper may use about two cores on average,
# leaving the rest of the Mac to the video call; without it, very little.
BUDGET_MEAN_CPU_PERCENT = {"fake": 15.0, "local": 200.0}
BUDGET_P95_LATENCY_S = {"fake": 2.0, "local": 6.0}
BUDGET_FINALIZE_S = 60.0
BUDGET_LATENCY_DRIFT_S = 1.0  # lines must not fall further behind as the meeting goes on


@dataclass
class Sample:
    t_s: float  # since recording started
    rss_mb: float
    cpu_s: float  # cumulative CPU time of the server process


@dataclass
class SoakResult:
    stt: str
    duration_s: float
    audio: str = "synthetic"
    mode: str = "virtual"
    speakers: list[str] = field(default_factory=list[str])  # labels on final lines
    samples: list[Sample] = field(default_factory=list[Sample])
    latencies_s: list[float] = field(default_factory=list[float])
    segments: int = 0
    notes_updates: int = 0
    reconnects: int = 0
    finalize_s: float | None = None
    final_status: str | None = None
    errors: list[str] = field(default_factory=list[str])


@dataclass(frozen=True)
class Check:
    name: str
    value: str
    budget: str
    ok: bool


def evaluate(result: SoakResult) -> list[Check]:
    """Compare a run with the budgets. Pure, so it is unit-tested."""
    checks: list[Check] = []
    steady = [s for s in result.samples if s.t_s >= min(WARMUP_S, result.duration_s / 3)]
    if len(steady) >= 2:
        # Whisper's buffers swing RSS by hundreds of MB from minute to minute;
        # a leak shows as the typical level rising, so compare window medians.
        window = max(1, len(steady) // 6)
        growth = statistics.median(s.rss_mb for s in steady[-window:]) - statistics.median(
            s.rss_mb for s in steady[:window]
        )
        checks.append(
            Check(
                "Memory growth after warm-up",
                f"{growth:.0f} MB",
                f"≤ {BUDGET_MEMORY_GROWTH_MB:.0f} MB",
                growth <= BUDGET_MEMORY_GROWTH_MB,
            )
        )
    if len(result.samples) >= 2:
        first, last = result.samples[0], result.samples[-1]
        span = last.t_s - first.t_s
        cpu = 100 * (last.cpu_s - first.cpu_s) / span if span > 0 else 0.0
        budget = BUDGET_MEAN_CPU_PERCENT.get(result.stt, 200.0)
        checks.append(
            Check("Mean CPU (one core)", f"{cpu:.1f} %", f"≤ {budget:.0f} %", cpu <= budget)
        )
    if len(result.latencies_s) >= 8:
        quarter = len(result.latencies_s) // 4
        drift = statistics.median(result.latencies_s[-quarter:]) - statistics.median(
            result.latencies_s[:quarter]
        )
        checks.append(
            Check(
                "Latency drift (last vs first quarter)",
                f"{drift:+.2f} s",
                f"≤ {BUDGET_LATENCY_DRIFT_S:.0f} s",
                drift <= BUDGET_LATENCY_DRIFT_S,
            )
        )
    if result.latencies_s:
        p95 = percentile(result.latencies_s, 95)
        budget = BUDGET_P95_LATENCY_S.get(result.stt, 6.0)
        checks.append(
            Check("Transcript latency p95", f"{p95:.2f} s", f"≤ {budget:.0f} s", p95 <= budget)
        )
    else:
        checks.append(Check("Transcript lines", "0", "> 0", False))
    checks.append(
        Check(
            "Post-meeting processing",
            "did not finish" if result.finalize_s is None else f"{result.finalize_s:.1f} s",
            f"≤ {BUDGET_FINALIZE_S:.0f} s, completed",
            result.finalize_s is not None
            and result.finalize_s <= BUDGET_FINALIZE_S
            and result.final_status == "completed",
        )
    )
    checks.append(Check("Errors", str(len(result.errors)), "0", not result.errors))
    return checks


def percentile(values: list[float], pct: float) -> float:
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, round(pct / 100 * (len(ordered) - 1))))
    return ordered[index]


def render_report(result: SoakResult, checks: list[Check]) -> str:
    rss = [s.rss_mb for s in result.samples]
    lines = [
        "# Stenivo soak test",
        "",
        f"- Duration: {result.duration_s / 3600:.2f} h recording, transcriber `{result.stt}`, "
        f"{result.audio} audio, {result.mode.replace('_', '-')} meeting, demo notes provider",
        f"- Transcript lines: {result.segments}; notes updates: {result.notes_updates}; "
        f"WebSocket reconnects: {result.reconnects}",
    ]
    if result.mode == "in_person":
        lines.append(f"- Speaker labels: {', '.join(result.speakers) or 'none'}")
    if rss:
        lines.append(
            f"- Server memory (RSS): start {rss[0]:.0f} MB, max {max(rss):.0f} MB, "
            f"end {rss[-1]:.0f} MB"
        )
    if result.latencies_s:
        lines.append(
            f"- Transcript latency: median {statistics.median(result.latencies_s):.2f} s, "
            f"p95 {percentile(result.latencies_s, 95):.2f} s, "
            f"max {max(result.latencies_s):.2f} s"
        )
    lines += ["", "| Check | Result | Budget | |", "|---|---|---|---|"]
    lines += [f"| {c.name} | {c.value} | {c.budget} | {'✅' if c.ok else '❌'} |" for c in checks]
    if result.errors:
        lines += ["", "Errors:", *(f"- {e}" for e in result.errors[:20])]
    return "\n".join(lines) + "\n"


# ------------------------------------------------------------------- runner


IN_PERSON_VOICES = {"system": "Samantha", "mic": "Daniel"}


def make_speech_clips(folder: Path, *, in_person: bool = False) -> Path:
    """Two looping clips that take turns: the call audio speaks, then the mic.

    In person, both voices (two different ``say`` voices) take turns on the
    microphone and the call audio stays silent.
    Uses macOS ``say``; returns the folder holding ``mic.wav`` and ``system.wav``.
    """
    folder.mkdir(parents=True, exist_ok=True)
    gap = np.zeros(round(0.8 * SAMPLE_RATE), dtype=np.float32)
    turns: list[tuple[str, np.ndarray]] = []
    for index in range(len(SCRIPT["system"])):
        for kind in ("system", "mic"):
            aiff = folder / f"{kind}-{index}.aiff"
            subprocess.run(  # noqa: S603 - fixed executable, our own text
                [
                    "/usr/bin/say",
                    *(["-v", IN_PERSON_VOICES[kind]] if in_person else []),
                    "-o",
                    str(aiff),
                    SCRIPT[kind][index],
                ],
                check=True,
            )
            turns.append((kind, np.concatenate([load_samples(aiff) * 0.6, gap])))
            aiff.unlink()
    for kind in ("system", "mic"):
        track = np.concatenate(
            [
                audio if (kind == "mic" if in_person else who == kind) else np.zeros_like(audio)
                for who, audio in turns
            ]
        )
        soundfile.write(folder / f"{kind}.wav", track, SAMPLE_RATE, subtype="PCM_16")
    return folder


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _process_stats(pid: int) -> tuple[float, float] | None:
    """(RSS in MB, cumulative CPU seconds) via ps, which macOS always has."""
    out = subprocess.run(  # noqa: S603 - fixed command
        ["/bin/ps", "-o", "rss=,time=", "-p", str(pid)],
        capture_output=True,
        text=True,
        check=False,
    ).stdout.split()
    if len(out) < 2:
        return None
    return int(out[0]) / 1024, _cpu_seconds(out[1])


def _cpu_seconds(text: str) -> float:
    """ps TIME: [[dd-]hh:]mm:ss[.ss]."""
    days, _, rest = text.rpartition("-")
    parts = [float(p) for p in rest.split(":")]
    seconds = 0.0
    for part in parts:
        seconds = seconds * 60 + part
    return seconds + (int(days) * 86400 if days else 0)


async def _wait_ready(client: httpx.AsyncClient, server: subprocess.Popen[bytes]) -> None:
    for _ in range(600):
        if server.poll() is not None:
            raise RuntimeError("The server exited during start-up")
        with contextlib.suppress(httpx.HTTPError):
            if (await client.get("/api/health")).status_code == 200:
                return
        await asyncio.sleep(0.2)
    raise RuntimeError("The server did not start within 2 minutes")


async def _listen(
    url: str, token: str, result: SoakResult, started: list[float], stop: asyncio.Event
) -> None:
    """Time transcript lines from the event stream; reconnect if it drops."""
    first = True
    while not stop.is_set():
        try:
            async with websockets.connect(url, subprotocols=["stenivo", token]) as ws:  # pyright: ignore[reportArgumentType]
                if not first:
                    result.reconnects += 1
                first = False
                while not stop.is_set():
                    try:
                        raw = await asyncio.wait_for(ws.recv(), 1.0)
                    except TimeoutError:
                        continue
                    event: dict[str, Any] = json.loads(raw)
                    kind = event.get("type")
                    if kind == "transcript.final" and started:
                        result.segments += 1
                        if event["speaker_label"] not in result.speakers:
                            result.speakers.append(event["speaker_label"])
                        recorded_s = time.monotonic() - started[0]
                        result.latencies_s.append(max(0.0, recorded_s - event["end_ms"] / 1000))
                    elif kind == "notes.updated":
                        result.notes_updates += 1
        except (OSError, websockets.ConnectionClosed) as exc:
            if not stop.is_set():
                result.errors.append(f"WebSocket: {type(exc).__name__}")
                await asyncio.sleep(1)


async def run_soak(
    *,
    duration_s: float,
    stt: str,
    sample_every_s: float,
    data_dir: Path,
    speech: bool,
    extra_env: dict[str, str] | None = None,
    mode: str = "virtual",
) -> SoakResult:
    port = _free_port()
    token = secrets.token_urlsafe(32)
    env = {
        **{k: v for k, v in os.environ.items() if not k.startswith("STENIVO_")},
        "STENIVO_PORT": str(port),
        "STENIVO_DATA_DIR": str(data_dir),
        "STENIVO_SESSION_TOKEN": token,
        "STENIVO_AUDIO_BACKEND": "synthetic",
        "STENIVO_STT_PROVIDER": stt,
        "STENIVO_LLM_PROVIDER": "fake",
        "STENIVO_SECRET_STORE": "memory",
        "STENIVO_PREVENT_SLEEP": "true",  # a soak run is a real recording
    }
    env.pop("ANTHROPIC_API_KEY", None)
    env.update(extra_env or {})
    if speech:
        clips = make_speech_clips(data_dir / "clips", in_person=mode == "in_person")
        env["STENIVO_SYNTHETIC_AUDIO_DIR"] = str(clips)
    if stt == "local":
        models = default_data_dir() / "models"
        if not models.exists():
            raise SystemExit("No Whisper model downloaded; run stenivo-transcribe-check --prepare")
        (data_dir / "models").symlink_to(models)

    result = SoakResult(
        stt=stt, duration_s=duration_s, audio="text-to-speech" if speech else "tone", mode=mode
    )
    server = _start_server(env)
    headers = {"Authorization": f"Bearer {token}"}
    base = f"http://127.0.0.1:{port}"
    try:
        async with httpx.AsyncClient(base_url=base, headers=headers, timeout=30) as client:
            await _wait_ready(client, server)
            meeting = (
                await client.post("/api/meetings", json={"title": "Soak test", "mode": mode})
            ).json()
            meeting_id = meeting["id"]
            stop = asyncio.Event()
            started: list[float] = []
            listener = asyncio.create_task(
                _listen(
                    f"ws://127.0.0.1:{port}/api/meetings/{meeting_id}/events",
                    token,
                    result,
                    started,
                    stop,
                )
            )
            await asyncio.sleep(0.5)
            response = await client.post(f"/api/meetings/{meeting_id}/session/start", json={})
            response.raise_for_status()
            started.append(time.monotonic())
            next_sample = 0.0
            while (elapsed := time.monotonic() - started[0]) < duration_s:
                if elapsed >= next_sample:
                    stats = _process_stats(server.pid)
                    if stats is None:
                        result.errors.append("Server process disappeared")
                        break
                    result.samples.append(Sample(round(elapsed, 1), *stats))
                    _progress(result, elapsed, duration_s)
                    next_sample += sample_every_s
                await asyncio.sleep(1)

            stopped = time.monotonic()
            (
                await client.post(f"/api/meetings/{meeting_id}/session/stop", json={})
            ).raise_for_status()
            for _ in range(int(BUDGET_FINALIZE_S * 4) + 40):
                status = (await client.get(f"/api/meetings/{meeting_id}")).json()["status"]
                if status not in ("finalizing", "recording", "paused"):
                    result.final_status = status
                    result.finalize_s = time.monotonic() - stopped
                    break
                await asyncio.sleep(0.5)
            stop.set()
            await listener
    finally:
        server.terminate()
        try:
            server.wait(timeout=20)
        except subprocess.TimeoutExpired:
            server.kill()
    return result


def _start_server(env: dict[str, str]) -> subprocess.Popen[bytes]:
    """Our own entry point in a child process, so its memory and CPU are its own."""
    return subprocess.Popen(
        [sys.executable, "-m", "stenivo.main"],
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


def _progress(result: SoakResult, elapsed: float, total: float) -> None:
    last = result.samples[-1]
    print(
        f"[{elapsed / 60:6.1f}/{total / 60:.0f} min] rss {last.rss_mb:6.0f} MB  "
        f"lines {result.segments:5d}  notes {result.notes_updates:4d}  "
        f"errors {len(result.errors)}",
        flush=True,
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="stenivo-soak", description="Long recording soak test")
    parser.add_argument("--hours", type=float, default=3.0)
    parser.add_argument("--stt", choices=["fake", "local"], default="fake")
    parser.add_argument("--sample-seconds", type=float, default=30.0)
    parser.add_argument("--report", type=Path, help="write the Markdown report here")
    parser.add_argument("--json", type=Path, help="write raw samples and timings here")
    parser.add_argument(
        "--audio",
        choices=["speech", "tones"],
        help="speech: looped text-to-speech clips (default with --stt local); tones: generated",
    )
    parser.add_argument(
        "--set",
        action="append",
        default=[],
        metavar="STENIVO_NAME=VALUE",
        help="extra server setting for experiments, e.g. STENIVO_INTERIM_INTERVAL_SECONDS=0",
    )
    parser.add_argument(
        "--mode",
        choices=["virtual", "in_person"],
        default="virtual",
        help="in_person: two voices on the microphone, with voice separation",
    )
    parser.add_argument("--keep-data", action="store_true")
    args = parser.parse_args(argv)

    data_dir = Path(tempfile.mkdtemp(prefix="stenivo-soak-"))
    try:
        result = asyncio.run(
            run_soak(
                duration_s=args.hours * 3600,
                stt=args.stt,
                sample_every_s=args.sample_seconds,
                data_dir=data_dir,
                speech=(args.audio or ("speech" if args.stt == "local" else "tones")) == "speech",
                extra_env=dict(item.split("=", 1) for item in args.set),
                mode=args.mode,
            )
        )
    finally:
        if not args.keep_data:
            shutil.rmtree(data_dir, ignore_errors=True)
    checks = evaluate(result)
    report = render_report(result, checks)
    print(report)
    if args.report:
        args.report.write_text(report)
    if args.json:
        args.json.write_text(json.dumps(asdict(result), indent=2))
    return 0 if all(c.ok for c in checks) else 1


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
