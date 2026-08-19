from pathlib import Path

from PIL import Image

from smart_stitch.image_io import load_image_items, natural_sort_key


def test_natural_ordering_handles_numeric_names() -> None:
    names = ["11.jpg", "2.jpg", "10.jpg", "1.jpg"]
    assert sorted(names, key=natural_sort_key) == ["1.jpg", "2.jpg", "10.jpg", "11.jpg"]


def test_loading_sorts_and_reports_dimensions(tmp_path: Path) -> None:
    paths = []
    for name, size in [("10.png", (5, 7)), ("2.png", (3, 4)), ("1.png", (2, 8))]:
        path = tmp_path / name
        Image.new("RGB", size, "white").save(path)
        paths.append(path)
    items, errors = load_image_items(paths)
    assert not errors
    assert [item.name for item in items] == ["1.png", "2.png", "10.png"]
    assert [(item.width, item.height) for item in items] == [(2, 8), (3, 4), (5, 7)]


def test_loading_isolates_corrupt_empty_wrong_extension_and_duplicate_inputs(tmp_path: Path) -> None:
    valid = tmp_path / "página muito pequena α.png"
    Image.new("LA", (1, 1), (120, 80)).save(valid)
    corrupt = tmp_path / "corrupt.webp"; corrupt.write_bytes(b"not an image")
    empty = tmp_path / "empty.jpg"; empty.write_bytes(b"")
    unsupported = tmp_path / "image.gif"; Image.new("RGB", (2, 2)).save(unsupported)
    items, errors = load_image_items([valid, valid, corrupt, empty, unsupported])
    assert len(items) == 1 and items[0].name == valid.name
    assert len(errors) == 3
    assert any("Formato não suportado" in error for error in errors)
