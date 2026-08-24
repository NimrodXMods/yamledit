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
    reason = paths.invalid_path_reason("fronts[")
    assert reason is not None
    assert "not a valid YAML Path" in reason


def test_scalar_list_self_search(tmp_path):
    """'.' is the attribute for matching a scalar list item by its own value."""
    document = tmp_path / "threads.yaml"
    document.write_text(
        "open_threads:\n"
        "  - Something in the courtyard went quiet\n"
        "  - Tunnel collapsed on purpose\n"
        "  - unrelated river noise\n",
        encoding="utf-8",
    )
    proc = paths.build_processor(yamlio.load(document))
    assert values(proc, 'open_threads[.%"courtyard"]') == [
        "Something in the courtyard went quiet"
    ]
    assert values(proc, 'open_threads[.^"Tunnel"]') == ["Tunnel collapsed on purpose"]
    assert values(proc, 'open_threads[.="unrelated river noise"]') == [
        "unrelated river noise"
    ]
    assert values(proc, 'open_threads[.$"quiet"]') == [
        "Something in the courtyard went quiet"
    ]


def test_keyless_scalar_search_explains_self_ref_syntax():
    """list[^"x"] is the guess agents make; the error must re-prime '.' syntax."""
    reason = paths.invalid_path_reason('open_threads[^"Something in the courtyard"]')
    assert reason is not None
    assert "not a valid YAML Path" in reason
    assert "Missing search operand" in reason
    assert "list[.%" in reason
    assert "'.'" in reason or '"."' in reason or "'.' as the attribute" in reason


def test_multi_match_write_is_refused_without_all(processor):
    with pytest.raises(paths.PathError, match="matches 6 nodes"):
        paths.resolve_for_write(processor, "stats.*.score")


def test_multi_match_write_allowed_with_all(processor):
    assert (
        len(paths.resolve_for_write(processor, "stats.*.score", allow_multi=True)) == 6
    )


def test_missing_path_suggests_create(processor):
    with pytest.raises(paths.PathError, match="--create"):
        paths.resolve_for_write(processor, "hp.currnet")


# Issue #19: the reported failure is almost always a wrong parent rather than a
# new key, and "use --create" is actively harmful advice there - it creates a
# duplicate shadowing the real nested key. When the leaf exists elsewhere, the
# error names where, and stops recommending creation.
def test_wrong_parent_names_the_real_location(processor):
    with pytest.raises(paths.PathError) as excinfo:
        paths.resolve_for_write(processor, "shapeshifter.xp")
    message = str(excinfo.value)
    assert "Did you mean 'xp'?" in message
    assert "use --create to add it" not in message


def test_wrong_parent_lists_several_candidates(processor):
    with pytest.raises(paths.PathError) as excinfo:
        paths.resolve_for_write(processor, "shapeshifter.current")
    message = str(excinfo.value)
    assert "'hp.current'" in message
    assert "'load.current'" in message


def test_near_miss_candidates_are_capped(processor):
    """Six nodes match `score`; a wall of candidates is not a hint."""
    hint = paths.near_miss_hint(processor, "nope.score")
    assert hint.count("'") == 6  # three quoted candidates


def test_near_miss_reattaches_a_trailing_index(processor):
    hint = paths.near_miss_hint(processor, "inventory.gear[0]")
    assert "'gear[0]'" in hint


def test_leaf_found_nowhere_keeps_the_create_advice(processor):
    """No near-miss to name, so the flag is still what the caller is told.

    The wording moved to the issue #28 middle case - 'hp' exists and only the
    leaf is new - but the advice, and the absence of a suggestion, are the
    point of this test. 'hp.currnet' no longer serves as the example: issue
    #27 gave that a fuzzy suggestion, which is the case below.
    """
    with pytest.raises(paths.PathError) as excinfo:
        paths.resolve_for_write(processor, "hp.zzzzzz")
    message = str(excinfo.value)
    assert "(use --create)" in message
    assert "Did you mean" not in message


# Issue #27: an exact-leaf search cannot help when the leaf itself is the
# typo, which was the fourth of four path failures in the reported session.
def test_a_misspelled_leaf_gets_the_closest_real_paths(processor):
    with pytest.raises(paths.PathError) as excinfo:
        paths.resolve_for_write(processor, "hp.currnet")
    message = str(excinfo.value)
    assert "hp.current" in message
    assert "Did you mean" in message


def test_a_misspelled_top_level_key_is_suggested(processor):
    assert "'debilities'" in paths.near_miss_hint(processor, "debilites")


def test_fuzzy_matching_does_not_reach_for_noise(processor):
    """A strict cutoff: two-letter neighbours are not suggestions."""
    assert paths.near_miss_hint(processor, "zp") == ""
    assert paths.near_miss_hint(processor, "zzzzzz") == ""


# Issue #28: parent_of answers "what would this key be added to?", and its
# answer is only ever used to look a node up and compare it by identity, so a
# wrong split fails closed rather than permitting anything.
def test_parent_of_strips_the_last_segment():
    assert paths.parent_of("a.b[0].c") == "a.b[0]"
    assert paths.parent_of("a[0]") == "a"
    assert paths.parent_of("a.b") == "a"
    assert paths.parent_of("a/b/c") == "a/b"
    assert paths.parent_of("top") == ""


def test_missing_leaf_says_the_parent_exists(processor):
    """'use --create to add it' read as though the parent were missing too."""
    with pytest.raises(paths.PathError) as excinfo:
        paths.resolve_for_write(processor, "load.zzzzzz")
    message = str(excinfo.value)
    assert "but 'load' does" in message
    assert "add a new key to it" in message


def test_missing_top_level_key_keeps_the_plain_wording(processor):
    with pytest.raises(paths.PathError) as excinfo:
        paths.resolve_for_write(processor, "sessoin_number")
    assert "does not exist (use --create to add it)" in str(excinfo.value)


def test_near_miss_hint_is_silent_on_wildcards(processor):
    assert paths.near_miss_hint(processor, "stats.*.nope") == ""
    assert paths.near_miss_hint(processor, 'gear[name="two words"]') == ""


# A search value containing spaces must be quoted inside the path: unquoted, the
# grammar ends the value at the first space and drops the rest, so the search
# looks for run-together text and matches nothing. That is upstream behaviour we
# document rather than change, so what is tested here is that the quoted form
# works and that the unquoted one explains itself.


def test_quoted_search_value_with_spaces_matches(tmp_path):
    doc = tmp_path / "m.yaml"
    doc.write_text(
        "monster_types:\n"
        "  - name: Ghoul\n    hp: 10\n"
        "  - name: Wound-grown livestock predator\n    hp: 14\n",
        encoding="utf-8",
    )
    proc = paths.build_processor(yamlio.load(doc))
    assert values(proc, 'monster_types[name="Wound-grown livestock predator"].hp') == [
        14
    ]
    assert values(proc, "monster_types[name='Wound-grown livestock predator'].hp") == [
        14
    ]


def test_unquoted_search_value_with_spaces_explains_itself(processor):
    with pytest.raises(paths.PathError, match="spaces were dropped"):
        paths.resolve_for_write(processor, "gear[name=two words]")


def test_whitespace_hint_does_not_fire_on_correct_paths():
    """The hint must stay quiet whenever the spaces actually survived."""
    for path in (
        'a[name="two words"]',
        "a[name='two words']",
        '"key with space".sub',
        "stats.*.score",
        "fronts[name=Cabal]",
    ):
        assert paths.whitespace_hint(path) == "", path


# Parentheses inside a quoted search value (issue #17). Upstream, `(` opens a
# collector segment without regard for the surrounding quotes, so the path
# shredded into nonsense and failed at resolve time with a bare, message-less
# NotImplementedError. Quoted punctuation must be literal.


@pytest.fixture
def paren_processor(tmp_path):
    doc = tmp_path / "p.yaml"
    doc.write_text(
        "items:\n"
        "  - name: Foo (bar)\n    hp: 1\n"
        "  - name: Foo [bar]\n    hp: 2\n"
        "  - name: Foo, bar\n    hp: 3\n"
        "  - name: Foo )bar\n    hp: 4\n"
        "  - name: Foo (bar\n    hp: 5\n",
        encoding="utf-8",
    )
    return paths.build_processor(yamlio.load(doc))


@pytest.mark.parametrize(
    "query,expected",
    [
        ('items[name="Foo (bar)"].hp', [1]),
        ("items[name='Foo (bar)'].hp", [1]),
        (r'items[name="Foo \(bar\)"].hp', [1]),  # the old manual workaround
        ('items[name="Foo [bar]"].hp', [2]),
        ('items[name="Foo, bar"].hp', [3]),
        ('items[name="Foo )bar"].hp', [4]),
        ('items[name="Foo (bar"].hp', [5]),
    ],
)
def test_parens_in_quoted_search_value(paren_processor, query, expected):
    assert values(paren_processor, query) == expected


def test_parens_in_quoted_search_value_resolve_for_write(paren_processor):
    match = paths.resolve_for_write(paren_processor, 'items[name="Foo (bar)"].hp')
    assert [paths.value_of(nc) for nc in match] == [1]


def test_collectors_outside_quotes_still_collect(paren_processor):
    assert values(paren_processor, "(items.hp)") == [[1, 2, 3, 4, 5]]


def test_whitespace_hint_stays_quiet_on_paren_paths():
    for path in ('a[name="two (words)"]', "a[name='two (words)']"):
        assert paths.whitespace_hint(path) == "", path


# --- a hint must never name a sibling record (issue #33) -----------------


@pytest.fixture
def roster_processor(tmp_path):
    """Two items in one list differing in which optional fields they carry."""
    doc = tmp_path / "roster.yaml"
    doc.write_text(
        "npcs:\n"
        "  - {name: Telchar, role: smith, disposition: wary}\n"
        "  - {name: Sahl, role: innkeeper}\n"
        "hp:\n"
        "  current: 10\n"
        "pause_state:\n"
        "  notes: later\n",
        encoding="utf-8",
    )
    return paths.build_processor(yamlio.load(doc))


def test_no_hint_points_at_another_item_of_the_same_list(roster_processor):
    """Following it would write Sahl's value onto Telchar."""
    assert paths.near_miss_hint(roster_processor, "npcs[name=Sahl].disposition") == ""


def test_no_hint_points_at_another_index_of_the_same_list(roster_processor):
    assert paths.near_miss_hint(roster_processor, "npcs[1].disposition") == ""


def test_the_refusal_names_the_right_record_instead(roster_processor):
    """Suppressing the hint falls through to the wording that fits."""
    message = paths.missing_write_message(
        roster_processor, "npcs[name=Sahl].disposition"
    )
    assert "'npcs[name=Sahl]' does" in message
    assert "--create" in message
    assert "npcs[0]" not in message


def test_a_same_parent_typo_still_gets_its_suggestion(roster_processor):
    """The reorder issue #33 also proposed would have killed this: `hp`
    resolves, so ordering by 'parent exists' suppresses every issue #19 hint."""
    assert "'hp.current'" in paths.near_miss_hint(roster_processor, "hp.currnet")


def test_a_wrong_parent_hint_across_containers_still_works(roster_processor):
    """Only siblings within one list are refused, not every relocation."""
    assert "'pause_state.notes'" in paths.near_miss_hint(roster_processor, "hp.notes")


# --- quoted keys: hints must name usable syntax ----------------------------


@pytest.fixture
def spaced_processor(tmp_path):
    """Keys that only parse when quoted: one with a space, one with an index."""
    doc = tmp_path / "spaced.yaml"
    doc.write_text(
        "stats:\n"
        '  "max hp": 18\n'
        "sheet:\n"
        "  level: 1\n"
        "pack:\n"
        '  "two words":\n'
        "    - torch\n",
        encoding="utf-8",
    )
    return paths.build_processor(yamlio.load(doc))


def test_a_quoted_spaced_leaf_gets_its_real_location(spaced_processor):
    hint = paths.near_miss_hint(spaced_processor, 'sheet."max hp"')
    assert "'stats.\"max hp\"'" in hint


def test_a_quoted_leaf_with_a_trailing_space_still_matches(spaced_processor):
    """The typo survives the quotes; the suggestion spells it correctly."""
    hint = paths.near_miss_hint(spaced_processor, 'sheet."max hp "')
    assert "'stats.\"max hp\"'" in hint


def test_a_quoted_leaf_suggestion_is_usable_syntax(spaced_processor):
    """`stats.max hp` would not parse; the hint has to carry the quotes."""
    hint = paths.near_miss_hint(spaced_processor, 'sheet."max hp"')
    assert "stats.max hp" not in hint.replace('stats."max hp"', "")


def test_a_quoted_leaf_keeps_its_trailing_index(spaced_processor):
    hint = paths.near_miss_hint(spaced_processor, 'bag."two words"[0]')
    assert "'pack.\"two words\"[0]'" in hint


def test_an_unquoted_spaced_leaf_stays_silent(spaced_processor):
    """Without quotes `sheet.max hp` is ambiguous spelling, not a key name."""
    assert paths.near_miss_hint(spaced_processor, "sheet.max hp") == ""


# --- suppression stops at the innermost list (issue #33 boundary) ----------


@pytest.fixture
def nested_processor(tmp_path):
    """Two npcs, each carrying their own items list."""
    doc = tmp_path / "nested.yaml"
    doc.write_text(
        "npcs:\n"
        "  - {role: smith, items: [{name: hammer}, {name: tongs}]}\n"
        "  - {role: innkeeper, items: [{name: lantern}]}\n",
        encoding="utf-8",
    )
    return paths.build_processor(yamlio.load(doc))


def test_a_hint_never_names_a_sibling_of_the_same_inner_list(nested_processor):
    """`npcs[0].items[1].name` is the same-list sibling shape issue #33 bans,
    one level deeper: following it would write onto Telchar's other item."""
    hint = paths.near_miss_hint(nested_processor, "npcs[0].items[0].nam")
    assert "npcs[0].items[1]" not in hint


def test_another_outer_item_is_not_treated_as_the_same_list(nested_processor):
    """_list_base compares the innermost list including its outer index, so
    Sahl's items are a different container from Telchar's and the cross-npc
    hint still gets through - the same boundary
    test_a_wrong_parent_hint_across_containers_still_works pins one level up."""
    hint = paths.near_miss_hint(nested_processor, "npcs[1].items[0].nam")
    assert "'npcs[0].items[0].name'" in hint
