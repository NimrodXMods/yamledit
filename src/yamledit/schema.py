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

import json
import re

from yamledit import yamlio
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
    if yamlio.is_temporal(node):
        # spell() rather than isoformat(): a date-only scalar is a datetime
        # underneath, and isoformat() invents a midnight time for it that the
        # document never had (issue #40).
        return yamlio.spell(node)
    if isinstance(node, str):
        return str(node)
    return node


def load_schema(schema_path):
    """Read a JSON Schema from a .json or .yaml file."""
    try:
        with open(schema_path, "r", encoding="utf-8") as handle:
            text = handle.read()
    except OSError as exc:
        raise SchemaError("cannot read schema {}: {}".format(schema_path, exc)) from exc

    if schema_path.lower().endswith((".yaml", ".yml")):
        try:
            return to_plain(yamlio.get_editor().load(text))
        except Exception as exc:  # noqa: BLE001 - ruamel raises several types
            # The JSON branch below has always reported a malformed schema as
            # a SchemaError; the YAML branch let ruamel's exception escape all
            # the way out as a traceback.
            raise SchemaError(
                "schema {} is not valid YAML: {}".format(schema_path, exc)
            ) from exc
    try:
        return json.loads(text)
    except ValueError as exc:
        raise SchemaError(
            "schema {} is not valid JSON: {}".format(schema_path, exc)
        ) from exc


def compile_schema(schema_path):
    """Compile a schema file into a validator callable."""
    schema = load_schema(schema_path)
    try:
        return fastjsonschema.compile(schema)
    except Exception as exc:  # noqa: BLE001 - fastjsonschema raises several types
        raise SchemaError(
            "cannot compile schema {}: {}".format(schema_path, exc)
        ) from exc


def validate(validator, data):
    """Validate a document. Returns a list of human-readable violations."""
    try:
        validator(to_plain(data))
    except fastjsonschema.JsonSchemaException as exc:
        return [exc.message]
    return []


#: Segments of a concrete path: `.key` or `[3]` or `[*]`.
_SEGMENT_RE = re.compile(r"\[([^\]]*)\]|([^.\[\]/]+)")

#: How many enum values to name before it stops being a hint and starts being
#: the schema pasted into an error.
MAX_ENUM_SHOWN = 4


def resolve_ref(schema, node):
    """Follow a local `$ref` to the node it names.

    Only local pointers (`#/definitions/pool`, `#/$defs/pool`) resolve; a
    remote ref would mean fetching a URL, which this tool has no business
    doing. Anything unresolvable comes back as an empty node, so a caller sees
    "nothing described here" rather than a crash.
    """
    seen = 0
    while isinstance(node, dict) and "$ref" in node:
        ref = node["$ref"]
        if not isinstance(ref, str) or not ref.startswith("#/"):
            return {}
        target = schema
        for part in ref[2:].split("/"):
            if not isinstance(target, dict) or part not in target:
                return {}
            target = target[part]
        node = target
        seen += 1
        if seen > 20:  # a ref cycle; stop rather than spin
            return {}
    return node if isinstance(node, dict) else {}


def node_at(schema, path):
    """The schema node describing `path`, or None if it describes nothing.

    Walks `properties` for a key and `items` for an index, resolving refs as it
    goes. An index is not checked against the document - `[0]`, `[7]` and `[*]`
    all describe the same item shape. A key no property names can still be
    described by `patternProperties` or a dict-valued `additionalProperties`.
    """
    node = resolve_ref(schema, schema)
    for index, key in _segments(path):
        if node is None:
            return None
        if index:
            node = resolve_ref(schema, node.get("items"))
        else:
            properties = node.get("properties")
            if isinstance(properties, dict) and key in properties:
                node = resolve_ref(schema, properties[key])
            else:
                node = _open_key_node(schema, node, key)
        if not node:
            return None
    return node or None


def _open_key_node(schema, node, key):
    """The schema for `key` when no explicit property names it.

    `patternProperties` patterns are unanchored per JSON Schema, so they match
    with `re.search`; the first matching pattern wins and an invalid pattern is
    skipped rather than fatal. A boolean `additionalProperties` carries no
    shape information, so it describes nothing.
    """
    patterns = node.get("patternProperties")
    if isinstance(patterns, dict):
        for pattern, child in patterns.items():
            try:
                matched = re.search(pattern, key)
            except re.error:
                continue
            if matched:
                return resolve_ref(schema, child)
    additional = node.get("additionalProperties")
    if isinstance(additional, dict):
        return resolve_ref(schema, additional)
    return None


def describe_type(node):
    """A schema node's type as a short string, with its enum when brief."""
    if not isinstance(node, dict):
        return ""
    declared = node.get("type")
    if isinstance(declared, list):
        text = "|".join(str(item) for item in declared)
    elif declared:
        text = str(declared)
    else:
        text = ""
    values = node.get("enum")
    if isinstance(values, list) and 0 < len(values) <= MAX_ENUM_SHOWN:
        return "{} [{}]".format(text, "|".join(str(value) for value in values)).strip()
    return text


def paths_under(schema, node, prefix, depth=6):
    """Yield (path, type) for every descendant `node` describes.

    Array items are spelled `[*]`, which is real yamlpath - so a listed path is
    one the caller can use once an item exists, rather than a notation they
    have to translate. Depth is bounded because a schema may describe a
    recursive shape and this is a listing, not a proof.

    Only `properties` and `items` are listed. Keys described by
    `patternProperties` or `additionalProperties` resolve through `node_at`
    but cannot be enumerated: a regex names no concrete path to spell.
    """
    node = resolve_ref(schema, node)
    if not node or depth <= 0:
        return
    properties = node.get("properties")
    if isinstance(properties, dict):
        for key, child in properties.items():
            child = resolve_ref(schema, child)
            here = "{}.{}".format(prefix, key) if prefix else str(key)
            yield here, describe_type(child)
            for found in paths_under(schema, child, here, depth - 1):
                yield found
    items = node.get("items")
    if isinstance(items, dict):
        here = "{}[*]".format(prefix)
        for found in paths_under(schema, items, here, depth - 1):
            yield found


def _segments(path):
    """Split a concrete path into (is_index, key) pairs."""
    for match in _SEGMENT_RE.finditer(path):
        index, key = match.group(1), match.group(2)
        if index is not None:
            yield True, index
        else:
            yield False, key
