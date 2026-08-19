from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import pytest
from PIL import Image

from smart_stitch.export import export_composition
from smart_stitch.image_io import load_image_items
from smart_stitch.models import CutCandidate, CutStatus, ExportSettings, ImageItem, SemanticRegion
from smart_stitch.semantic import SemanticAnalysis, SemanticAnalyzer
from smart_stitch.stitcher import (
    CutEditHistory, CutSafety, MaximumHeightOverrideRequired, analyze_chapter_semantics,
    build_chapter_plan, evaluate_cut_position, semantic_layout_indices,
)


def _chapter(tmp_path: Path, count: int = 3, height: int = 100):
    tmp_path.mkdir(parents=True, exist_ok=True)
    paths = []
    for index in range(count):
        image = Image.new("L", (4, height))
        for y in range(height):
            image.paste((index * height + y) % 256, (0, y, 4, y + 1))
        path = tmp_path / f"{index:03d}.png"
        image.save(path)
        paths.append(path)
    items, errors = load_image_items(paths)
    assert not errors
    chapter = build_chapter_plan(items)
    chapter.cuts = [
        CutCandidate((index + 1) * height, (index + 1) * height, 0.0, CutStatus.SAFE, "automático")
        for index in range(count - 1)
    ]
    return chapter


def test_global_cut_can_move_inside_next_source_and_only_adjacent_outputs_change(tmp_path: Path) -> None:
    chapter = _chapter(tmp_path)
    history = CutEditHistory(chapter)
    before = [segment.height for segment in chapter.segments()]

    history.move(0, 120, minimum_segment_height=10)

    after = [segment.height for segment in chapter.segments()]
    assert chapter.layout_at(120) == 1
    assert before == [100, 100, 100]
    assert after == [120, 80, 100]
    assert chapter.cuts[0].status is CutStatus.MANUAL


def test_manual_edit_preserves_every_row_exactly_once(tmp_path: Path) -> None:
    chapter = _chapter(tmp_path)
    CutEditHistory(chapter).move(0, 127, minimum_segment_height=10)

    rows = []
    for output in chapter.iter_output_images():
        rows.extend(output.convert("L").crop((0, y, 1, y + 1)).getpixel((0, 0)) for y in range(output.height))

    assert rows == [value % 256 for value in range(300)]


def test_undo_redo_and_restore_keep_automatic_position_and_diagnostic(tmp_path: Path) -> None:
    chapter = _chapter(tmp_path)
    history = CutEditHistory(chapter)
    history.move(0, 120, minimum_segment_height=10)
    assert chapter.cuts[0].automatic_y == 100
    assert chapter.cuts[0].automatic_reason == "automático"

    assert history.undo() == 0
    assert chapter.cuts[0].suggested_y == 100
    assert history.redo() == 0
    assert chapter.cuts[0].suggested_y == 120
    history.restore(0)
    assert chapter.cuts[0].suggested_y == 100
    assert chapter.cuts[0].status is CutStatus.SAFE


def test_manual_height_override_requires_explicit_permission(tmp_path: Path) -> None:
    chapter = _chapter(tmp_path)
    history = CutEditHistory(chapter)

    with pytest.raises(MaximumHeightOverrideRequired):
        history.move(0, 120, minimum_segment_height=10, maximum_height=100)

    history.move(0, 120, minimum_segment_height=10, maximum_height=100, allow_height_override=True)
    assert chapter.cuts[0].manual_max_override is True
    assert chapter.segments()[0].height == 120


def test_editor_reports_hard_semantic_protection(tmp_path: Path) -> None:
    chapter = _chapter(tmp_path)
    chapter.semantic_regions = [
        SemanticRegion(0, 110, 4, 130, "balloon", 0.9, "fake", "001.png", {"protection_strength": "hard"}),
    ]
    assert evaluate_cut_position(chapter, 120) is CutSafety.HARD_PROTECTION


def test_export_after_manual_edit_uses_exact_new_boundaries(tmp_path: Path) -> None:
    chapter = _chapter(tmp_path / "chapter")
    CutEditHistory(chapter).move(0, 120, minimum_segment_height=10)
    output = tmp_path / "output"
    output.mkdir()

    paths = export_composition(chapter, output, ExportSettings("PNG"))

    with Image.open(paths[0]) as first, Image.open(paths[1]) as second, Image.open(paths[2]) as third:
        assert [first.height, second.height, third.height] == [120, 80, 100]


@dataclass
class _CountingAnalyzer:
    calls: list[str]

    def analyze(self, item: ImageItem, image: Image.Image, cancellation=None) -> SemanticAnalysis:
        self.calls.append(item.name)
        return SemanticAnalysis([], "available")


def test_semantic_analysis_is_limited_to_cut_windows_and_navigation_needs_no_inference(tmp_path: Path) -> None:
    chapter = _chapter(tmp_path, count=10, height=100)
    chapter.cuts = [
        CutCandidate(y, y, 0.0, CutStatus.SAFE, "visual") for y in (250, 500, 750)
    ]
    selected = semantic_layout_indices(chapter, maximum_height=250, window_percent=10, scope="cuts", prefetch_layouts=0)
    analyzer = _CountingAnalyzer([])

    analyze_chapter_semantics(chapter, analyzer, selected)  # type: ignore[arg-type]
    calls_after_analysis = list(analyzer.calls)
    chapter.layout_at(620)
    chapter.segments()

    assert 0 < len(selected) < len(chapter.layouts)
    assert len(analyzer.calls) == len(selected)
    assert analyzer.calls == calls_after_analysis
    assert chapter.semantic_scope == "partial"


def test_precise_scope_selects_every_source_in_large_chapter(tmp_path: Path) -> None:
    chapter = _chapter(tmp_path, count=120, height=5)
    assert semantic_layout_indices(chapter, 100, 15, scope="all") == list(range(120))
    assert chapter.working_set_pixel_bound < chapter.width * chapter.total_height
