"""Command-line interface: batch edits, queries, and machine-readable output."""
import argparse
import json
import os
import re
import sys

from yamledit import (
    __version__, config as config_mod, help_llm, hooks, ops, paths,
    schema as schema_mod, script as script_mod, yamlio,
)

#: Shown whenever a caller supplies operations the old way. Models trained on
#: 2.x will reach for `yamledit f.yaml xp +1`; that must be corrected loudly
#: rather than misparsed, which is the whole risk of removing the argv form.
SCRIPT_FORM = """\
operations are read from stdin, not from the command line. Use:

    yamledit FILE [flags] <<'EOF'
    PATH -> VALUE
    EOF

or --script FILE. Every line is `PATH -> VALUE`; `PATH -> ?` reads."""

USAGE_EPILOG = """\
Operations come from stdin, one per line, as `PATH -> VALUE`:

    yamledit sheet.yaml <<'EOF'
    hp.current -> -4
    xp -> +1
    EOF

The quoted heredoc is what removes shell quoting from the problem: inside it
nothing is expanded, so no value ever needs escaping. --script FILE reads the
same text from a file, for callers without a POSIX shell.

PATH accepts the full YAML Path grammar (dot or /slash notation):

    hp.current                     a key
    fronts[0].dangers[1].checked   list indices, negative indices too
    stats.*.score                  every immediate child
    **.name                        deep traversal
    fronts[name=Ragnar]            search: = ^ $ % < > <= >= =~ , negate with !
    npcs[has_child(portents)]      search keywords: has_child max min
                                   distinct unique parent name
    session_log[0:3]               slices
    (gear)+(inventory)             collectors: + - &
    stats."max hp"                 quoted keys; escape with \\.

VALUE rules:

    ?              read the value instead of writing it
    +N / -N        against a number, adds or subtracts it (hp.current -> -4)
    +ITEM          against a list, appends
    -ITEM          against a list, removes the first equal element
    +{k: v}        inline flow YAML, for appending a short mapping
    =VALUE         clobber: replace the node outright, including a whole list
                   or mapping. =[] , ={a: 1} all work. This is the only form
                   allowed to overwrite a collection.
    !delete        remove the node entirely (to write the literal string,
                   clobber it: =!delete)
    anything else  absolute set, parsed as int/float/bool/null if it looks like
                   one, otherwise a plain string. Spaces need no quoting.

Blocks and files - the sigil picks the flavour, '<' picks the source:

    @NAME  ... NAME    literal text, verbatim, until a line reading NAME
    @@NAME ... NAME    the same, but parsed as a YAML document
    @<FILE             literal text from a file
    @@<FILE            a YAML document from a file

All four combine with + - and = (gear -> +@@<item.yaml). '<' is the only thing
that ever means "read a file".

The batch is atomic: if any operation fails, nothing is written.

Examples:

    yamledit sheet.yaml <<'EOF'
    hp.current -> -4
    xp -> +1
    gear -> +torch
    gear -> -rations
    hp.current -> ?
    notes -> @END
    Anything at all: quotes, apostrophes, "colons", # hashes.
    END
    EOF
"""


def build_parser():
    parser = argparse.ArgumentParser(
        prog="yamledit",
        description="Targeted, low-token YAML edits with full YAML Path support.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=USAGE_EPILOG)
    parser.add_argument("file", help="YAML file to read or edit")
    # Nothing else is positional. Anything that lands here is a caller using
    # the removed 2.x form, and is reported as such rather than parsed.
    parser.add_argument("legacy", nargs="*", help=argparse.SUPPRESS)
    parser.add_argument("--script", metavar="FILE",
                        help="read the operation script from FILE ('-' means "
                             "stdin, which is also the default)")
    parser.add_argument("--help-llm", action="store_true", dest="help_llm",
                        help="print the dense full reference written for LLM "
                             "callers, then exit")
    parser.add_argument("--version", action="store_true",
                        help="print the version and exit")
    # default=None, not False: it lets apply_to() tell "not given" from
    # "given as false", so config never overrides an explicit flag.
    parser.add_argument("--json", action="store_true", default=None,
                        help="emit machine-readable JSON results")
    parser.add_argument("--dry-run", action="store_true",
                        help="report what would change, write nothing")
    parser.add_argument("--create", action="store_true",
                        help="allow creating paths that do not exist yet")
    parser.add_argument("--all", action="store_true", dest="edit_all",
                        help="allow one PATH to edit every node it matches")
    parser.add_argument("--schema", metavar="FILE",
                        help="validate the edited document against a JSON Schema")
    parser.add_argument("--schema-mode", choices=("error", "warn"),
                        default=None,
                        help="error (default) aborts the write; warn writes anyway")
    return parser


#: Records name their operation explicitly; reads join the ops.OP_* set so a
#: single stream can carry reads, writes and deletions in script order.
OP_READ = "read"

#: `PATH -> ??` - the matching paths, without their values.
OP_PATHS = "paths"


def _describe(exc):
    """Text for an exception, never empty.

    An exception raised bare (`raise NotImplementedError`) stringifies to "",
    and interpolating that produced `ERROR:  (nothing was written)` - a failure
    report with no failure in it, which reads as "the tool is broken" rather
    than naming a fixable mistake (issue #17). Any message beats none.
    """
    return str(exc).strip() or "unexpected {}".format(type(exc).__name__)


def fail(message, use_json):
    if use_json:
        json.dump({"ok": False, "error": message}, sys.stdout, indent=2)
        sys.stdout.write("\n")
    else:
        print("ERROR: {}".format(message), file=sys.stderr)
    return 1


def _resolve_read(processor, op, file, missing):
    """Resolve a non-writing operation, or raise with `missing`'s text.

    Reads and path listings fail identically but need different advice: a
    listing is already the thing you reach for when you do not know the path,
    so telling it to "write first with --create" is nonsense.
    """
    try:
        matches = paths.resolve(processor, op.path, mustexist=True)
    except paths.PathError as exc:
        if not _looks_like_missing_path(exc):
            # Non-missing yamlpath failures keep their detail (issue #14).
            raise paths.PathError(
                "{}{}".format(exc, paths.whitespace_hint(op.path))) from exc
        raise paths.PathError(missing(processor, op.path, file)) from exc
    if not matches:
        raise paths.PathError(missing(processor, op.path, file))
    return matches


def read_op(processor, op, file):
    """Resolve one `PATH -> ?` into read records."""
    matches = _resolve_read(processor, op, file, _missing_read_message)
    return [{
        "op": OP_READ,
        "path": paths.describe(node, op.path),
        "value": schema_mod.to_plain(paths.value_of(node)),
    } for node in matches]


def paths_op(args, processor, op):
    """Resolve one `PATH -> ??` into path records, with types.

    Same resolution as a read, minus the values. That is the whole point: a
    caller who does not know the shape can point a wildcard at it and get back
    the addresses alone, instead of the document.

    With --schema, the answer also covers what the file does not have yet. Two
    of the reported path failures were not "where is this key" but "what may I
    write here": an empty `npcs: []` shows one line and hides the item shape an
    append needs, and a key no schema defines is visibly not part of this
    document type at all (issue #27).
    """
    schema_doc = _schema_document(args)
    try:
        matches = _resolve_read(processor, op, args.file, _no_paths_message)
    except paths.PathError:
        # Nothing resolved - but the reason may be that the key does not exist
        # *yet*, which is exactly when a caller needs the schema's answer.
        records = _schema_records(
            schema_doc, _literal_prefix(op.path), set(),
            depth=6 if "**" in op.path else 1)
        if not records:
            raise
        return records

    records = []
    present = set()
    for node in matches:
        path = paths.describe(node, op.path)
        present.add(path)
        records.append({
            "op": OP_PATHS,
            "path": path,
            "type": _typed(schema_doc, path, paths.value_of(node)),
            "source": "file",
        })
    records.extend(_empty_collections(processor, matches, op, present))
    records.extend(
        _schema_additions(schema_doc, processor, matches, op, present))
    return records


def _empty_collections(processor, matches, op, present):
    """List empty containers under what matched - yamlpath cannot see them.

    Deep traversal yields value-bearing leaves only, so `open_threads: []`
    appears in neither the matches nor, being present in the document, the
    schema additions. Without this it would vanish from a listing entirely,
    which is worse than either: it exists, and it is where the next write is
    going.
    """
    entries = paths.document_entries(processor)
    records = []
    for anchor in _anchors(matches, op):
        for path, value in entries.items():
            if path in present or not _under(path, anchor, op):
                continue
            if isinstance(value, (dict, list)) and not value:
                present.add(path)
                records.append({
                    "op": OP_PATHS,
                    "path": path,
                    "type": _value_type(value),
                    "source": "file",
                })
    return records


def _under(path, anchor, op):
    """True when `path` sits beneath `anchor`, within the expression's reach."""
    if anchor and not path.startswith(anchor + "."):
        return False
    rest = path[len(anchor) + 1:] if anchor else path
    return "**" in op.path or ("." not in rest and "[" not in rest)


def _anchors(matches, op):
    """The containers a listing should look inside: a matched container, or
    the parent of a matched leaf."""
    anchors = []
    for node in matches:
        path = paths.describe(node, op.path)
        value = paths.value_of(node)
        anchor = path if isinstance(value, (dict, list)) else paths.parent_of(path)
        if anchor not in anchors:
            anchors.append(anchor)
    return anchors


def _shape_of(path):
    """A path with concrete indices generalised: `cast[0].name` -> `cast[*].name`.

    Presence is judged by shape, not by string. Having `cast[0].name` in the
    file already tells the caller what an item looks like, so repeating it from
    the schema as `cast[*].name` is noise, and two anchors that differ only by
    index would otherwise each contribute a copy of the same subtree.
    """
    return re.sub(r"\[\d+\]", "[*]", path)


def _schema_additions(schema_doc, processor, matches, op, present):
    """Schema-defined descendants of what resolved, that the file lacks.

    Anchored to the document deliberately: yamlpath still resolves the
    expression, so searches, slices and collectors keep working in a listing,
    and the schema only ever fills in beneath what that found.
    """
    if schema_doc is None:
        return []
    anchors = _anchors(matches, op)
    # The expression says how far to look. `* -> ??` asked for one level, so
    # answering it with the whole schema tree would be the output flood of
    # issue #29 arriving by way of discovery.
    depth = 6 if "**" in op.path else 1
    # Seeded from the whole document, not just what this expression matched:
    # a key the file has is never a schema suggestion, even when the listing
    # did not happen to reach it.
    # Both spellings go in: an exact path settles a concrete candidate, and
    # its shape settles a `[*]` one. They can never collide, since only a
    # generalised path contains `[*]`.
    known = paths.document_paths(processor) | present
    seen = set(known)
    seen.update(_shape_of(path) for path in known)
    records = []
    for anchor in anchors:
        records.extend(_schema_records(schema_doc, anchor, seen, depth))
    return records


def _schema_records(schema_doc, anchor, seen, depth=6):
    """Path records from the schema subtree at `anchor`, minus what is known.

    `seen` is shared across anchors and updated as it goes, so a shape is
    listed once however many anchors describe it.
    """
    if schema_doc is None:
        return []
    node = (schema_doc if anchor == ""
            else schema_mod.node_at(schema_doc, anchor))
    if node is None:
        return []
    records = []
    for path, kind in schema_mod.paths_under(
            schema_doc, node, anchor, depth=depth):
        # A concrete candidate is judged on its own path: `fronts[0]` having
        # an impulse says nothing about whether `fronts[1]` does, and
        # suppressing it there hides exactly the "what may I write here" the
        # listing is for. Only a `[*]` candidate is judged by shape, where any
        # one real item already demonstrates the shape.
        key = _shape_of(path) if "[*]" in path else path
        if key in seen:
            continue
        seen.add(key)
        records.append({
            "op": OP_PATHS,
            "path": path,
            "type": kind,
            "source": "schema",
        })
    return records


def _schema_document(args):
    """The raw schema for a listing, or None.

    Loaded lazily and forgivingly: finalize() is where a bad schema is
    reported, and failing a listing here would move that error to a line that
    writes nothing. Loaded per listing rather than cached - a script has few
    of them and the file is small.
    """
    if not getattr(args, "schema", None):
        return None
    try:
        return schema_mod.load_schema(args.schema)
    except Exception:  # noqa: BLE001 - validation reports the real problem
        return None


def _literal_prefix(path):
    """The leading segments of `path` before any wildcard or search."""
    kept = []
    for segment in path.replace("/", ".").split("."):
        if not segment or "*" in segment or "[" in segment:
            break
        kept.append(segment)
    return ".".join(kept)


def _typed(schema_doc, path, value):
    """The value's own type, plus the schema's enum where there is one.

    The type comes from the document - it is what is actually there - but a
    closed set of allowed values is worth carrying over, since it is the
    difference between knowing a field is a string and knowing which strings
    it will accept.
    """
    kind = _value_type(value)
    if schema_doc is None:
        return kind
    described = schema_mod.describe_type(schema_mod.node_at(schema_doc, path))
    if "[" in described:
        return "{} {}".format(kind, described[described.index("["):])
    return kind


def _value_type(value):
    """The document's own name for a value's type."""
    if isinstance(value, bool):  # bool is an int subclass; check it first
        return "boolean"
    if isinstance(value, dict):
        return "object"
    if isinstance(value, list):
        return "array"
    if isinstance(value, int):
        return "integer"
    if isinstance(value, float):
        return "number"
    if value is None:
        return "null"
    if yamlio.is_temporal(value):
        # Checked before the string fallback, and by class rather than by the
        # `datetime` -> `date` isinstance ordering the obvious version reaches
        # for: ruamel's date-only scalar subclasses datetime, so that ordering
        # would label every date a timestamp (issue #41).
        return "date" if yamlio.is_date_only(value) else "timestamp"
    return "string"


def _no_paths_message(processor, path, file):
    """Nothing matched a `??` listing - which is itself the discovery tool."""
    hint = paths.near_miss_hint(processor, path)
    return (
        "{!r} matches nothing in {}{}{} (listing creates nothing; widen it - "
        "`** -> ??` lists every path, `**.key -> ??` finds a key at any "
        "depth)".format(path, file, "." + hint if hint else "",
                        paths.whitespace_hint(path)))


def _missing_read_message(processor, path, file):
    """Read-specific missing-path text with re-prime (reads never create).

    When the leaf key is named elsewhere in the document, the near-miss
    locations replace the "write first with --create" advice entirely: the
    caller was looking a value up, and creating an empty key that shadows the
    real nested one is the last thing a failed read should invite (issue #19).
    """
    hint = paths.near_miss_hint(processor, path)
    if hint:
        return (
            "{!r} does not exist in {}.{}{} (reads cannot create; check the "
            "path)".format(path, file, hint, paths.whitespace_hint(path)))
    return (
        "{!r} does not exist in {}{} (reads cannot create; check the path, "
        "or write first with --create: {} -> =VALUE)".format(
            path, file, paths.whitespace_hint(path), path))


def apply_ops(args, processor, operations):
    """Run every operation in order, in memory. Returns the record stream.

    Each operation is planned and committed before the next is planned, so it
    always sees the results of the ones before it. Planning the whole script up
    front instead would make `xp -> +1` twice produce 1 rather than 2, because
    both deltas would be computed against the same starting value. It is also
    what lets a read placed after an edit report the edited value.

    Committing as we go does not weaken atomicity: every change here is to the
    in-memory document only, and the caller does not write the file until the
    whole script - and schema validation - has succeeded. A failure part-way
    through simply means the mutated document is discarded unwritten.
    """
    records = []
    #: Identities of the containers this batch itself put into the document.
    #: A new key under one of them needs no --create (issue #28): the typo
    #: guard exists to stop `pause_state.situatoin` becoming a field, and a
    #: mapping the script authored two lines ago has no prior shape for a key
    #: to be a typo of. Identity, not path text, is what is tracked, so a
    #: mis-split path can only fail closed.
    fresh = set()

    for op in operations:
        try:
            new_records = _apply_one(args, processor, op, fresh)
        except (paths.PathError, ops.OpError) as exc:
            # Issue #12: every apply-loop failure names its script line.
            raise _with_line(op.line, exc) from exc
        records.extend(new_records)

    return records


def _remember_fresh(fresh, value):
    """Note a container the batch just put into the document, by identity.

    The value has to come from the live document, not from a record: records
    carry schema_mod.to_plain() copies, whose ids belong to throwaway objects.
    """
    if isinstance(value, (dict, list)):
        fresh.add(id(value))


def _parent_is_fresh(processor, path, fresh):
    """True when `path` would add a key to a container this batch created."""
    parent = paths.parent_of(path)
    if not parent:
        return False
    try:
        matches = paths.resolve(processor, parent, mustexist=True)
    except paths.PathError:
        return False
    if len(matches) != 1:
        return False
    return id(paths.value_of(matches[0])) in fresh


def _apply_one(args, processor, op, fresh=()):
    """Apply a single operation; raises without a line prefix (caller adds it)."""
    reason = paths.invalid_path_reason(op.path)
    if reason is not None:
        raise paths.PathError(reason)

    if op.kind == script_mod.READ:
        return read_op(processor, op, args.file)

    if op.kind == script_mod.PATHS:
        return paths_op(args, processor, op)

    raw_value = op.value
    try:
        matches = paths.resolve_for_write(
            processor, op.path, allow_multi=args.edit_all)
    except paths.PathError as exc:
        # --create is only for paths that truly do not exist. Multi-match
        # refusals are also PathError; treating them as create would bypass
        # --all and rewrite every match via set_value (issue #10).
        if not _looks_like_missing_path(exc):
            raise
        if not args.create and not _parent_is_fresh(processor, op.path, fresh):
            raise
        record = create(args, processor, op)
        _remember_fresh(fresh, record["new"])
        return [record]

    if raw_value == ops.DELETE_SENTINEL:
        return delete_matches(processor, matches, op.path)

    records = []
    for node in matches:
        edit = ops.plan(node.node, raw_value,
                        paths.describe(node, op.path), op.payload)
        edit.commit(node)
        if edit.op == ops.OP_APPEND:
            # The appended item is what is new, not the list around it.
            _remember_fresh(fresh, node.node[-1])
        elif edit.op == ops.OP_SET:
            _remember_fresh(fresh, edit.new)
        old_plain = schema_mod.to_plain(edit.old)
        new_plain = schema_mod.to_plain(edit.new)
        records.append({
            "op": edit.op,
            "path": edit.path,
            "old": old_plain,
            "new": new_plain,
            "warning": edit.warning or _silent_change_warning(
                edit, old_plain, new_plain),
        })
    return records


def _silent_change_warning(edit, old_plain, new_plain):
    """Refuse to let a write that changed the document print `X -> X`.

    Reported as a warning rather than a refusal: the write is legitimate, and
    the only thing wrong with it was that the report gave a caller no reason to
    look (issue #40). Two values of different types can render identically -
    a date and the string spelling of that date being the case that prompted
    this - and a line reading `2026-08-22 -> 2026-08-22` says nothing happened
    while the file says otherwise.
    """
    old_type, new_type = _value_type(edit.old), _value_type(edit.new)
    if old_type == new_type:
        return None
    # Compared as the report will print them, not as the document holds them:
    # a date str()s to `2026-08-22 00:00:00` and would look distinct from its
    # own spelling, hiding exactly the collision this exists to catch.
    if _render_value(old_plain) != _render_value(new_plain):
        # The types differ but so does the text, so the line already shows it.
        return None
    return (
        "{} changed type ({} -> {}); the values print the same but the "
        "document changed".format(edit.path, old_type, new_type))


def _with_line(line, exc):
    """Ensure an apply-loop error is prefixed with `line N:` (issue #12)."""
    text = _describe(exc)
    if text.startswith("line "):
        return exc
    return type(exc)("line {}: {}".format(line, text))


def _looks_like_missing_path(exc):
    """True when a path failure means 'no such node', not multi-match / other.

    Covers our 'does not exist' wording and yamlpath's 'does not match any
    nodes' text. Multi-match errors must not match (issue #10 / #14).
    """
    text = str(exc).lower()
    if "matches" in text and "nodes" in text and "--all" in text:
        return False
    return ("does not exist" in text
            or "does not match any nodes" in text)


def create(args, processor, op):
    """--create: set a path that does not exist yet.

    Creation is an absolute set only: there is no current value for a delta to
    add to, and no list for +ITEM/-ITEM to act on. A block or file payload is
    fine, since it carries a whole value rather than an adjustment to one.
    """
    raw_value = op.value
    if op.payload is None:
        # Bare !delete means remove a node; there is nothing to remove on a
        # missing path. (=!delete still stores the literal string — strip
        # happens below.) Issue #11.
        if raw_value == ops.DELETE_SENTINEL:
            raise paths.PathError(
                "line {}: {!r} does not exist; !delete needs an existing path "
                "(nothing to remove). To store the literal string, use "
                "=!delete".format(op.line, op.path))
        if ops.is_delta(raw_value) or raw_value[:1] in "+-":
            raise paths.PathError(
                "line {}: {!r} does not exist; --create can only set an "
                "absolute value, not apply {!r} (create with =VALUE / "
                "=[item] / ={{k: v}}, e.g. {} -> =[\"Meadcalm\"])".format(
                    op.line, op.path, raw_value, op.path))
        value = ops.parse_item(ops.strip_clobber(raw_value))
    else:
        if raw_value in ("+", "-"):
            raise paths.PathError(
                "line {}: {!r} does not exist; --create cannot append to or "
                "remove from a list that is not there (create the list first "
                "with =[] or =[item], then +ITEM on a later line)".format(
                    op.line, op.path))
        value = op.payload

    if isinstance(value, (dict, list)):
        # set_value() stringifies a collection into a quoted scalar, so the
        # structure has to be assigned into the ruamel parent the same way
        # Edit.commit does. Creating the key as null first is what gives us a
        # parent and parentref to assign through.
        processor.set_value(op.path, None)
        node = paths.resolve_for_write(processor, op.path)[0]
        node.parent[node.parentref] = value
    else:
        processor.set_value(op.path, value)
    return {"op": ops.OP_CREATE, "path": op.path, "old": None, "new": value,
            "warning": None}


def delete_matches(processor, matches, path):
    """Remove already-resolved nodes, recording what was there first."""
    records = [{
        "op": ops.OP_DELETE,
        "path": paths.describe(node, path),
        "old": schema_mod.to_plain(paths.value_of(node)),
        "new": None,
        "warning": None,
    } for node in matches]
    processor.delete_gathered_nodes(matches)
    return records


def payload(results, args):
    """Build the JSON object.

    Used both by --json and as the hook's stdin, so the two can never disagree
    and --json doubles as a way to preview what a hook will receive. It carries
    deltas only - path, old and new per edit - never the document's contents.
    """
    body = {
        "ok": True,
        "file": args.file,
        "dry_run": bool(args.dry_run),
        "records": results["records"],
    }
    if results.get("schema_violations"):
        body["schema_violations"] = results["schema_violations"]
    if results.get("hook"):
        body["hook"] = results["hook"]
    return body


#: Longest value rendering kept verbatim on a human output line. Beyond this a
#: value is summarised (issue #29): appending one item to a list of sixteen
#: prose paragraphs echoed all thirty-two, on a tool whose whole premise is
#: low-token edits. Small collections stay verbatim - `['torch'] -> ['torch',
#: 'rope']` is short and says everything - so only the floods change.
#:
#: This is a per-value budget and a line carries two of them, so it bounds an
#: edit line at roughly twice this plus the path. 160 allowed ~320 characters
#: of value on one line, which is not what a low-token tool should call terse.
MAX_SHOWN = 80

#: How much of a single item to show in an append/remove suffix.
MAX_ITEM_SHOWN = 60


#: Widest path a listing will pad its type column out to. Past this one
#: monstrous path would indent every other line off the screen.
MAX_PATH_COLUMN = 44


def _path_column(records):
    """Width to pad listed paths to, so the type column lines up."""
    widths = [len(r["path"]) for r in records if r["op"] == OP_PATHS]
    return min(max(widths, default=0), MAX_PATH_COLUMN)


def _paths_line(record, width):
    """`PATH  TYPE  (schema)` - no colon, so a listing is not a read."""
    line = record["path"].ljust(width)
    kind = record.get("type") or ""
    if kind:
        line = "{}  {}".format(line, kind)
    if record.get("source") == "schema":
        line = "{}  (schema)".format(line.rstrip() if not kind else line)
    return line.rstrip()


def _render_value(value):
    """The human-output rendering of one value, summarised when oversized.

    A newline summarises regardless of length. Output is one line per change,
    and a value printed raw across several of them emits continuations with no
    `FILE: PATH` prefix - indistinguishable from a malformed record to anything
    splitting on newlines, which is how the format is meant to be read
    (issue #39). Multi-line prose is not an edge case either: the literal block
    form exists to write it.
    """
    if value == "" and isinstance(value, str):
        # The only value that renders as absence, leaving `campaign   -> X`
        # with a hole where OLD belongs - indistinguishable from a null, or
        # from something having gone wrong producing it. Spelled the way it
        # would be written back into the file (issue #37). Filling in a
        # template is exactly the run where every OLD is empty.
        return "''"
    text = str(value)
    lines = text.splitlines() or [""]
    # A single line with a trailing newline is still one line. Block payloads
    # routinely carry one, and summarising those would be noise.
    multiline = len(lines) > 1
    if len(text) <= MAX_SHOWN and not multiline:
        return lines[0] if text.endswith("\n") else text
    if isinstance(value, list):
        return "[{} items]".format(len(value))
    if isinstance(value, dict):
        return "{{{} keys}}".format(len(value))
    if multiline:
        return "{}... ({} lines, {} chars)".format(
            _clip(lines[0]), len(lines), len(text))
    return "{}... ({} chars)".format(text[:MAX_ITEM_SHOWN], len(text))


def _clip(text):
    """One line of a value, shortened to the per-item budget."""
    return text if len(text) <= MAX_ITEM_SHOWN else text[:MAX_ITEM_SHOWN]


def _render_read(value):
    """A read's value: verbatim unless newlines would break the line contract.

    A read is an explicit request for the value, so length alone never
    abbreviates one - that distinction is the whole reason reads were exempt
    from issue #29's summarising. Newlines are different in kind: they break
    the one-line-per-record shape rather than merely making the line long. The
    bare single-read form bypasses this entirely and stays verbatim, since it
    is documented as capturable straight from a shell.
    """
    text = str(value)
    lines = text.splitlines() or [""]
    if len(lines) <= 1:
        return lines[0]
    return "{}... ({} lines, {} chars)".format(
        _clip(lines[0]), len(lines), len(text))


def _change_suffix(record):
    """Name the one item an abbreviated append or remove touched.

    Once the lists are counts, the answer to "did my item land?" has to come
    from somewhere. It is derived from the record rather than stored on it, so
    the JSON shape is unchanged: an append puts its item last, and -ITEM removes
    exactly one element, so the first index where old and new differ is it.
    """
    old, new = record.get("old"), record.get("new")
    if not isinstance(old, list) or not isinstance(new, list):
        return ""
    if len(str(new)) <= MAX_SHOWN and len(str(old)) <= MAX_SHOWN:
        return ""
    if record["op"] == ops.OP_APPEND and new:
        return " (appended {})".format(_render_item(new[-1]))
    if record["op"] == ops.OP_REMOVE:
        removed = _first_difference(old, new)
        if removed is not None:
            return " (removed {})".format(_render_item(removed))
    return ""


def _first_difference(old, new):
    """The element `new` is missing, or None if the lists do not differ that way."""
    for index, item in enumerate(old):
        if index >= len(new) or new[index] != item:
            return item
    return None


def _render_item(item):
    text = str(item)
    if len(text) <= MAX_ITEM_SHOWN:
        return text
    return "{}...".format(text[:MAX_ITEM_SHOWN])


def report(results, args):
    """Emit results in either human or JSON form."""
    if args.json:
        json.dump(payload(results, args), sys.stdout, indent=2, default=str)
        sys.stdout.write("\n")
        return

    records = results["records"]
    # A script that did nothing but read one node prints the bare value, so the
    # single-read case stays trivially consumable from a shell. Anything else is
    # labelled: an unlabelled column of numbers, or a value sitting among edit
    # lines, tells the reader nothing about which path it came from.
    if len(records) == 1 and records[0]["op"] == OP_READ:
        print(records[0]["value"])
        # Still warned about, on stderr, so the bare stdout value stays
        # capturable: a read of a document that fails its schema is exactly
        # the case issue #42 stopped refusing, and it must not go unmentioned.
        _warn_violations(results)
        return

    prefix = "[dry-run] " if args.dry_run else ""
    width = _path_column(records)
    for record in records:
        if record["op"] == OP_PATHS:
            print(_paths_line(record, width))
            continue
        if record["op"] == OP_READ:
            # Length never abbreviates a read - it is an explicit request for
            # the value. Only newlines do, and only here: the single-read form
            # above is documented as capturable and stays verbatim.
            print("{}: {}".format(record["path"], _render_read(record["value"])))
            continue
        shown = ("(deleted)" if record["op"] == ops.OP_DELETE
                 else _render_value(record["new"]))
        print("{}{}: {}  {} -> {}{}".format(
            prefix, args.file, record["path"],
            _render_value(record["old"]), shown, _change_suffix(record)))
        if record["warning"]:
            print("WARNING: {}".format(record["warning"]))
    _warn_violations(results)


def _warn_violations(results):
    for violation in results["schema_violations"]:
        print("WARNING: schema: {}".format(violation), file=sys.stderr)


def run_script(args, data, processor, operations):
    # Everything below mutates the in-memory document only. The file is not
    # written until the whole script, and any schema check, has succeeded - so
    # any failure here leaves the file exactly as it was.
    try:
        records = apply_ops(args, processor, operations)
    except (paths.PathError, ops.OpError) as exc:
        return fail(
            "{} (nothing was written)".format(_describe(exc)), args.json)
    except Exception as exc:  # noqa: BLE001 - any failure must abort the batch
        return fail(
            "{} (nothing was written)".format(_describe(exc)), args.json)

    return finalize(args, data, records)


def finalize(args, data, records):
    """Validate the edited document, write it, then fire any hook.

    The hook runs last and only if the write actually happened, so it never sees
    a document that was rolled back. A read-only script writes nothing at all,
    so it also fires no hook: there is no new state for one to react to.
    """
    read_only = all(r["op"] in (OP_READ, OP_PATHS) for r in records)
    violations, refusal = _check_schema(args, data, read_only)
    if refusal is not None:
        return fail(refusal, args.json)

    results = {"records": records, "schema_violations": violations}

    if args.dry_run or read_only:
        report(results, args)
        return 0

    try:
        yamlio.save(args.file, data)
    except OSError as exc:
        return fail("could not write {}: {}".format(args.file, exc), args.json)

    # Only now, with the write on disk, may a hook run.
    if hooks.should_run(args.config):
        hook_result = hooks.run(args.config, args.file, payload(results, args))
        if hook_result is not None:
            hooks.warn(hook_result)
            results["hook"] = hook_result

    report(results, args)
    return 0


def _check_schema(args, data, read_only):
    """Validate if asked to. Returns (violations, refusal-message or None).

    A read-only script is never refused. Validation guards a write, and a
    script of reads and `??` listings makes none: the document is exactly as it
    was found, so reporting a violation it already had as a failed operation
    confuses "your file is invalid" with "your operation was rejected" - and
    then prints nothing, because a refusal suppresses the answer (issue #42).

    That mattered most where it hurt most. `??` exists to discover what a
    document may hold, and a file that fails validation is exactly when a
    caller needs to look inside it. The recovery was to drop --schema, which
    also drops the schema-defined paths from the listing, so the answer got
    worse at the moment it mattered. The violations are still reported - as
    warnings, alongside the answer, rather than instead of it.

    A schema that will not compile is treated the same way on a read, for the
    same reason: a broken schema file is not a reason to refuse to show a value.
    """
    if not args.schema:
        return [], None
    try:
        validator = schema_mod.compile_schema(args.schema)
    except schema_mod.SchemaError as exc:
        if read_only:
            return [_describe(exc)], None
        return [], "{} (nothing was written)".format(_describe(exc))

    violations = schema_mod.validate(validator, data)
    if violations and args.schema_mode == "error" and not read_only:
        # The advice fits only a write, which is now the only case that gets it.
        return violations, (
            "schema validation failed: {} (fix the document, or --schema-mode "
            "warn to write anyway; nothing was written)".format(
                "; ".join(violations)))
    return violations, None


def use_utf8_output():
    """Force stdout and stderr to UTF-8, whatever the platform locale says.

    Both default to the locale encoding, which is cp1252 on Windows, and
    printing a value it cannot represent - CJK, an emoji - raised
    UnicodeEncodeError *after* the file had already been written. The caller saw
    a traceback and exit 1 for an edit that had in fact landed, and would retry
    it. That is the same reasoning as the hook rule: once the write is on disk,
    nothing downstream may report failure.

    Skipped silently for streams without reconfigure(), as under pytest capture.
    """
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):
            pass


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    use_utf8_output()

    # Handled before parsing because FILE is a required positional, and these
    # flags have to be callable with nothing else.
    if "--help-llm" in argv:
        sys.stdout.write(help_llm.render())
        return 0
    if "--version" in argv:
        print("yamledit {}".format(__version__))
        return 0

    # Also before parsing: argparse would reject these as unknown options and
    # exit 2 with a message that says nothing about where they went. Their work
    # moved into the script grammar, so the error has to say so.
    for gone, replacement in (("--get", "`PATH -> ?`"),
                              ("--delete", "`PATH -> !delete`")):
        if gone in argv:
            print("ERROR: {} was removed; use {} in the script. {}".format(
                gone, replacement, SCRIPT_FORM), file=sys.stderr)
            return 1

    args = build_parser().parse_args(argv)

    try:
        args.config = config_mod.load()
    except config_mod.ConfigError as exc:
        # A broken config must never be shrugged off: it may be the thing that
        # was supposed to be validating or rendering the document.
        args.config = config_mod.Config()
        return fail(str(exc), args.json)

    if os.environ.get(config_mod.ENV_SHOW_CONFIG):
        print(config_mod.describe(args.config), file=sys.stderr)
    config_mod.apply_to(args, args.config)

    if args.legacy:
        return fail("{} (nothing was written)".format(SCRIPT_FORM), args.json)

    try:
        text = read_script(args)
    except OSError as exc:
        return fail("could not read script: {}".format(exc), args.json)

    try:
        operations = script_mod.parse(text)
    except script_mod.ScriptError as exc:
        return fail("{} (nothing was written)".format(exc), args.json)

    try:
        data = yamlio.load(args.file)
    except OSError as exc:
        return fail("could not read {}: {}".format(args.file, exc), args.json)

    return run_script(args, data, paths.build_processor(data), operations)


def read_script(args):
    """Fetch the script text from --script FILE or from stdin.

    A TTY on stdin means the caller supplied no script at all; reading it would
    hang waiting for input that is not coming, so it is refused with the usage
    form instead.
    """
    if args.script and args.script != "-":
        # utf-8-sig strips a leading BOM so Windows-edited scripts do not turn
        # the first path into '\ufeffstats.str.score' (issue #13).
        with open(args.script, "r", encoding="utf-8-sig") as handle:
            return handle.read()
    if sys.stdin.isatty():
        raise OSError("stdin is a terminal. {}".format(SCRIPT_FORM))
    # Decode UTF-8 explicitly rather than trusting sys.stdin: its encoding is
    # the platform locale, which is cp1252 on Windows, and that silently turns
    # an em-dash into 'â€”'. Prose full of em-dashes and smart quotes is exactly
    # what this interface exists to carry, so the locale must not get a vote.
    # `buffer` is absent when stdin has been replaced by a text object, as tests
    # do, in which case decoding has already happened.
    raw = getattr(sys.stdin, "buffer", None)
    if raw is None:
        return sys.stdin.read()
    return raw.read().decode("utf-8")


if __name__ == "__main__":
    sys.exit(main())
