import shutil
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "src"))

TEMPLATES = REPO_ROOT / "example_assets" / "yaml_templates"
EXAMPLE_SCHEMAS = REPO_ROOT / "example_assets" / "schemas"
TEST_SCHEMAS = Path(__file__).resolve().parent / "schemas"


@pytest.fixture
def character(tmp_path):
    """A throwaway copy of the character template."""
    target = tmp_path / "character.yaml"
    shutil.copy(TEMPLATES / "character_template.yaml", target)
    return target


@pytest.fixture
def gmsecret(tmp_path):
    target = tmp_path / "gmsecret.yaml"
    shutil.copy(TEMPLATES / "gmsecret_template.yaml", target)
    return target


@pytest.fixture
def run():
    """Invoke the CLI in-process and capture its exit code."""
    from yamledit.cli import main

    def _run(*argv):
        return main([str(arg) for arg in argv])

    return _run
