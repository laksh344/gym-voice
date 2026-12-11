"""Versioned consent notices (D-013).

``notices/registry.json`` lists, per purpose, every notice version in order (oldest first):
its status (``draft`` or ``approved``), whether it is ``material`` (needs everyone to
consent again) and the SHA-256 of each locale's text. Texts live in
``notices/<purpose>/<version>.<locale>.md`` and are hash-pinned, so a notice cannot change
without a new version. Outside local/test/ci the app refuses to start while any current
notice is a draft.
"""

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter

from app.consent.purposes import PURPOSES, Purpose

NOTICE_DIR = Path(__file__).resolve().parent / "notices"
VERSION_PATTERN = r"^[0-9]{4}-[0-9]{2}-[0-9]{2}\.[0-9]+$"
DRAFTS_ALLOWED_IN = frozenset({"local", "test", "ci"})

Locale = Literal["en", "hi"]


class NoticeError(Exception):
    """The notice registry or its texts are inconsistent, or drafts would be served."""


class NoticeVersion(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)

    version: str = Field(pattern=VERSION_PATTERN)
    status: Literal["draft", "approved"]
    material: bool
    sha256: dict[Locale, str] = Field(min_length=1)


_REGISTRY_SHAPE = TypeAdapter(dict[Purpose, list[NoticeVersion]])


def _version_key(version: str) -> tuple[str, int]:
    day, _, serial = version.partition(".")
    return day, int(serial)


def normalized_text(raw: bytes) -> str:
    """Notice text as served: UTF-8 with LF line endings (checkouts may use CRLF)."""
    return raw.decode("utf-8").replace("\r\n", "\n")


def text_sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class NoticeRegistry:
    versions: dict[Purpose, tuple[NoticeVersion, ...]]
    texts: dict[tuple[Purpose, str, Locale], str]

    def current(self, purpose: Purpose) -> NoticeVersion:
        return self.versions[purpose][-1]

    def text(self, purpose: Purpose, locale: Locale) -> str | None:
        return self.texts.get((purpose, self.current(purpose).version, locale))

    def reconsent_required(self, purpose: Purpose, recorded_version: str) -> bool:
        """True if a grant on ``recorded_version`` no longer covers the current notice."""
        versions = [v.version for v in self.versions[purpose]]
        if recorded_version not in versions:
            return True
        later = self.versions[purpose][versions.index(recorded_version) + 1 :]
        return any(v.material for v in later)

    def drafts(self) -> list[Purpose]:
        return [p for p in PURPOSES if self.current(p).status == "draft"]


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
        keys = [_version_key(entry.version) for entry in entries]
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


def require_servable(registry: NoticeRegistry, env: str) -> None:
    """Refuse to serve draft notices outside local/test/ci (release gate, D-013)."""
    drafts = registry.drafts()
    if drafts and env not in DRAFTS_ALLOWED_IN:
        raise NoticeError(
            f"consent notices still in draft for: {', '.join(drafts)}; they must be approved"
            f" before the API runs in {env}"
        )
