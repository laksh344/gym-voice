"""Consent purposes, notice registry and planning rules (D-013), without a database."""

import json
import re
import shutil
from pathlib import Path
from typing import Any

import pytest
from pydantic import SecretStr

from app.consent import service
from app.consent.notices import (
    NOTICE_DIR,
    NoticeCatalog,
    NoticeError,
    NoticeRegistry,
    NoticeVersion,
    catalog_from_rows,
    load_notices,
    require_servable,
    synthetic_registry,
    text_sha256,
)
from app.consent.purposes import (
    DEPENDS_ON,
    GROUP_OF,
    PURPOSES,
    ancestors,
    dependents,
)
from app.consent.service import Change, Current, Decision, plan_changes
from app.main import create_app
from app.settings import Settings

ROOT = Path(__file__).resolve().parents[3]
V1, V2, V3 = "2026-12-11.1", "2026-12-20.1", "2027-01-05.1"
# Planning tests use every purpose at V1, independent of the shipped notice text.
REG = synthetic_registry(V1)


def registry_with(**extra_versions: list[NoticeVersion]) -> NoticeRegistry:
    """The planning registry, with extra (synthetic) versions appended per purpose."""
    base = REG
    versions = dict(base.versions)
    texts = dict(base.texts)
    for purpose, entries in extra_versions.items():
        key: Any = purpose
        versions[key] = (*versions[key], *entries)
        for entry in entries:
            texts[(key, entry.version, "en")] = f"Synthetic notice {entry.version}"
    return NoticeRegistry(versions=versions, texts=texts)


def version(v: str, *, material: bool, status: str = "approved") -> NoticeVersion:
    return NoticeVersion.model_validate(
        {"version": v, "status": status, "material": material, "sha256": {"en": "0" * 64}}
    )


# ------------------------------------------------------------------ purposes


def test_purposes_match_the_database_check() -> None:
    schema = (ROOT / "docs/DATABASE_SCHEMA.md").read_text(encoding="utf-8")
    block = re.search(r"CREATE TABLE consent_records \((.*?)\n\);", schema, re.S)
    assert block is not None
    check = re.search(r"purpose IN \((.*?)\)\)", block.group(1), re.S)
    assert check is not None
    assert set(re.findall(r"'([a-z_]+)'", check.group(1))) == set(PURPOSES)


def test_every_purpose_has_a_group_and_dependencies_are_acyclic() -> None:
    assert set(GROUP_OF) == set(PURPOSES)
    for purpose in PURPOSES:
        assert purpose not in ancestors(purpose)
    assert ancestors("transcript_retention") == ["voice_processing"]
    assert dependents("voip_calls") == ["call_recording"]
    assert set(DEPENDS_ON) == {"transcript_retention", "call_recording", "physique_photos"}


def test_model_improvement_is_not_a_dependency_or_default() -> None:
    # FR-PRV-003: a separate opt-in, never implied by another choice.
    assert "model_improvement" not in DEPENDS_ON
    assert "model_improvement" not in DEPENDS_ON.values()


# ------------------------------------------------------------------ notices


def test_shipped_notices_load_and_match_their_pinned_hashes() -> None:
    registry = load_notices()
    for purpose in PURPOSES:
        current = registry.current(purpose)
        assert current is not None
        text = registry.text(purpose, current.version, "en")
        assert text and text.startswith("# ")
        assert text_sha256(text) == current.sha256["en"]


def test_edited_notice_text_is_refused(tmp_path: Path) -> None:
    copy = tmp_path / "notices"
    shutil.copytree(NOTICE_DIR, copy)
    target = copy / "memory" / f"{V1}.en.md"
    target.write_text(target.read_text(encoding="utf-8") + "\nQuietly changed.\n", "utf-8")
    with pytest.raises(NoticeError, match="pinned hash"):
        load_notices(copy)


def test_crlf_checkouts_hash_the_same(tmp_path: Path) -> None:
    copy = tmp_path / "notices"
    shutil.copytree(NOTICE_DIR, copy)
    target = copy / "memory" / f"{V1}.en.md"
    target.write_bytes(target.read_bytes().replace(b"\n", b"\r\n"))
    assert load_notices(copy).text("memory", V1, "en") == load_notices().text("memory", V1, "en")


@pytest.mark.parametrize(
    ("mutation", "message"),
    [
        (lambda reg: reg.pop("memory"), "no notice versions"),
        (lambda reg: reg["memory"].append(dict(reg["memory"][0])), "unique and oldest first"),
        (lambda reg: reg["memory"][0]["sha256"].pop("en"), "unreadable|English"),
        (lambda reg: reg["memory"][0].update(status="final"), "unreadable"),
    ],
    ids=["missing purpose", "duplicate version", "no english", "bad status"],
)
def test_inconsistent_registries_are_refused(tmp_path: Path, mutation: Any, message: str) -> None:
    copy = tmp_path / "notices"
    shutil.copytree(NOTICE_DIR, copy)
    registry = json.loads((copy / "registry.json").read_text(encoding="utf-8"))
    mutation(registry)
    (copy / "registry.json").write_text(json.dumps(registry), encoding="utf-8")
    with pytest.raises(NoticeError, match=message):
        load_notices(copy)


@pytest.mark.parametrize("env", ["staging", "production"])
def test_draft_notices_block_deployed_environments(env: str) -> None:
    with pytest.raises(NoticeError, match="draft"):
        require_servable(REG, env)  # every purpose's current notice is a synthetic draft


@pytest.mark.parametrize("env", ["staging", "production"])
def test_one_draft_purpose_blocks_deployed_environments(env: str) -> None:
    approved = {p: [version(V2, material=False)] for p in PURPOSES}
    approved["memory"] = [version(V2, material=False), version(V3, material=False, status="draft")]
    registry = registry_with(**approved)  # type: ignore[arg-type]
    assert registry.drafts() == ["memory"]
    with pytest.raises(NoticeError, match="memory"):
        require_servable(registry, env)


@pytest.mark.parametrize("env", ["local", "test", "ci"])
def test_draft_notices_are_allowed_in_development(env: str) -> None:
    assert REG.drafts()
    require_servable(REG, env)


def test_approved_notices_are_servable_everywhere() -> None:
    registry = registry_with(
        **{p: [version(V2, material=False)] for p in PURPOSES}  # type: ignore[arg-type]
    )
    require_servable(registry, "production")


def test_app_refuses_to_start_in_production_with_draft_notices(
    auth_key_settings: dict[str, Any],
) -> None:
    settings = Settings(
        _env_file=None,  # type: ignore[call-arg]
        env="production",
        database_url=SecretStr("postgresql+asyncpg://unused:unused@127.0.0.1:1/unused"),
        **auth_key_settings,
    )
    with pytest.raises(NoticeError, match="draft"):
        create_app(settings, notices=synthetic_registry(V1, status="draft"))


def test_reconsent_needed_only_after_a_material_notice() -> None:
    registry = registry_with(memory=[version(V2, material=False), version(V3, material=True)])
    current = registry.current("memory")
    assert current is not None and current.version == V3
    assert registry.reconsent_required("memory", V1)  # V3 is material
    assert not registry.reconsent_required("memory", V3)
    assert registry.reconsent_required("memory", "2020-01-01.1")  # unknown version
    assert registry.reconsent_required("memory", "v1")  # legacy, never published
    minor = registry_with(memory=[version(V2, material=False)])
    assert not minor.reconsent_required("memory", V1)


# ------------------------------------------------------------------ planning


def cur(granted: bool, notice: str = V1) -> Current:
    return Current(granted, notice)


def test_grant_needs_the_current_notice() -> None:
    assert plan_changes(REG, {}, [Decision("memory", True, V1)]) == [
        Change("memory", "granted", V1)
    ]
    for shown in (None, "2020-01-01.1"):
        assert plan_changes(REG, {}, [Decision("memory", True, shown)]) == (
            service.NoticeOutdated("memory", V1)
        )


def test_resending_the_current_state_changes_nothing() -> None:
    assert plan_changes(REG, {"memory": cur(True)}, [Decision("memory", True, V1)]) == []
    assert plan_changes(REG, {"memory": cur(False)}, [Decision("memory", False)]) == []


def test_refusals_need_no_notice_and_record_the_current_one() -> None:
    assert plan_changes(REG, {}, [Decision("memory", False)]) == [Change("memory", "declined", V1)]
    assert plan_changes(
        REG, {"memory": cur(True)}, [Decision("memory", False, "2020-01-01.1")]
    ) == [Change("memory", "withdrawn", V1)]


def test_regrant_on_a_newer_notice_is_a_new_decision() -> None:
    registry = registry_with(memory=[version(V2, material=True)])
    assert plan_changes(registry, {"memory": cur(True, V1)}, [Decision("memory", True, V2)]) == [
        Change("memory", "granted", V2)
    ]


def test_dependent_needs_its_parent() -> None:
    assert plan_changes(REG, {}, [Decision("transcript_retention", True, V1)]) == (
        service.DependencyMissing("transcript_retention", "voice_processing")
    )
    both = [Decision("transcript_retention", True, V1), Decision("voice_processing", True, V1)]
    assert plan_changes(REG, {}, both) == [
        Change("voice_processing", "granted", V1),
        Change("transcript_retention", "granted", V1),
    ]
    # Granting a dependent while withdrawing its parent is refused, not half-applied.
    current = {"voice_processing": cur(True)}
    conflicting = [Decision("voice_processing", False), Decision("transcript_retention", True, V1)]
    assert plan_changes(REG, current, conflicting) == (
        service.DependencyMissing("transcript_retention", "voice_processing")
    )


def test_dependent_needs_a_parent_that_still_counts() -> None:
    # Review P2: a parent granted on a notice superseded by a material change is not
    # effective consent, so it cannot carry a new dependent grant.
    catalog = registry_with(voice_processing=[version(V2, material=True)])
    current = {"voice_processing": cur(True, V1)}
    dependent = [Decision("transcript_retention", True, V1)]
    assert plan_changes(catalog, current, dependent) == (
        service.DependencyMissing("transcript_retention", "voice_processing")
    )
    # Renewing the parent in the same batch is enough.
    renewed = [*dependent, Decision("voice_processing", True, V2)]
    assert plan_changes(catalog, current, renewed) == [
        Change("voice_processing", "granted", V2),
        Change("transcript_retention", "granted", V1),
    ]
    # A minor change keeps the parent effective.
    minor = registry_with(voice_processing=[version(V2, material=False)])
    assert plan_changes(minor, current, dependent) == [
        Change("transcript_retention", "granted", V1)
    ]
    # A legacy parent on an unpublished version doesn't count either.
    legacy = {"voice_processing": cur(True, "v1")}
    assert plan_changes(REG, legacy, dependent) == (
        service.DependencyMissing("transcript_retention", "voice_processing")
    )


def test_unpublished_purposes_cannot_be_decided() -> None:
    versions = dict(REG.versions)
    del versions["memory"]
    catalog = NoticeCatalog(versions)
    for decision in (Decision("memory", True, V1), Decision("memory", False)):
        assert plan_changes(catalog, {}, [decision]) == service.NoticeUnpublished("memory")


def test_catalog_rows_are_parsed_and_ordered() -> None:
    hashes = {"en": "0" * 64}
    catalog = catalog_from_rows(
        [
            ("memory", "2026-12-11.10", "approved", True, json.dumps(hashes)),
            ("memory", V1, "draft", False, hashes),
            ("memory", "2026-12-11.2", "approved", False, hashes),
        ]
    )
    assert [v.version for v in catalog.versions["memory"]] == [V1, "2026-12-11.2", "2026-12-11.10"]
    assert catalog.reconsent_required("memory", V1)
    assert catalog.current("calendar") is None
    with pytest.raises(ValueError):
        catalog_from_rows([("not_a_purpose", V1, "draft", False, hashes)])


def test_withdrawing_a_parent_withdraws_its_dependents() -> None:
    current = {"voip_calls": cur(True), "call_recording": cur(True), "memory": cur(True)}
    assert plan_changes(REG, current, [Decision("voip_calls", False)]) == [
        Change("voip_calls", "withdrawn", V1),
        Change("call_recording", "withdrawn", V1, cascaded_from="voip_calls"),
    ]
    # A dependent that was never granted is left alone.
    assert plan_changes(REG, {"voip_calls": cur(True)}, [Decision("voip_calls", False)]) == [
        Change("voip_calls", "withdrawn", V1)
    ]


def test_duplicate_purposes_are_refused() -> None:
    decisions = [Decision("memory", True, V1), Decision("memory", False)]
    assert plan_changes(REG, {}, decisions) == service.DuplicatePurpose("memory")


def test_every_purpose_defaults_to_not_granted() -> None:
    states = service._states(REG, {})  # pyright: ignore[reportPrivateUsage]
    assert [s.purpose for s in states] == list(PURPOSES)
    assert all(s.granted is None and not s.reconsent_required for s in states)
