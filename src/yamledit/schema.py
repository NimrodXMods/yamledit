"""Optional JSON Schema validation of the edited document.

This exists to catch the failure mode --create introduces: a typo'd path like
`hp.currnet` quietly becoming a brand new field. A schema that is open
everywhere cannot catch that by definition, so the intended pattern is a
*selectively* open schema - `additionalProperties: false` on the shapes that are
genuinely fixed (hp, load, stats.str), left open where extension is the point.
That is the same approach Kubernetes CRDs take.

yamledit never embeds a schema. It only ever accepts one via --schema; the
canonical schema for any given document type belongs with that document type.

fastjsonschema is used rather than the more common jsonschema package because it
is a single pure-Python wheel with zero dependencies. jsonschema pulls in
rpds-py, which ships as a compiled Rust wheel built per interpreter and platform,
and that would break the "one file that runs on whatever Python is present"
property the bundled builds depend on.
"""
import datetime
import json

from yamledit.yamlio import MISSING_DEPS_MSG

try:
    import fastjsonschema
except ImportError:  # pragma: no cover - exercised only in a broken environment
    raise SystemExit(MISSING_DEPS_MSG)


class SchemaError(Exception):
    """The schema itself could not be read or compiled."""


def to_plain(node):
    """Convert a ruamel document into plain Python types for validation.

    CommentedMap/CommentedSeq are dict/list subclasses and would mostly validate
    as-is, but ruamel also yields date and datetime objects for unquoted
    timestamps, which no JSON Schema `string` rule would accept. Normalising up
    front keeps validation errors about the data rather than about ruamel.
    """
    if isinstance(node, dict):
        return {str(key): to_plain(value) for key, value in node.items()}
    if isinstance(node, (list, tuple)):
        return [to_plain(value) for value in node]
    if isinstance(node, (datetime.datetime, datetime.date)):
        return node.isoformat()
    if isinstance(node, str):
        return str(node)
    return node


def load_schema(schema_path):
    """Read a JSON Schema from a .json or .yaml file."""
    try:
        with open(schema_path, "r", encoding="utf-8") as handle:
            text = handle.read()
    except OSError as exc:
        raise SchemaError("cannot read schema {}: {}".format(
            schema_path, exc)) from exc

    if schema_path.lower().endswith((".yaml", ".yml")):
        from yamledit import yamlio
        return to_plain(yamlio.get_editor().load(text))
    try:
        return json.loads(text)
    except ValueError as exc:
        raise SchemaError("schema {} is not valid JSON: {}".format(
            schema_path, exc)) from exc


def compile_schema(schema_path):
    """Compile a schema file into a validator callable."""
    schema = load_schema(schema_path)
    try:
        return fastjsonschema.compile(schema)
    except Exception as exc:  # noqa: BLE001 - fastjsonschema raises several types
        raise SchemaError("cannot compile schema {}: {}".format(
            schema_path, exc)) from exc


def validate(validator, data):
    """Validate a document. Returns a list of human-readable violations."""
    try:
        validator(to_plain(data))
    except fastjsonschema.JsonSchemaException as exc:
        return [exc.message]
    return []
