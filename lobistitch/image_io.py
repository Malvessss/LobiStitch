from __future__ import annotations

import re
from pathlib import Path

from PIL import Image, UnidentifiedImageError

from .models import ImageItem

SUPPORTED_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp"}


def natural_sort_key(value: str) -> list[object]:
    return [int(part) if part.isdigit() else part.casefold() for part in re.split(r"(\d+)", value)]


def load_image_item(path: str | Path) -> ImageItem:
    image_path = Path(path)
    if image_path.suffix.casefold() not in SUPPORTED_EXTENSIONS:
        raise ValueError(f"Formato não suportado: {image_path.name}")
    try:
        with Image.open(image_path) as image:
            image.verify()
        with Image.open(image_path) as image:
            return ImageItem(
                path=image_path.resolve(),
                name=image_path.name,
                width=image.width,
                height=image.height,
                image_format=(image.format or image_path.suffix.lstrip(".")).upper(),
            )
    except (OSError, UnidentifiedImageError) as error:
        raise ValueError(f"Não foi possível abrir {image_path.name}: {error}") from error


def load_image_items(paths: list[str | Path]) -> tuple[list[ImageItem], list[str]]:
    items: list[ImageItem] = []
    errors: list[str] = []
    seen: set[Path] = set()
    for path in paths:
        resolved = Path(path).resolve()
        if resolved in seen:
            continue
        seen.add(resolved)
        try:
            items.append(load_image_item(resolved))
        except ValueError as error:
            errors.append(str(error))
    items.sort(key=lambda item: natural_sort_key(item.name))
    return items, errors
