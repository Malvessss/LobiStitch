from __future__ import annotations

import json
from pathlib import Path

import pytest
from PIL import Image

from lobistitch.image_io import load_image_items
from lobistitch.invalidation import InvalidationLevel, InvalidationState
from lobistitch.models import CutCandidate, CutStatus, WatermarkPlacement, WatermarkSettings
from lobistitch.production import PRODUCTION_PRESETS, assess_resize, watermark_bounds
from lobistitch.project import (
    FORMAT_VERSION, ProjectError, build_payload, cut_from_record, load_project,
    newer_recoveries, placement_from_record, preserve_human_cuts, recovery_path, relink_missing_sources, save_payload,
)
from lobistitch.semantic import SemanticCache


def _items(directory: Path, count: int = 2):
    paths = []
    for index in range(count):
        path = directory / f"página {index + 1:03d}.png"
        Image.new("RGB", (80, 120), (index * 30, 40, 70)).save(path)
        paths.append(path)
    items, errors = load_image_items(paths)
    assert not errors
    return items


def _payload(path: Path, items) -> dict:
    cut = CutCandidate(
        100, 104, .2, CutStatus.MANUAL, "ajuste humano", automatic_y=100,
        automatic_status=CutStatus.UNCERTAIN, automatic_reason="automático",
        manual_max_override=True, review_level="elevated", review_reasons=["balão próximo"],
    )
    placement = WatermarkPlacement(
        0, 7, 9, 20, 10, "Manual", "posição humana", manual=True,
        automatic_x=2, automatic_y=3, automatic_status="Boa", automatic_reason="área livre",
        visible_left=3, visible_top=2, visible_right=18, visible_bottom=9,
    )
    return build_payload(
        project_path=path, sources=items,
        planning={"target_width": 80, "maximum_height": 120, "analysis_stale": False},
        cuts=[cut], production={"format": "WEBP", "quality": 92},
        watermark={"enabled": True, "kind": "image", "image_path": str(items[0].path), "trim_transparent": True},
        placements=[placement], interface={"view": 2, "selected_output": 0},
    )


def test_project_roundtrip_is_versioned_small_atomic_and_preserves_human_decisions(tmp_path: Path) -> None:
    sources = tmp_path / "fontes"; sources.mkdir()
    items = _items(sources)
    path = tmp_path / "capítulo.smartstitch"
    save_payload(path, _payload(path, items))
    loaded = load_project(path)
    assert loaded.payload["format_version"] == FORMAT_VERSION
    assert not loaded.analysis_stale
    assert [item.name for item in loaded.items] == [item.name for item in items]
    assert loaded.payload["sources"][0]["path_mode"] == "relative"
    assert path.stat().st_size < 32_000
    cut = cut_from_record(loaded.payload["cuts"][0])
    placement = placement_from_record(loaded.payload["watermark"]["placements"][0])
    assert cut.status is CutStatus.MANUAL and cut.manual_max_override
    assert cut.automatic_status is CutStatus.UNCERTAIN
    assert placement.manual and (placement.x, placement.y) == (7, 9)
    assert placement.automatic_x == 2
    assert (placement.visible_left, placement.visible_top, placement.visible_right, placement.visible_bottom) == (3, 2, 18, 9)
    assert not list(tmp_path.glob("*.tmp"))


def test_new_project_defaults_to_lobistitch_and_preserves_format_version(tmp_path: Path) -> None:
    sources = tmp_path / "fontes"; sources.mkdir()
    items = _items(sources, 1)
    requested = tmp_path / "capítulo"

    saved = save_payload(requested, _payload(requested, items))
    loaded = load_project(saved)

    assert saved.suffix == ".lobistitch"
    assert loaded.payload["format_version"] == FORMAT_VERSION == 1
    assert loaded.items[0].name == items[0].name


def test_legacy_smartstitch_project_stays_at_original_path(tmp_path: Path) -> None:
    items = _items(tmp_path, 1)
    legacy = tmp_path / "legado.smartstitch"
    saved = save_payload(legacy, _payload(legacy, items))

    assert saved == legacy.resolve()
    assert load_project(saved).payload["format_version"] == FORMAT_VERSION
    assert not (tmp_path / "legado.lobistitch").exists()


def test_legacy_watermark_side_region_is_retained_in_project_payload(tmp_path: Path) -> None:
    items = _items(tmp_path, 1)
    path = tmp_path / "legacy-side.smartstitch"
    payload = build_payload(
        project_path=path, sources=items, planning={}, cuts=[], production={},
        watermark={"enabled": True, "position": "intelligent", "intelligent_region": "left"},
        placements=[],
    )
    save_payload(path, payload)
    assert load_project(path).payload["watermark"]["intelligent_region"] == "left"


def test_failed_atomic_project_replace_preserves_previous_file(tmp_path: Path, monkeypatch) -> None:
    sources = tmp_path / "sources"; sources.mkdir()
    items = _items(sources, 1)
    path = tmp_path / "chapter.smartstitch"
    save_payload(path, _payload(path, items))
    previous = path.read_bytes()
    monkeypatch.setattr("lobistitch.project.os.replace", lambda *_args: (_ for _ in ()).throw(OSError("locked")))
    with pytest.raises(OSError, match="locked"):
        save_payload(path, _payload(path, items))
    assert path.read_bytes() == previous
    assert not list(tmp_path.glob("*.tmp"))


def test_project_reports_missing_source_and_can_relink_without_losing_payload(tmp_path: Path) -> None:
    original = tmp_path / "original"; original.mkdir()
    items = _items(original, 1)
    path = tmp_path / "chapter.smartstitch"
    payload = _payload(path, items)
    save_payload(path, payload)
    moved = tmp_path / "moved"; moved.mkdir()
    items[0].path.rename(moved / items[0].name)
    loaded = load_project(path)
    assert loaded.missing_sources and not loaded.items
    relinked, unresolved = relink_missing_sources(loaded.payload, path, moved)
    assert not unresolved
    save_payload(path, relinked)
    reopened = load_project(path)
    assert not reopened.missing_sources
    assert reopened.items[0].path.parent == moved


def test_project_detects_content_changed_with_same_name_and_dimensions(tmp_path: Path) -> None:
    items = _items(tmp_path, 1)
    path = tmp_path / "changed.smartstitch"
    save_payload(path, _payload(path, items))
    Image.new("RGB", (80, 120), "magenta").save(items[0].path)
    loaded = load_project(path)
    assert loaded.changed_sources == (str(items[0].path),)
    assert loaded.analysis_stale


def test_project_conservatively_detects_source_metadata_change(tmp_path: Path) -> None:
    import os
    items = _items(tmp_path, 1)
    path = tmp_path / "changed.smartstitch"
    save_payload(path, _payload(path, items))
    stat = items[0].path.stat()
    os.utime(items[0].path, ns=(stat.st_atime_ns, stat.st_mtime_ns + 1_000_000))
    assert load_project(path).changed_sources == (str(items[0].path),)


def test_project_rejects_unknown_or_corrupt_format(tmp_path: Path) -> None:
    unknown = tmp_path / "future.smartstitch"
    unknown.write_text(json.dumps({"format_version": 999, "sources": [], "planning": {}}), encoding="utf-8")
    with pytest.raises(ProjectError, match="não suportada"):
        load_project(unknown)
    corrupt = tmp_path / "corrupt.smartstitch"; corrupt.write_text("{", encoding="utf-8")
    with pytest.raises(ProjectError, match="Não foi possível ler"):
        load_project(corrupt)


def test_recovery_path_is_separate_and_stable(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    project = tmp_path / "chapter.smartstitch"
    first = recovery_path(project, "one")
    second = recovery_path(project, "other-session")
    untitled = recovery_path(None, "one")
    assert first == second
    assert first.parent.name == "recovery"
    assert untitled != first


def test_saved_project_recovery_resolves_sources_from_original_project_base(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    project_dir = tmp_path / "work"; project_dir.mkdir()
    items = _items(project_dir, 1)
    project = project_dir / "chapter.smartstitch"
    payload = _payload(project, items)
    payload["recovery"] = {"project_path": str(project)}
    recovery = recovery_path(project, "session")
    save_payload(recovery, payload)
    loaded = load_project(recovery)
    assert not loaded.missing_sources
    assert loaded.items[0].path == items[0].path


def test_only_recovery_newer_than_saved_project_is_offered(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    items = _items(tmp_path, 1)
    project = tmp_path / "chapter.smartstitch"
    payload = _payload(project, items)
    save_payload(project, payload)
    recovery = recovery_path(project, "session")
    payload["recovery"] = {"project_path": str(project)}
    save_payload(recovery, payload)
    older = project.stat().st_mtime_ns - 1
    import os
    os.utime(recovery, ns=(older, older))
    assert newer_recoveries() == []
    newer = project.stat().st_mtime_ns + 1_000_000
    os.utime(recovery, ns=(newer, newer))
    assert newer_recoveries() == [recovery]


def test_invalidation_matrix_distinguishes_geometry_semantics_and_export() -> None:
    state = InvalidationState()
    assert state.mark("quality", "quality") is InvalidationLevel.EXPORT
    assert not state.analysis_stale
    assert state.mark("watermark_style", "watermark") is InvalidationLevel.WATERMARK
    assert not state.analysis_stale
    assert state.mark("maximum_height", "height") is InvalidationLevel.CUTS
    assert state.analysis_stale
    assert state.mark("target_width", "width") is InvalidationLevel.GEOMETRY
    state.clear(); assert state.level is InvalidationLevel.NONE


def test_compatible_reanalysis_preserves_human_cut_but_keeps_new_automatic_diagnostic() -> None:
    old = [CutCandidate(100, 108, .5, CutStatus.MANUAL, "manual", automatic_y=99, manual_max_override=True)]
    fresh = [CutCandidate(100, 101, .1, CutStatus.SAFE, "fresh automatic")]
    restored, indexes = preserve_human_cuts(old, fresh, 200, True)
    assert indexes == (0,)
    assert restored[0].suggested_y == 108 and restored[0].status is CutStatus.MANUAL
    assert restored[0].automatic_y == 101 and restored[0].automatic_reason == "fresh automatic"
    refused, indexes = preserve_human_cuts(old, fresh, 200, False)
    assert not indexes and refused[0].suggested_y == 101


def test_resize_guard_and_production_presets_are_coherent() -> None:
    assert assess_resize([800], 4).extreme
    assert assess_resize([800], 400) and not assess_resize([800], 400).extreme
    assert assess_resize([800], 0) is None
    assert PRODUCTION_PRESETS["Alta qualidade"]["resize_filter"] == "lanczos"
    assert PRODUCTION_PRESETS["Compacto"]["resize_filter"] == "bicubic"
    assert PRODUCTION_PRESETS["Lossless"]["webp_lossless"] is True


def test_transparent_logo_trim_keeps_soft_alpha_and_full_image_mode(tmp_path: Path) -> None:
    logo = Image.new("RGBA", (40, 30), (0, 0, 0, 0))
    logo.putpixel((8, 7), (255, 255, 255, 4))  # soft effect must survive threshold
    for x in range(10, 30):
        for y in range(9, 22):
            logo.putpixel((x, y), (255, 0, 0, 255))
    path = tmp_path / "logo.png"; logo.save(path)
    trimmed = watermark_bounds(WatermarkSettings(enabled=True, kind="image", image_path=str(path), trim_transparent=True))
    complete = watermark_bounds(WatermarkSettings(enabled=True, kind="image", image_path=str(path), trim_transparent=False))
    assert trimmed == (22, 15)
    assert complete == (40, 30)
    opaque = tmp_path / "opaque.jpg"; Image.new("RGB", (19, 11), "white").save(opaque)
    assert watermark_bounds(WatermarkSettings(enabled=True, kind="image", image_path=str(opaque), trim_transparent=True)) == (19, 11)


def test_corrupt_semantic_cache_entry_is_discarded_instead_of_breaking_chapter(tmp_path: Path) -> None:
    cache = SemanticCache(tmp_path / "cache")
    cache.directory.mkdir()
    entry = cache.directory / "bad.json"
    entry.write_text("not-json", encoding="utf-8")
    assert cache.load("bad") is None
    assert not entry.exists()
