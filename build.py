#!/usr/bin/env python3
"""Build the single-file distributions of yamledit.

Produces two artifacts from one staged tree:

    dist/yamledit.pyz   a stdlib zipapp; run with `python yamledit.pyz ...`
    dist/yamledit.py    a self-extracting single file that imports its
                        dependencies from an embedded archive, in memory

Both carry every dependency internally, so the target machine needs nothing but
a Python interpreter. That is the whole point: the intended consumer is an
ephemeral sandbox whose filesystem resets between runs, where a per-session
`pip install` is not an option.

Only the standard library is used here (plus pip, to fetch the wheels).
"""
import argparse
import base64
import shutil
import subprocess
import sys
import zipapp
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SRC = ROOT / "src"
DIST = ROOT / "dist"
STAGE = ROOT / "build" / "stage"
REQUIREMENTS = ROOT / "requirements.txt"

# Pruned from the staged tree: metadata, caches, type stubs, and yamlpath's
# seven console-script commands, none of which we expose.
# "bin"/"Scripts" hold the console-script wrappers pip generates, which on
# Windows are native .exe launchers - platform-specific binaries that have no
# business inside a bundle whose entire value is being platform-independent.
PRUNE_DIRS = {"__pycache__", "tests", "test", "bin", "Scripts"}
NATIVE_SUFFIXES = (".exe", ".so", ".pyd", ".dll", ".dylib")
PRUNE_SUFFIXES = (".dist-info", ".egg-info")
PRUNE_PACKAGE_PATHS = ("yamlpath/commands",)


def log(message):
    print("[build] {}".format(message))


def clean():
    for path in (STAGE, DIST):
        if path.exists():
            shutil.rmtree(path)
    STAGE.mkdir(parents=True)
    DIST.mkdir(parents=True)


def install_dependencies():
    """Fetch dependencies as pure-Python wheels into the staging tree.

    --only-binary=:all: is deliberate: it makes the build fail loudly if a
    dependency ever starts shipping a compiled wheel, rather than silently
    producing a bundle that only works on the machine that built it.
    """
    log("installing dependencies into {}".format(STAGE))
    subprocess.run(
        [sys.executable, "-m", "pip", "install", "--quiet",
         "--target", str(STAGE), "--only-binary=:all:",
         "-r", str(REQUIREMENTS)],
        check=True)


def copy_application():
    log("copying application sources")
    shutil.copytree(SRC / "yamledit", STAGE / "yamledit")


def prune():
    """Drop everything that would only add weight to the archive."""
    removed = 0
    for relative in PRUNE_PACKAGE_PATHS:
        target = STAGE / relative
        if target.exists():
            shutil.rmtree(target)
            removed += 1

    for path in sorted(STAGE.rglob("*"), key=lambda p: -len(p.parts)):
        if path.is_dir():
            if path.name in PRUNE_DIRS or path.name.endswith(PRUNE_SUFFIXES):
                shutil.rmtree(path, ignore_errors=True)
                removed += 1
        elif path.suffix in (".pyc", ".pyi") or path.name == "py.typed":
            path.unlink()
            removed += 1
    log("pruned {} paths".format(removed))


def materialize_namespace_packages():
    """Give PEP 420 namespace packages a real __init__.py.

    `ruamel` ships as a namespace package - there is no ruamel/__init__.py, only
    ruamel/yaml/. zipimport does not implement namespace packages, so a zipapp
    containing it would fail at `import ruamel.yaml` with a bare ImportError.
    Writing an empty __init__.py turns it into an ordinary package, which
    zipimport handles.

    This is the single most likely thing to break a rebuild after a dependency
    bump, which is why it is detected rather than hard-coded to `ruamel`.
    """
    created = []
    for directory in sorted(STAGE.rglob("*")):
        if not directory.is_dir() or directory.name in PRUNE_DIRS:
            continue
        if (directory / "__init__.py").exists():
            continue
        has_package_child = any(
            (child / "__init__.py").exists()
            for child in directory.iterdir() if child.is_dir())
        if has_package_child:
            (directory / "__init__.py").write_text("", encoding="utf-8")
            created.append(directory.relative_to(STAGE).as_posix())
    if created:
        log("materialized namespace package(s): {}".format(", ".join(created)))


def assert_pure_python():
    """Fail the build if any compiled binary made it into the staging tree.

    The bundles are only portable because every dependency is pure Python. A
    dependency bump that starts shipping a compiled wheel would otherwise
    produce an artifact that silently works on the build machine and nowhere
    else, which is exactly the failure that would be hardest to notice.
    """
    offenders = [
        path.relative_to(STAGE).as_posix()
        for path in STAGE.rglob("*")
        if path.is_file() and path.suffix.lower() in NATIVE_SUFFIXES
    ]
    if offenders:
        raise SystemExit(
            "refusing to build: native binaries in the staged tree, so the "
            "result would not be portable:\n  " + "\n  ".join(offenders))
    log("verified staged tree is pure Python")


#: zipapp's own generated entry point is `import yamledit.cli; yamledit.cli.main()`
#: - it throws the return value away, so the archive would always exit 0 and
#: every failure would look like a success to whatever is driving the tool.
#: Supplying our own __main__.py is the fix; create_archive() uses it when no
#: `main=` is given.
ARCHIVE_ENTRY_POINT = '''\
import sys

from yamledit.cli import main

sys.exit(main())
'''


def build_pyz():
    target = DIST / "yamledit.pyz"
    log("writing {}".format(target.name))
    (STAGE / "__main__.py").write_text(ARCHIVE_ENTRY_POINT, encoding="utf-8")
    # Source .py files are archived, never .pyc: bytecode is tied to one
    # interpreter's magic number, which would destroy the "runs on whatever
    # Python is present" property this bundle exists to provide.
    zipapp.create_archive(
        STAGE, target=target, compressed=True,
        interpreter="/usr/bin/env python3")
    return target


SELF_EXTRACTING_TEMPLATE = '''\
#!/usr/bin/env python3
"""yamledit - single-file distribution. Generated by build.py; do not edit.

Everything this tool needs is in the base64 archive at the bottom of this file.
It is read into memory and imported from there - nothing is unpacked to disk, so
this works on a read-only filesystem and leaves nothing behind.

Run it exactly like any script:  python yamledit.py FILE PATH VALUE
"""
import base64
import importlib.abc
import importlib.util
import io
import sys
import zipfile


class _ArchiveLoader(importlib.abc.Loader):
    def __init__(self, archive, path):
        self._archive = archive
        self._path = path

    def create_module(self, spec):
        return None

    def exec_module(self, module):
        source = self._archive.read(self._path)
        code = compile(source, "<yamledit>/" + self._path, "exec")
        exec(code, module.__dict__)

    def get_source(self, fullname):
        return self._archive.read(self._path).decode("utf-8")


class _ArchiveFinder(importlib.abc.MetaPathFinder):
    """Import modules straight out of the embedded zip, held in memory."""

    def __init__(self, archive):
        self._archive = archive
        self._names = set(archive.namelist())

    def find_spec(self, fullname, path=None, target=None):
        base = fullname.replace(".", "/")
        package_init = base + "/__init__.py"
        module_file = base + ".py"

        if package_init in self._names:
            spec = importlib.util.spec_from_loader(
                fullname, _ArchiveLoader(self._archive, package_init),
                is_package=True)
            spec.submodule_search_locations = [base]
            return spec
        if module_file in self._names:
            return importlib.util.spec_from_loader(
                fullname, _ArchiveLoader(self._archive, module_file))
        return None


def _bootstrap():
    payload = base64.b64decode(_ARCHIVE)
    archive = zipfile.ZipFile(io.BytesIO(payload))
    sys.meta_path.insert(0, _ArchiveFinder(archive))


# The payload is defined before it is used, so it has to sit above the entry
# point rather than at the tidier end of the file.
_ARCHIVE = """\\
{payload}"""


if __name__ == "__main__":
    _bootstrap()
    from yamledit.cli import main
    sys.exit(main())
'''


def build_self_extracting(pyz_path):
    target = DIST / "yamledit.py"
    log("writing {}".format(target.name))
    payload = base64.b64encode(pyz_path.read_bytes()).decode("ascii")
    wrapped = "\n".join(payload[i:i + 76] for i in range(0, len(payload), 76))
    target.write_text(
        SELF_EXTRACTING_TEMPLATE.format(payload=wrapped), encoding="utf-8")
    return target


def verify(artifact):
    """Run each artifact once so a broken build fails here, not downstream."""
    result = subprocess.run(
        [sys.executable, str(artifact), "--help"],
        capture_output=True, text=True)
    if result.returncode != 0:
        raise SystemExit(
            "verification failed for {}:\n{}".format(artifact, result.stderr))
    log("verified {} ({:.0f} KB)".format(
        artifact.name, artifact.stat().st_size / 1024))


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--keep-stage", action="store_true",
                        help="leave build/stage in place for inspection")
    args = parser.parse_args()

    clean()
    install_dependencies()
    copy_application()
    prune()
    materialize_namespace_packages()
    assert_pure_python()

    pyz = build_pyz()
    script = build_self_extracting(pyz)

    verify(pyz)
    verify(script)

    if not args.keep_stage:
        shutil.rmtree(STAGE.parent, ignore_errors=True)

    log("done -> {} and {}".format(pyz, script))
    return 0


if __name__ == "__main__":
    sys.exit(main())
