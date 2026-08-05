"""The version is part of the contract: it identifies a copied bundle."""
import re

import yamledit
from yamledit import help_llm

SEMVER = re.compile(r"^\d+\.\d+\.\d+$")


def test_version_is_semver():
    assert SEMVER.match(yamledit.__version__)


def test_version_flag_prints_it(run, capsys):
    """Must work with no FILE argument, like --help-llm."""
    assert run("--version") == 0
    assert capsys.readouterr().out.strip() == "yamledit {}".format(
        yamledit.__version__)


def test_llm_reference_reports_the_same_version():
    assert yamledit.__version__ in help_llm.render().splitlines()[0]
