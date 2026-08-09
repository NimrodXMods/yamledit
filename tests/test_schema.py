"""Schema validation, including the selectively-open behaviour it depends on."""
import pytest

from conftest import EXAMPLE_SCHEMAS, TEST_SCHEMAS
from yamledit import schema as schema_mod

CLOSED_POOL = TEST_SCHEMAS / "closed_pool.json"
TYPED_LEVEL = TEST_SCHEMAS / "typed_level.yaml"
CHARACTER_SCHEMA = EXAMPLE_SCHEMAS / "character.schema.yaml"
GMSECRET_SCHEMA = EXAMPLE_SCHEMAS / "gmsecret.schema.json"


def test_closed_subtree_rejects_a_typo(character, run):
    """The whole point: hp.currnet must not become a new field."""
    assert run(character, "--create", "--schema", CLOSED_POOL,
               script="hp.currnet -> 5\n") == 1


def test_open_subtree_accepts_a_genuinely_new_key(character, run):
    assert run(character, "--create", "--schema", CLOSED_POOL,
               script="quirks -> brooding\n") == 0


def test_type_mismatch_is_caught(character, run):
    assert run(character, "--schema", TYPED_LEVEL, script="level -> veteran\n") == 1


def test_yaml_and_json_schemas_both_load():
    assert schema_mod.compile_schema(str(TYPED_LEVEL))
    assert schema_mod.compile_schema(str(CLOSED_POOL))


@pytest.mark.parametrize("base", ["character", "gmsecret"])
def test_yaml_and_json_versions_are_equivalent(base):
    """Each example schema ships in both formats; they must not drift apart.

    The YAML copies carry explanatory comments the JSON cannot, but the parsed
    documents have to be identical.
    """
    as_yaml = schema_mod.load_schema(
        str(EXAMPLE_SCHEMAS / "{}.schema.yaml".format(base)))
    as_json = schema_mod.load_schema(
        str(EXAMPLE_SCHEMAS / "{}.schema.json".format(base)))
    assert as_yaml == as_json


@pytest.mark.parametrize("base", ["character", "gmsecret"])
@pytest.mark.parametrize("suffix", ["yaml", "json"])
def test_every_example_schema_compiles(base, suffix):
    assert schema_mod.compile_schema(
        str(EXAMPLE_SCHEMAS / "{}.schema.{}".format(base, suffix)))


def test_character_template_validates_against_json_form(character, run):
    assert run(character, "--schema", EXAMPLE_SCHEMAS / "character.schema.json",
               script="hp.current -> 5\n") == 0


def test_gmsecret_template_validates_against_yaml_form(gmsecret, run):
    assert run(gmsecret, "--schema", EXAMPLE_SCHEMAS / "gmsecret.schema.yaml",
               script="session_number -> +1\n") == 0


def test_unreadable_schema_is_reported():
    with pytest.raises(schema_mod.SchemaError, match="cannot read"):
        schema_mod.compile_schema("no_such_schema.json")


def test_schema_compile_error_says_nothing_was_written(character, run, capsys, tmp_path):
    """Issue #14: compile failures use the same 'nothing was written' shape."""
    bad = tmp_path / "broken.json"
    bad.write_text("{not valid json", encoding="utf-8")
    before = character.read_bytes()
    assert run(character, "--schema", bad, script="xp -> +1\n") == 1
    assert character.read_bytes() == before
    err = capsys.readouterr().err
    assert "nothing was written" in err


def test_warn_mode_writes_anyway(character, run, capsys):
    assert run(character, "--schema", TYPED_LEVEL, "--schema-mode", "warn",
               script="level -> veteran\n") == 0
    assert "schema" in capsys.readouterr().err
    from yamledit import yamlio
    assert yamlio.load(character)["level"] == "veteran"


def test_violations_appear_in_json_payload(character, run, capsys):
    import json
    assert run(character, "--schema", TYPED_LEVEL, "--schema-mode", "warn", "--json",
               script="level -> veteran\n") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["schema_violations"]


# End-to-end against the full example schemas.

def test_character_template_validates(character, run):
    assert run(character, "--schema", CHARACTER_SCHEMA, script="hp.current -> 5\n") == 0


def test_gmsecret_template_validates(gmsecret, run):
    assert run(gmsecret, "--schema", GMSECRET_SCHEMA,
               script="session_number -> +1\n") == 0


def test_character_schema_closes_the_stat_shape(character, run):
    assert run(character, "--create", "--schema", CHARACTER_SCHEMA,
               script="stats.str.scroe -> 12\n") == 1


def test_character_schema_stays_open_at_the_top_level(character, run):
    """Class-specific extras must remain addable."""
    assert run(character, "--create", "--schema", CHARACTER_SCHEMA,
               script="totem -> raven\n") == 0


def test_gmsecret_schema_closes_the_portent_shape(gmsecret, run):
    assert run(gmsecret, "--create", "--schema", GMSECRET_SCHEMA,
               script="fronts[0].dangers[0].portents[0].chekced -> true\n") == 1


def test_gmsecret_schema_enforces_front_level_enum(gmsecret, run):
    assert run(gmsecret, "--schema", GMSECRET_SCHEMA,
               script="fronts[0].level -> epic\n") == 1
