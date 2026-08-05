"""Path resolution, delegated to yamlpath, plus the write-safety rules it lacks.

yamlpath gives us the entire YAML Path grammar for free - all eight segment types
(keys, indices, `*`, `**`, searches, search keywords, collectors, anchors), the
nine search operators with `!` negation, slices, negative indices, dot and slash
notation, escaping and quoted keys. What it does not give us is any notion of a
mutation being *unsafe*, because it is a general-purpose query engine. That part
lives here.
"""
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


def resolve(processor, path, mustexist=True):
    """Return the NodeCoords matching `path`.

    Each NodeCoords carries .node (the value), .parent (the containing map or
    sequence) and .parentref (the key or index within it), which is exactly the
    (container, key) pair a write needs - so we never re-walk the tree ourselves.
    """
    try:
        return list(processor.get_nodes(path, mustexist=mustexist))
    except YAMLPathException as exc:
        raise PathError(str(exc)) from exc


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
        raise PathError(
            "{!r} does not exist (use --create to add it)".format(path)) from exc
    if not matches:
        raise PathError(
            "{!r} does not exist (use --create to add it)".format(path))
    if len(matches) > 1 and not allow_multi:
        raise PathError(
            "{!r} matches {} nodes; pass --all to edit them all, or narrow the "
            "path (refusing to change several nodes by accident)".format(
                path, len(matches)))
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
    try:
        len(YAMLPath(path))
        return True
    except YAMLPathException:
        return False
