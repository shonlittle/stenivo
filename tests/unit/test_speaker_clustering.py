"""Pure voice clustering: online assignment, window smoothing, final re-cluster."""

from __future__ import annotations

import itertools

import numpy as np
from hypothesis import given
from hypothesis import strategies as st

from stenivo.domain.speakers import (
    MIN_NEW_SPEAKER_SECONDS,
    SpeakerClusters,
    Vector,
    normalize,
    recluster,
    speaker_name,
    window_runs,
)


def voice(index: int, noise: float = 0.0, seed: int = 0) -> Vector:
    """A unit vector per voice; ``noise`` jitters it like real voiceprints."""
    rng = np.random.default_rng(seed)
    v = np.zeros(16, dtype=np.float32)
    v[index] = 1.0
    return normalize(v + rng.normal(0, noise, 16).astype(np.float32))


def test_new_voice_starts_a_speaker_and_the_same_voice_joins_it() -> None:
    clusters = SpeakerClusters(threshold=0.5)
    assert clusters.assign(voice(0), 2.0) == 0
    assert clusters.assign(voice(0, 0.1, 1), 2.0) == 0
    assert clusters.assign(voice(1), 2.0) == 1
    assert clusters.assign(voice(1, 0.1, 2), 2.0) == 1
    assert len(clusters) == 2


def test_short_audio_never_starts_a_new_speaker_unless_it_is_the_first() -> None:
    clusters = SpeakerClusters(threshold=0.5)
    short = MIN_NEW_SPEAKER_SECONDS / 2
    assert clusters.assign(voice(0), short) == 0  # first voice heard
    assert clusters.assign(voice(1), short) == 0  # too short to trust: joins the nearest
    assert clusters.assign(voice(2), MIN_NEW_SPEAKER_SECONDS) == 1


def test_the_users_count_caps_speakers() -> None:
    clusters = SpeakerClusters(threshold=0.5, max_speakers=2)
    for i in range(4):
        clusters.assign(voice(i), 2.0)
    assert len(clusters) == 2


def test_copy_leaves_the_original_untouched() -> None:
    clusters = SpeakerClusters(threshold=0.5)
    clusters.assign(voice(0), 2.0)
    trial = clusters.copy()
    trial.assign(voice(1), 2.0)
    assert len(clusters) == 1
    assert len(trial) == 2


def test_window_runs_smooth_one_window_blips() -> None:
    assert window_runs([0, 0, 0, 1, 0, 0, 1, 1, 1]) == [(0, 0, 5), (1, 6, 8)]
    assert window_runs([0, 0, 1, 1]) == [(0, 0, 1), (1, 2, 3)]
    assert window_runs([3]) == [(3, 0, 0)]
    assert window_runs([1, 0, 0, 0]) == [(0, 0, 3)]


@given(st.lists(st.integers(0, 3), min_size=1, max_size=60))
def test_window_runs_cover_every_window_in_order(labels: list[int]) -> None:
    runs = window_runs(labels)
    assert runs[0][1] == 0
    assert runs[-1][2] == len(labels) - 1
    for (_, _, last), (_, first, _) in itertools.pairwise(runs):
        assert first == last + 1
    for a, b in itertools.pairwise(runs):
        assert a[0] != b[0]  # neighbours differ
    if len(runs) > 1:
        assert all(last - first + 1 >= 2 for _, first, last in runs)


def test_recluster_merges_a_voice_split_in_two_and_numbers_by_first_appearance() -> None:
    embeddings = [voice(1, 0.05, 1), voice(0, 0.05, 2), voice(1, 0.05, 3), voice(0, 0.05, 4)]
    # Online, voice 1 was (wrongly) split into ids 0 and 2.
    final = recluster(embeddings, [2.0] * 4, [0, 1, 2, 1], threshold=0.5)
    assert final == [0, 1, 0, 1]


def test_recluster_folds_a_voice_heard_only_briefly() -> None:
    embeddings = [voice(0), voice(0), voice(1), voice(0)]
    final = recluster(embeddings, [4.0, 4.0, 1.5, 4.0], [0, 0, 1, 0], threshold=0.5)
    assert final == [0, 0, 0, 0]


def test_recluster_with_a_count_merges_down_to_it_only() -> None:
    embeddings = [voice(0), voice(1), voice(2), voice(0)]
    three = recluster(embeddings, [4.0] * 4, [0, 1, 2, 0], threshold=0.9, expected=3)
    assert len(set(three)) == 3
    two = recluster(embeddings, [4.0] * 4, [0, 1, 2, 0], threshold=0.9, expected=2)
    assert len(set(two)) == 2


@given(
    st.lists(st.tuples(st.integers(0, 3), st.floats(0.2, 8.0)), min_size=1, max_size=40),
    st.integers(0, 1000),
)
def test_recluster_labels_are_dense_and_in_first_appearance_order(
    items: list[tuple[int, float]], seed: int
) -> None:
    embeddings = [voice(v, 0.2, seed + i) for i, (v, _) in enumerate(items)]
    seconds = [s for _, s in items]
    final = recluster(embeddings, seconds, [v for v, _ in items], threshold=0.5)
    assert len(final) == len(items)
    seen: list[int] = []
    for label in final:
        if label not in seen:
            assert label == len(seen)
            seen.append(label)


def test_speaker_names_count_from_one() -> None:
    assert speaker_name(0) == "Speaker 1"
    assert speaker_name(2, "Others") == "Others 3"
