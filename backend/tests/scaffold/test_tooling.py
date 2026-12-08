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


@pytest.mark.parametrize("target", ["db-migrate", "db-test-migrations", "eval-smoke", "ios-test"])
def test_unimplemented_commands_fail_with_actionable_message(target: str) -> None:
    result = subprocess.run(["make", target], cwd=ROOT, capture_output=True, text=True)
    assert result.returncode != 0
    assert "not implemented" in result.stderr
    assert "docs/DEVELOPMENT.md" in result.stderr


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
