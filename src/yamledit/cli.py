"""Command-line interface: batch edits, queries, and machine-readable output."""
import argparse
import json
import os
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


def paths_op(processor, op, file):
    """Resolve one `PATH -> ??` into path-only records.

    Same resolution as a read, minus the values. That is the whole point: a
    caller who does not know the shape can point a wildcard at it and get back
    the addresses alone, instead of the document.
    """
    matches = _resolve_read(processor, op, file, _no_paths_message)
    return [{
        "op": OP_PATHS,
        "path": paths.describe(node, op.path),
    } for node in matches]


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
        return paths_op(processor, op, args.file)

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
        records.append({
            "op": edit.op,
            "path": edit.path,
            "old": schema_mod.to_plain(edit.old),
            "new": schema_mod.to_plain(edit.new),
            "warning": edit.warning,
        })
    return records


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
MAX_SHOWN = 160

#: How much of a single item to show in an append/remove suffix.
MAX_ITEM_SHOWN = 60


def _render_value(value):
    """The human-output rendering of one value, summarised when oversized."""
    text = str(value)
    if len(text) <= MAX_SHOWN:
        return text
    if isinstance(value, list):
        return "[{} items]".format(len(value))
    if isinstance(value, dict):
        return "{{{} keys}}".format(len(value))
    return "{}... ({} chars)".format(text[:MAX_ITEM_SHOWN], len(text))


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
        return

    prefix = "[dry-run] " if args.dry_run else ""
    for record in records:
        if record["op"] == OP_PATHS:
            print(record["path"])
            continue
        if record["op"] == OP_READ:
            # Never abbreviated: a read is an explicit request for the value,
            # and the single-read form is documented as capturable directly.
            print("{}: {}".format(record["path"], record["value"]))
            continue
        shown = ("(deleted)" if record["op"] == ops.OP_DELETE
                 else _render_value(record["new"]))
        print("{}{}: {}  {} -> {}{}".format(
            prefix, args.file, record["path"],
            _render_value(record["old"]), shown, _change_suffix(record)))
        if record["warning"]:
            print("WARNING: {}".format(record["warning"]))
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
    violations = []
    if args.schema:
        try:
            validator = schema_mod.compile_schema(args.schema)
        except schema_mod.SchemaError as exc:
            return fail(
                "{} (nothing was written)".format(_describe(exc)), args.json)
        violations = schema_mod.validate(validator, data)
        if violations and args.schema_mode == "error":
            return fail(
                "schema validation failed: {} (fix the document, or "
                "--schema-mode warn to write anyway; nothing was written)"
                .format("; ".join(violations)), args.json)

    results = {"records": records, "schema_violations": violations}

    if args.dry_run or all(r["op"] in (OP_READ, OP_PATHS) for r in records):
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
