"""Command-line interface: batch edits, queries, and machine-readable output."""
import argparse
import json
import os
import sys

from yamledit import (
    __version__, config as config_mod, help_llm, hooks, ops, paths,
    schema as schema_mod, yamlio,
)

USAGE_EPILOG = """\
PATH accepts the full YAML Path grammar (dot or /slash notation):

    hp.current                     a key
    fronts[0].dangers[1].checked   list indices, negative indices too
    stats.*.score                  every immediate child
    **.name                        deep traversal
    fronts[name=Ragnar]            search: = ^ $ %% < > <= >= =~ , negate with !
    npcs[has_child(portents)]      search keywords: has_child max min
                                   distinct unique parent name
    session_log[0:3]               slices
    (gear)+(inventory)             collectors: + - &
    stats."max hp"                 quoted keys; escape with \\.

VALUE rules:

    +N / -N        against a number, adds or subtracts it (hp.current -4)
    +ITEM          against a list, appends
    -ITEM          against a list, removes the first equal element
    +{k: v}        inline flow YAML, for appending a short mapping
    +@FILE / +@-   load a whole YAML document from a file or stdin and append
                   it - use this for anything with multi-line prose
    =VALUE         clobber: replace the node outright, including a whole list
                   or mapping. =[] , ={a: 1} , =@FILE all work. This is the
                   only form allowed to overwrite a collection.
    !delete        remove the node entirely (to write the literal string,
                   clobber it: =!delete)
    anything else  absolute set, parsed as int/float/bool/null if it looks like
                   one, otherwise a plain string

Several PATH VALUE pairs may be given in one invocation. The batch is atomic:
if any edit fails, nothing is written.

Examples:

    yamledit sheet.yaml hp.current -4 xp +1
    yamledit sheet.yaml gear +torch gear -rations
    yamledit gm.yaml session_log +@recap.yaml
    yamledit sheet.yaml stats.*.score --get
    yamledit sheet.yaml hp.current -4 --schema char.schema.json --json
"""

BOOLEAN_FLAGS = {
    "-h", "--help", "--help-llm", "--version", "--get", "--json", "--dry-run",
    "--create", "--all", "--delete",
}
VALUE_FLAGS = {"--schema", "--schema-mode"}


def preprocess_argv(argv):
    """Force every non-flag token to be treated as a positional argument.

    argparse only accepts a leading-'-' positional when it looks like a negative
    number, so `-rations` (a list removal) would be rejected as an unknown
    option. The original tool special-cased a single trailing value; with batch
    editing a dashed value can appear at any position, so instead we partition
    the tokens ourselves and insert '--' before the positionals.
    """
    flags = []
    positionals = []
    index = 0
    while index < len(argv):
        token = argv[index]
        if token == "--":
            positionals.extend(argv[index + 1:])
            break
        if token in BOOLEAN_FLAGS:
            flags.append(token)
        elif token in VALUE_FLAGS:
            flags.append(token)
            if index + 1 < len(argv):
                index += 1
                flags.append(argv[index])
        elif any(token.startswith(flag + "=") for flag in VALUE_FLAGS):
            flags.append(token)
        else:
            positionals.append(token)
        index += 1
    return flags + ["--"] + positionals


def option_like_paths(args):
    """Report any PATH that is really a misplaced option.

    Everything after an explicit `--` is positional, so `-- p v --schema S.yaml`
    silently becomes two edits, the second creating a key named '--schema'. With
    --create that exits 0, writes junk into the document, and skips the schema
    check the caller asked for - three failures at once, none of them visible.

    Only PATHs are inspected, never VALUEs: `--foo` is a legitimate value, being
    the removal of the list item '-foo'.

    Note callers do not need `--` in the first place - preprocess_argv routes a
    dashed value to the positionals wherever it appears. That is worth saying in
    the error, because reaching for `--` is what causes this.
    """
    checked = args.args if (args.get or args.delete) else args.args[0::2]
    return [token for token in checked
            if token in BOOLEAN_FLAGS or token in VALUE_FLAGS
            or token.startswith("--")]


def swallowed_value_flags(args):
    """Report a guard flag that ended up as a VALUE and so never took effect.

    option_like_paths() catches these at a PATH position; at a VALUE position
    the pair count still looks right, and `--schema` silently validating nothing
    is exactly the kind of quiet non-enforcement worth an error of its own.

    Reported without consulting the parsed flag: --schema-mode's default is
    truthy, so "did it take effect?" cannot be asked that way.

    Long options only, and only ones we actually define. An unknown '--foo' stays
    a value, because that is the removal of the list item '-foo'; and '-h' is
    excluded for the same reason, being indistinguishable from removing 'h'.
    A value literally equal to '--schema' or '--json' is not a real use.
    """
    if args.get or args.delete:
        return []
    known = BOOLEAN_FLAGS | VALUE_FLAGS
    return [token for token in args.args[1::2]
            if token in known and token.startswith("--")]


def build_parser():
    parser = argparse.ArgumentParser(
        prog="yamledit",
        description="Targeted, low-token YAML edits with full YAML Path support.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=USAGE_EPILOG)
    parser.add_argument("file", help="YAML file to read or edit")
    parser.add_argument(
        "args", nargs="*", metavar="PATH VALUE",
        help="one or more PATH VALUE pairs, or bare PATHs with --get")
    parser.add_argument("--help-llm", action="store_true", dest="help_llm",
                        help="print the dense full reference written for LLM "
                             "callers, then exit")
    parser.add_argument("--version", action="store_true",
                        help="print the version and exit")
    parser.add_argument("--get", action="store_true",
                        help="print current values instead of editing")
    parser.add_argument("--delete", action="store_true",
                        help="delete every node matched by the given bare PATHs")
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


def fail(message, use_json):
    if use_json:
        json.dump({"ok": False, "error": message}, sys.stdout, indent=2)
        sys.stdout.write("\n")
    else:
        print("ERROR: {}".format(message), file=sys.stderr)
    return 1


def run_get(args, processor):
    """Print the value at each requested path, one result per line."""
    results = []
    for path in args.args:
        if not paths.is_valid(path):
            return fail("{!r} is not a valid YAML Path".format(path), args.json)
        try:
            matches = paths.resolve(processor, path, mustexist=True)
        except paths.PathError as exc:
            return fail("{}{}".format(exc, paths.whitespace_hint(path)),
                        args.json)
        if not matches:
            return fail("{!r} does not exist in {}{}".format(
                path, args.file, paths.whitespace_hint(path)), args.json)
        for node in matches:
            results.append({
                "path": paths.describe(node, path),
                "value": schema_mod.to_plain(paths.value_of(node)),
            })

    if args.json:
        json.dump({"ok": True, "file": args.file, "results": results},
                  sys.stdout, indent=2, default=str)
        sys.stdout.write("\n")
    else:
        # A single match prints the bare value, so `--get` stays trivially
        # consumable. Several matches would otherwise be an unlabelled column of
        # numbers, so those get their resolved path.
        label = len(results) > 1
        for result in results:
            if label:
                print("{}: {}".format(result["path"], result["value"]))
            else:
                print(result["value"])
    return 0


def apply_edits(args, processor):
    """Apply every PATH VALUE pair in order, in memory. Returns edit records.

    Each pair is planned and committed before the next is planned, so an edit
    always sees the results of the ones before it. Planning the whole batch up
    front instead would make `xp +1 xp +1` produce 3 rather than 4, because both
    deltas would be computed against the same starting value.

    Committing as we go does not weaken the batch's atomicity: every change here
    is to the in-memory document only, and the caller does not write the file
    until the entire batch - and schema validation - has succeeded. A failure
    part-way through simply means the mutated document is discarded unwritten.
    """
    records = []
    pairs = list(zip(args.args[0::2], args.args[1::2]))

    for path, raw_value in pairs:
        if not paths.is_valid(path):
            raise paths.PathError("{!r} is not a valid YAML Path".format(path))

        try:
            matches = paths.resolve_for_write(
                processor, path, allow_multi=args.edit_all)
        except paths.PathError:
            if not args.create:
                raise
            # Creation is an absolute set only: there is no current value for a
            # delta to add to, and no list for +ITEM/-ITEM to act on.
            if ops.is_delta(raw_value) or raw_value[:1] in "+-":
                raise paths.PathError(
                    "{!r} does not exist; --create can only set an absolute "
                    "value, not apply {!r}".format(path, raw_value))
            value = ops.parse_item(ops.strip_clobber(raw_value))
            if isinstance(value, (dict, list)):
                # set_value() stringifies a collection into a quoted scalar, so
                # the structure has to be assigned into the ruamel parent the
                # same way Edit.commit does. Creating the key as null first is
                # what gives us a parent and parentref to assign through.
                processor.set_value(path, None)
                node = paths.resolve_for_write(processor, path)[0]
                node.parent[node.parentref] = value
            else:
                processor.set_value(path, value)
            records.append({
                "op": ops.OP_CREATE, "path": path, "old": None, "new": value,
                "warning": None})
            continue

        if raw_value == ops.DELETE_SENTINEL:
            records.extend(delete_matches(processor, matches, path))
            continue

        for node in matches:
            edit = ops.plan(node.node, raw_value, paths.describe(node, path))
            edit.commit(node)
            records.append({
                "op": edit.op,
                "path": edit.path,
                "old": schema_mod.to_plain(edit.old),
                "new": schema_mod.to_plain(edit.new),
                "warning": edit.warning,
            })

    return records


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


def run_delete(args, data, processor):
    """--delete: remove every node matched by the given bare paths."""
    records = []
    try:
        for path in args.args:
            if not paths.is_valid(path):
                raise paths.PathError(
                    "{!r} is not a valid YAML Path".format(path))
            matches = paths.resolve_for_write(
                processor, path, allow_multi=args.edit_all)
            records.extend(delete_matches(processor, matches, path))
    except (paths.PathError, ops.OpError) as exc:
        return fail("{} (nothing was written)".format(exc), args.json)

    return finalize(args, data, records)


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
        "edits": results["edits"],
    }
    if results.get("schema_violations"):
        body["schema_violations"] = results["schema_violations"]
    if results.get("hook"):
        body["hook"] = results["hook"]
    return body


def report(results, args):
    """Emit results in either human or JSON form."""
    if args.json:
        json.dump(payload(results, args), sys.stdout, indent=2, default=str)
        sys.stdout.write("\n")
        return

    prefix = "[dry-run] " if args.dry_run else ""
    for edit in results["edits"]:
        shown = "(deleted)" if edit["op"] == ops.OP_DELETE else edit["new"]
        print("{}{}: {}  {} -> {}".format(
            prefix, args.file, edit["path"], edit["old"], shown))
        if edit["warning"]:
            print("WARNING: {}".format(edit["warning"]))
    for violation in results["schema_violations"]:
        print("WARNING: schema: {}".format(violation), file=sys.stderr)


def run_edit(args, data, processor):
    if len(args.args) % 2 != 0:
        return fail(
            "expected PATH VALUE pairs, got {} argument(s) after the filename "
            "(use --get to just read)".format(len(args.args)), args.json)

    # Everything below mutates the in-memory document only. The file is not
    # written until the whole batch, and any schema check, has succeeded - so
    # any failure here leaves the file exactly as it was.
    try:
        edits = apply_edits(args, processor)
    except (paths.PathError, ops.OpError) as exc:
        return fail("{} (nothing was written)".format(exc), args.json)
    except Exception as exc:  # noqa: BLE001 - any failure must abort the batch
        return fail("{} (nothing was written)".format(exc), args.json)

    return finalize(args, data, edits)


def finalize(args, data, edits):
    """Validate the edited document, write it, then fire any hook.

    Shared by edit and delete. The hook runs last and only if the write actually
    happened, so it never sees a document that was rolled back.
    """
    violations = []
    if args.schema:
        try:
            validator = schema_mod.compile_schema(args.schema)
        except schema_mod.SchemaError as exc:
            return fail(str(exc), args.json)
        violations = schema_mod.validate(validator, data)
        if violations and args.schema_mode == "error":
            return fail(
                "schema validation failed: {} (nothing was written)".format(
                    "; ".join(violations)), args.json)

    results = {"edits": edits, "schema_violations": violations}

    if args.dry_run:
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


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv

    # Handled before parsing because FILE is a required positional, and these
    # flags have to be callable with nothing else.
    if "--help-llm" in argv:
        sys.stdout.write(help_llm.render())
        return 0
    if "--version" in argv:
        print("yamledit {}".format(__version__))
        return 0

    args = build_parser().parse_args(preprocess_argv(argv))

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

    if not args.args:
        return fail("no PATH given", args.json)

    misplaced = option_like_paths(args)
    if misplaced:
        return fail(
            "{} looks like an option, not a path. Options must come before "
            "'--'; everything after it is positional. You almost certainly do "
            "not need '--' at all - a value starting with '-' is handled "
            "anywhere on the line (nothing was written)".format(
                ", ".join(repr(token) for token in misplaced)), args.json)

    swallowed = swallowed_value_flags(args)
    if swallowed:
        return fail(
            "{} was passed as a value, so it never took effect - it would have "
            "been stored as text and silently ignored. Move it before '--', "
            "or drop the '--' entirely (nothing was written)".format(
                ", ".join(repr(token) for token in swallowed)), args.json)

    try:
        data = yamlio.load(args.file)
    except OSError as exc:
        return fail("could not read {}: {}".format(args.file, exc), args.json)

    processor = paths.build_processor(data)

    if args.get and args.delete:
        return fail("--get and --delete are mutually exclusive", args.json)
    if args.get:
        return run_get(args, processor)
    if args.delete:
        return run_delete(args, data, processor)
    return run_edit(args, data, processor)


if __name__ == "__main__":
    sys.exit(main())
