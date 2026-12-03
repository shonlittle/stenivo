import pytest

from stenivo.storage.fts import MAX_TERMS, to_fts_query


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("roadmap", '"roadmap"*'),
        ("Q3 roadmap", '"Q3"* "roadmap"*'),
        ('"quoted" OR NEAR(x)', '"quoted"* "OR"* "NEAR"* "x"*'),
        ("title:secret -foo", '"title"* "secret"* "foo"*'),
        ("café naïve", '"café"* "naïve"*'),
    ],
)
def test_words_become_quoted_prefix_terms(text: str, expected: str) -> None:
    assert to_fts_query(text) == expected


@pytest.mark.parametrize("text", [None, "", "   ", "?!*()\"'"])
def test_no_words_means_no_query(text: str | None) -> None:
    assert to_fts_query(text) is None


def test_term_count_is_capped() -> None:
    query = to_fts_query(" ".join(f"w{i}" for i in range(50)))
    assert query is not None
    assert query.count("*") == MAX_TERMS
