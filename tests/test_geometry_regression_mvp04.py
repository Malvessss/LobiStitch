from __future__ import annotations

from pathlib import Path

from PIL import Image
from PySide6.QtWidgets import QApplication

from smart_stitch.export import export_composition
from smart_stitch.image_io import load_image_items
from smart_stitch.models import ExportSettings
from smart_stitch.stitcher import build_chapter_plan
from smart_stitch.ui.chapter_view import VirtualChapterView
from smart_stitch.ui.preview import PreviewWidget


def _app() -> QApplication:
    return QApplication.instance() or QApplication([])


def _items(tmp_path: Path, sizes: list[tuple[int, int]]):
    paths = []
    for index, size in enumerate(sizes, start=1):
        path = tmp_path / f"{index:03d}.png"
        Image.new("RGB", size, (index * 40, 20, 30)).save(path)
        paths.append(path)
    items, errors = load_image_items(paths)
    assert not errors
    return items


def _assert_export_width(chapter, directory: Path) -> None:
    directory.mkdir()
    report = export_composition(chapter, directory, ExportSettings("PNG"))
    assert all(path.exists() for path in report)
    for path in report:
        with Image.open(path) as exported:
            assert exported.width == chapter.width


def test_target_width_with_upscale_blocked_resolves_one_common_geometry(tmp_path: Path) -> None:
    chapter = build_chapter_plan(_items(tmp_path, [(80, 40), (160, 40)]), target_width=160, allow_upscale=False)
    assert chapter.requested_target_width == 160
    assert chapter.effective_target_width == 80
    assert chapter.width == 80
    assert [layout.output_width for layout in chapter.layouts] == [80, 80]
    assert [layout.output_height for layout in chapter.layouts] == [40, 20]
    rendered = chapter.render_segment(0)
    assert rendered.size == (80, 60)
    assert rendered.getpixel((79, 45)) == (80, 20, 30)
    _assert_export_width(chapter, tmp_path / "out")


def test_target_width_with_upscale_allowed_has_matching_logical_raster_and_export_width(tmp_path: Path) -> None:
    chapter = build_chapter_plan(_items(tmp_path, [(80, 40), (160, 40)]), target_width=160, allow_upscale=True)
    assert chapter.effective_target_width == 160
    assert chapter.width == 160
    assert [layout.output_width for layout in chapter.layouts] == [160, 160]
    assert chapter.render_segment(0).width == 160
    _assert_export_width(chapter, tmp_path / "out")


def test_no_resize_preserves_equal_source_geometry_and_has_no_hidden_scale(tmp_path: Path) -> None:
    chapter = build_chapter_plan(_items(tmp_path, [(120, 30), (120, 50)]))
    diagnostic = chapter.geometry_diagnostic()
    assert diagnostic["requested_target_width"] is None
    assert diagnostic["chapter_width"] == 120
    assert [row["resize_factor"] for row in diagnostic["layouts"]] == [1.0, 1.0]
    _assert_export_width(chapter, tmp_path / "out")


def test_reanalysis_with_new_width_creates_new_geometry_without_reusing_old_layout(tmp_path: Path) -> None:
    items = _items(tmp_path, [(100, 30), (200, 30)])
    first = build_chapter_plan(items, target_width=200, allow_upscale=False)
    second = build_chapter_plan(items, target_width=150, allow_upscale=False)
    assert first.width == 100
    assert second.width == 100
    third = build_chapter_plan(items, target_width=150, allow_upscale=True)
    assert third.width == 150
    assert all(layout.output_width == 150 for layout in third.layouts)
    assert first.layouts != third.layouts


def test_presentation_zoom_never_changes_logical_pixels_or_export_dimensions(tmp_path: Path) -> None:
    _app()
    chapter = build_chapter_plan(_items(tmp_path, [(140, 80)]), target_width=140)
    before = chapter.render_segment(0)
    before_bytes = before.tobytes()
    original = VirtualChapterView()
    original.resize(500, 500)
    original.set_chapter(chapter)
    original.set_zoom_percent(50)
    original.set_zoom_percent(100)
    preview = PreviewWidget()
    preview.resize(500, 500)
    preview.set_composition(before, cuts=[])
    preview.set_zoom_percent(50)
    preview.set_zoom_percent(100)
    after = chapter.render_segment(0)
    assert after.size == before.size == (140, 80)
    assert after.tobytes() == before_bytes
    _assert_export_width(chapter, tmp_path / "out")
    original.deleteLater()
    preview.deleteLater()
