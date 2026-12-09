"""Exercise tooling contracts; these are not backend feature or RLS tests."""

import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
pytestmark = pytest.mark.scaffold


def test_backend_is_installed_outside_repository(tmp_path: Path) -> None:
    result = subprocess.run(
        [
            sys.executable,
            "-I",
            "-c",
            "import app; from importlib.metadata import version; print(version('forma-backend'))",
        ],
        cwd=tmp_path,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "0.0.0"


@pytest.mark.parametrize("target", ["eval-smoke", "ios-test"])
def test_unimplemented_commands_fail_with_actionable_message(target: str) -> None:
    result = subprocess.run(["make", target], cwd=ROOT, capture_output=True, text=True)
    assert result.returncode != 0
    assert "not implemented" in result.stderr
    assert "docs/DEVELOPMENT.md" in result.stderr


@pytest.mark.parametrize(
    "target",
    ["db-up", "db-down", "db-reset", "db-migrate", "db-roles", "db-test-migrations", "schema-sql"],
)
def test_database_commands_are_real(target: str) -> None:
    result = subprocess.run(
        ["make", "-n", target], cwd=ROOT, capture_output=True, text=True, check=True
    )
    assert "not implemented" not in result.stdout + result.stderr
    assert "exit 2" not in result.stdout


def test_migration_sql_matches_schema_doc() -> None:
    result = subprocess.run(
        [sys.executable, str(ROOT / "scripts/extract_schema_sql.py"), "--check"],
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr


_TWO_MIGRATION_DOC = (
    "# x\n\n```sql\nCREATE TABLE a (id int);\n```\n\n"
    "```sql\n-- migration: 0002_more\nCREATE TABLE b (id int);\n```\n\n"
    "```sql\nCREATE TABLE c (id int);\n```\n"
)


def _extract(*args: str) -> subprocess.CompletedProcess[str]:
    script = str(ROOT / "scripts/extract_schema_sql.py")
    return subprocess.run([sys.executable, script, *args], capture_output=True, text=True)


def test_schema_blocks_are_grouped_by_migration_tag(tmp_path: Path) -> None:
    doc = tmp_path / "schema.md"
    doc.write_text(_TWO_MIGRATION_DOC, encoding="utf-8")
    out = tmp_path / "sql"
    assert _extract("--doc", str(doc), "--output-dir", str(out)).returncode == 0
    first = (out / "0001_initial.sql").read_text(encoding="utf-8")
    second = (out / "0002_more.sql").read_text(encoding="utf-8")
    assert "TABLE a" in first and "TABLE c" in first and "TABLE b" not in first
    assert "TABLE b" in second and "TABLE a" not in second
    assert _extract("--check", "--doc", str(doc), "--output-dir", str(out)).returncode == 0


@pytest.mark.parametrize("damage", ["edit", "delete", "extra"])
def test_schema_drift_is_detected(tmp_path: Path, damage: str) -> None:
    doc = tmp_path / "schema.md"
    doc.write_text(_TWO_MIGRATION_DOC, encoding="utf-8")
    out = tmp_path / "sql"
    _extract("--doc", str(doc), "--output-dir", str(out))
    if damage == "edit":
        (out / "0002_more.sql").write_text("-- stale\n", encoding="utf-8")
    elif damage == "delete":
        (out / "0002_more.sql").unlink()
    else:
        (out / "0003_orphan.sql").write_text("-- not in doc\n", encoding="utf-8")
    result = _extract("--check", "--doc", str(doc), "--output-dir", str(out))
    assert result.returncode == 1
    assert "out of date" in result.stderr


@pytest.mark.parametrize(
    ("licence", "expected"),
    [
        ("MIT License", 0),
        ("GNU General Public License v3 (GPLv3)", 1),
        ("AGPL-3.0-only", 1),
        ("UNKNOWN", 1),
        ("MIT; GPL-3.0-only", 1),
    ],
)
def test_licence_policy_rejects_unapproved_inventory(
    tmp_path: Path,
    licence: str,
    expected: int,
) -> None:
    inventory = tmp_path / "inventory.json"
    inventory.write_text(json.dumps([{"Name": "synthetic-package", "License": licence}]))
    result = subprocess.run(
        [
            sys.executable,
            str(ROOT / "scripts/check_licences.py"),
            "--inventory",
            str(inventory),
            "--asset-root",
            str(tmp_path / "assets"),
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )
    assert result.returncode == expected, result.stdout + result.stderr
    assert "synthetic-package" in result.stdout + result.stderr or expected == 0


def test_asset_import_is_blocked_until_provenance_gate_exists(tmp_path: Path) -> None:
    inventory = tmp_path / "inventory.json"
    inventory.write_text('[{"Name": "synthetic-package", "License": "MIT License"}]')
    assets = tmp_path / "assets"
    assets.mkdir()
    (assets / "unlicensed.svg").write_text("<svg/>")
    result = subprocess.run(
        [
            sys.executable,
            str(ROOT / "scripts/check_licences.py"),
            "--inventory",
            str(inventory),
            "--asset-root",
            str(assets),
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 1
    assert "asset_licenses" in result.stderr


@pytest.mark.parametrize(
    ("relative", "content", "reason"),
    [
        ("backend/app/vendor.py", "# SPDX-License-Identifier: AGPL-3.0-only\n", "GPL"),
        ("voice-service/COPYING", "GNU GENERAL PUBLIC LICENSE Version 3", "GPL"),
        ("ios-app/App/Assets.xcassets/exercise.imageset/exercise.png", "synthetic", "asset"),
        ("datasets/photo.jpg", "synthetic", "asset"),
        ("exercise-assets/licensed_2d/.gitkeep", "not an empty placeholder", "asset"),
    ],
)
def test_repository_licence_gate_rejects_forbidden_imports(
    tmp_path: Path,
    relative: str,
    content: str,
    reason: str,
) -> None:
    source = tmp_path / "repo"
    source.mkdir()
    subprocess.run(["git", "init", "-q", str(source)], check=True)
    file = source / relative
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text(content)
    subprocess.run(["git", "-C", str(source), "add", "."], check=True)
    inventory = tmp_path / "inventory.json"
    inventory.write_text('[{"Name": "synthetic-package", "License": "MIT License"}]')
    result = subprocess.run(
        [
            sys.executable,
            str(ROOT / "scripts/check_licences.py"),
            "--inventory",
            str(inventory),
            "--source-root",
            str(source),
            "--asset-root",
            str(source / "exercise-assets"),
        ],
        capture_output=True,
        text=True,
    )
    assert result.returncode == 1, result.stdout + result.stderr
    assert reason in result.stderr
