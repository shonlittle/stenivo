# Soak test

`stenivo-soak` records one long meeting against a real server process and
checks memory, CPU and transcript latency against the Phase 1 budgets.

```bash
uv run stenivo-soak --hours 3 --stt local --report soak.md --json soak.json
```

## How it works

- The tool starts `stenivo` as a child process in a throwaway data folder,
  with the synthetic audio backend, the demo notes provider (no network) and
  the chosen transcriber. With `--stt local` the real Whisper model is used
  (it must already be downloaded) and the audio is **speech**: scripted
  meeting lines spoken by macOS `say`, looped, with the call audio and the
  microphone taking turns. Tones (`--audio tones`) are fine for the fake
  transcriber but useless for Whisper, which finds nothing to transcribe.
- The workload is the worst case for transcription: someone is speaking for
  the whole run, with live (interim) lines on.
- Every sample interval it reads the server's resident memory and cumulative
  CPU time with `ps`. Transcript latency is the time from the end of an
  utterance (its `end_ms` on the meeting clock) to the moment its final line
  arrives on the WebSocket, i.e. silence detection + transcription + saving +
  broadcast.
- At the end it stops the meeting and times post-meeting processing.

## Budgets

| Check | Budget | Why |
|---|---|---|
| Memory growth after a 10-minute warm-up | ≤ 100 MB over the run | Memory must stay flat in a 2–4 hour meeting; Whisper's buffers settle in the first minutes. |
| Mean CPU, local Whisper | ≤ 200 % of one core | About two cores while someone is always talking, leaving most of the Mac to the video call. |
| Mean CPU, fake transcriber | ≤ 15 % | Everything except Whisper: capture, segmentation, storage, events, notes. |
| Transcript latency p95 (local / fake) | ≤ 6 s / ≤ 2 s | A final line appears within a few seconds of the speaker pausing; about 1.2 s of that is the silence that ends an utterance. |
| Post-meeting processing (demo provider) | ≤ 60 s, ends `completed` | The meeting must always finish cleanly after a long session. |
| Errors | 0 | No dropped WebSocket, no crashed server. |

## What the first measurements changed

Short local-Whisper runs (2 minutes, speech) before the fix:

| Setting | Mean CPU | Latency p95 |
|---|---|---|
| Interim lines back to back (before) | 343 % | 6.7 s |
| No interim lines | 35 % | 1.6 s |
| Interims capped at 25 % of the worker (now) | 152 % | 5.2 s |
| Capped, `STENIVO_WHISPER_THREADS=2` | 80 % | 6.9 s |

Interim lines re-transcribe the speech in progress. Run back to back they kept
Whisper busy on every core all the time and made final lines wait. They now
use at most a quarter of the transcription worker's time
(`TranscriptionConfig.interim_share`); finals are never held back by the cap.
Limiting Whisper to two threads halves CPU again at the cost of latency, so
it is a setting (`STENIVO_WHISPER_THREADS`) rather than the default.

## Results

### Current defaults: Whisper `small` on the Apple GPU, beam 5

3-hour run, 5 December 2026, Apple M2 Max,
`uv run stenivo-soak --hours 3 --stt local --sample-seconds 60`:

- Transcript lines: 2,530; notes updates: 121; WebSocket reconnects: 0
- Server memory (RSS): start 575 MB, max 575 MB, end 121 MB
- Transcript latency: median 1.55 s, p95 1.60 s, max 2.07 s

| Check | Result | Budget | |
|---|---|---|---|
| Memory growth after warm-up | -14 MB | ≤ 100 MB | ✅ |
| Mean CPU (one core) | 24.1 % | ≤ 200 % | ✅ |
| Latency drift (last vs first quarter) | -0.01 s | ≤ 1 s | ✅ |
| Transcript latency p95 | 1.60 s | ≤ 6 s | ✅ |
| Post-meeting processing | 1.0 s | ≤ 60 s, completed | ✅ |
| Errors | 0 | 0 | ✅ |

On the GPU the model's weights live in Metal buffers, which `ps` does not
count in RSS; the memory check covers the server process, not the GPU.

How we got here (6-minute runs unless noted, Small, speech):

| Setting | Mean CPU | Latency p95 |
|---|---|---|
| CPU, beam 5 (30 min) | 239 % | 12.2 s |
| CPU, greedy | 215 % | 9.6 s |
| GPU, beam 5, before the decoding caps (30 min) | 18 % | 19.1 s |
| GPU, beam 5, with the caps (now) | 24 % | 1.6 s |
| CPU, beam 5, with the caps (`STENIVO_WHISPER_DEVICE=cpu`) | 223 % | 3.2 s |

The stalls on the GPU were Whisper repetition loops: a live line made from a
fragment of speech (0.3–1.9 s) generated up to Whisper's 448-token limit and
was then retried at each fallback temperature, taking 10–40 s and holding up
every final line behind it. Each call is now capped at about twice the
tokens fast speech needs, and live lines are a single greedy pass; final
lines keep beam search and the temperature fallback. Calls slower than 5 s
log a `Slow transcription` warning (timings and sizes only).

Without the GPU (Intel Macs, or `STENIVO_WHISPER_DEVICE=cpu`) Small uses
about 2.2 cores under this worst-case load, over the 200 % budget, though
latency is fine. Choose **Base** in Settings on those Macs.

### In person, with voice separation (M9)

1-hour run, 7 December 2026, Apple M2 Max, Whisper `small` on the GPU,
`uv run stenivo-soak --hours 1 --stt local --mode in_person --sample-seconds 60`.
Both scripted voices (Samantha, Daniel) are mixed onto the microphone, so every
line goes through voice separation.

- Transcript lines: 871; notes updates: 41; WebSocket reconnects: 0
- Speaker labels: Speaker 1, Speaker 2
- Server memory (RSS): start 655 MB, max 694 MB, end 207 MB
- Transcript latency: median 1.65 s, p95 5.24 s, max 5.31 s

| Check | Result | Budget | |
|---|---|---|---|
| Memory growth after warm-up | 6 MB | ≤ 100 MB | ✅ |
| Mean CPU (one core) | 27.7 % | ≤ 200 % | ✅ |
| Latency drift (last vs first quarter) | -3.05 s | ≤ 1 s | ✅ |
| Transcript latency p95 | 5.24 s | ≤ 6 s | ✅ |
| Post-meeting processing | 1.4 s | ≤ 60 s, completed | ✅ |
| Errors | 0 | 0 | ✅ |

The p95 is higher than in virtual meetings because a line split between two
voices is saved as several segments that arrive together, and each is timed
from the end of its own audio: the first voice's part waits for the rest of
the line (up to about 6 s, the soft line limit below).

The first in-person run failed: median 27.5 s, p95 49.1 s. The scripted turns
pause for 0.4–1.5 s, as people do in a quick back-and-forth, so lines rarely
reached the 1.2 s pause that ends one and ran to the 45 s cap. Since then, once
a line has run 6 s a 0.5 s pause also ends it
(`STENIVO_SOFT_MAX_UTTERANCE_SECONDS`, `STENIVO_SOFT_SILENCE_SECONDS`); this
applies to every meeting.

### Previous defaults: Whisper `base` on the CPU, greedy

3-hour run, 4 December 2026, Apple M2 Max,
`uv run stenivo-soak --hours 3 --stt local --sample-seconds 60`:

- Transcript lines: 2,530; notes updates: 121; WebSocket reconnects: 0
- Server memory (RSS): start 512 MB, max 789 MB, end 421 MB
- Transcript latency: median 1.48 s, p95 5.80 s, max 9.53 s

| Check | Result | Budget | |
|---|---|---|---|
| Memory growth after warm-up | 3 MB | ≤ 100 MB | ✅ |
| Mean CPU (one core) | 150.6 % | ≤ 200 % | ✅ |
| Latency drift (last vs first quarter) | +0.00 s | ≤ 1 s | ✅ |
| Transcript latency p95 | 5.80 s | ≤ 6 s | ✅ |
| Post-meeting processing | 4.6 s | ≤ 60 s, completed | ✅ |
| Errors | 0 | 0 | ✅ |

An earlier 3-hour run showed latency growing steadily (+3.8 s drift, p95
9.2 s). The cause was the test audio, not Stenivo: the looping synthetic
source dropped the leftover samples at each loop seam, so the audio ran
about 1.3 % short of real time and the meeting clock drifted ahead of the
`end_ms` values. With the seam fixed (`SyntheticSource.looping`, covered by
`test_audio_primitives`) the drift is gone.
