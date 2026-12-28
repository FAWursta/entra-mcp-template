"""The setup command, run on a copy of the template. The command deletes this file."""

import shutil
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

ROOT = Path(__file__).parent.parent
NOT_COPIED = [".git", ".venv", ".env", ".adk", "__pycache__", ".pytest_cache", ".ruff_cache"]


@pytest.fixture
def copy(tmp_path) -> Path:
    return shutil.copytree(
        ROOT, tmp_path / "copy", ignore=shutil.ignore_patterns(*NOT_COPIED), symlinks=True
    )


def run(copy: Path, *arguments: str) -> subprocess.CompletedProcess[str]:
    command = [sys.executable, "scripts/new_server.py", *arguments]
    return subprocess.run(command, cwd=copy, capture_output=True, text=True, timeout=30)


def test_the_new_name_is_everywhere(copy):
    description = 'Reads "open" orders \\ as the signed-in user'
    result = run(copy, "sap-mcp", "--description", description)
    assert result.returncode == 0, result.stderr

    files = [path for path in copy.rglob("*") if path.is_file()]
    for path in files:
        text = path.read_text(errors="replace")
        assert "entra-mcp" not in text and "entra_mcp" not in text, path
        if path.suffix == ".py":
            compile(text, path, "exec")
    assert (copy / "src/sap_mcp/tools.py").is_file()
    assert not (copy / "src/entra_mcp").exists()

    project = tomllib.loads((copy / "pyproject.toml").read_text())["project"]
    assert project["name"] == "sap-mcp"
    assert project["description"] == description
    assert project["scripts"] == {"sap-mcp": "sap_mcp.__main__:main"}
    assert (copy / "README.md").read_text().startswith(f"# sap-mcp\n\n{description}\n")
    assert "GCP_SERVICE_ACCOUNT=sap-mcp@" in (copy / ".env").read_text()
    assert not (copy / "scripts/new_server.py").exists()


@pytest.mark.parametrize("name", ["sap", "SAP-MCP", "sap_mcp", "sap--mcp", "requests", "x" * 31])
def test_bad_names_change_nothing(copy, name):
    assert run(copy, name).returncode != 0
    assert (copy / "src/entra_mcp").is_dir()
    assert not (copy / ".env").exists()


def test_a_copy_that_is_in_use_is_left_alone(copy):
    (copy / ".env").write_text("ENTRA_TENANT_ID=real")
    result = run(copy, "sap-mcp")
    assert "in use" in result.stderr
    assert (copy / "src/entra_mcp").is_dir()
