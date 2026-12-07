"""Telling voices apart from speaker embeddings (pure; no I/O).

A speaker embedding ("voiceprint") is a unit vector: two stretches of audio
from one voice point the same way (cosine similarity near 1), different
voices diverge. Clusters keep the running sum of their members, so a
centroid is that sum normalised.

- ``SpeakerClusters`` groups embeddings as a meeting goes (online): each new
  one joins the closest cluster, or starts a new speaker when nothing is
  close enough and the audio is long enough to trust.
- ``window_runs`` turns per-window cluster ids inside one line into runs,
  smoothing one-window blips, so a line can be split where the voice changes.
- ``recluster`` revisits every embedding at the end of a meeting, when all
  voices are known, so labels settle.

Labels are numbered by first appearance: "Speaker 1" speaks first.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field

import numpy as np
import numpy.typing as npt

Vector = npt.NDArray[np.float32]

# Measured on the CAM++ (VoxCeleb) model: the same voice scores 0.35-0.65,
# clearly different voices 0.1-0.25 (M9 spike, docs/voice-separation.md).
DEFAULT_THRESHOLD = 0.3
# Shorter audio gives an unreliable voiceprint: it may join a speaker but
# never start a new one (unless it is the first voice heard).
MIN_NEW_SPEAKER_SECONDS = 1.0
# At the end, a "speaker" heard for less than this is folded into the nearest.
MIN_SPEAKER_SECONDS = 3.0
# When the user says how many people talk, a new voice may start more readily
# (similar voices score up to ~0.5): the count, not the threshold, caps it.
COUNTED_THRESHOLD = 0.5


def speaker_name(index: int, prefix: str = "Speaker") -> str:
    return f"{prefix} {index + 1}"


def normalize(vector: npt.ArrayLike) -> Vector:
    v = np.asarray(vector, dtype=np.float32).reshape(-1)
    norm = float(np.linalg.norm(v))
    return v / norm if norm > 0 else v


@dataclass
class SpeakerClusters:
    """Online clustering of voiceprints; cluster ids are stable once given."""

    threshold: float = DEFAULT_THRESHOLD
    max_speakers: int | None = None  # the user's "how many people", if given
    _sums: list[Vector] = field(default_factory=list[Vector])

    def __len__(self) -> int:
        return len(self._sums)

    def copy(self) -> SpeakerClusters:
        return SpeakerClusters(self.threshold, self.max_speakers, [s.copy() for s in self._sums])

    def centroids(self) -> list[Vector]:
        return [normalize(s) for s in self._sums]

    def nearest(self, embedding: Vector) -> tuple[int, float]:
        """Closest cluster and its similarity; (-1, -1.0) when there are none."""
        if not self._sums:
            return -1, -1.0
        sims = [float(c @ embedding) for c in self.centroids()]
        best = int(np.argmax(sims))
        return best, sims[best]

    def assign(self, embedding: Vector, seconds: float, *, weight: float | None = None) -> int:
        """Cluster id for this voiceprint, creating a speaker when warranted."""
        e = normalize(embedding)
        best, sim = self.nearest(e)
        full = self.max_speakers is not None and len(self._sums) >= self.max_speakers
        may_create = best < 0 or (seconds >= MIN_NEW_SPEAKER_SECONDS and not full)
        if best >= 0 and (sim >= self.threshold or not may_create):
            added = e * np.float32(weight if weight is not None else seconds)
            self._sums[best] = (self._sums[best] + added).astype(np.float32)
            return best
        self._sums.append(
            (e * np.float32(weight if weight is not None else max(seconds, 0.1))).astype(np.float32)
        )
        return len(self._sums) - 1


def window_runs(labels: Sequence[int], min_run: int = 2) -> list[tuple[int, int, int]]:
    """(label, first window, last window) runs, with runs shorter than
    ``min_run`` windows merged into a neighbour (the longer one)."""
    runs: list[list[int]] = []
    for i, label in enumerate(labels):
        if runs and runs[-1][0] == label:
            runs[-1][2] = i
        else:
            runs.append([label, i, i])
    changed = True
    while changed and len(runs) > 1:
        changed = False
        for i, (_, first, last) in enumerate(runs):
            if last - first + 1 >= min_run:
                continue
            before = runs[i - 1] if i > 0 else None
            after = runs[i + 1] if i + 1 < len(runs) else None
            if before is None and after is None:
                break
            if before is not None and (
                after is None or before[2] - before[1] >= after[2] - after[1]
            ):
                before[2] = last
            elif after is not None:
                after[1] = first
            del runs[i]
            changed = True
            break
        # Neighbours that now share a label become one run.
        merged: list[list[int]] = []
        for run in runs:
            if merged and merged[-1][0] == run[0]:
                merged[-1][2] = run[2]
            else:
                merged.append(run)
        runs = merged
    return [(label, first, last) for label, first, last in runs]


def recluster(
    embeddings: Sequence[Vector],
    seconds: Sequence[float],
    initial: Sequence[int],
    *,
    threshold: float = DEFAULT_THRESHOLD,
    expected: int | None = None,
    iterations: int = 3,
) -> list[int]:
    """Final speaker index per embedding, numbered by first appearance.

    Starts from the online assignment, then (1) re-assigns every voiceprint
    to its nearest centroid a few times, (2) merges speakers whose centroids
    are as close as one voice (with ``expected``: down to that count), (3) folds speakers
    heard for under ``MIN_SPEAKER_SECONDS`` into their nearest.
    """
    n = len(embeddings)
    if n == 0:
        return []
    E = np.stack([normalize(e) for e in embeddings])
    w = np.asarray(seconds, dtype=np.float32)
    labels = np.asarray(initial, dtype=np.int64)
    reliable = w >= MIN_NEW_SPEAKER_SECONDS
    if not reliable.any():
        reliable = np.ones(n, dtype=bool)

    def centroids(lab: npt.NDArray[np.int64]) -> dict[int, Vector]:
        out: dict[int, Vector] = {}
        for k in np.unique(lab):
            mask = (lab == k) & reliable
            if not mask.any():
                mask = lab == k
            out[int(k)] = normalize((E[mask] * w[mask, None]).sum(axis=0))
        return out

    def reassign(lab: npt.NDArray[np.int64]) -> npt.NDArray[np.int64]:
        cents = centroids(lab)
        keys = list(cents)
        C = np.stack([cents[k] for k in keys])
        nearest: list[int] = [keys[int(i)] for i in np.argmax(E @ C.T, axis=1)]
        return np.asarray(nearest, dtype=np.int64)

    for _ in range(iterations):
        new = reassign(labels)
        if np.array_equal(new, labels):
            break
        labels = new

    # Merge the closest pair while they look like one voice (or too many).
    while True:
        cents = centroids(labels)
        keys = list(cents)
        if len(keys) < 2:
            break
        C = np.stack([cents[k] for k in keys])
        S = C @ C.T
        np.fill_diagonal(S, -np.inf)
        i, j = np.unravel_index(int(np.argmax(S)), S.shape)
        # With a count from the user, merge only down to it; else by similarity.
        if (len(keys) <= expected) if expected is not None else (S[i, j] < threshold):
            break
        labels[labels == keys[j]] = keys[i]

    # Fold voices heard only briefly into their nearest speaker.
    while True:
        keys = [int(k) for k in np.unique(labels)]
        if len(keys) < 2:
            break
        totals = {k: float(w[labels == k].sum()) for k in keys}
        small = min(keys, key=lambda k: totals[k])
        if totals[small] >= MIN_SPEAKER_SECONDS:
            break
        cents = centroids(labels)
        others = [k for k in keys if k != small]
        target = max(others, key=lambda k: float(cents[k] @ cents[small]))
        labels[labels == small] = target

    order: dict[int, int] = {}
    for k in labels:
        order.setdefault(int(k), len(order))
    return [order[int(k)] for k in labels]
