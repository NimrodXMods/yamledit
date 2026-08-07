"""Every record names its operation explicitly.

Before `op` existed, callers had to infer the operation from null-ness plus a
`deleted` flag, and that was ambiguous: a created key and an existing key whose
value was already null both reported `old: null`.
"""
import json


def records(run, capsys, document, script, *flags):
    assert run(document, "--json", *flags, script=script) == 0
    return json.loads(capsys.readouterr().out)["records"]


def test_set(character, run, capsys):
    assert records(run, capsys, character, "level -> 3\n")[0]["op"] == "set"


def test_delta(character, run, capsys):
    assert records(run, capsys, character, "xp -> +1\n")[0]["op"] == "delta"


def test_clobber_reports_set(character, run, capsys):
    assert records(run, capsys, character, "gear -> =[]\n")[0]["op"] == "set"


def test_append(character, run, capsys):
    assert records(run, capsys, character, "gear -> +torch\n")[0]["op"] == "append"


def test_remove(character, run, capsys):
    run(character, script="gear -> +torch\n")
    capsys.readouterr()  # discard the setup call's output
    assert records(run, capsys, character, "gear -> -torch\n")[0]["op"] == "remove"


def test_read(character, run, capsys):
    record = records(run, capsys, character, "level -> ?\n")[0]
    assert record["op"] == "read"
    assert record["value"] == 1


def test_create(character, run, capsys):
    record = records(run, capsys, character, "coin -> 5\n", "--create")[0]
    assert record["op"] == "create"
    assert record["old"] is None


def test_delete(character, run, capsys):
    record = records(run, capsys, character, "notes -> !delete\n")[0]
    assert record["op"] == "delete"
    assert record["new"] is None


def test_create_is_distinguishable_from_setting_an_existing_null(
        tmp_path, run, capsys):
    """The ambiguity `op` was introduced to remove.

    Both records report old: null; only `op` separates them.
    """
    document = tmp_path / "d.yaml"
    document.write_text("existing: null\n", encoding="utf-8")

    created = records(run, capsys, document, "brand_new -> 1\n", "--create")[0]
    updated = records(run, capsys, document, "existing -> 1\n")[0]

    assert created["old"] is None and updated["old"] is None
    assert created["op"] == "create"
    assert updated["op"] == "set"


def test_delete_no_longer_uses_a_side_flag(character, run, capsys):
    record = records(run, capsys, character, "notes -> !delete\n")[0]
    assert "deleted" not in record


def test_op_survives_a_mixed_script(character, run, capsys):
    stream = records(run, capsys, character,
                     "xp -> +1\nlevel -> 2\ngear -> +rope\nlevel -> ?\n")
    assert [r["op"] for r in stream] == ["delta", "set", "append", "read"]
