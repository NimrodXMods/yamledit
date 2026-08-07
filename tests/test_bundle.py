"""Checks against the built artifacts in dist/.

Skipped when dist/ is empty, so `pytest` works on a fresh clone. Run `python
build.py` first to exercise these.
"""
import json
import os
import shutil
import subprocess
import sys
import zipfile

import pytest

from conftest import REPO_ROOT, TEMPLATES

DIST = REPO_ROOT / "dist"
PYZ = DIST / "yamledit.pyz"
SCRIPT = DIST / "yamledit.py"

pytestmark = pytest.mark.skipif(
    not PYZ.exists() or not SCRIPT.exists(),
    reason="no build artifacts; run `python build.py` first")

ARTIFACTS = [pytest.param(PYZ, id="pyz"), pytest.param(SCRIPT, id="self-extracting")]

NATIVE_SUFFIXES = (".exe", ".so", ".pyd", ".dll", ".dylib")


def invoke(artifact, *args, script=""):
    """Run a built artifact with the operation script on real piped stdin."""
    return subprocess.run(
        [sys.executable, str(artifact)] + [str(a) for a in args],
        input=script, capture_output=True, text=True)


@pytest.mark.parametrize("artifact", ARTIFACTS)
def test_artifact_runs(artifact):
    assert invoke(artifact, "--help").returncode == 0


@pytest.mark.parametrize("artifact", ARTIFACTS)
def test_artifact_serves_the_llm_reference(artifact):
    """Skills point LLMs at this, so it has to work from the shipped file."""
    result = invoke(artifact, "--help-llm")
    assert result.returncode == 0
    assert "PREFER ONE CALL" in result.stdout


@pytest.mark.parametrize("artifact", ARTIFACTS)
def test_artifact_edits_a_document(artifact, tmp_path):
    target = tmp_path / "c.yaml"
    shutil.copy(TEMPLATES / "character_template.yaml", target)

    result = invoke(artifact, target, script="xp -> +3\nhp.current -> 12\n")
    assert result.returncode == 0, result.stderr
    assert "xp  0 -> 3" in result.stdout

    text = target.read_text(encoding="utf-8")
    assert "xp: 3" in text
    assert "# Template character sheet." in text  # comments still survive


def test_both_artifacts_agree(tmp_path):
    """The two builds come from one staged tree and must behave identically."""
    outputs = []
    for artifact in (PYZ, SCRIPT):
        target = tmp_path / "{}.yaml".format(artifact.suffix.strip("."))
        shutil.copy(TEMPLATES / "character_template.yaml", target)
        invoke(artifact, target,
               script="hp.max -> 20\nxp -> +3\ngear -> +torch\n")
        outputs.append(target.read_text(encoding="utf-8"))
    assert outputs[0] == outputs[1]


@pytest.mark.parametrize("artifact", ARTIFACTS)
def test_failure_exits_nonzero(artifact, tmp_path):
    """A caller detects failure by exit code, so it has to be right.

    zipapp's own generated entry point calls main() and discards the result,
    which silently made every .pyz failure look like a success.
    """
    target = tmp_path / "c.yaml"
    shutil.copy(TEMPLATES / "character_template.yaml", target)
    assert invoke(artifact, target, script="no.such.path -> 1\n").returncode == 1


@pytest.mark.parametrize("artifact", ARTIFACTS)
def test_success_exits_zero(artifact, tmp_path):
    target = tmp_path / "c.yaml"
    shutil.copy(TEMPLATES / "character_template.yaml", target)
    assert invoke(artifact, target, script="xp -> +1\n").returncode == 0


@pytest.mark.parametrize("artifact", ARTIFACTS)
def test_config_is_found_beside_the_artifact(artifact, tmp_path):
    """The only real check that artifact-adjacent config discovery works.

    Locating "next to the script" differs between the two builds: in the .pyz,
    __file__ is `.../yamledit.pyz/yamledit/config.py`, and in the
    self-extracting build it is a synthetic path that does not exist on disk.
    Copy the artifact somewhere fresh, drop a config beside it, and see whether
    the hook actually fires.
    """
    copied = tmp_path / artifact.name
    shutil.copy(artifact, copied)

    document = tmp_path / "c.yaml"
    shutil.copy(TEMPLATES / "character_template.yaml", document)

    (tmp_path / "yamledit.yaml").write_text(
        "hook:\n  command: [{}, -c, {}]\n".format(
            json.dumps(sys.executable),
            json.dumps("import sys; open(sys.argv[1] + '.ran', 'w').write('x')")),
        encoding="utf-8")

    environment = dict(os.environ)
    for name in ("YAMLEDIT_CONFIG", "YAMLEDIT_NO_CONFIG", "YAMLEDIT_NO_HOOK",
                 "YAMLEDIT_HOOK"):
        environment.pop(name, None)

    result = subprocess.run(
        [sys.executable, str(copied), str(document)],
        input="xp -> +1\n",
        capture_output=True, text=True, env=environment, cwd=str(tmp_path))

    assert result.returncode == 0, result.stderr
    assert (tmp_path / "c.yaml.ran").exists(), (
        "config beside {} was not discovered".format(artifact.name))


def test_bundle_contains_no_native_binaries():
    """The bundles are portable only because everything inside is pure Python."""
    offenders = [
        name for name in zipfile.ZipFile(PYZ).namelist()
        if name.lower().endswith(NATIVE_SUFFIXES)
    ]
    assert offenders == []


def test_bundle_ships_sources_not_bytecode():
    """.pyc is tied to one interpreter's magic number and would not port."""
    names = zipfile.ZipFile(PYZ).namelist()
    assert not [n for n in names if n.endswith(".pyc")]
    assert any(n.endswith(".py") for n in names)


def test_bundle_carries_its_dependencies():
    names = zipfile.ZipFile(PYZ).namelist()
    for expected in ("yamlpath/", "ruamel/yaml/", "fastjsonschema/",
                     "yamledit/cli.py"):
        assert any(n.startswith(expected) for n in names), expected


def test_ruamel_namespace_package_was_materialized():
    """zipimport cannot load PEP 420 namespace packages; ruamel ships as one."""
    assert "ruamel/__init__.py" in zipfile.ZipFile(PYZ).namelist()
