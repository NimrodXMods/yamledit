"""YAML load/save that preserves comments, quoting, and block scalars.

The predecessor of this tool round-tripped through PyYAML's safe_load/dump, which
has no comment-preserving mode at all: GM annotations were silently eaten on every
write and multi-line prose came back as escaped quoted strings that degraded a
little more each time. Everything here exists to make a write lossless.
"""

import datetime
import os
import tempfile

MISSING_DEPS_MSG = (
    "ERROR: yamledit's dependencies are not installed.\n"
    "  Run:  pip install -r requirements.txt\n"
    "  Or use a bundled build (dist/yamledit.pyz), which carries them internally."
)

try:
    from ruamel.yaml.representer import RoundTripRepresenter
    from ruamel.yaml.scalarstring import LiteralScalarString
    from yamlpath.common import Parsers
except ImportError:  # pragma: no cover - exercised only in a broken environment
    raise SystemExit(MISSING_DEPS_MSG)


def get_editor():
    """Build the round-trip YAML editor.

    Reuses yamlpath's helper, which already sets indent(2, 4, 2),
    preserve_quotes=True, and width=maxsize. Those last two matter: ruamel's
    default width of 80 rewraps prose into something unrecognizable, and that
    plus lost quoting is the source of most "ruamel mangled my file" reports.

    explicit_start is forced off - the helper defaults it to True, which would
    add a `---` marker to files that never had one.
    """
    return Parsers.get_yaml_editor(explicit_start=False)


#: ruamel spells a date-only scalar with a dedicated class that nonetheless
#: subclasses datetime, so `isinstance(v, datetime.date)` cannot tell a date
#: from a timestamp - both answer True, and so does the datetime check the
#: obvious ordering would try first. The class is the only honest signal.
#: Imported defensively: it is a patch class inside yamlpath rather than part
#: of its API, so a dependency bump could move it, and losing the distinction
#: should degrade to "everything is a timestamp" rather than fail to import.
try:
    from yamlpath.patches.timestamp import AnchoredDate as _DateOnly
    from yamlpath.patches.timestamp import AnchoredTimeStamp as _TimeStamp
except ImportError:  # pragma: no cover - depends on yamlpath internals
    _DateOnly = _TimeStamp = None


def _represent_timestamp(representer, data):
    """Write a timestamp exactly as the document spells it.

    Replaces yamlpath's representer, which shifts an offset-zoned timestamp
    forward by its own offset on every save - `09:30+05:30` becomes `15:00`,
    then `20:30`, compounding on each write and reaching untouched keys, since
    saving rewrites the whole document (issue #45).

    The cause is a stale patch, not a ruamel bug: stock ruamel round trips
    these correctly. yamlpath's constructor builds its anchor-tracking subclass
    from a `create_timestamp()` result that *is* offset-aware in current
    ruamel, keeping the wall-clock time while dropping the tzinfo and stashing
    the offset separately; its representer then adds that offset back on, as
    though the constructor had normalised to UTC. Its own comment ("this has
    delta applied") describes a ruamel that has since moved on, and the patch
    is documented as removable once ruamel incorporated it - which, on the
    version pinned here, it has.

    So the fix is simply not to re-apply the offset. This is a whole
    replacement rather than an adjustment of yamlpath's, which means it stays
    correct if a later yamlpath fixes this itself.
    """
    try:
        anchor = data.yaml_anchor()
    except AttributeError:  # pragma: no cover - only for a non-anchored subclass
        anchor = None
    meta = _tz_meta(data)
    value = (
        data.date().isoformat()
        if is_date_only(data)
        else data.isoformat("T" if meta.get("t") else " ")
    )
    return representer.represent_scalar(
        "tag:yaml.org,2002:timestamp", value + (meta.get("tz") or ""), anchor=anchor
    )


if _TimeStamp is not None:  # pragma: no branch - absent only on a moved patch
    # Registered on the class, exactly as yamlpath registers its own, so it
    # also covers the bare `YAML(typ="rt")` an inline fragment parses with.
    for _cls in {_TimeStamp, _DateOnly} - {None}:
        RoundTripRepresenter.add_representer(_cls, _represent_timestamp)


def is_temporal(value):
    """True for a YAML date or timestamp scalar."""
    return isinstance(value, (datetime.date, datetime.datetime))


def is_date_only(value):
    """True for `2026-08-22`, false for `2026-08-22T04:00:00`."""
    if _DateOnly is not None and isinstance(value, _DateOnly):
        return True
    return isinstance(value, datetime.date) and not isinstance(value, datetime.datetime)


def spell(value):
    """A temporal scalar as the document writes it.

    `.isoformat()` on a date-only scalar returns `2026-08-22T00:00:00`, because
    the object really is a datetime underneath. Reading that back gave a caller
    a value that is not what the file says and that writes back as a different
    type (issue #40).
    """
    if is_date_only(value):
        return value.date().isoformat()
    return "{}{}".format(value.isoformat(), _tz_suffix(value) or "")


def _tz_meta(value):
    """ruamel's round-trip metadata for a timestamp, or an empty mapping."""
    meta = getattr(value, "_yaml", None)
    return meta if isinstance(meta, dict) else {}


def _tz_suffix(value):
    """The zone as the document spells it (`Z`, `+05:30`), or None.

    ruamel leaves tzinfo None and records the zone here instead, so isoformat()
    alone silently drops it. This reports the zone the document currently
    holds, deliberately not the one ruamel will write: an offset-zoned stamp
    drifts by its own offset on every save, untouched keys included, which is
    an upstream round-trip bug and not something a read should bake in - a read of `...T04:00:00Z` came back without the
    Z, and writing that back changed the file while reporting a no-op, which is
    issue #40 arriving by a second route.
    """
    return _tz_meta(value).get("tz")


def parse_like(text, old_value):
    """Re-parse `text` as the same temporal type as `old_value`, or None.

    This is what keeps a date lossless across read-then-write-back. The value
    grammar has no date literal and is not gaining one: `2026-08-22` is still
    the string it always was, *except* when it lands on a node the document
    already holds a date in, where preserving the existing type is the same
    principle as preserving a comment or an empty collection's flow style.

    Parsing is delegated to ruamel rather than pattern-matched, so exactly the
    spellings YAML calls dates are the ones accepted here. A caller who wants
    a date field to genuinely become a string still has the literal-text
    payload form (`path -> @END ... END`), which never reaches this path.
    """
    if not is_temporal(old_value) or not isinstance(text, str):
        return None
    if "\n" in text or not text.strip():
        return None
    try:
        parsed = get_editor().load("v: {}".format(text))["v"]
    except Exception:  # noqa: BLE001 - anything unparseable is simply not a date
        return None
    if not is_temporal(parsed):
        return None
    if is_date_only(parsed) != is_date_only(old_value):
        return None
    return parsed


def load(file_path, editor=None):
    """Load a YAML document, preserving comments and formatting."""
    editor = editor or get_editor()
    with open(file_path, "r", encoding="utf-8") as handle:
        return editor.load(handle)


def coerce_block_scalars(node):
    """Rewrite multi-line plain strings as `|` literal block scalars.

    Without this, a session recap round-trips into one enormous quoted line with
    escaped newlines. Applied to the whole tree so it also fixes strings that
    arrived from a prior lossy write.
    """
    if isinstance(node, dict):
        for key, value in node.items():
            replacement = coerce_block_scalars(value)
            if replacement is not None:
                node[key] = replacement
    elif isinstance(node, list):
        for index, value in enumerate(node):
            replacement = coerce_block_scalars(value)
            if replacement is not None:
                node[index] = replacement
    elif isinstance(node, str) and not isinstance(node, LiteralScalarString):
        if "\n" in node:
            return LiteralScalarString(node)
    return None


def flow_empty_collections(node):
    """Render collections that have become empty as `[]` / `{}` inline.

    A collection loaded from block style carries an explicit block-style flag.
    Emptied, it has no items to indent under its key, and ruamel writes the
    `[]` on the *next* line at column 0 - outside the parent mapping, so the
    file no longer parses. A comment on the key is what exposes it, by forcing
    the line break that leaves `[]` stranded:

        custom_moves:       # list of {trigger, effect}
        []
        other_field: hello

    Clearing the flag restores exactly the spelling such a field has when it is
    empty in a hand-written file - `custom_moves: []  # list of ...` - comment
    and all. Only empty collections are touched, so a block-style list that
    still has items keeps its style.

    Applied to the whole tree at save time rather than at each mutation site:
    --delete, `!delete` and `-ITEM` can all empty a collection, and a document
    can also arrive already carrying one from an earlier write.
    """
    if isinstance(node, dict):
        children = node.values()
    elif isinstance(node, list):
        children = node
    else:
        return

    # `is not True`, not `is False`: a collection loaded from block style
    # carries an explicit False, but one built or moved programmatically can
    # carry None - and an emptied collection must flow either way, before a
    # ruamel change in that default ever gets a vote.
    if not len(node) and hasattr(node, "fa") and node.fa.flow_style() is not True:
        node.fa.set_flow_style()

    for value in children:
        flow_empty_collections(value)


def save(file_path, data, editor=None):
    """Write the document atomically.

    Dumps to a temp file in the same directory and os.replace()s it into place,
    so an interrupted or failing write can never leave a half-written state file.
    """
    editor = editor or get_editor()
    coerce_block_scalars(data)
    flow_empty_collections(data)

    directory = os.path.dirname(os.path.abspath(file_path)) or "."
    handle, temp_path = tempfile.mkstemp(
        dir=directory, prefix=".yamledit-", suffix=".tmp"
    )
    try:
        with os.fdopen(handle, "w", encoding="utf-8", newline="") as stream:
            editor.dump(data, stream)
        os.replace(temp_path, file_path)
    except BaseException:
        try:
            os.unlink(temp_path)
        except OSError:
            pass
        raise


def dumps(data, editor=None):
    """Serialize a document to a string (used by --dry-run and tests)."""
    import io

    editor = editor or get_editor()
    buffer = io.StringIO()
    editor.dump(data, buffer)
    return buffer.getvalue()
