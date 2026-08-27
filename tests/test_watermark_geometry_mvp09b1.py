from __future__ import annotations

import os
from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import QPointF, Qt
from PySide6.QtTest import QSignalSpy, QTest
from PySide6.QtWidgets import QApplication

from lobistitch.export import export_composition
from lobistitch.image_io import load_image_items
from lobistitch.models import ExportSettings, ProtectedRegion, WatermarkPlacement, WatermarkSettings
from lobistitch.production import (
    WatermarkImageContentError, WatermarkPlacementUnavailableError, apply_watermark, validate_watermark_settings,
    watermark_geometry, watermark_placement_geometry, watermark_repeat_origins, watermark_visible_bounds,
)
from lobistitch.stitcher import build_chapter_plan
from lobistitch.watermark_intelligence import suggest_placement
from lobistitch.ui.preview import PreviewWidget


def _padded_logo(path: Path) -> Path:
    logo = Image.new("RGBA", (300, 200), (0, 0, 0, 0))
    logo.paste(Image.new("RGBA", (210, 150), (245, 30, 20, 255)), (40, 20))
    logo.save(path)
    return path


def _app() -> QApplication:
    return QApplication.instance() or QApplication([])


def _visible_box(image: Image.Image) -> tuple[int, int, int, int]:
    rgba = image.convert("RGBA")
    try:
        bounds = watermark_visible_bounds(rgba)
    finally:
        rgba.close()
    assert bounds is not None
    return bounds


def _red_box(image: Image.Image) -> tuple[int, int, int, int]:
    rgba = image.convert("RGBA")
    try:
        points = [(x, y) for y in range(rgba.height) for x in range(rgba.width) if (pixel := rgba.getpixel((x, y)))[0] > 180 and pixel[1] < 110 and pixel[2] < 110 and pixel[3] > 0]
    finally:
        rgba.close()
    assert points
    return min(x for x, _ in points), min(y for _, y in points), max(x for x, _ in points) + 1, max(y for _, y in points) + 1


@pytest.mark.parametrize("position,expected_x,expected_y", [
    ("top_left", "left", "top"), ("top_right", "right", "top"),
    ("bottom_left", "left", "bottom"), ("bottom_right", "right", "bottom"),
])
@pytest.mark.parametrize("margin", [0, 5, 20])
@pytest.mark.parametrize("scale,rotation", [(45, 0), (100, 15), (160, 45), (100, 90), (100, 180), (100, 270)])
def test_fixed_anchor_margin_is_measured_from_visible_alpha(
    tmp_path: Path, position: str, expected_x: str, expected_y: str, margin: int, scale: int, rotation: int,
) -> None:
    logo = _padded_logo(tmp_path / "marca acolchoada.png")
    settings = WatermarkSettings(enabled=True, kind="image", image_path=str(logo), trim_transparent=False,
        image_scale_percent=scale, rotation=rotation, opacity=100, position=position, margin=margin)
    canvas = Image.new("RGBA", (620, 500), (0, 0, 0, 0))
    placement = watermark_placement_geometry(canvas.size, settings, 0)
    assert placement is not None
    visible_x, visible_y = placement.x + placement.visible_left, placement.y + placement.visible_top
    if expected_x == "left": assert visible_x == margin
    else: assert canvas.width - (visible_x + placement.visible_width) == margin
    if expected_y == "top": assert visible_y == margin
    else: assert canvas.height - (visible_y + placement.visible_height) == margin
    rendered = apply_watermark(canvas, settings, 0)
    assert _visible_box(rendered) == (visible_x, visible_y, visible_x + placement.visible_width, visible_y + placement.visible_height)


@pytest.mark.parametrize("opacity", [0, 3, 55, 100])
def test_opacity_does_not_change_resolved_geometry(tmp_path: Path, opacity: int) -> None:
    logo = _padded_logo(tmp_path / "opacity.png")
    baseline = WatermarkSettings(enabled=True, kind="image", image_path=str(logo), trim_transparent=False,
        position="bottom_right", margin=13, rotation=27, image_scale_percent=130, opacity=100)
    changed = WatermarkSettings(**{**baseline.__dict__, "opacity": opacity})
    first = watermark_placement_geometry((700, 450), baseline, 0)
    second = watermark_placement_geometry((700, 450), changed, 0)
    assert first is not None and second is not None
    assert (first.x, first.y, first.width, first.height, first.visible_left, first.visible_top, first.visible_right, first.visible_bottom) == (
        second.x, second.y, second.width, second.height, second.visible_left, second.visible_top, second.visible_right, second.visible_bottom,
    )


def test_geometry_exposes_raster_and_visible_alpha_bounds_separately(tmp_path: Path) -> None:
    logo = _padded_logo(tmp_path / "padding.png")
    settings = WatermarkSettings(enabled=True, kind="image", image_path=str(logo), trim_transparent=False, rotation=0, opacity=0)
    geometry = watermark_geometry(settings)
    try:
        assert geometry.raster_size == (300, 200)
        assert geometry.visible_bounds == (40, 20, 250, 170)
    finally:
        geometry.close()


def test_fully_transparent_or_corrupt_logo_is_a_domain_error(tmp_path: Path) -> None:
    blank = tmp_path / "blank.png"; Image.new("RGBA", (20, 20), (0, 0, 0, 0)).save(blank)
    with pytest.raises(WatermarkImageContentError, match="não possui conteúdo visível"):
        validate_watermark_settings(WatermarkSettings(enabled=True, kind="image", image_path=str(blank)))
    corrupt = tmp_path / "corrupt.png"; corrupt.write_bytes(b"not an image")
    with pytest.raises(ValueError):
        validate_watermark_settings(WatermarkSettings(enabled=True, kind="image", image_path=str(corrupt)))


def test_visible_content_larger_than_canvas_is_not_silently_clipped(tmp_path: Path) -> None:
    logo = _padded_logo(tmp_path / "too-large.png")
    settings = WatermarkSettings(enabled=True, kind="image", image_path=str(logo), trim_transparent=False, position="top_left")
    assert watermark_placement_geometry((80, 60), settings, 0) is None
    with pytest.raises(WatermarkPlacementUnavailableError, match="não cabe"):
        apply_watermark(Image.new("RGBA", (80, 60)), settings, 0)


def test_intelligent_uses_visible_alpha_for_region_and_protection(tmp_path: Path) -> None:
    logo = _padded_logo(tmp_path / "smart.png")
    settings = WatermarkSettings(enabled=True, kind="image", image_path=str(logo), trim_transparent=False,
        position="intelligent", intelligent_region="top_right", margin=12, opacity=100, intelligent_safety_margin=12)
    image = Image.new("RGB", (700, 500), "white")
    layout = SimpleNamespace(start_y=0, end_y=500, output_width=700)
    blocked = [ProtectedRegion(420, 0, 700, 210, "balloon", .99, "semantic_hard")]
    unavailable = suggest_placement(image, settings, 0, 0, [layout], {0}, blocked).placement
    assert unavailable.status == "Sem posição segura"
    fallback = WatermarkSettings(**{**settings.__dict__, "intelligent_allow_outside_region": True})
    placement = suggest_placement(image, fallback, 0, 0, [layout], {0}, blocked).placement
    assert placement.status in {"Ótima", "Boa", "Aceitável"}
    visible = (placement.x + placement.visible_left, placement.y + placement.visible_top,
        placement.x + placement.visible_left + placement.visible_width, placement.y + placement.visible_top + placement.visible_height)
    assert not (visible[0] < 700 and visible[2] > 420 and visible[1] < 210 and visible[3] > 0)


@pytest.mark.parametrize("region_name", ["top_left", "top_right", "bottom_left", "bottom_right"])
@pytest.mark.parametrize("distance", [0, 4, 20])
def test_intelligent_confirmed_protection_is_never_disabled_by_zero_distance(tmp_path: Path, region_name: str, distance: int) -> None:
    logo = _padded_logo(tmp_path / f"{region_name}-{distance}.png")
    settings = WatermarkSettings(enabled=True, kind="image", image_path=str(logo), trim_transparent=False,
        image_scale_percent=20, rotation=15, opacity=100, position="intelligent", intelligent_region=region_name,
        margin=0, intelligent_safety_margin=distance)
    image = Image.new("RGB", (400, 300), "white")
    layout = SimpleNamespace(start_y=0, end_y=300, output_width=400)
    regions = {
        "top_left": (0, 0, 160, 120), "top_right": (240, 0, 400, 120),
        "bottom_left": (0, 180, 160, 300), "bottom_right": (240, 180, 400, 300),
    }
    x1, y1, x2, y2 = regions[region_name]
    protected = [ProtectedRegion(x1, y1, x2, y2, "text", .99, "semantic_hard")]
    blocked = suggest_placement(image, settings, 0, 0, [layout], {0}, protected).placement
    assert blocked.status == "Sem posição segura"
    fallback = WatermarkSettings(**{**settings.__dict__, "intelligent_allow_outside_region": True})
    accepted = suggest_placement(image, fallback, 0, 0, [layout], {0}, protected).placement
    assert accepted.status in {"Ótima", "Boa", "Aceitável"}
    visible = (accepted.x + accepted.visible_left, accepted.y + accepted.visible_top,
        accepted.x + accepted.visible_left + accepted.visible_width, accepted.y + accepted.visible_top + accepted.visible_height)
    expanded = (x1 - distance, y1 - distance, x2 + distance, y2 + distance)
    assert not (visible[0] < expanded[2] and visible[2] > expanded[0] and visible[1] < expanded[3] and visible[3] > expanded[1])


def test_rejected_intelligent_candidate_is_never_previewed_or_exported(tmp_path: Path) -> None:
    source = tmp_path / "caso-ctd-realista.png"; Image.new("RGB", (360, 260), "#f7f7f7").save(source)
    logo = _padded_logo(tmp_path / "logo.png")
    base = WatermarkSettings(enabled=True, kind="image", image_path=str(logo), trim_transparent=False,
        image_scale_percent=20, opacity=100, position="intelligent", intelligent_region="top_right",
        margin=0, intelligent_safety_margin=0)
    layout = SimpleNamespace(start_y=0, end_y=260, output_width=360)
    # Mimics a confirmed CTD box in the requested upper-right region.
    diagnostic = suggest_placement(Image.new("RGB", (360, 260), "white"), base, 0, 0, [layout], {0}, [
        ProtectedRegion(210, 0, 360, 104, "text", .99, "semantic_hard"),
    ])
    assert diagnostic.placement.status == "Sem posição segura"
    settings = WatermarkSettings(**{**base.__dict__, "placements": (diagnostic.placement,)})
    with Image.open(source) as original:
        preview = apply_watermark(original, settings, 0)
        assert preview.convert("RGBA").tobytes() == original.convert("RGBA").tobytes()
    items, errors = load_image_items([source]); assert not errors
    chapter = build_chapter_plan(items)
    output = tmp_path / "export"; output.mkdir()
    with pytest.raises(WatermarkPlacementUnavailableError, match="segura"):
        export_composition(chapter, output, ExportSettings("PNG", watermark=settings))


def test_repeat_uses_only_complete_visible_instances(tmp_path: Path) -> None:
    logo = _padded_logo(tmp_path / "repeat-complete.png")
    settings = WatermarkSettings(enabled=True, kind="image", image_path=str(logo), trim_transparent=False,
        image_scale_percent=20, rotation=45, opacity=100, position="top_left", margin=0, repeat=True, repeat_spacing=7)
    placement = watermark_placement_geometry((120, 90), settings, 0)
    assert placement is not None
    geometry = watermark_geometry(settings)
    try:
        origins = watermark_repeat_origins((120, 90), geometry, (placement.x, placement.y), settings.repeat_spacing)
        assert origins
        for origin in origins:
            left, top, right, bottom = geometry.visible_rect(origin)
            assert 0 <= left < right <= 120 and 0 <= top < bottom <= 90
        expected = Image.new("RGBA", (120, 90), (0, 0, 0, 0))
        for origin in origins:
            expected.alpha_composite(geometry.layer, origin)
        expected_bytes = expected.tobytes()
        expected.close()
    finally:
        geometry.close()
    rendered = apply_watermark(Image.new("RGBA", (120, 90), (0, 0, 0, 0)), settings, 0)
    assert rendered.tobytes() == expected_bytes


@pytest.mark.parametrize("target_format", ["PNG", "JPG", "WEBP"])
def test_resolved_intelligent_preview_and_export_share_visible_bounds(tmp_path: Path, target_format: str) -> None:
    source = tmp_path / "capítulo.png"; Image.new("RGB", (360, 260), "#203050").save(source)
    logo = _padded_logo(tmp_path / "logo unicode ç.png")
    items, errors = load_image_items([source]); assert not errors
    chapter = build_chapter_plan(items)
    base = WatermarkSettings(enabled=True, kind="image", image_path=str(logo), trim_transparent=False,
        position="intelligent", intelligent_region="free", margin=17, rotation=23, image_scale_percent=40, opacity=100)
    layout = SimpleNamespace(start_y=0, end_y=260, output_width=360)
    placement = suggest_placement(Image.new("RGB", (360, 260), "#203050"), base, 0, 0, [layout], {0}, []).placement
    settings = WatermarkSettings(**{**base.__dict__, "placements": (placement,)})
    preview = apply_watermark(chapter.render_segment(0), settings, 0)
    output = tmp_path / target_format; output.mkdir()
    report = export_composition(chapter, output, ExportSettings(target_format, quality=100, webp_lossless=True, watermark=settings))
    with Image.open(report[0]) as exported:
        first, second = _red_box(preview), _red_box(exported)
        assert all(abs(left - right) <= 1 for left, right in zip(first, second))


def test_schedule_is_inclusive_and_repeat_never_creates_visible_pixels_outside_canvas(tmp_path: Path) -> None:
    logo = _padded_logo(tmp_path / "repeat.png")
    settings = WatermarkSettings(enabled=True, kind="image", image_path=str(logo), trim_transparent=False,
        position="top_left", margin=9, image_scale_percent=20, repeat=True, repeat_spacing=7,
        apply_to="range", range_start=2, range_end=20, range_interval=3, opacity=100)
    assert [index + 1 for index in range(22) if __import__("lobistitch.production", fromlist=["watermark_applies"]).watermark_applies(settings, index)] == [2, 5, 8, 11, 14, 17, 20]
    rendered = apply_watermark(Image.new("RGBA", (120, 90), (0, 0, 0, 0)), WatermarkSettings(**{**settings.__dict__, "apply_to": "all"}), 0)
    left, top, right, bottom = _visible_box(rendered)
    assert 0 <= left < right <= 120 and 0 <= top < bottom <= 90


def test_drag_and_snap_use_visible_bounds_instead_of_transparent_raster() -> None:
    app = _app()
    preview = PreviewWidget(); preview.resize(520, 400); preview.show()
    # The raster origin is outside the canvas only through transparent pixels;
    # its visible content starts at (10, 12), which is the interactive box.
    placement = WatermarkPlacement(0, -30, -8, 300, 200, "Manual", manual=True,
        visible_left=40, visible_top=20, visible_right=250, visible_bottom=170)
    preview.set_composition(Image.new("RGB", (500, 350), "white"), [], watermark_placement=placement,
        editable_watermark_index=0, watermark_output_height=350, watermark_snap_enabled=True, watermark_snap_tolerance=8)
    app.processEvents()
    spy = QSignalSpy(preview.watermarkMoveRequested)
    start = preview.mapFromScene(QPointF(80, 70))
    near_right = preview.mapFromScene(QPointF(486, 95))
    QTest.mousePress(preview.viewport(), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, start)
    QTest.mouseMove(preview.viewport(), near_right)
    QTest.mouseRelease(preview.viewport(), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, near_right)
    assert spy.count() == 1
    moved = spy.at(0)
    # Signal stores raster origin; adding the inset proves the visible mark,
    # not its transparent canvas, snapped flush with the right edge.
    assert moved[1] + placement.visible_left + placement.visible_width == 500
    preview.close()
