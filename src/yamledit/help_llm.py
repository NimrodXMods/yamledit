"""Dense reference emitted by --help-llm.

Written for a model reading it once and then acting, so it differs from --help
in both directions: terser where prose adds nothing (tables, no worked-example
padding), and fuller where a wrong guess costs a failed call - the exact output
contract, the exit codes, and every rule that causes a refusal. The YAML Path
grammar is summarised rather than reproduced; the full specification is a URL.
"""

YAMLPATH_SPEC_URL = "https://github.com/wwkimball/yamlpath/wiki"

LLM_HELP = """\
yamledit {version} - read and edit YAML files by path, without loading the whole file.

Comments, quoting, flow style and blank lines are preserved. Multi-line strings
are written as `|` block scalars.

INVOCATION
  Operations are read from stdin, never from the command line. ALWAYS use a
  quoted heredoc:

    yamledit FILE [flags] <<'EOF'
    PATH -> VALUE      # write
    PATH -> ?          # read
    PATH -> ??         # list paths+types; with --schema, absent ones too
    EOF

  The quotes around EOF matter: they stop the shell touching the text, so
  nothing inside ever needs escaping - not apostrophes, quotes, em-dashes, $,
  backticks, * or !. Write values exactly as they should appear in the file.
  Without a POSIX shell, use --script FILE, or pipe the same text in.

EXIT CODES
  0  success        1  any failure (nothing was written)

PREFER ONE CALL. One script does every read and every write. Do not read the
file to find a value; query it in the same script that edits it.

ORDERING AND ATOMICITY
  Lines apply in order and each sees the previous one's result, so `xp -> +1`
  twice adds 2, and a `?` after an edit reports the edited value. Everything
  happens in memory; the file is written once at the end. Any failure ->
  nothing is written, file is byte-identical. There is no partial write to
  recover from, so just make the edit: a failed call costs nothing and reports
  exactly what was wrong, with the line number.

WHEN TO --dry-run
  Rarely. Atomicity already provides the safety it is usually reached for: a
  bad script writes nothing. Reserve it for migration-shaped work - multi-field
  restructuring where seeing the whole change set first has real value. Apply
  ordinary field updates directly; dry-running every edit doubles the calls and
  adds no meaningful safety.

PATH SYNTAX (subset shown; full spec: {spec_url})
  key.sub            mapping key            /key/sub is equivalent
  list[0]  list[-1]  index, negatives ok
  parent.*           every immediate child
  **.key             deep traversal at any depth
  [key=value]        search a list of maps by field; ops = ^ $ % < > <= >= =~
                     negate [!key=value]
  [.=v] [.^"p"] [.$"s"] [.%"mid"] [.=~"re"]
                     same ops on a list of *scalars* ('.' = the item itself).
                     Setting that path replaces the item; !delete removes it.
  [key="two words"]  a search value containing spaces MUST be quoted inside
                     the path, as shown. Unquoted it ends at the first space
                     and matches nothing. This is the path grammar, not the
                     shell, so the heredoc does not save you here.
  [has_child(k)] [max(k)] [min(k)] [distinct()] [unique()] [parent()] [name()]
  [0:3]              slice
  (a)+(b)            collectors, combine with + - &
  "key with space"   quoted        key\\.with\\.dots   escaped

VALUE SYNTAX
  Every line is `PATH -> VALUE`. Spaces around `->` are required (the first
  ` -> ` splits the line). Later arrows belong to the value: `note -> a -> b`
  sets the string 'a -> b'. Blank lines and lines starting with # are ignored.
  ?             READ this path instead of writing it     hp.current -> ?
  ??            list matching paths + types        ** -> ??  **.key -> ??
  +N  -N        numeric delta on the current value       hp.current -> -4
  +ITEM         append to a list                         gear -> +torch
  -ITEM         remove first matching element            gear -> -rations
  +{{k: v}}       append a short mapping (single line)
  =VALUE        clobber: replace the node outright, including a whole list or
                mapping. =[] ={{a: 1}} =scalar
  !delete       remove the node
  other         absolute set; int/float/bool/null if it looks like one
                (true/false/yes/no, null/none/~, 1e2), else str. Spaces need
                no quoting: `name -> The Hollow Cabal`. Force a string with a
                block if a bare token would coerce.

BLOCKS AND FILES - for multi-line text, or anything structured
  @NAME  ... NAME    literal text, verbatim, until a line reading exactly NAME
  @@NAME ... NAME    the same, but the body is parsed as a YAML document
  @<FILE             literal text read from a file
  @@<FILE            a YAML document read from a file
  The sigil picks the flavour, '<' picks the source, and '<' is the ONLY thing
  that means "read a file". All four combine with + - and =:
    notes -> @END          gear -> +@@<item.yaml     gear -> =@@<loadout.yaml
  SHAPE CONTRACT for @@ (parsed) against a collection: = needs the document's
  top level to match the target - a list for a list, a mapping for a mapping -
  and + appends ONE item, so a list-of-items document is a replace (=), not an
  append. A mismatch is refused, never wrapped or flattened.
  A literal block is the answer to any awkward value: its body is stored exactly
  as written - colons, quotes, blank lines, '#' - and written back as a `|`
  block scalar.

RULES THAT CAUSE REFUSAL (all exit 1)
  Path matches >1 node on a write        -> pass --all
  Path does not exist                    -> pass --create (absolute set only;
                                            a delta or +ITEM has nothing to act
                                            on and is rejected even with it).
                                            If the leaf key exists elsewhere
                                            the error names where - that is a
                                            wrong parent, not a new key. No
                                            flag is needed to add keys to a
                                            container an earlier line created.
  Bare value onto a list                 -> use +ITEM / -ITEM / =VALUE
  Bare value onto a mapping              -> use =VALUE, or edit a key inside it
  Delta onto a non-number                -> not applicable
  -ITEM whose item is not present        -> nothing to remove
  Reading a path that does not exist     -> not applicable
  A line with no ' -> ' separator        -> every line needs one
  These exist because a wrong path silently writing garbage costs far more than
  a failed call. Read the error; it names the fix and the line.

FLAGS
  --version          print the version and exit
  --script FILE      read the script from FILE instead of stdin ('-' is stdin)
  --json             machine-readable output (see below)
  --dry-run          report what would change, write nothing
  --create           permit missing paths; absolute set only (=value, =[],
                     ={{…}}). Not +ITEM / +N / -ITEM / -N — a new path has
                     nothing to adjust. Create-and-populate: key -> =[item]
  --all              permit one path to edit/delete every node it matches
  --schema FILE      validate the edited document before writing (JSON or YAML)
  --schema-mode M    error (default; aborts the write) | warn (writes anyway)

OUTPUT
  Human, one line per change:  FILE: PATH  OLD -> NEW
  A number at or below zero adds:  WARNING: PATH is at or below 0
  Deletions show:  FILE: PATH  OLD -> (deleted)
  Reads show:  PATH: VALUE - unless the script's only operation is one read,
  which prints the bare value so it can be captured directly.
  A large OLD/NEW is summarised ([16 items], {{5 keys}}, truncated text) and an
  append/remove names its item; reads and --json always carry the full value.

JSON (--json)
  success:  {{"ok": true, "file": F, "dry_run": B,
             "records": [{{"op": OP, "path": P, "old": O, "new": N,
                          "warning": W|null}},
                         {{"op": "read", "path": P, "value": V}}],
             "schema_violations": [S]}}               // only if any
  failure:  {{"ok": false, "error": "..."}}
  One records array, in script order, carrying reads and writes together.
  OP is read | set | delta | append | remove | create | delete. Use it rather
  than inferring from nulls: a created key and an existing null key both give
  "old": null, and a deleted node and a node set to null both give "new": null.
  Prefer --json when parsing. Check "ok", or just the exit code.

SCHEMA
  --schema validates after the edits and before the write, so a violation aborts
  the script and leaves the file untouched. Schemas should be selectively open:
  additionalProperties false on fixed shapes, open where new keys are expected,
  or a typo like hp.currnet is accepted as a new field.

CONFIG AND HOOKS
  A deployment may ship a config that presets --schema and runs a command after
  each successful write. Nothing is required of you: it is automatic. A
  "WARNING: hook ..." line means that command failed, not your edit - the edit
  was still written.

EXAMPLES
  yamledit c.yaml <<'EOF'
  hp.current -> -4                       reads and writes, one call, in order
  gear -> +torch
  open_threads -> -Some thread           exact full-string remove (leading - ok)
  open_threads[.%"courtyard"] -> updated # scalar list: partial match, replace
  notes -> !delete
  name -> The Hollow Cabal               spaces need no quotes
  hp.current -> ?                        prints `hp.current: 16`
  EOF

  yamledit g.yaml --create <<'EOF'
  fronts[name="The Hollow Cabal"].dangers[0].checked -> true
  active_combat -> =[{{monster: Ghoul, hp: 9}}]
  steadings -> =["Meadcalm"]             # new list in one step (not +ITEM)
  session_log -> +@LOGEND
  The envoy said "no" - twice. Costs: 3 coin; see note #4.
  A second paragraph, stored verbatim.
  LOGEND
  EOF
"""


def render():
    """Return the reference text with its placeholders filled in."""
    from yamledit import __version__

    return LLM_HELP.format(
        spec_url=YAMLPATH_SPEC_URL, version=__version__)
