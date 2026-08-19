from pathlib import Path

from PIL import Image

from smart_stitch.image_io import load_image_items
from smart_stitch.models import CutCandidate, CutStatus
from smart_stitch.stitcher import compose_images, set_manual_cut


def _save(path: Path, color: str, size: tuple[int, int]) -> Path:
    Image.new("RGB", size, color).save(path)
    return path


def test_vertical_composition_keeps_order_and_pixels(tmp_path: Path) -> None:
    items, errors = load_image_items([
        _save(tmp_path / "1.png", "red", (4, 2)),
        _save(tmp_path / "2.png", "blue", (4, 3)),
    ])
    assert not errors
    composition = compose_images(items)
    assert composition.image.size == (4, 5)
    assert composition.image.getpixel((1, 0)) == (255, 0, 0)
    assert composition.image.getpixel((1, 1)) == (255, 0, 0)
    assert composition.image.getpixel((1, 2)) == (0, 0, 255)
    assert composition.image.getpixel((1, 4)) == (0, 0, 255)


def test_output_images_are_contiguous_without_lost_or_duplicated_rows(tmp_path: Path) -> None:
    source = Image.new("L", (2, 9))
    for y in range(9):
        for x in range(2):
            source.putpixel((x, y), y)
    path = tmp_path / "1.png"
    source.save(path)
    items, _ = load_image_items([path])
    composition = compose_images(items)
    composition.cuts = [CutCandidate(3, 3, 0.0, CutStatus.SAFE, "test"), CutCandidate(6, 6, 0.0, CutStatus.SAFE, "test")]
    outputs = composition.output_images()
    assert [output.height for output in outputs] == [3, 3, 3]
    reconstructed = [pixel for output in outputs for pixel in output.convert("L").tobytes()[::2]]
    assert reconstructed == list(range(9))


def test_manual_cut_rejects_empty_or_too_small_segments(tmp_path: Path) -> None:
    path = _save(tmp_path / "1.png", "white", (4, 100))
    items, _ = load_image_items([path])
    composition = compose_images(items)
    composition.cuts = [CutCandidate(50, 50, 0.0, CutStatus.SAFE, "test")]
    set_manual_cut(composition, 0, 40)
    assert composition.cuts[0].status is CutStatus.MANUAL
    assert composition.cuts[0].suggested_y == 40
