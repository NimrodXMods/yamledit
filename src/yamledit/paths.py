"""Path resolution, delegated to yamlpath, plus the write-safety rules it lacks.

yamlpath gives us the entire YAML Path grammar for free - all eight segment types
(keys, indices, `*`, `**`, searches, search keywords, collectors, anchors), the
nine search operators with `!` negation, slices, negative indices, dot and slash
notation, escaping and quoted keys. What it does not give us is any notion of a
mutation being *unsafe*, because it is a general-purpose query engine. That part
lives here.
"""

import difflib
import re
import types

from yamledit.yamlio import MISSING_DEPS_MSG

try:
    from yamlpath import Processor, YAMLPath
    from yamlpath.exceptions import YAMLPathException
    from yamlpath.wrappers import ConsolePrinter, NodeCoords
except ImportError:  # pragma: no cover - exercised only in a broken environment
    raise SystemExit(MISSING_DEPS_MSG)


class PathError(Exception):
    """A path could not be parsed, or resolved in a way the caller allows."""


def build_processor(data):
    """Wrap a loaded document in a yamlpath Processor with logging silenced."""
    log_args = types.SimpleNamespace(quiet=True, verbose=False, debug=False)
    return Processor(ConsolePrinter(log_args), data)


def _for_yamlpath(path):
    """Escape `(` and `)` inside a quoted portion of `path`.

    yamlpath's parser does not honour quote state when it meets `(`: in
    `items[name="Foo (bar)"].hp` the paren opens a *collector* segment inside
    what should be a literal search value, and the path shreds into
    `items` / `"Foo ` / a collector / `"` / `hp`. It still "parses", so the
    syntax check upstream of a write passes, and the failure only surfaces at
    resolve time as a bare `NotImplementedError` (issue #17). `[`, `]` and `,`
    are quote-aware already, and a lone `)` is harmless; only these two need
    help.

    Escaping them by hand (`[name="Foo \\(bar\\)"]`) has always worked, so the
    fix is to do it for the caller. A backslash carries its next character
    through untouched, which is what keeps an already-escaped path from being
    escaped twice.
    """
    if "(" not in path and ")" not in path:
        return path
    out = []
    quote = None
    index = 0
    while index < len(path):
        char = path[index]
        if char == "\\" and index + 1 < len(path):
            out.append(char)
            out.append(path[index + 1])
            index += 2
            continue
        if quote is None and char in "\"'":
            quote = char
        elif quote == char:
            quote = None
        elif quote is not None and char in "()":
            out.append("\\")
        out.append(char)
        index += 1
    return "".join(out)


def whitespace_hint(path):
    """Explain a path that yamlpath silently stripped the spaces out of.

    In the YAML Path grammar an unquoted search value ends at whitespace, so
    `[name=Wound-grown livestock predator]` searches for the run-together
    'Wound-grownlivestockpredator' and matches nothing. The value has to be
    quoted *inside* the path - shell quoting is stripped long before we see it,
    so the usual single quotes around the whole argument do not help.

    This is upstream grammar, not something we can fix without re-implementing
    the path parser we deliberately delegate. So a failed lookup explains it
    instead. Returns '' when it does not apply.

    Detection compares the input against yamlpath's own round-trip: a correctly
    quoted value comes back with its spaces escaped (`\\ `), a stripped one
    comes back with them gone entirely.
    """
    if " " not in path:
        return ""
    try:
        rendered = str(YAMLPath(_for_yamlpath(path)))
    except YAMLPathException:
        return ""
    if " " in rendered or "\\ " in rendered:
        return ""
    return (
        " (note: the spaces were dropped - an unquoted search value ends at "
        'whitespace; quote it inside the path, e.g. [name="two words"])'
    )


def resolve(processor, path, mustexist=True):
    """Return the NodeCoords matching `path`.

    Each NodeCoords carries .node (the value), .parent (the containing map or
    sequence) and .parentref (the key or index within it), which is exactly the
    (container, key) pair a write needs - so we never re-walk the tree ourselves.
    """
    try:
        return list(processor.get_nodes(_for_yamlpath(path), mustexist=mustexist))
    except YAMLPathException as exc:
        raise PathError(str(exc)) from exc
    except NotImplementedError as exc:
        # yamlpath raises this bare, with no message, when a segment parses
        # into something its resolver has no branch for - so an unguarded
        # str(exc) here is the empty string (issue #17). Never let that reach
        # the caller: name the failure and re-prime the quoting rule, which is
        # what the known cases have in common.
        raise PathError(
            "{!r} parsed into a path segment yamlpath cannot resolve; if a "
            "search value contains punctuation, quote it inside the path, "
            'e.g. [name="Foo (bar)"], and escape a literal ( ) [ ] with a '
            "backslash".format(path)
        ) from exc


def near_miss_hint(processor, path, limit=3):
    """Name where a missing path's leaf key actually lives, if it lives anywhere.

    The reported failure mode (issue #19) is a *wrong parent*, not a new key:
    `shapeshifter.active_form` against a document holding
    `class_specifics.active_form`. "use --create" is the worst possible advice
    there - following it adds a duplicate key shadowing the real nested one -
    so the caller needs the real location named, on the first failed call,
    without falling back to grepping the file.

    Best effort by construction: this decorates an error that has already been
    decided, so any failure here returns "" rather than replacing a real
    refusal with a traceback.
    """
    try:
        leaf, suffix = _leaf_of(path)
        if not leaf:
            return ""
        known = _key_index(processor)
        candidates = _matches_for_leaf(known, leaf, suffix, path, limit)
        if not candidates:
            # The leaf itself is misspelled rather than misplaced, so an exact
            # match finds nothing: 'campaign_name' where the key is
            # 'campaign'. Fall back to the closest key names in the document
            # (issue #27). Second, because an exact hit is always the better
            # answer.
            candidates = _fuzzy_matches(known, leaf, suffix, path, limit)
        if not candidates:
            return ""
        if len(candidates) == 1:
            return " Did you mean {!r}?".format(candidates[0])
        return " Did you mean one of: {}?".format(
            ", ".join(repr(found) for found in candidates)
        )
    except Exception:  # noqa: BLE001 - a hint must never become the failure
        return ""


def _matches_for_leaf(known, leaf, suffix, path, limit):
    """Concrete paths whose last segment is exactly `leaf`."""
    return _paths_for_keys(known, [leaf], suffix, path, limit)


def _fuzzy_matches(known, leaf, suffix, path, limit):
    """Concrete paths whose last segment is a near spelling of `leaf`.

    The cutoff is deliberately strict: 'campaign_name' -> 'campaign' scores
    0.76 and is worth offering, 'xp_total' -> 'xp' scores 0.40 and is noise.
    """
    close = difflib.get_close_matches(leaf, list(known), n=limit, cutoff=0.7)
    return _paths_for_keys(known, close, suffix, path, limit)


def _spell_candidate(described):
    """Quote a candidate's last segment when it is not plain path syntax.

    The document-side index spells keys raw, so a key like `max hp` is stored
    as `stats.max hp` - which is not what the caller can type. The hint has to
    name usable syntax: `stats."max hp"`.
    """
    head, key, suffix = _split_last_segment(described)
    if not key or _PLAIN_LEAF_RE.match(key) or suffix:
        return described
    if '"' in key and "'" in key:  # no clean quoting; keep the raw spelling
        return described
    quote = "'" if '"' in key else '"'
    return "{}{}{}{}{}".format(head, "." if head else "", quote, key, quote)


def _paths_for_keys(known, keys, suffix, path, limit):
    candidates = []
    for key in keys:
        for described in known.get(key, ()):
            found = "{}{}".format(_spell_candidate(described), suffix)
            if (
                found != path
                and found not in candidates
                and not _is_sibling_record(path, found)
            ):
                candidates.append(found)
            if len(candidates) == limit:
                return candidates
    return candidates


def _is_sibling_record(path, candidate):
    """True when `candidate` is the same field on a *different* item of the
    same list, which is never what the caller meant (issue #33).

    `npcs[name=Sahl].disposition` failing because only Telchar has one must not
    suggest `npcs[0].disposition`: a caller following that hint writes Sahl's
    value onto Telchar - the wrong-record write the guards exist to prevent,
    arriving through the hint rather than around it. Suppressed here, the
    refusal falls through to the "parent exists, this would add a key to it"
    wording, which names --create and points at the right record.

    Deliberately narrower than reordering missing_write_message's branches,
    which is the other fix the issue offers: the parent of a plain typo
    (`hp.currnet`) also resolves, so ordering by that would suppress the
    same-parent suggestions issue #19 exists to give. Only a sibling *within
    one list* is refused, so a genuine wrong-parent hint across two different
    containers still gets through.
    """
    here, there = parent_of(path), parent_of(candidate)
    if here == there:
        return False
    here_list, there_list = _list_base(here), _list_base(there)
    return here_list is not None and here_list == there_list


def _list_base(path):
    """The list a `list[...]` element belongs to, or None if not an element."""
    if not path.endswith("]"):
        return None
    opened = path.rfind("[")
    return path[:opened] if opened > 0 else None


def document_entries(processor):
    """Every path in the document, mapped to the value at it.

    Walked directly rather than queried as `**`, because yamlpath's deep
    traversal yields only value-bearing leaves: an empty `debilities: []` is
    invisible to it. Those are exactly the paths that matter here - both for
    suggesting a key that exists but is empty (issue #27), and for answering
    "does this already exist?" about one.
    """
    found = {}

    def walk(node, prefix):
        if isinstance(node, dict):
            for key, value in node.items():
                here = "{}.{}".format(prefix, key) if prefix else str(key)
                found[here] = value
                walk(value, here)
        elif isinstance(node, list):
            for index, value in enumerate(node):
                here = "{}[{}]".format(prefix, index)
                found[here] = value
                walk(value, here)

    walk(getattr(processor, "data", None), "")
    return found


def document_paths(processor):
    """Every path the document contains, containers and empty ones included."""
    return set(document_entries(processor))


def _key_index(processor):
    """Map every key name in the document to the paths that spell it."""
    known = {}
    for path in document_entries(processor):
        _, key, _ = _split_last_segment(path)
        if key:
            known.setdefault(key, []).append(path)
    return known


#: A leaf key that can appear in a path unquoted, as-is.
_PLAIN_LEAF_RE = re.compile(r"^[\w-]+$")


def _unquote(key):
    """Strip one pair of surrounding quotes, or return the key unchanged."""
    if len(key) >= 2 and key[0] == key[-1] and key[0] in "\"'":
        return key[1:-1]
    return key


def _quoted_tail(text):
    """The (start, quote) of a trailing `"..."` / '...' key span, or None.

    The character before the opening quote has to be a separator; that is what
    keeps a search value inside a `[...]` suffix (where the brackets were
    already stripped, leaving `gear[name="two words"`) from being mistaken for
    a quoted key.
    """
    if len(text) < 2 or text[-1] not in "\"'":
        return None
    quote = text[-1]
    opened = text.rfind(quote, 0, len(text) - 1)
    if opened <= 0 or text[opened - 1] not in "./":
        return None
    return opened, quote


def _split_last_segment(path):
    """Split `path` into (everything before the last key, key, trailing suffix).

    `class_features.spells.prepared_spells[0]` ->
    ("class_features.spells", "prepared_spells", "[0]"). One splitter serves
    both callers below, so a near-miss hint and a parent lookup can never
    disagree about where the last segment starts.

    A quoted final key keeps its whole spelling, quotes included: the
    separator is the dot before the opening quote, never a dot inside the
    quotes, so `stats."a.b"` splits as ("stats", "\"a.b\"", "") and not at the
    dot the key itself contains.
    """
    head, suffix = path, ""
    while head.endswith("]"):
        opened = head.rfind("[")
        if opened <= 0:
            break
        suffix = head[opened:] + suffix
        head = head[:opened]
    quoted = _quoted_tail(head)
    if quoted is not None:
        opened, _ = quoted
        return head[:opened].rstrip("./"), head[opened:], suffix
    match = re.search(r"[./]", head[::-1])
    if match is None:
        return "", head, suffix
    cut = len(head) - match.start() - 1
    return head[:cut], head[cut + 1 :], suffix


def _leaf_of(path):
    """Split `path` into (leaf key, trailing suffix), or ("", "") if unusable.

    The leaf is what a deep search can look for and the suffix is what has to be
    re-attached to make a suggestion directly usable. A wildcard or search
    segment has no single leaf to search for, hence the reject test.

    A quoted leaf may hold spaces - quoting is what makes those legal path
    syntax (`stats."max hp"`), so its content is searched as-is, minus
    wildcard/search punctuation that would make any suggestion misleading.
    An unquoted leaf still has to be plain: `sheet.max hp` is ambiguous
    spelling, not a key named "max hp".

    Known limit: a quoted key containing a dot is extracted correctly here,
    but the document-side index spells keys raw (`section.a.b`), so the two
    never meet and such keys get no hint - silence, never a wrong one.
    """
    _, raw_leaf, suffix = _split_last_segment(path)
    if _PLAIN_LEAF_RE.match(raw_leaf):
        return raw_leaf, suffix
    leaf = _unquote(raw_leaf)
    if leaf == raw_leaf:  # was not quoted; non-plain unquoted stays rejected
        return "", ""
    if not leaf or any(ch in leaf for ch in "[]*"):
        return "", ""
    return leaf, suffix


def parent_of(path):
    """The path of the container `path` sits in, or "" when there is none.

    `a.b[0].c` -> `a.b[0]`, `a[0]` -> `a`, `top` -> "". Used to ask whether the
    thing a missing leaf would be added to is a container this batch just made
    (issue #28), so a wrong answer must fail closed: callers compare the
    resolved node by identity, never by this string.
    """
    head, key, suffix = _split_last_segment(path)
    if suffix and key:
        # A trailing index makes the keyed node itself the parent: the parent
        # of `list[0]` is `list`, not the mapping `list[0]` lives beside.
        return "{}{}{}".format(
            head + "." if head else "", key, suffix[: suffix.rfind("[")]
        )
    return head


def missing_write_message(processor, path):
    """The refusal text for a write to a path that is not there.

    One formatter for both of resolve_for_write's missing branches, and the
    place the --create advice is suppressed: when the leaf is named elsewhere,
    creating is almost certainly not what the caller wants (issue #19).
    """
    hint = near_miss_hint(processor, path)
    if hint:
        return (
            "{!r} does not exist.{}{} (use --create only if you intend to "
            "add a genuinely new key)".format(path, hint, whitespace_hint(path))
        )
    parent = parent_of(path)
    if parent and _resolves_to_one(processor, parent):
        # "use --create to add it" reads as though the parent were missing too.
        # It is not: only the leaf is new, which is a different mistake to look
        # for and a different thing to confirm before passing the flag.
        return (
            "{!r} does not exist, but {!r} does - this would add a new key "
            "to it (use --create){}".format(path, parent, whitespace_hint(path))
        )
    return "{!r} does not exist (use --create to add it){}".format(
        path, whitespace_hint(path)
    )


def _resolves_to_one(processor, path):
    """True when `path` matches exactly one node. Never raises."""
    try:
        return len(resolve(processor, path, mustexist=True)) == 1
    except Exception:  # noqa: BLE001 - a message detail must not become the error
        return False


def resolve_for_write(processor, path, allow_multi=False):
    """Resolve a path for mutation, enforcing the safety rules.

    Two rules, both absent from yamlpath itself:

    * A path matching several nodes is refused unless the caller opted in with
      --all. A wildcard or search that quietly rewrites twelve fields at once is
      the exact failure this tool exists to prevent.
    * A path matching nothing is an error. Creation is a separate, explicit
      opt-in (--create), so a typo'd path cannot invent a field.
    """
    try:
        matches = resolve(processor, path, mustexist=True)
    except PathError as exc:
        # yamlpath raises rather than returning empty for an unmatched path.
        # The caller has already checked the syntax, so this means "not found".
        raise PathError(missing_write_message(processor, path)) from exc
    if not matches:
        raise PathError(missing_write_message(processor, path))
    if len(matches) > 1 and not allow_multi:
        raise PathError(
            "{!r} matches {} nodes; pass --all to edit them all, or narrow the "
            "path (refusing to change several nodes by accident)".format(
                path, len(matches)
            )
        )
    return matches


def value_of(node_coords):
    """Return a match's plain value.

    Collector results (`(a)+(b)`) come back as a list of NodeCoords wrappers
    rather than a list of values, so printing .node directly would emit object
    reprs. unwrap_node_coords resolves that recursively.
    """
    return NodeCoords.unwrap_node_coords(node_coords.node)


def describe(node_coords, fallback):
    """Best-effort concrete path for a match, for use in output messages.

    A query like `stats.*.score` matches several nodes; reporting the resolved
    `stats.str.score` for each is far more useful than echoing the query.
    """
    resolved = getattr(node_coords, "path", None)
    if resolved is None:
        return fallback
    text = str(resolved)
    return text if text else fallback


def is_valid(path):
    """Report whether a string parses as a YAML Path at all."""
    return invalid_path_reason(path) is None


def invalid_path_reason(path):
    """Explain why `path` fails to parse, or return None if it is valid.

    Callers (especially LLM agents mid-session) often hit parse errors after
    context has drifted away from the path grammar. The message therefore
    includes yamlpath's own detail *and* re-primes the syntax that usually
    fixes the mistake, rather than only saying "not a valid YAML Path".
    """
    try:
        len(YAMLPath(_for_yamlpath(path)))
    except YAMLPathException as exc:
        return _format_invalid_path(path, exc)
    return None


def _format_invalid_path(path, exc):
    detail = str(exc).strip().rstrip(".")
    message = "{!r} is not a valid YAML Path ({})".format(path, detail)
    hint = _invalid_path_hint(detail)
    if hint:
        message = "{}{}".format(message, hint)
    return message


def _invalid_path_hint(detail):
    """Re-prime syntax for common parse failures. Returns '' when none fits."""
    # Keyless search like list[^"foo"] or list[="x"] - agents invent this when
    # they only remember [key=value] and try to match a scalar list item.
    if "missing search operand" in detail.lower():
        return (
            "; to match a scalar list item by its own value use '.' as the "
            'attribute: list[.%"mid"], list[.="exact"], list[.^"prefix"], '
            'list[.$"suffix"], list[.=~"re"]; for a list of maps use '
            "[key=value]"
        )

    return ""
