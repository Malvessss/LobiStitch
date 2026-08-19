from hashlib import sha256
from pathlib import Path

from PIL import Image

from smart_stitch.export import export_composition
from smart_stitch.image_io import load_image_items
from smart_stitch.models import CutCandidate, CutStatus, ExportSettings
from smart_stitch.stitcher import compose_images


def test_export_creates_new_pngs_without_modifying_sources(tmp_path: Path) -> None:
    source = tmp_path / "input.png"
    Image.new("RGBA", (4, 8), (10, 20, 30, 120)).save(source)
    before = sha256(source.read_bytes()).hexdigest()
    items, _ = load_image_items([source])
    composition = compose_images(items)
    composition.cuts = [CutCandidate(4, 4, 0.0, CutStatus.SAFE, "test")]
    output_dir = tmp_path / "output"
    output_dir.mkdir()
    paths = export_composition(composition, output_dir, ExportSettings("PNG", compression=6))
    assert [path.name for path in paths] == ["smart_stitch_001.png", "smart_stitch_002.png"]
    assert all(path.exists() for path in paths)
    assert sha256(source.read_bytes()).hexdigest() == before


def test_export_supports_jpg_and_webp(tmp_path: Path) -> None:
    source = tmp_path / "input.png"
    Image.new("RGBA", (4, 4), (10, 20, 30, 120)).save(source)
    items, _ = load_image_items([source])
    composition = compose_images(items)
    for image_format, extension in [("JPG", ".jpg"), ("WEBP", ".webp")]:
        output_dir = tmp_path / image_format.lower()
        output_dir.mkdir()
        paths = export_composition(composition, output_dir, ExportSettings(image_format, quality=85))
        assert len(paths) == 1
        assert paths[0].suffix == extension
        with Image.open(paths[0]) as exported:
            assert exported.size == (4, 4)


def test_export_uses_configured_name_pattern_and_can_fail_on_existing_file(tmp_path: Path) -> None:
    source = tmp_path / "input.png"
    Image.new("RGB", (4, 4), "white").save(source)
    items, _ = load_image_items([source])
    composition = compose_images(items)
    output_dir = tmp_path / "output"
    output_dir.mkdir()
    settings = ExportSettings("PNG", name_pattern="capitulo_{index:02d}", existing_policy="error")

    paths = export_composition(composition, output_dir, settings)
    assert paths[0].name == "capitulo_01.png"

    import pytest
    with pytest.raises(FileExistsError):
        export_composition(composition, output_dir, settings)
