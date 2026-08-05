"""One test per YAML Path segment type, proving the full grammar is available.

These do not re-test yamlpath's own correctness; they prove that yamledit
actually exposes each segment type through its own resolution layer.
"""
import pytest

from yamledit import paths, yamlio


@pytest.fixture
def processor(character):
    return paths.build_processor(yamlio.load(character))


@pytest.fixture
def gm_processor(gmsecret):
    return paths.build_processor(yamlio.load(gmsecret))


def values(processor, query):
    return [paths.value_of(nc) for nc in paths.resolve(processor, query)]


def test_key_and_index(gm_processor):
    assert values(gm_processor, "session_number") == [1]
    assert values(gm_processor, "fronts[0].level") == ["adventure"]


def test_negative_index(gm_processor):
    assert values(gm_processor, "players[-1].name") == [""]


def test_match_all_wildcard(processor):
    assert values(processor, "stats.*.score") == [0] * 6


def test_deep_traversal(processor):
    """** finds `score` at whatever depth it lives."""
    assert len(values(processor, "**.score")) == 6


def test_slash_notation_is_equivalent(processor):
    assert values(processor, "/hp/current") == values(processor, "hp.current")


def test_search_expression(gm_processor):
    matches = values(gm_processor, "fronts[level=adventure]")
    assert len(matches) == 1


def test_negated_search(gm_processor):
    assert values(gm_processor, "fronts[!level=campaign]")


def test_search_keyword_has_child(gm_processor):
    assert values(gm_processor, "fronts[has_child(dangers)]")


def test_search_keyword_max(processor):
    """max() picks the child of `stats` with the highest `score`."""
    assert values(processor, "stats[max(score)]")


def test_slice(gm_processor):
    assert len(values(gm_processor, "players[0:1]")) == 1


def test_collector(processor):
    """A collector returns its results as a single list node."""
    collected = values(processor, "(stats.*.score)")
    assert collected == [[0] * 6]


def test_quoted_key_with_space(tmp_path):
    document = tmp_path / "spaced.yaml"
    document.write_text('stats:\n  "max hp": 12\n', encoding="utf-8")
    processor = paths.build_processor(yamlio.load(document))
    assert values(processor, 'stats."max hp"') == [12]


def test_escaped_dot_in_key(tmp_path):
    document = tmp_path / "dotted.yaml"
    document.write_text('"a.b": 7\n', encoding="utf-8")
    processor = paths.build_processor(yamlio.load(document))
    assert values(processor, r"a\.b") == [7]


def test_invalid_path_is_reported(processor):
    assert not paths.is_valid("fronts[")


def test_multi_match_write_is_refused_without_all(processor):
    with pytest.raises(paths.PathError, match="matches 6 nodes"):
        paths.resolve_for_write(processor, "stats.*.score")


def test_multi_match_write_allowed_with_all(processor):
    assert len(paths.resolve_for_write(
        processor, "stats.*.score", allow_multi=True)) == 6


def test_missing_path_suggests_create(processor):
    with pytest.raises(paths.PathError, match="--create"):
        paths.resolve_for_write(processor, "hp.currnet")
