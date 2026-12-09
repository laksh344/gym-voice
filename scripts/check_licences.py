"""Fail closed on unreviewed Python metadata; block assets until provenance exists."""

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PROPRIETARY_ROOTS = {
    "backend",
    "ios-app",
    "voice-service",
    "food-intelligence",
    "body-intelligence",
    "scripts",
    "infrastructure",
}
MEDIA_SUFFIXES = {
    ".png",
    ".jpg",
    ".jpeg",
    ".gif",
    ".webp",
    ".svg",
    ".heic",
    ".avif",
    ".pdf",
    ".mp3",
    ".wav",
    ".m4a",
    ".mp4",
    ".mov",
    ".usdz",
    ".glb",
    ".obj",
    ".zip",
}


def repository_errors(root: Path) -> list[str]:
    """Check explicit declarations and imports, not the origin of unmarked code."""
    names = subprocess.check_output(
        ["git", "-C", str(root), "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
        text=True,
    ).split("\0")
    errors = []
    for name in sorted(set(names) - {""}):
        path = root / name
        parts = Path(name).parts
        product = parts[0] in PROPRIETARY_ROOTS
        data = parts[0] in {"datasets", "exercise-assets"}
        if not (product or data or path.name.upper().startswith(("LICENSE", "COPYING"))):
            continue
        if path.is_symlink():
            errors.append(f"{name}: source/asset symlinks require review")
            continue
        if not path.exists():  # A tracked deletion is not an imported file.
            continue
        if path.suffix.lower() in MEDIA_SUFFIXES:
            errors.append(f"{name}: asset imports require asset_licenses provenance")
            continue
        if data:
            placeholder = path.name == ".gitkeep" and path.stat().st_size == 0
            manifest = path.suffix == ".json" and (
                "license_manifests" in parts or path.name.endswith(".manifest.json")
            )
            if manifest:
                if not isinstance(json.loads(path.read_text()), dict):
                    errors.append(f"{name}: a manifest must be a JSON object")
            elif not placeholder and path.name != "README.md":
                errors.append(f"{name}: asset/data imports are unavailable; manifests only")
        if product and "tests" not in parts or path.name.upper().startswith(("LICENSE", "COPYING")):
            content = path.read_text(errors="replace")
            spdx = re.findall(
                r"(?m)^\s*(?:(?:#|//|/\*+|\*|<!--)\s*)?SPDX-License-Identifier:\s*(.+)$",
                content,
            )
            if any("gpl" in licence.lower() for licence in spdx) or re.search(
                r"\bGNU\s+(?:AFFERO\s+)?GENERAL\s+PUBLIC\s+LICENSE\b",
                content,
                re.I,
            ):
                errors.append(f"{name}: forbidden GPL/AGPL source or licence notice")
    return errors


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--inventory", type=Path, help="Read a pip-licenses JSON inventory")
    parser.add_argument("--source-root", type=Path, default=ROOT)
    parser.add_argument("--asset-root", type=Path, default=ROOT / "exercise-assets")
    args = parser.parse_args()
    try:
        raw = (
            args.inventory.read_text()
            if args.inventory
            else subprocess.check_output(
                [
                    sys.executable,
                    "-m",
                    "piplicenses",
                    "--format=json",
                    "--with-system",
                    "--ignore-packages",
                    "forma-backend",
                ],
                text=True,
            )
        )
        inventory = json.loads(raw)
        allowed = json.loads((ROOT / "security/licence-policy.json").read_text())[
            "allowed_python_licences"
        ]
        if not isinstance(inventory, list) or not inventory:
            raise ValueError("dependency inventory is empty or malformed")
        errors = []
        for package in inventory:
            name, licence = package["Name"], package["License"]
            if not isinstance(name, str) or not isinstance(licence, str):
                raise ValueError("dependency names and licences must be strings")
            if "gpl" in licence.lower() or "general public" in licence.lower():
                errors.append(f"{name}: forbidden licence {licence}")
            elif licence not in allowed:
                errors.append(f"{name}: unreviewed licence {licence}")
        errors.extend(repository_errors(args.source_root))
        for path in args.asset_root.rglob("*"):
            placeholder = path.name == ".gitkeep" and path.stat().st_size == 0
            manifest = path.suffix == ".json" and "license_manifests" in path.parts
            if path.is_symlink() or (
                path.is_file() and not placeholder and not manifest and path.name != "README.md"
            ):
                errors.append(
                    f"{path.name}: asset imports require provenance validation and "
                    "asset_licenses persistence, which are not implemented"
                )
        if errors:
            print("Licence check failed:\n" + "\n".join(errors), file=sys.stderr)
            return 1
        print(
            f"Licence check passed: {len(inventory)} Python dependencies; "
            "source notices and asset import gate passed."
        )
        return 0
    except (OSError, ValueError, KeyError, TypeError, subprocess.CalledProcessError) as exc:
        print(f"Licence check failed: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
