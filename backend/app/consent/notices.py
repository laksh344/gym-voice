"""Versioned consent notices (D-013, DATABASE_SCHEMA §15).

Two views of the same versions:

- The **file registry** (``notices/registry.json`` plus ``notices/<purpose>/<version>.<locale>.md``)
  ships with the code. Each version records its status (``draft``/``approved``), whether it is
  ``material`` (everyone must consent again) and the SHA-256 of each locale's text; a text that
  doesn't match its hash is refused.
- The **published catalog** (``consent_notice_versions``) is what is live. The owner publishes
  file versions into it (``make db-notices``); published rows are immutable, and every API
  instance decides current versions and re-consent from it, never from its own files. The
  files only supply the text to show, and only if it matches the published hash.
"""

import hashlib
import json
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter

from app.audit.formats import NOTICE_VERSION
from app.consent.purposes import PURPOSES, Purpose

NOTICE_DIR = Path(__file__).resolve().parent / "notices"
VERSION_PATTERN = NOTICE_VERSION
DRAFTS_ALLOWED_IN = frozenset({"local", "test", "ci"})

Locale = Literal["en", "hi"]


class NoticeError(Exception):
    """The notices are inconsistent, would change a published version, or are drafts."""


class NoticeVersion(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)

    version: str = Field(pattern=VERSION_PATTERN)
    status: Literal["draft", "approved"]
    material: bool
    sha256: dict[Locale, str] = Field(min_length=1)


_REGISTRY_SHAPE = TypeAdapter(dict[Purpose, list[NoticeVersion]])
_PURPOSE = TypeAdapter(Purpose)


def version_key(version: str) -> tuple[str, int]:
    day, _, serial = version.partition(".")
    return day, int(serial)


def normalized_text(raw: bytes) -> str:
    """Notice text as served: UTF-8 with LF line endings (checkouts may use CRLF)."""
    return raw.decode("utf-8").replace("\r\n", "\n")


def text_sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class NoticeCatalog:
    """Notice versions per purpose, oldest first."""

    versions: Mapping[Purpose, tuple[NoticeVersion, ...]]

    def current(self, purpose: Purpose) -> NoticeVersion | None:
        entries = self.versions.get(purpose, ())
        return entries[-1] if entries else None

    def find(self, purpose: Purpose, version: str) -> NoticeVersion | None:
        return next((v for v in self.versions.get(purpose, ()) if v.version == version), None)

    def reconsent_required(self, purpose: Purpose, recorded_version: str) -> bool:
        """True if a grant on ``recorded_version`` no longer covers the current notice."""
        entries = self.versions.get(purpose, ())
        names = [v.version for v in entries]
        if recorded_version not in names:
            return True  # never published (e.g. legacy "v1"): not valid consent
        return any(v.material for v in entries[names.index(recorded_version) + 1 :])


@dataclass(frozen=True)
class NoticeRegistry(NoticeCatalog):
    """The file registry: versions plus their texts."""

    texts: Mapping[tuple[Purpose, str, Locale], str] = field(
        default_factory=dict[tuple[Purpose, str, Locale], str]
    )

    def text(self, purpose: Purpose, version: str, locale: Locale) -> str | None:
        return self.texts.get((purpose, version, locale))

    def drafts(self) -> list[Purpose]:
        return [p for p in PURPOSES if (c := self.current(p)) is not None and c.status == "draft"]


def catalog_from_rows(
    rows: list[tuple[str, str, str, bool, str | dict[str, str]]],
) -> NoticeCatalog:
    """Build a catalog from ``consent_notice_versions`` rows (jsonb may arrive as text)."""
    versions: dict[Purpose, list[NoticeVersion]] = {}
    for purpose, version, status, material, raw_hashes in rows:
        hashes = json.loads(raw_hashes) if isinstance(raw_hashes, str) else raw_hashes
        key = _PURPOSE.validate_python(purpose)
        versions.setdefault(key, []).append(
            NoticeVersion.model_validate(
                {"version": version, "status": status, "material": material, "sha256": hashes},
                strict=False,
            )
        )
    return NoticeCatalog(
        {p: tuple(sorted(v, key=lambda n: version_key(n.version))) for p, v in versions.items()}
    )


def load_notices(directory: Path = NOTICE_DIR) -> NoticeRegistry:
    try:
        raw = json.loads((directory / "registry.json").read_text(encoding="utf-8"))
        parsed = _REGISTRY_SHAPE.validate_python(raw)
    except (OSError, ValueError) as exc:
        raise NoticeError(f"notice registry is unreadable: {exc}") from exc

    missing = [p for p in PURPOSES if not parsed.get(p)]
    if missing:
        raise NoticeError(f"no notice versions for: {', '.join(missing)}")

    texts: dict[tuple[Purpose, str, Locale], str] = {}
    versions: dict[Purpose, tuple[NoticeVersion, ...]] = {}
    for purpose, entries in parsed.items():
        keys = [version_key(entry.version) for entry in entries]
        if keys != sorted(set(keys)):
            raise NoticeError(f"{purpose}: versions must be unique and oldest first")
        for entry in entries:
            if "en" not in entry.sha256:
                raise NoticeError(f"{purpose} {entry.version}: English text is required")
            for locale, expected in entry.sha256.items():
                path = directory / purpose / f"{entry.version}.{locale}.md"
                try:
                    text = normalized_text(path.read_bytes())
                except OSError as exc:
                    raise NoticeError(f"{purpose} {entry.version} {locale}: {exc}") from exc
                if text_sha256(text) != expected:
                    raise NoticeError(
                        f"{purpose} {entry.version} {locale}: text does not match its pinned"
                        " hash; publish a new version instead of editing this one"
                    )
                texts[(purpose, entry.version, locale)] = text
        versions[purpose] = tuple(entries)
    return NoticeRegistry(versions=versions, texts=texts)


def synthetic_registry(
    version: str, *, status: Literal["draft", "approved"] = "draft", material: bool = True
) -> NoticeRegistry:
    """Every purpose at one synthetic version (English only), for tests and synthetic runs.

    Tests use it so that revising the shipped notice text never changes test behaviour; the
    shipped files are checked separately (hash pins, release gate, publishing).
    """
    versions: dict[Purpose, tuple[NoticeVersion, ...]] = {}
    texts: dict[tuple[Purpose, str, Locale], str] = {}
    for purpose in PURPOSES:
        text = f"# Synthetic {purpose} notice {version}\n"
        versions[purpose] = (
            NoticeVersion(
                version=version, status=status, material=material, sha256={"en": text_sha256(text)}
            ),
        )
        texts[(purpose, version, "en")] = text
    return NoticeRegistry(versions=versions, texts=texts)


def require_servable(registry: NoticeRegistry, env: str) -> None:
    """Refuse to run with draft notices outside local/test/ci (release gate, D-013)."""
    drafts = registry.drafts()
    if drafts and env not in DRAFTS_ALLOWED_IN:
        raise NoticeError(
            f"consent notices still in draft for: {', '.join(drafts)}; they must be approved"
            f" before the API runs in {env}"
        )
