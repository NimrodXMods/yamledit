"""YAML load/save that preserves comments, quoting, and block scalars.

The predecessor of this tool round-tripped through PyYAML's safe_load/dump, which
has no comment-preserving mode at all: GM annotations were silently eaten on every
write and multi-line prose came back as escaped quoted strings that degraded a
little more each time. Everything here exists to make a write lossless.
"""
import os
import tempfile

MISSING_DEPS_MSG = (
    "ERROR: yamledit's dependencies are not installed.\n"
    "  Run:  pip install -r requirements.txt\n"
    "  Or use a bundled build (dist/yamledit.pyz), which carries them internally."
)

try:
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

    if not len(node) and hasattr(node, "fa") and node.fa.flow_style() is False:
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
        dir=directory, prefix=".yamledit-", suffix=".tmp")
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
