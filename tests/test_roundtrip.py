"""Round-trip fidelity - the data-loss bug that motivated this rewrite.

The predecessor round-tripped through PyYAML, which silently ate every comment
and turned multi-line prose into escaped one-liners. These tests exist so that
can never regress.
"""

from yamledit import yamlio


def test_comments_survive_an_edit(character, run):
    original = character.read_text(encoding="utf-8")
    assert original.count("#") > 5

    assert run(character, script="xp -> +1\n") == 0

    edited = character.read_text(encoding="utf-8")
    assert "# Template character sheet." in edited
    assert "# Class-specific extras" in edited
    assert "e.g. [Hard Eyes, Wild Hair" in edited


def test_inline_flow_style_is_preserved(character, run):
    run(character, script="hp.current -> 12\n")
    edited = character.read_text(encoding="utf-8")
    # `hp: {current: 0, max: 0}` must not explode into block style.
    assert "hp: {current: 12, max: 0}" in edited


def test_quoting_is_preserved(character, run):
    run(character, script="xp -> +1\n")
    assert 'name: ""' in character.read_text(encoding="utf-8")


def test_no_document_start_marker_is_added(character, run):
    """ruamel will happily add `---` to a file that never had one."""
    assert not character.read_text(encoding="utf-8").startswith("---")
    run(character, script="xp -> +1\n")
    assert not character.read_text(encoding="utf-8").startswith("---")


def test_blank_line_layout_survives(character, run):
    before = character.read_text(encoding="utf-8").count("\n\n")
    run(character, script="xp -> +1\n")
    assert character.read_text(encoding="utf-8").count("\n\n") == before


def test_multiline_string_becomes_a_block_scalar(tmp_path, run):
    document = tmp_path / "recap.yaml"
    document.write_text("log: []\n", encoding="utf-8")

    entry = tmp_path / "entry.yaml"
    entry.write_text(
        "session: 4\nrecap: |\n  They crossed the bridge.\n  It collapsed.\n",
        encoding="utf-8",
    )

    assert run(document, script="log -> +@@<{}\n".format(entry)) == 0

    written = document.read_text(encoding="utf-8")
    # A `|` block scalar, not one long line with escaped newlines.
    assert "|-" in written or "|" in written
    assert "\\n" not in written
    assert "They crossed the bridge." in written

    reloaded = yamlio.load(document)
    assert reloaded["log"][0]["recap"].count("\n") >= 1


# An emptied collection that is explicitly block-styled and carries a comment
# serialized as `[]` at column 0 - outside its parent mapping, so the file no
# longer parsed. It needed three separate invocations' worth of state to appear
# (github.com/NimrodXMods/yamledit/issues/2), which is why these go end-to-end
# through the CLI and re-load the result rather than asserting on a string.


def emptying(tmp_path, run, source, script):
    document = tmp_path / "d.yaml"
    document.write_text(source, encoding="utf-8")
    assert run(document, "--create", script=script) == 0
    return document


def test_emptying_a_commented_list_leaves_valid_yaml(tmp_path, run):
    document = emptying(
        tmp_path,
        run,
        "custom_moves:                 # list of {trigger, effect}\n"
        "  - {trigger: x, effect: y}\n"
        "other_field: hello\n",
        "custom_moves[0] -> !delete\n",
    )

    reloaded = yamlio.load(document)  # would raise on the corrupted output
    assert reloaded["custom_moves"] == []
    assert reloaded["other_field"] == "hello"
    assert "# list of {trigger, effect}" in document.read_text(encoding="utf-8")


def test_emptying_a_commented_mapping_leaves_valid_yaml(tmp_path, run):
    document = emptying(
        tmp_path,
        run,
        "cfg:                  # a mapping\n  a: 1\nother_field: hello\n",
        "cfg.a -> !delete\n",
    )

    reloaded = yamlio.load(document)
    assert reloaded["cfg"] == {}
    assert reloaded["other_field"] == "hello"


def test_emptying_a_list_by_item_removal_leaves_valid_yaml(tmp_path, run):
    """The other route to an empty list: -ITEM rather than !delete."""
    document = emptying(
        tmp_path,
        run,
        "gear:                 # carried\n  - rope\nother_field: hello\n",
        "gear -> -rope\n",
    )

    assert yamlio.load(document)["gear"] == []


def test_the_full_issue_2_sequence_across_two_invocations(tmp_path, run):
    """Append then delete, in separate calls, with a disk round-trip between."""
    document = tmp_path / "mini.yaml"
    document.write_text(
        "custom_moves: []              # list of {trigger, effect}\n"
        "other_field: hello\n",
        encoding="utf-8",
    )

    assert (
        run(
            document,
            "--create",
            script='custom_moves -> +{trigger: "x", effect: "y"}\n',
        )
        == 0
    )
    assert run(document, "--create", script="custom_moves[0] -> !delete\n") == 0

    assert yamlio.load(document)["other_field"] == "hello"


def test_a_non_empty_list_keeps_its_block_style(tmp_path, run):
    """The fix must apply only when the collection is actually empty."""
    document = emptying(
        tmp_path,
        run,
        "gear:                 # carried\n  - rope\n  - torch\nother: hi\n",
        "gear -> -rope\n",
    )

    text = document.read_text(encoding="utf-8")
    assert "- torch" in text, text  # still block style, not flow


def test_an_emptied_collection_with_no_explicit_style_still_flows():
    """A built-or-moved collection can carry flow_style None rather than an
    explicit False; the guard must not depend on which of the two it is.
    Not reachable through the CLI - loading always sets an explicit flag -
    which is exactly why it is pinned here instead."""
    from ruamel.yaml.comments import CommentedSeq

    seq = CommentedSeq()
    assert seq.fa.flow_style() is None  # the state the old guard missed
    yamlio.flow_empty_collections(seq)
    assert seq.fa.flow_style() is True


def test_write_is_atomic_and_leaves_no_temp_files(character, run):
    run(character, script="xp -> +1\n")
    leftovers = list(character.parent.glob(".yamledit-*"))
    assert leftovers == []


# --- timestamps (issue #45) ----------------------------------------------

#: Every temporal spelling that has to survive a save untouched. The zoned
#: entries are the point: an offset-zoned stamp used to move forward by its own
#: offset on every write, so `a` compounded to 15:00, then 20:30, then rolled
#: into the next day - and none of these keys is ever edited by these tests.
TIMESTAMPS = (
    "a: 2026-08-22T09:30:00+05:30\n"
    "west: 2026-08-22T09:30:00-08:00\n"
    "zulu: 2026-08-22T04:00:00Z\n"
    "naive: 2026-08-22T04:00:00\n"
    "spaced: 2026-08-22 04:00:00\n"
    "micro: 2026-08-22T04:00:00.123456Z\n"
    "day: 2026-08-22\n"
    "anchored: &ts 2026-08-22T01:02:03+02:00\n"
    "alias: *ts\n"
    "counter: 1\n"
)


def _timestamps(tmp_path):
    target = tmp_path / "stamps.yaml"
    target.write_text(TIMESTAMPS, encoding="utf-8")
    return target


def test_timestamps_survive_an_unrelated_edit(tmp_path, run):
    target = _timestamps(tmp_path)
    assert run(target, script="counter -> 2\n") == 0
    assert target.read_text(encoding="utf-8") == TIMESTAMPS.replace(
        "counter: 1", "counter: 2"
    )


def test_timestamps_do_not_drift_across_repeated_writes(tmp_path, run):
    """The compounding half: saving rewrites every key, not just the edited one."""
    target = _timestamps(tmp_path)
    for _ in range(5):
        assert run(target, script="counter -> +1\n") == 0
    assert target.read_text(encoding="utf-8") == TIMESTAMPS.replace(
        "counter: 1", "counter: 6"
    )


def test_a_zoned_timestamp_reads_as_the_document_spells_it(tmp_path, run, capsys):
    target = _timestamps(tmp_path)
    assert run(target, script="a -> ?\n") == 0
    assert capsys.readouterr().out.strip() == "2026-08-22T09:30:00+05:30"


def test_a_zoned_timestamp_writes_back_unchanged(tmp_path, run):
    target = _timestamps(tmp_path)
    assert run(target, script="a -> 2026-08-22T09:30:00+05:30\n") == 0
    assert target.read_text(encoding="utf-8") == TIMESTAMPS


def test_the_editor_alone_does_not_drift(tmp_path):
    """Below the CLI: the representer is registered on the class, so a bare
    round trip through the editor has to be stable too."""
    text = TIMESTAMPS
    editor = yamlio.get_editor()
    for _ in range(3):
        text = yamlio.dumps(editor.load(text), editor)
    assert text == TIMESTAMPS
