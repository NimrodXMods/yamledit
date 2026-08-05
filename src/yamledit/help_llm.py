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
  yamledit FILE PATH VALUE [PATH VALUE ...]   edit; pairs, applied in order
  yamledit FILE PATH [PATH ...] --get         read
  yamledit FILE PATH [PATH ...] --delete      remove nodes

EXIT CODES
  0  success        1  any failure (nothing was written)

PREFER ONE CALL. Every pair in an edit, and every path in a --get, is handled in
a single invocation. Do not read the file to find a value; query it. Do not make
N calls to change N fields.
  yamledit c.yaml hp.current -4 xp +1 gear +torch debilities +shaky
  yamledit c.yaml hp.current hp.max xp level --get

ORDERING AND ATOMICITY
  Edits apply in order and each sees the previous one's result, so `xp +1 xp +1`
  adds 2. Everything happens in memory; the file is written once at the end. Any
  failure -> nothing is written, file is byte-identical. There is no partial
  write to recover from, so just make the edit: a failed call costs nothing and
  reports exactly what was wrong.

PATH SYNTAX (subset shown; full spec: {spec_url})
  key.sub            mapping key            /key/sub is equivalent
  list[0]  list[-1]  index, negatives ok
  parent.*           every immediate child
  **.key             deep traversal at any depth
  [key=value]        search; ops = ^ $ % < > <= >= =~ ; negate [!key=value]
  [key="two words"]  a search value containing spaces MUST be quoted inside the
                     path. Unquoted, it ends at the first space and the rest is
                     dropped, so the search silently looks for the run-together
                     text and matches nothing. Shell quotes do not count - they
                     are gone before yamledit sees the path. Names with spaces
                     are common, so this is the usual cause of a search that
                     "should" match.
  [has_child(k)] [max(k)] [min(k)] [distinct()] [unique()] [parent()] [name()]
  [0:3]              slice
  (a)+(b)            collectors, combine with + - &
  "key with space"   quoted        key\\.with\\.dots   escaped
  Quote paths containing * [ ( ! so the shell does not expand them.

VALUE SYNTAX
  +N  -N        numeric delta on the current value      hp.current -4
  +ITEM         append to a list                        gear +torch
  -ITEM         remove first matching element           gear -rations
  +{{k: v}}       append a short mapping (single line)
  +@FILE  +@-   append a whole YAML doc from file/stdin; USE THIS for any
                multi-line prose - inline forms cannot contain newlines
  =VALUE        clobber: replace the node outright, including a whole list or
                mapping. =[] ={{a: 1}} =@FILE =scalar
  !delete       remove the node
  other         absolute set; int/float/bool/null if it looks like one, else str
  Do NOT pass '--'. A value starting with '-' is handled anywhere on the line,
  and everything after '--' is positional - so an option written after it turns
  into a PATH VALUE pair instead. That is refused now, but the fix is simply to
  never use '--'.

RULES THAT CAUSE REFUSAL (all exit 1)
  Path matches >1 node on a write        -> pass --all
  Path does not exist                    -> pass --create (absolute set only;
                                            a delta or +ITEM has nothing to act
                                            on and is rejected even with it)
  Bare value onto a list                 -> use +ITEM / -ITEM / =VALUE
  Bare value onto a mapping              -> use =VALUE, or edit a key inside it
  Delta onto a non-number                -> not applicable
  -ITEM whose item is not present        -> nothing to remove
  These exist because a wrong path silently writing garbage is far more
  expensive than a failed call. Read the error; it names the fix.

FLAGS
  --version          print the version and exit
  --get              print values instead of editing
  --delete           delete the nodes matched by the given bare paths
  --json             machine-readable output (see below)
  --dry-run          report what would change, write nothing
  --create           permit creating paths that do not exist
  --all              permit one path to edit/delete every node it matches
  --schema FILE      validate the edited document before writing (JSON or YAML)
  --schema-mode M    error (default; aborts the write) | warn (writes anyway)

OUTPUT
  Human, one line per change:  FILE: PATH  OLD -> NEW
  A number at or below zero adds:  WARNING: PATH is at or below 0
  Deletions show:  FILE: PATH  OLD -> (deleted)
  --get prints the bare value for a single match, or `PATH: VALUE` per line when
  a path matched several nodes.

JSON (--json)
  edit/delete: {{"ok": true, "file": F, "dry_run": B,
                "edits": [{{"op": OP, "path": P, "old": O, "new": N,
                           "warning": W|null}}],
                "schema_violations": [S]}}               // only if any
  get:         {{"ok": true, "file": F,
                "results": [{{"path": P, "value": V}}]}}   // one per match
  failure:     {{"ok": false, "error": "..."}}
  OP is set | delta | append | remove | create | delete. Use it rather than
  inferring from nulls: a created key and an existing null key both give
  "old": null, and a deleted node and a node set to null both give "new": null.
  Prefer --json when parsing. Check "ok", or just the exit code.

SCHEMA
  --schema validates after the edits and before the write, so a violation aborts
  the batch and leaves the file untouched. Schemas should be selectively open:
  additionalProperties false on fixed shapes, open where new keys are expected.
  Otherwise a typo like hp.currnet is accepted as a new field.

CONFIG AND HOOKS
  A deployment may ship a config file that presets --schema and runs a command
  after each successful write (to regenerate a rendered view, say). Nothing is
  required of you: it is automatic. A "WARNING: hook ..." line means that
  command failed, not that your edit failed - the edit was still written.

EXAMPLES
  yamledit c.yaml hp.current -4 xp +1              two edits, one call
  yamledit c.yaml 'stats.*.score' --get            all six, labelled
  yamledit c.yaml 'stats.*.score' 12 --all         write all six
  yamledit g.yaml 'fronts[name="The Hollow Cabal"].dangers[0].checked' true
  yamledit g.yaml session_log +@recap.yaml         prose entry from a file
  yamledit c.yaml gear '=[]'                       empty a list
  yamledit g.yaml open_threads '--Some thread'     remove the item '-Some thread'
  yamledit g.yaml active_combat '=[{{monster: Ghoul, hp: 9}}]' --create
  yamledit c.yaml notes '!delete' xp +1            delete and edit together
  yamledit c.yaml tmp scratch --delete             delete several keys
"""


def render():
    """Return the reference text with its placeholders filled in."""
    from yamledit import __version__

    return LLM_HELP.format(
        spec_url=YAMLPATH_SPEC_URL, version=__version__)
