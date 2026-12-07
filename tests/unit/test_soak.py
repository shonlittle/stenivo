"""The soak report: budgets and parsing (the long run itself is manual)."""

from __future__ import annotations

from stenivo.tools.soak import Sample, SoakResult, _cpu_seconds, evaluate, percentile, render_report


def run(**changes: object) -> SoakResult:
    result = SoakResult(
        stt="fake",
        duration_s=3 * 3600,
        samples=[Sample(t, 120 + t / 3600, cpu_s=t * 0.05) for t in range(0, 3 * 3600 + 1, 600)],
        latencies_s=[0.2, 0.3, 0.4, 0.5, 1.0],
        segments=5,
        finalize_s=4.0,
        final_status="completed",
    )
    for key, value in changes.items():
        setattr(result, key, value)
    return result


def test_a_healthy_run_passes_every_budget() -> None:
    checks = evaluate(run())
    assert all(c.ok for c in checks), checks
    report = render_report(run(), checks)
    assert "| Mean CPU (one core) | 5.0 % |" in report
    assert "❌" not in report


def test_leaks_slow_lines_and_failures_are_flagged() -> None:
    swinging = [Sample(t, 260 if t % 120 else 640, cpu_s=0) for t in range(0, 10_801, 60)]
    assert {c.name: c.ok for c in evaluate(run(samples=swinging))}["Memory growth after warm-up"]
    leaky = [Sample(t, 100 + t / 30, cpu_s=0) for t in range(0, 10_801, 600)]
    failed = {c.name: c.ok for c in evaluate(run(samples=leaky))}
    assert failed["Memory growth after warm-up"] is False
    slow = {c.name: c.ok for c in evaluate(run(latencies_s=[5.0] * 20))}
    assert slow["Transcript latency p95"] is False
    stuck = {c.name: c.ok for c in evaluate(run(finalize_s=None, final_status=None))}
    assert stuck["Post-meeting processing"] is False
    falling_behind = [0.5 + i * 0.01 for i in range(400)]
    drifting = {c.name: c.ok for c in evaluate(run(latencies_s=falling_behind))}
    assert drifting["Latency drift (last vs first quarter)"] is False
    silent = {c.name: c.ok for c in evaluate(run(latencies_s=[]))}
    assert silent["Transcript lines"] is False
    broken = {c.name: c.ok for c in evaluate(run(errors=["boom"]))}
    assert broken["Errors"] is False


def test_ps_cpu_time_and_percentiles() -> None:
    assert _cpu_seconds("0:01.50") == 1.5
    assert _cpu_seconds("12:03.00") == 723
    assert _cpu_seconds("1:00:00") == 3600
    assert _cpu_seconds("2-01:00:00") == 2 * 86400 + 3600
    assert percentile([1, 2, 3, 4, 5, 6, 7, 8, 9, 10], 95) == 10
    assert percentile([3.0], 50) == 3.0
