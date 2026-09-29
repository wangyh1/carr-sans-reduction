"""Tests for the top-level package namespace and its version contract."""

from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
import subprocess
import sys

import pytest

import sans_reduction


_SOURCE_DIRECTORY = Path(__file__).resolve().parents[1] / "src"


def _run_in_fresh_interpreter(statement: str) -> subprocess.CompletedProcess:
    """Run one statement in a new interpreter importing the source tree."""

    return subprocess.run(
        [sys.executable, "-c", statement],
        capture_output=True,
        check=True,
        text=True,
        cwd=str(_SOURCE_DIRECTORY),
    )


def test_version_is_a_non_empty_string():
    assert isinstance(sans_reduction.__version__, str)
    assert sans_reduction.__version__


def test_version_matches_the_installed_distribution_metadata():
    try:
        installed_version = version("carr-sans-reduction")
    except PackageNotFoundError:
        assert sans_reduction.__version__ == "0.0.0+unknown"
    else:
        assert sans_reduction.__version__ == installed_version


def test_every_declared_public_name_exists():
    assert sans_reduction.__all__ == ["__version__"]
    for name in sans_reduction.__all__:
        assert hasattr(sans_reduction, name), name


@pytest.mark.skipif(
    getattr(sys, "frozen", False),
    reason="the frozen build preloads third-party modules before this import",
)
def test_importing_the_namespace_does_not_load_heavy_submodules():
    completed = _run_in_fresh_interpreter(
        "import sys\n"
        "import sans_reduction\n"
        "assert sans_reduction.__version__\n"
        "loaded = [\n"
        "    name for name in sys.modules\n"
        "    if name.split('.')[0] in {'numpy', 'scipy', 'h5py', 'matplotlib',\n"
        "                              'yaml', 'PIL'}\n"
        "    or name.startswith('sans_reduction.')\n"
        "]\n"
        "print(','.join(sorted(loaded)))\n"
    )
    assert completed.stdout.strip() == ""
