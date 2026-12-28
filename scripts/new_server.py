# /// script
# requires-python = ">=3.12"
# dependencies = []
# ///
"""Turn a fresh copy of the template into a new MCP server. Run this once per copy.

uv run scripts/new_server.py sap-mcp --description "Reads SAP orders as the signed-in user"

It puts the new name everywhere, starts a .env file and a README, and then deletes itself.
"""

import argparse
import json
import keyword
import os
import re
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OLD_NAME, OLD_PACKAGE = "entra-mcp", "entra_mcp"
SKIP_FOLDERS = {".git", ".venv", ".adk", "__pycache__", ".pytest_cache", ".ruff_cache"}
TEMPLATE_ONLY = ["scripts/new_server.py", "scripts/server-readme.md", "tests/test_new_server.py"]


def problem_with(name: str) -> str | None:
    # The service account gets the same name, and Google allows 6 to 30 characters there.
    if not re.fullmatch(r"[a-z][a-z0-9]*(-[a-z0-9]+)*", name) or not 6 <= len(name) <= 30:
        return "use 6 to 30 lowercase letters, digits and single hyphens, starting with a letter"
    package = name.replace("-", "_")
    lock = tomllib.loads((ROOT / "uv.lock").read_text())
    dependencies = {entry["name"].replace("-", "_") for entry in lock["package"]} - {OLD_PACKAGE}
    if package in dependencies | set(sys.stdlib_module_names) or keyword.iskeyword(package):
        return f"{package} is already the name of a Python package that this server uses"
    return None


def text_files() -> list[Path]:
    found = []
    for folder, subfolders, names in os.walk(ROOT):
        subfolders[:] = [name for name in subfolders if name not in SKIP_FOLDERS]
        found += [Path(folder) / name for name in names]
    return found


def main() -> None:
    parser = argparse.ArgumentParser(description="Turn this copy of the template into a server.")
    parser.add_argument("name", nargs="?", help="such as sap-mcp")
    parser.add_argument("--description", help="one sentence about what the server does")
    args = parser.parse_args()

    if not (ROOT / "src" / OLD_PACKAGE).is_dir():
        sys.exit("error: this copy already has its own name")
    if (ROOT / ".env").exists():
        sys.exit("error: this copy has a .env file, so it is in use. Run this in a fresh copy.")

    name = args.name or input("Name of the new server, such as sap-mcp: ").strip()
    if problem := problem_with(name):
        sys.exit(f"error: {name!r} won't work: {problem}")
    description = args.description or f"{name}: an MCP server protected by Microsoft Entra ID"
    package = name.replace("-", "_")

    (ROOT / "scripts/server-readme.md").replace(ROOT / "README.md")
    for path in TEMPLATE_ONLY:
        (ROOT / path).unlink(missing_ok=True)
    for path in text_files():
        try:
            before = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        after = before.replace(OLD_NAME, name).replace(OLD_PACKAGE, package)
        if path == ROOT / "README.md":
            after = after.replace("DESCRIPTION", description)
        if path == ROOT / "pyproject.toml":
            lines = after.splitlines(keepends=True)
            index = next(i for i, line in enumerate(lines) if line.startswith("description = "))
            lines[index] = f"description = {json.dumps(description, ensure_ascii=False)}\n"
            after = "".join(lines)
        if after != before:
            path.write_text(after, encoding="utf-8")
    (ROOT / "src" / OLD_PACKAGE).rename(ROOT / "src" / package)
    (ROOT / ".env").write_text((ROOT / ".env.example").read_text())

    print(f"{name} is ready. Next, follow docs/new-server.md from step 2.")


if __name__ == "__main__":
    main()
