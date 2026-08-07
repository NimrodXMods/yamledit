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
        encoding="utf-8")

    assert run(document, script="log -> +@@<{}\n".format(entry)) == 0

    written = document.read_text(encoding="utf-8")
    # A `|` block scalar, not one long line with escaped newlines.
    assert "|-" in written or "|" in written
    assert "\\n" not in written
    assert "They crossed the bridge." in written

    reloaded = yamlio.load(document)
    assert reloaded["log"][0]["recap"].count("\n") >= 1


def test_write_is_atomic_and_leaves_no_temp_files(character, run):
    run(character, script="xp -> +1\n")
    leftovers = list(character.parent.glob(".yamledit-*"))
    assert leftovers == []
