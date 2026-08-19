from __future__ import annotations

from pathlib import Path

import pytest
from PIL import Image

from smart_stitch.export import ExportReport, estimate_export_size, export_composition
from smart_stitch.image_io import load_image_items
from smart_stitch.models import CutCandidate, CutStatus, ExportSettings, WatermarkPlacement, WatermarkSettings
from smart_stitch.production import WatermarkImageUnavailableError, apply_watermark
from smart_stitch.stitcher import CancellationToken, OperationCancelled, build_chapter_plan, compose_images


def _items(tmp_path: Path, *images: tuple[str, tuple[int, int], str]) -> list:
    paths = []
    for name, size, color in images:
        path = tmp_path / name
        Image.new("RGBA", size, color).save(path)
        paths.append(path)
    loaded, errors = load_image_items(paths)
    assert not errors
    return loaded


@pytest.mark.parametrize("source_format,target_format", [("PNG", "JPG"), ("PNG", "WEBP"), ("JPEG", "PNG"), ("WEBP", "JPG")])
def test_production_converts_all_supported_formats(tmp_path: Path, source_format: str, target_format: str) -> None:
    source = tmp_path / f"input.{source_format.lower()}"
    source_image = Image.new("RGBA", (8, 6), (22, 44, 66, 140))
    if source_format == "JPEG":
        source_image = source_image.convert("RGB")
    source_image.save(source, format=source_format)
    items, errors = load_image_items([source])
    assert not errors
    output = tmp_path / "out"; output.mkdir()
    report = export_composition(compose_images(items), output, ExportSettings(target_format, quality=91))
    assert isinstance(report, ExportReport)
    with Image.open(report[0]) as image:
        assert image.size == (8, 6)
        if target_format == "JPG":
            assert image.mode == "RGB"


def test_webp_lossless_and_png_preserve_transparency(tmp_path: Path) -> None:
    items = _items(tmp_path, ("alpha.png", (5, 5), (10, 20, 30, 110)))
    for name, settings in (
        ("webp", ExportSettings("WEBP", webp_lossless=True)),
        ("png", ExportSettings("PNG", compression=9, png_optimize=True)),
    ):
        directory = tmp_path / name; directory.mkdir()
        report = export_composition(compose_images(items), directory, settings)
        with Image.open(report[0]) as image:
            assert image.convert("RGBA").getpixel((1, 1))[3] == 110


def test_resize_normalizes_width_without_unapproved_upscale_and_keeps_proportion(tmp_path: Path) -> None:
    items = _items(tmp_path, ("wide.png", (20, 10), "red"), ("small.png", (10, 10), "blue"))
    no_upscale = build_chapter_plan(items, target_width=20, allow_upscale=False, resize_filter_name="bicubic")
    assert [(layout.output_width, layout.output_height) for layout in no_upscale.layouts] == [(10, 10), (10, 5)]
    allowed = build_chapter_plan(items, target_width=20, allow_upscale=True, resize_filter_name="nearest")
    assert [(layout.output_width, layout.output_height) for layout in allowed.layouts] == [(20, 20), (20, 10)]
    assert allowed.layouts[0].resize_filter == "nearest"


def test_watermark_text_image_positions_custom_repeat_and_selected_outputs(tmp_path: Path) -> None:
    base = Image.new("RGBA", (80, 60), (0, 0, 0, 0))
    text = WatermarkSettings(enabled=True, text="X", text_size=24, opacity=100, position="top_left", margin=3)
    marked = apply_watermark(base, text, 0)
    assert marked.getbbox() is not None
    assert marked.getbbox()[0] <= 5 and marked.getbbox()[1] <= 5

    logo = tmp_path / "logo.png"
    Image.new("RGBA", (8, 6), (255, 0, 0, 255)).save(logo)
    image = WatermarkSettings(enabled=True, kind="image", image_path=str(logo), image_scale_percent=200, opacity=50, rotation=25, position="custom", custom_x_percent=50, custom_y_percent=50)
    assert apply_watermark(base, image, 0).getbbox() is not None
    selected = WatermarkSettings(enabled=True, text="S", opacity=100, apply_to="selected", selected_outputs=(1,))
    assert apply_watermark(base, selected, 0).getbbox() is None
    assert apply_watermark(base, selected, 1).getbbox() is not None
    repeated = WatermarkSettings(enabled=True, text="R", opacity=100, repeat=True, repeat_spacing=5)
    assert apply_watermark(base, repeated, 0).getbbox() is not None


def test_missing_image_watermark_fails_with_an_actionable_message_not_errno(tmp_path: Path) -> None:
    missing = tmp_path / "logo-movida.png"
    watermark = WatermarkSettings(enabled=True, kind="image", image_path=str(missing))

    with pytest.raises(WatermarkImageUnavailableError, match="imagem da marca d’água não foi encontrada"):
        apply_watermark(Image.new("RGBA", (32, 24), "white"), watermark, 0)


def test_preview_renderer_and_png_export_are_equivalent(tmp_path: Path) -> None:
    items = _items(tmp_path, ("source.png", (30, 20), "black"))
    chapter = build_chapter_plan(items)
    watermark = WatermarkSettings(enabled=True, text="Prévia", opacity=70, rotation=18, position="bottom_right")
    settings = ExportSettings("PNG", watermark=watermark)
    preview = apply_watermark(chapter.render_segment(0), watermark, 0)
    output = tmp_path / "out"; output.mkdir()
    report = export_composition(chapter, output, settings)
    with Image.open(report[0]) as exported:
        assert exported.convert("RGBA").tobytes() == preview.convert("RGBA").tobytes()


def test_transparent_logo_preview_and_export_share_the_same_renderer(tmp_path: Path) -> None:
    items = _items(tmp_path, ("source.png", (48, 32), "#17365D"))
    logo = tmp_path / "logo.png"
    Image.new("RGBA", (12, 9), (240, 20, 30, 180)).save(logo)
    watermark = WatermarkSettings(
        enabled=True, kind="image", image_path=str(logo), opacity=83, rotation=17,
        position="intelligent", placements=(WatermarkPlacement(0, 8, 7, 14, 13, "Manual", manual=True),),
    )
    chapter = build_chapter_plan(items)
    preview = apply_watermark(chapter.render_segment(0), watermark, 0)
    output = tmp_path / "out-logo"; output.mkdir()
    report = export_composition(chapter, output, ExportSettings("PNG", watermark=watermark))
    with Image.open(report[0]) as exported:
        assert exported.convert("RGBA").tobytes() == preview.convert("RGBA").tobytes()


@pytest.mark.parametrize("target_format", ["PNG", "JPG", "WEBP"])
@pytest.mark.parametrize("apply_to,selected_outputs,expected", [("all", (), (0, 1)), ("selected", (0,), (0,)), ("selected", (1,), (1,))])
def test_transparent_logo_survives_export_for_resolved_intelligent_and_manual_positions(
    tmp_path: Path, target_format: str, apply_to: str, selected_outputs: tuple[int, ...], expected: tuple[int, ...],
) -> None:
    """Regression for the old JPEG path, which re-encoded the unmarked source."""
    items = _items(tmp_path, ("one.png", (64, 40), "#183050"), ("two.png", (64, 40), "#183050"))
    chapter = build_chapter_plan(items)
    chapter.cuts = [CutCandidate(40, 40, 0.0, CutStatus.SAFE, "auto")]
    logo = tmp_path / "transparent-logo.png"
    logo_image = Image.new("RGBA", (16, 12), (0, 0, 0, 0))
    for x in range(3, 13):
        for y in range(2, 10):
            logo_image.putpixel((x, y), (245, 25, 30, 255))
    logo_image.save(logo)
    placements = (
        WatermarkPlacement(0, 4, 4, 16, 12, "Manual", manual=True, automatic_x=4, automatic_y=4),
        WatermarkPlacement(1, 4, 4, 16, 12, "Boa", manual=False, automatic_x=4, automatic_y=4),
    )
    watermark = WatermarkSettings(
        enabled=True, kind="image", image_path=str(logo), opacity=100, position="intelligent",
        apply_to=apply_to, selected_outputs=selected_outputs, placements=placements,
    )
    output = tmp_path / f"out-{target_format}-{apply_to}"; output.mkdir()
    report = export_composition(chapter, output, ExportSettings(target_format, quality=100, webp_lossless=True, watermark=watermark))
    assert report.watermarked_indexes == expected
    for index, path in enumerate(report.paths):
        with Image.open(path) as exported:
            pixels = list(exported.convert("RGB").get_flattened_data())
            red_pixels = sum(red > 180 and red > green * 2 and red > blue * 2 for red, green, blue in pixels)
            assert (red_pixels > 10) == (index in expected)


def test_estimate_is_bounded_and_export_does_not_touch_semantic_data(tmp_path: Path) -> None:
    items = _items(tmp_path, ("one.png", (30, 30), "white"), ("two.png", (30, 30), "black"))
    chapter = build_chapter_plan(items)
    chapter.semantic_status = "available"
    before = (chapter.semantic_status, list(chapter.semantic_regions), set(chapter.semantic_analyzed_layouts))
    estimate = estimate_export_size(chapter, ExportSettings("WEBP", quality=85))
    assert 0 < estimate.lower_bytes <= estimate.upper_bytes
    output = tmp_path / "out"; output.mkdir()
    export_composition(chapter, output, ExportSettings("WEBP", quality=85))
    assert (chapter.semantic_status, chapter.semantic_regions, chapter.semantic_analyzed_layouts) == before


def test_export_cancellation_keeps_output_directory_without_partial_files(tmp_path: Path) -> None:
    items = _items(tmp_path, ("one.png", (30, 30), "white"))
    output = tmp_path / "out"; output.mkdir()
    cancellation = CancellationToken(); cancellation.cancel()
    with pytest.raises(OperationCancelled):
        export_composition(compose_images(items), output, ExportSettings("PNG"), cancellation=cancellation)
    assert not list(output.iterdir())


def test_disk_full_failure_removes_operation_files_but_preserves_older_exports(tmp_path: Path, monkeypatch) -> None:
    items = _items(tmp_path, ("one.png", (30, 30), "white"))
    output = tmp_path / "out"; output.mkdir()
    older = output / "previous.png"; older.write_bytes(b"valid previous export")

    def fail_save(*_args, **_kwargs):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(Image.Image, "save", fail_save)
    with pytest.raises(OSError, match="espaço suficiente"):
        export_composition(compose_images(items), output, ExportSettings("PNG"))
    assert older.read_bytes() == b"valid previous export"
    assert list(output.iterdir()) == [older]
