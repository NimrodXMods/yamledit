"""Dense reference emitted by --help-llm.

Written for a model reading it once and then acting, so it differs from --help
in both directions: terser where prose adds nothing (tables, no worked-example
padding), and fuller where a wrong guess costs a failed call - the exact output
contract, the exit codes, and every rule that causes a refusal. The YAML Path
grammar is summarised rather than reproduced; the full specification is a URL.

Contract before grammar: a caller reads top-down and starts acting before it
reaches the end, so the invocation form, atomicity and the value grammar come
ahead of the path grammar, which most lines never need past `key.sub`.

There is exactly one worked script, and it is inside INVOCATION rather than in
a section of its own, with no annotation column. The grammar has no trailing
comments - a `#` after a value is part of that value - so an annotated example
is not input a caller can copy, which is the only thing an example is for.

Advice is not worth a line here where a fact would do: every line is paid for
by every LLM caller on every invocation. tests/test_help_llm.py asserts the
budget, and checks the FLAGS section against the real parser in both
directions.
"""

YAMLPATH_SPEC_URL = "https://github.com/wwkimball/yamlpath/wiki"

LLM_HELP = """\
yamledit {version} - read and edit YAML files by path, without loading the whole file.

Comments, quoting, flow style and blank lines are preserved. Multi-line strings
are written as `|` block scalars.

INVOCATION
  Operations are read from stdin, never from the command line. ALWAYS use a
  quoted heredoc. Every line of this one is real input, verbatim:

    yamledit game.yaml --create <<'EOF'
    hp.current -> -4
    name -> The Hollow Cabal
    gear -> +torch
    open_threads -> -Some thread
    fronts[name="The Hollow Cabal"].dangers[0].checked -> true
    steadings -> =["Meadcalm"]
    notes -> !delete
    session_log -> =@LOGEND
    The envoy said "no" - twice. Costs: 3 coin; see note #4.
    LOGEND
    hp.current -> ?
    EOF

  The quotes around EOF matter: they stop the shell touching the text, so
  nothing inside ever needs escaping - not apostrophes, quotes, em-dashes, $,
  backticks, * or !. Values appear in the file exactly as written here.
  Without a POSIX shell, use --script FILE, or pipe the same text in.
  PREFER ONE CALL: never read the file to find a value; query it in the
  script that edits it.

EXIT CODES
  0  success
  1  any failure - nothing was written, the file is byte-identical
  2  the command line itself was malformed (bad flag, no FILE)

ORDERING AND ATOMICITY
  Lines apply in order and each sees the previous one's result, so `xp -> +1`
  twice adds 2, and a `?` after an edit reports the edited value. It all
  happens in memory; the file is written once at the end, only if every line
  succeeded. So just make the edit: a failure changes nothing and says why.

VALUE SYNTAX
  Every line is `PATH -> VALUE`. Spaces around `->` are required (the first
  ` -> ` splits the line). Later arrows belong to the value: `note -> a -> b`
  sets the string 'a -> b'. Blank lines and lines whose FIRST character is #
  are ignored; there are no trailing comments, so `hp -> 4  # x` sets `4  # x`.
  ?             READ this path instead of writing it       hp.current -> ?
  ??            list matching paths + types          ** -> ??  **.key -> ??
  +N  -N        numeric delta on the current value         hp.current -> -4
  +ITEM         append to a list                           gear -> +torch
  -ITEM         remove first matching element              gear -> -rations
  +{{k: v}}       append a short mapping (single line)
  =VALUE        clobber: replace the node outright, including a whole list or
                mapping. =[] ={{a: 1}} =scalar
  !delete       remove the node. For the literal text, clobber it: =!delete
  other         absolute set; int/float/bool/null if it looks like one
                (true/false/yes/no, null/none/~, 1e2), else str. Spaces need
                no quoting: `name -> The Hollow Cabal`. Force a string with a
                block if a bare token would coerce.

PATH SYNTAX - subset; key.sub and /key/sub are equivalent.
  Full grammar: {spec_url}
  list[0]  list[-1]  index, negatives ok
  parent.*           every immediate child
  **.key             deep traversal at any depth
  [key=value]        search a list of maps by field; ops = ^ $ % < > <= >= =~
                     negate [!key=value]
  [.=v] [.^"p"] [.$"s"] [.%"mid"] [.=~"re"]
                     same ops on a list of *scalars* ('.' = the item itself).
                     Setting that path replaces the item; !delete removes it.
  [key="two words"]  a search value containing spaces MUST be quoted inside the
                     path: that is the path grammar, not the shell.
  [has_child(k)] [max(k)] [min(k)] [distinct()] [unique()] [parent()] [name()]
  [0:3]              slice        (a)+(b)  collectors, combine with + - &
  "key with space"   quoted        key\\.with\\.dots   escaped

BLOCKS AND FILES - for multi-line text, or anything structured
  @NAME  ... NAME    literal text, verbatim, until a line reading exactly NAME
  @@NAME ... NAME    the same, but the body is parsed as a YAML document
  @<FILE             literal text read from a file
  @@<FILE            a YAML document read from a file
  '<' is the ONLY thing that ever means "read a file". All four take + - and =:
    notes -> @END          gear -> +@@<item.yaml     gear -> =@@<loadout.yaml
  SHAPE CONTRACT for @@ against a collection: = needs the document's top level
  to match the target - a list for a list, a mapping for a mapping - and +
  appends ONE item, so a list-of-items document is a replace (=), not an
  append. A mismatch is refused, never wrapped or flattened.
  A literal block is the answer to any awkward value.

RULES THAT CAUSE REFUSAL (all exit 1)
  Path matches >1 node on a write  -> pass --all. Reads and ?? never need it.
  Path does not exist              -> pass --create. Absolute set only: a delta
                                      or +ITEM has nothing to act on and is
                                      refused even with it: create and fill in
                                      one line, key -> =[item]. No flag is
                                      needed inside a container an earlier line
                                      created.
  Bare value onto a list           -> use +ITEM / -ITEM / =VALUE
  Bare value onto a mapping        -> use =VALUE, or edit a key inside it
  Delta onto a non-number          -> check it first with `path -> ?`
  -ITEM whose item is not present  -> read it first; -ITEM matches a whole
                                      item, never a substring
  Reading a path that is not there -> reads never create; locate it with
                                      `**.key -> ??` or `** -> ??`
  A line with no ' -> ' separator  -> every line needs one, spaces included
  A wrong path silently writing garbage costs far more than a failed call.

FLAGS
  --version          print the version and exit
  --script FILE      read the script from FILE instead of stdin ('-' is stdin)
  --json             machine-readable output (see below)
  --dry-run          report what would change, write nothing. Rarely worth it -
                     atomicity is already the safety it is reached for.
  --create           permit missing paths; absolute set only (=value, =[],
                     ={{…}}), never +ITEM / +N / -ITEM / -N. See REFUSALS.
  --all              permit one path to edit/delete every node it matches
  --schema FILE      validate the edited document before writing (JSON or YAML)
  --schema-mode M    error (default; aborts the write) | warn (writes anyway)

OUTPUT
  Human, one line per record, in script order.
  Change    FILE: PATH  OLD -> NEW       Delete  FILE: PATH  OLD -> (deleted)
  Read      PATH: VALUE - one line per match, at the resolved concrete path
            (`gear.* -> ?` gives `gear[0]: torch`, `gear[1]: rope`). A lone
            read prints the bare value, to be captured directly.
  Listing   PATH  TYPE - two spaces, no colon, which is what tells a listing
            from a read. A trailing `(schema)` marks a path the schema allows
            that the file does not have yet.
  WARNING: PATH is at or below 0
  WARNING: PATH changed type (X -> Y) - when both values render identically,
           so the line above would otherwise look like nothing happened.
  A large OLD/NEW is summarised ([16 items], {{5 keys}}, truncated text) and an
  append/remove names its item; reads and --json carry the full value.

JSON (--json)
  success:  {{"ok": true, "file": F, "dry_run": B,
             "records": [{{"op": OP, "path": P, "old": O, "new": N,
                          "warning": W|null}},
                         {{"op": "read", "path": P, "value": V}}],
             "schema_violations": [S]}}               // only if any
  failure:  {{"ok": false, "error": "..."}}
  One records array, in script order, carrying reads and writes together.
  OP is read | paths | set | delta | append | remove | create | delete. Use it
  rather than inferring from nulls: a created key and an existing null key both
  give "old": null; a deleted node and one set to null both give "new": null.
  Prefer --json when parsing. Check "ok", or just the exit code.

SCHEMA, CONFIG AND HOOKS
  --schema validates after the edits and before the write, so a violation
  aborts the write and leaves the file untouched. A script of only reads and
  ?? writes nothing, so there a violation is a warning beside the answer.
  A deployment may preset --schema and run a command after each successful
  write; that is automatic, and a read fires nothing. A "WARNING: hook ..."
  line means that command failed, not your edit - the edit was still written.
"""


def render():
    """Return the reference text with its placeholders filled in."""
    from yamledit import __version__

    return LLM_HELP.format(
        spec_url=YAMLPATH_SPEC_URL, version=__version__)
