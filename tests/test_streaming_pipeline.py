from pathlib import Path

import pytest
from PIL import Image

from smart_stitch.export import export_composition
from smart_stitch.image_io import load_image_items
from smart_stitch.models import ExportSettings
from smart_stitch.stitcher import (
    CancellationToken,
    OperationCancelled,
    build_chapter_plan,
    compose_images,
    plan_chapter_cuts,
    plan_cuts,
)


def _chapter_items(tmp_path: Path, count: int, height: int = 5):
    tmp_path.mkdir(parents=True, exist_ok=True)
    paths = []
    for index in range(count):
        image = Image.new("L", (3, height))
        for y in range(height):
            image.paste((index * height + y) % 256, (0, y, image.width, y + 1))
        path = tmp_path / f"{index + 1:03d}.png"
        image.save(path)
        paths.append(path)
    items, errors = load_image_items(paths)
    assert not errors
    return items


def _planned_chapter(tmp_path: Path, count: int):
    chapter = build_chapter_plan(_chapter_items(tmp_path, count))
    return plan_chapter_cuts(chapter, maximum_height=20, window_percent=15, minimum_segment_height=2)


def test_many_images_stream_to_contiguous_outputs_without_full_chapter_bitmap(tmp_path: Path) -> None:
    chapter = _planned_chapter(tmp_path, 80)

    reconstructed_rows = []
    for output in chapter.iter_output_images():
        red = output.convert("RGB").getchannel("R")
        reconstructed_rows.extend(red.crop((0, y, 1, y + 1)).getpixel((0, 0)) for y in range(red.height))

    assert reconstructed_rows == [value % 256 for value in range(80 * 5)]
    assert chapter.total_height == 400
    assert all(segment.height <= 20 for segment in chapter.segments())


def test_working_set_bound_stays_constant_when_chapter_height_grows(tmp_path: Path) -> None:
    short = _planned_chapter(tmp_path / "short", 12)
    long = _planned_chapter(tmp_path / "long", 120)

    assert long.total_height == short.total_height * 10
    assert long.working_set_pixel_bound == short.working_set_pixel_bound
    assert long.working_set_pixel_bound < long.width * long.total_height


def test_streaming_plan_keeps_existing_cut_choice_for_a_local_window(tmp_path: Path) -> None:
    items = _chapter_items(tmp_path, 8, height=8)
    legacy = plan_cuts(compose_images(items), maximum_height=20, window_percent=15, minimum_segment_height=2)
    streaming = plan_chapter_cuts(build_chapter_plan(items), maximum_height=20, window_percent=15, minimum_segment_height=2)

    assert [cut.diagnostic_record(index) for index, cut in enumerate(streaming.cuts, start=1)] == [
        cut.diagnostic_record(index) for index, cut in enumerate(legacy.cuts, start=1)
    ]


def test_cancelled_streaming_export_leaves_no_output_files(tmp_path: Path) -> None:
    chapter = _planned_chapter(tmp_path / "chapter", 20)
    output_dir = tmp_path / "output"
    output_dir.mkdir()
    cancellation = CancellationToken()

    def cancel_after_first_output(percent: int, _message: str) -> None:
        if percent >= 1:
            cancellation.cancel()

    with pytest.raises(OperationCancelled):
        export_composition(
            chapter,
            output_dir,
            ExportSettings("PNG"),
            progress=cancel_after_first_output,
            cancellation=cancellation,
        )
    assert not list(output_dir.iterdir())
