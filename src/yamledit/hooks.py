"""Run a configured command after a successful write.

The tool's own job ends at the write; a hook is how a deployment reacts to one -
regenerating an HTML view of the file, for instance - without the caller having
to remember to trigger it.

Deliberate constraints, each earning its place:

* Fires only after a write actually happened. Not on --get, not on --dry-run,
  not on a failed batch, and once per invocation rather than once per edit.
* Never `shell=True`. The command is a list, so there is no quoting minefield
  and no injection surface.
* A failing hook never changes yamledit's exit code. The write already
  succeeded; reporting failure would tell the model its edit did not land and
  invite a retry that corrupts state. Warn instead.
* A recursion guard, because a hook that calls yamledit would otherwise
  re-trigger itself forever.
"""

import json
import os
import shlex
import subprocess
import sys

from yamledit import __version__
from yamledit.config import DEFAULT_HOOK_TIMEOUT, ENV_NO_HOOK

ENV_HOOK = "YAMLEDIT_HOOK"
ENV_FILE = "YAMLEDIT_FILE"
ENV_PATHS = "YAMLEDIT_PATHS"
ENV_VERSION = "YAMLEDIT_VERSION"

#: Enough of a failing hook's stderr to diagnose it, without flooding an LLM's
#: context with a full traceback.
STDERR_EXCERPT = 500


def should_run(config, env=None):
    """Whether a hook is configured, enabled, and not already inside one."""
    env = os.environ if env is None else env
    if env.get(ENV_NO_HOOK):
        return False
    if env.get(ENV_HOOK):
        # Already running inside a hook: this invocation is the hook itself (or
        # something it called), so firing again would recurse without end.
        return False
    hook = config.hook
    if not hook.get("command"):
        return False
    return bool(hook.get("enabled", True))


def build_command(config, file_path):
    """Resolve the configured command and append the edited file's path."""
    command = config.hook["command"]
    if isinstance(command, str):
        command = shlex.split(command)
    else:
        command = [str(part) for part in command]
    if not command:
        return None

    # The executable, if given as a relative path, belongs to the config's
    # directory rather than to whatever the current working directory happens
    # to be - a skill's CWD is arbitrary.
    command = list(command)
    for index, part in enumerate(command[:2]):
        candidate = config.directory / part
        if candidate.exists():
            command[index] = str(candidate)

    command.append(str(file_path))
    return command


def run(config, file_path, payload):
    """Execute the hook. Returns a result dict, or None if none was run.

    `payload` is the same object --json prints: deltas only, never the file's
    contents. Passing it on stdin means --json doubles as a way to preview
    exactly what a hook will receive.
    """
    command = build_command(config, file_path)
    if not command:
        return None

    timeout = config.hook.get("timeout", DEFAULT_HOOK_TIMEOUT)
    timeout = None if not timeout else float(timeout)

    environment = dict(os.environ)
    environment[ENV_HOOK] = "1"
    environment[ENV_FILE] = str(os.path.abspath(file_path))
    # Reads and `??` listings are excluded: this variable names what changed,
    # and a hook that rebuilds a rendered view would otherwise refresh on
    # paths nothing touched.
    environment[ENV_PATHS] = "\n".join(
        record["path"]
        for record in payload.get("records", [])
        if record["op"] not in ("read", "paths")
    )
    environment[ENV_VERSION] = __version__

    result = {"command": command, "returncode": None, "timed_out": False, "stderr": ""}
    try:
        completed = subprocess.run(
            command,
            input=json.dumps(payload, default=str),
            text=True,
            capture_output=True,
            timeout=timeout,
            env=environment,
        )
    except FileNotFoundError:
        result["error"] = "hook command not found: {}".format(command[0])
        return result
    except subprocess.TimeoutExpired:
        result["timed_out"] = True
        return result
    except BrokenPipeError:
        # The hook exited without reading stdin, which is entirely legitimate.
        result["returncode"] = 0
        return result
    except OSError as exc:
        result["error"] = "could not run hook: {}".format(exc)
        return result

    result["returncode"] = completed.returncode
    result["stderr"] = (completed.stderr or "")[:STDERR_EXCERPT]
    return result


def warn(result):
    """Report a hook problem on stderr without failing the invocation."""
    if result is None:
        return
    if result.get("error"):
        print("WARNING: {}".format(result["error"]), file=sys.stderr)
        return
    if result.get("timed_out"):
        print(
            "WARNING: hook timed out and was killed: {}".format(
                " ".join(result["command"])
            ),
            file=sys.stderr,
        )
        return
    if result.get("returncode"):
        message = "WARNING: hook exited {}: {}".format(
            result["returncode"], " ".join(result["command"])
        )
        if result.get("stderr"):
            message += "\n  {}".format(result["stderr"].strip())
        print(message, file=sys.stderr)
