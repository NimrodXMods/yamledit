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
    assert (
        run(character, "--create", "--schema", CLOSED_POOL, script="hp.currnet -> 5\n")
        == 1
    )


def test_open_subtree_accepts_a_genuinely_new_key(character, run):
    assert (
        run(
            character,
            "--create",
            "--schema",
            CLOSED_POOL,
            script="quirks -> brooding\n",
        )
        == 0
    )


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
        str(EXAMPLE_SCHEMAS / "{}.schema.yaml".format(base))
    )
    as_json = schema_mod.load_schema(
        str(EXAMPLE_SCHEMAS / "{}.schema.json".format(base))
    )
    assert as_yaml == as_json


@pytest.mark.parametrize("base", ["character", "gmsecret"])
@pytest.mark.parametrize("suffix", ["yaml", "json"])
def test_every_example_schema_compiles(base, suffix):
    assert schema_mod.compile_schema(
        str(EXAMPLE_SCHEMAS / "{}.schema.{}".format(base, suffix))
    )


def test_character_template_validates_against_json_form(character, run):
    assert (
        run(
            character,
            "--schema",
            EXAMPLE_SCHEMAS / "character.schema.json",
            script="hp.current -> 5\n",
        )
        == 0
    )


def test_gmsecret_template_validates_against_yaml_form(gmsecret, run):
    assert (
        run(
            gmsecret,
            "--schema",
            EXAMPLE_SCHEMAS / "gmsecret.schema.yaml",
            script="session_number -> +1\n",
        )
        == 0
    )


def test_unreadable_schema_is_reported():
    with pytest.raises(schema_mod.SchemaError, match="cannot read"):
        schema_mod.compile_schema("no_such_schema.json")


def test_schema_compile_error_says_nothing_was_written(
    character, run, capsys, tmp_path
):
    """Issue #14: compile failures use the same 'nothing was written' shape."""
    bad = tmp_path / "broken.json"
    bad.write_text("{not valid json", encoding="utf-8")
    before = character.read_bytes()
    assert run(character, "--schema", bad, script="xp -> +1\n") == 1
    assert character.read_bytes() == before
    err = capsys.readouterr().err
    assert "nothing was written" in err


def test_warn_mode_writes_anyway(character, run, capsys):
    assert (
        run(
            character,
            "--schema",
            TYPED_LEVEL,
            "--schema-mode",
            "warn",
            script="level -> veteran\n",
        )
        == 0
    )
    assert "schema" in capsys.readouterr().err
    from yamledit import yamlio

    assert yamlio.load(character)["level"] == "veteran"


def test_violations_appear_in_json_payload(character, run, capsys):
    import json

    assert (
        run(
            character,
            "--schema",
            TYPED_LEVEL,
            "--schema-mode",
            "warn",
            "--json",
            script="level -> veteran\n",
        )
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["schema_violations"]


# End-to-end against the full example schemas.


def test_character_template_validates(character, run):
    assert run(character, "--schema", CHARACTER_SCHEMA, script="hp.current -> 5\n") == 0


def test_gmsecret_template_validates(gmsecret, run):
    assert (
        run(gmsecret, "--schema", GMSECRET_SCHEMA, script="session_number -> +1\n") == 0
    )


def test_character_schema_closes_the_stat_shape(character, run):
    assert (
        run(
            character,
            "--create",
            "--schema",
            CHARACTER_SCHEMA,
            script="stats.str.scroe -> 12\n",
        )
        == 1
    )


def test_character_schema_stays_open_at_the_top_level(character, run):
    """Class-specific extras must remain addable."""
    assert (
        run(
            character,
            "--create",
            "--schema",
            CHARACTER_SCHEMA,
            script="totem -> raven\n",
        )
        == 0
    )


def test_gmsecret_schema_closes_the_portent_shape(gmsecret, run):
    assert (
        run(
            gmsecret,
            "--create",
            "--schema",
            GMSECRET_SCHEMA,
            script="fronts[0].dangers[0].portents[0].chekced -> true\n",
        )
        == 1
    )


def test_gmsecret_schema_enforces_front_level_enum(gmsecret, run):
    assert (
        run(gmsecret, "--schema", GMSECRET_SCHEMA, script="fronts[0].level -> epic\n")
        == 1
    )


# --- the walker behind `?? ` with --schema (issue #27) --------------------

GMSECRET_YAML = EXAMPLE_SCHEMAS / "gmsecret.schema.yaml"


def test_node_at_follows_a_ref():
    """`hp: {$ref: '#/definitions/pool'}` has to resolve to the pool shape."""
    schema = schema_mod.load_schema(str(CHARACTER_SCHEMA))
    assert (
        schema_mod.describe_type(schema_mod.node_at(schema, "hp.current")) == "integer"
    )


def test_node_at_returns_none_for_an_undescribed_path():
    schema = schema_mod.load_schema(str(CHARACTER_SCHEMA))
    assert schema_mod.node_at(schema, "nope") is None
    assert schema_mod.node_at(schema, "hp.nope") is None


def test_an_index_describes_the_item_shape():
    """[0], [7] and [*] all name the same schema node."""
    schema = schema_mod.load_schema(str(GMSECRET_YAML))
    for spelling in ("fronts[0].level", "fronts[7].level", "fronts[*].level"):
        assert "adventure" in schema_mod.describe_type(
            schema_mod.node_at(schema, spelling)
        )


def test_paths_under_spells_array_items_with_a_star():
    schema = schema_mod.load_schema(str(GMSECRET_YAML))
    found = dict(
        schema_mod.paths_under(schema, schema_mod.node_at(schema, "players"), "players")
    )
    assert found["players[*].name"] == "string"
    assert found["players[*].file"] == "string"


def test_a_list_type_is_joined():
    schema = schema_mod.load_schema(str(GMSECRET_YAML))
    assert (
        schema_mod.describe_type(schema_mod.node_at(schema, "regions"))
        == "array|object"
    )


def test_an_unknown_keyword_yields_nothing_rather_than_raising():
    schema = {"type": "object", "oneOf": [{"properties": {"a": {}}}]}
    assert list(schema_mod.paths_under(schema, schema, "")) == []


def test_a_ref_cycle_terminates():
    schema = {
        "definitions": {"loop": {"$ref": "#/definitions/loop"}},
        "properties": {"x": {"$ref": "#/definitions/loop"}},
    }
    assert list(schema_mod.paths_under(schema, schema, "")) == [("x", "")]


def test_to_plain_spells_a_date_without_inventing_a_time():
    """isoformat() on a date-only scalar reports a midnight it never had."""
    from yamledit import yamlio

    doc = yamlio.get_editor().load("a: 2026-08-22\nb: 2026-08-22T04:00:00Z\n")
    assert schema_mod.to_plain(doc) == {"a": "2026-08-22", "b": "2026-08-22T04:00:00Z"}


def test_to_plain_reaches_dates_inside_containers():
    from yamledit import yamlio

    doc = yamlio.get_editor().load("log:\n  - when: 2026-08-22\n")
    assert schema_mod.to_plain(doc) == {"log": [{"when": "2026-08-22"}]}


# --- keys described by patternProperties / additionalProperties ------------

PATTERN_SCHEMA = {
    "type": "object",
    "properties": {"known": {"type": "string"}},
    "patternProperties": {"^custom_": {"type": "integer"}},
    "additionalProperties": {"type": "boolean"},
}


def test_node_at_resolves_through_pattern_properties():
    assert (
        schema_mod.describe_type(schema_mod.node_at(PATTERN_SCHEMA, "custom_hp"))
        == "integer"
    )


def test_a_non_matching_key_falls_through_to_additional_properties():
    """patternProperties misses, so the open additionalProperties shape wins."""
    assert (
        schema_mod.describe_type(schema_mod.node_at(PATTERN_SCHEMA, "anything"))
        == "boolean"
    )


def test_an_explicit_property_beats_the_open_shapes():
    assert (
        schema_mod.describe_type(schema_mod.node_at(PATTERN_SCHEMA, "known"))
        == "string"
    )


def test_boolean_additional_properties_describes_nothing():
    for value in (False, True):
        schema = {"type": "object", "additionalProperties": value}
        assert schema_mod.node_at(schema, "nope") is None


def test_an_invalid_pattern_is_skipped_rather_than_fatal():
    schema = {
        "type": "object",
        "patternProperties": {"[": {"type": "integer"}, "^ok_": {"type": "string"}},
    }
    assert schema_mod.describe_type(schema_mod.node_at(schema, "ok_thing")) == "string"
    assert schema_mod.node_at(schema, "other") is None


def test_pattern_keys_are_not_listed_as_concrete_paths():
    """A regex names no concrete path to spell, so listings stay properties-only."""
    found = list(schema_mod.paths_under(PATTERN_SCHEMA, PATTERN_SCHEMA, ""))
    assert [path for path, _ in found] == ["known"]
