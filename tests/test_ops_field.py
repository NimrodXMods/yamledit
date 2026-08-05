"""Every edit record names its operation explicitly.

Before `op` existed, callers had to infer the operation from null-ness plus a
`deleted` flag, and that was ambiguous: a created key and an existing key whose
value was already null both reported `old: null`.
"""
import json

import pytest


def edits(run, capsys, *argv):
    assert run(*argv, "--json") == 0
    return json.loads(capsys.readouterr().out)["edits"]


def test_set(character, run, capsys):
    assert edits(run, capsys, character, "level", "3")[0]["op"] == "set"


def test_delta(character, run, capsys):
    assert edits(run, capsys, character, "xp", "+1")[0]["op"] == "delta"


def test_clobber_reports_set(character, run, capsys):
    assert edits(run, capsys, character, "gear", "=[]")[0]["op"] == "set"


def test_append(character, run, capsys):
    assert edits(run, capsys, character, "gear", "+torch")[0]["op"] == "append"


def test_remove(character, run, capsys):
    run(character, "gear", "+torch")
    capsys.readouterr()  # discard the setup call's output
    assert edits(run, capsys, character, "gear", "-torch")[0]["op"] == "remove"


def test_create(character, run, capsys):
    record = edits(run, capsys, character, "coin", "5", "--create")[0]
    assert record["op"] == "create"
    assert record["old"] is None


def test_delete(character, run, capsys):
    record = edits(run, capsys, character, "notes", "--delete")[0]
    assert record["op"] == "delete"
    assert record["new"] is None


def test_create_is_distinguishable_from_setting_an_existing_null(
        tmp_path, run, capsys):
    """The ambiguity `op` was introduced to remove.

    Both records report old: null; only `op` separates them.
    """
    document = tmp_path / "d.yaml"
    document.write_text("existing: null\n", encoding="utf-8")

    created = edits(run, capsys, document, "brand_new", "1", "--create")[0]
    updated = edits(run, capsys, document, "existing", "1")[0]

    assert created["old"] is None and updated["old"] is None
    assert created["op"] == "create"
    assert updated["op"] == "set"


def test_delete_no_longer_uses_a_side_flag(character, run, capsys):
    record = edits(run, capsys, character, "notes", "--delete")[0]
    assert "deleted" not in record


@pytest.mark.parametrize("argv,expected", [
    (("xp", "+1"), "delta"),
    (("level", "2"), "set"),
    (("gear", "+rope"), "append"),
])
def test_op_survives_a_mixed_batch(character, run, capsys, argv, expected):
    records = edits(run, capsys, character, "xp", "+1", "level", "2",
                    "gear", "+rope")
    assert [r["op"] for r in records] == ["delta", "set", "append"]
