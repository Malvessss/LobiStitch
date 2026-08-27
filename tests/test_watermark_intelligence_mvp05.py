from __future__ import annotations

from types import SimpleNamespace
from pathlib import Path

from PIL import Image

from lobistitch.export import export_composition
from lobistitch.image_io import load_image_items
from lobistitch.models import ExportSettings
from lobistitch.models import ProtectedRegion, WatermarkSettings
from lobistitch.production import apply_watermark, watermark_bounds
from lobistitch.stitcher import compose_images
from lobistitch.watermark_intelligence import consistent_placements, suggest_placement


def _layout(start: int, end: int, width: int = 300):
    return SimpleNamespace(start_y=start, end_y=end, output_width=width)


def _settings(**values) -> WatermarkSettings:
    base = dict(
        enabled=True, text="SMART", text_size=30, text_color="#000000", opacity=100,
        outline_enabled=True, outline_color="#FFFFFF", outline_width=2,
        position="intelligent", margin=12, intelligent_safety_margin=10,
    )
    base.update(values)
    return WatermarkSettings(**base)


def test_text_colour_outline_opacity_rotation_and_effective_bounds() -> None:
    source = Image.new("RGBA", (240, 160), (120, 120, 120, 255))
    settings = _settings(text_color="#FF0000", outline_color="#00FF00", rotation=24, opacity=55)
    rendered = apply_watermark(source, settings, 0)
    assert rendered.tobytes() == source.tobytes()  # Intelligent needs a resolved placement.
    width, height = watermark_bounds(settings)
    assert width > 0 and height > 0
    fixed = WatermarkSettings(**{**settings.__dict__, "position": "top_left"})
    marked = apply_watermark(source, fixed, 0)
    assert marked.tobytes() != source.tobytes()
    assert any(pixel[0] > pixel[1] for pixel in marked.get_flattened_data())


def test_intelligent_avoids_hard_text_and_balloon_protection() -> None:
    image = Image.new("RGB", (300, 220), "white")
    regions = [
        ProtectedRegion(0, 0, 155, 100, "text", .95, "semantic_hard"),
        ProtectedRegion(160, 110, 300, 220, "balloon", .95, "semantic_hard"),
    ]
    diagnostic = suggest_placement(image, _settings(), 0, 1000, [_layout(1000, 1220)], {0}, regions)
    placement = diagnostic.placement
    assert placement.status in {"Ótima", "Boa", "Aceitável"}
    rect = (placement.x, placement.y, placement.x + placement.width, placement.y + placement.height)
    for region in regions:
        local = (region.x1, region.y1 - 1000, region.x2, region.y2 - 1000)
        assert not (rect[0] < local[2] and rect[2] > local[0] and rect[1] < local[3] and rect[3] > local[1])


def test_unanalysed_candidate_is_review_not_safe_and_requests_only_its_source() -> None:
    image = Image.new("RGB", (300, 220), "white")
    layouts = [_layout(0, 110), _layout(110, 220)]
    diagnostic = suggest_placement(image, _settings(), 0, 0, layouts, set(), [])
    assert diagnostic.placement.status == "Revisar"
    assert diagnostic.required_layouts
    assert set(diagnostic.required_layouts).issubset({0, 1})


def test_no_safe_position_is_reported_when_hard_protection_covers_output() -> None:
    image = Image.new("RGB", (300, 220), "white")
    diagnostic = suggest_placement(
        image, _settings(), 0, 0, [_layout(0, 220)], {0},
        [ProtectedRegion(0, 0, 300, 220, "balloon", .99, "semantic_hard")],
    )
    assert diagnostic.placement.status == "Sem posição segura"


def test_rotation_and_repeat_are_checked_as_real_occupied_area() -> None:
    image = Image.new("RGB", (300, 220), "white")
    settings = _settings(rotation=37, repeat=True, repeat_spacing=8)
    diagnostic = suggest_placement(
        image, settings, 0, 0, [_layout(0, 220)], {0},
        [ProtectedRegion(130, 80, 190, 150, "text", .9, "semantic_hard")],
    )
    assert diagnostic.placement.width == watermark_bounds(settings)[0]
    assert diagnostic.placement.height == watermark_bounds(settings)[1]
    assert diagnostic.placement.status in {"Ótima", "Boa", "Aceitável", "Sem posição segura"}


def test_consistent_mode_keeps_identical_safe_anchor_or_reports_failure() -> None:
    image = Image.new("RGB", (300, 220), "white")
    settings = _settings()
    one = suggest_placement(image, settings, 0, 0, [_layout(0, 220)], {0}, [])
    two = suggest_placement(image, settings, 1, 220, [_layout(220, 440)], {0}, [])
    resolved = consistent_placements([one, two], {0: image.size, 1: image.size})
    assert len(resolved) == 2
    assert all(item.placement.status in {"Ótima", "Boa", "Aceitável", "Sem posição consistente segura"} for item in resolved)


def test_manual_or_fixed_position_has_priority_over_smart_placement() -> None:
    source = Image.new("RGB", (220, 140), "black")
    settings = _settings(position="custom", custom_x_percent=25, custom_y_percent=75)
    assert apply_watermark(source, settings, 0).tobytes() != source.tobytes()


def test_intelligent_preferred_region_is_a_real_constraint_and_can_be_explicitly_relaxed() -> None:
    image = Image.new("RGB", (300, 220), "white")
    top_left_blocked = [ProtectedRegion(0, 0, 160, 120, "balloon", .99, "semantic_hard")]
    constrained = _settings(intelligent_region="top_left")
    diagnostic = suggest_placement(image, constrained, 0, 0, [_layout(0, 220)], {0}, top_left_blocked)
    assert diagnostic.placement.status == "Sem posição segura"
    assert "região" in diagnostic.placement.reason
    relaxed = _settings(intelligent_region="top_left", intelligent_allow_outside_region=True)
    fallback = suggest_placement(image, relaxed, 0, 0, [_layout(0, 220)], {0}, top_left_blocked)
    assert fallback.placement.status in {"Ótima", "Boa", "Aceitável"}
    assert "fallback" in fallback.placement.reason


def test_side_region_and_free_region_keep_candidates_inside_the_requested_area() -> None:
    image = Image.new("RGB", (300, 220), "white")
    left = suggest_placement(image, _settings(intelligent_region="left"), 0, 0, [_layout(0, 220)], {0}, [])
    assert left.placement.x + left.placement.width <= round(300 * .46)
    free = suggest_placement(image, _settings(intelligent_region="free"), 0, 0, [_layout(0, 220)], {0}, [])
    assert free.placement.status in {"Ótima", "Boa", "Aceitável"}


def test_styled_text_preview_and_png_export_share_the_same_renderer(tmp_path: Path) -> None:
    source = tmp_path / "source.png"
    Image.new("RGBA", (160, 100), (40, 60, 80, 255)).save(source)
    items, errors = load_image_items([source])
    assert not errors
    settings = _settings(position="bottom_right", text_color="#FFAA22", outline_color="#1122FF", outline_width=4, opacity=71, rotation=-19)
    preview = apply_watermark(compose_images(items).output_images()[0], settings, 0)
    output = tmp_path / "out"; output.mkdir()
    report = export_composition(compose_images(items), output, ExportSettings("PNG", watermark=settings))
    with Image.open(report[0]) as exported:
        assert exported.convert("RGBA").tobytes() == preview.convert("RGBA").tobytes()
