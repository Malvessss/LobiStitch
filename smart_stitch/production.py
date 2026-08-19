"""Small, shared production transforms used by preview and export.

This module deliberately knows nothing about cuts, semantic inference, or Qt.
It receives one already-rendered output at a time, which keeps the large
chapter pipeline incremental and makes preview/export use the same renderer.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from PIL import Image, ImageColor, ImageDraw, ImageFont

from .models import WatermarkPlacement, WatermarkSettings


_RESAMPLE_FILTERS = {
    "nearest": Image.Resampling.NEAREST,
    "bilinear": Image.Resampling.BILINEAR,
    "bicubic": Image.Resampling.BICUBIC,
    "lanczos": Image.Resampling.LANCZOS,
}

PRODUCTION_PRESETS: dict[str, dict[str, object]] = {
    "Alta qualidade": {"format": "WEBP", "quality": 92, "compression": 6, "webp_lossless": False, "resize_quality": "Alta", "resize_filter": "lanczos"},
    "Compacto": {"format": "WEBP", "quality": 76, "compression": 7, "webp_lossless": False, "resize_quality": "Padrão", "resize_filter": "bicubic"},
    "Lossless": {"format": "WEBP", "quality": 100, "compression": 6, "webp_lossless": True, "resize_quality": "Alta", "resize_filter": "lanczos"},
}


class WatermarkImageUnavailableError(ValueError):
    """The configured image watermark cannot be read from its saved path."""


def validate_watermark_image(settings: WatermarkSettings | None) -> None:
    """Fail with an actionable message instead of letting Pillow raise Errno 2."""
    if not settings or not settings.enabled or settings.kind != "image":
        return
    path = Path(settings.image_path)
    if not settings.image_path or not path.is_file():
        location = settings.image_path or "(nenhuma imagem foi selecionada)"
        raise WatermarkImageUnavailableError(
            f"A imagem da marca d’água não foi encontrada: {location}"
        )


@dataclass(frozen=True)
class ResizeAssessment:
    original_width: int
    target_width: int
    scale: float
    extreme: bool
    reason: str


def assess_resize(original_widths: list[int], target_width: int) -> ResizeAssessment | None:
    """Warn about likely input errors while retaining an explicit override."""
    if not original_widths or target_width <= 0:
        return None
    reference = max(original_widths)
    scale = target_width / max(1, reference)
    extreme = target_width < 64 or scale < .10
    reason = ""
    if extreme:
        reason = f"Largura original de referência: {reference}px; largura final: {target_width}px; redução: {(1 - scale) * 100:.1f}%."
    return ResizeAssessment(reference, target_width, scale, extreme, reason)


def resample_filter(name: str) -> Image.Resampling:
    """Return a stable Pillow filter, defaulting conservatively to Lanczos."""
    return _RESAMPLE_FILTERS.get(name.casefold(), Image.Resampling.LANCZOS)


def resize_quality_filter(quality: str) -> str:
    """Map simple UI choices to a renderer filter without exposing math by default."""
    return {"Rápida": "bilinear", "Padrão": "bicubic", "Alta": "lanczos"}.get(quality, "lanczos")


def watermark_applies(settings: WatermarkSettings | None, output_index: int) -> bool:
    if not settings or not settings.enabled:
        return False
    return settings.apply_to == "all" or output_index in settings.selected_outputs


def validate_watermark_settings(settings: WatermarkSettings | None) -> None:
    if not settings or not settings.enabled:
        return
    if settings.kind == "image":
        if not settings.image_path:
            raise ValueError("A marca d'água de imagem está ativada, mas nenhuma imagem foi selecionada.")
        if not Path(settings.image_path).is_file():
            raise ValueError(f"A imagem da marca d'água não foi encontrada: {settings.image_path}")
    if settings.repeat and settings.repeat_spacing < 1:
        raise ValueError("O espaçamento da marca d'água repetida deve ser maior que zero.")


def _system_font(size: int) -> ImageFont.ImageFont:
    candidates = [
        Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts" / "segoeui.ttf",
        Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts" / "arial.ttf",
    ]
    for candidate in candidates:
        if candidate.is_file():
            return ImageFont.truetype(str(candidate), size)
    return ImageFont.load_default()


def _load_font(settings: WatermarkSettings) -> ImageFont.ImageFont:
    if settings.font_path:
        try:
            return ImageFont.truetype(settings.font_path, max(1, settings.text_size))
        except OSError:
            pass
    return _system_font(max(1, settings.text_size))


def _set_opacity(image: Image.Image, opacity: int) -> Image.Image:
    image = image.convert("RGBA")
    alpha = image.getchannel("A")
    alpha = alpha.point(lambda value: value * max(0, min(100, opacity)) // 100)
    image.putalpha(alpha)
    return image


def _color(value: str, fallback: str) -> tuple[int, int, int, int]:
    """Accept Qt-style hexadecimal colours without letting a bad value break export."""
    try:
        red, green, blue = ImageColor.getrgb(value)
        return red, green, blue, 255
    except ValueError:
        red, green, blue = ImageColor.getrgb(fallback)
        return red, green, blue, 255


def watermark_layer(settings: WatermarkSettings, cached_image: Image.Image | None = None) -> Image.Image:
    if settings.kind == "image":
        if cached_image is None:
            if not settings.image_path:
                return Image.new("RGBA", (1, 1))
            validate_watermark_image(settings)
            with Image.open(settings.image_path) as source:
                cached_image = source.convert("RGBA")
        layer = cached_image.copy()
        if settings.trim_transparent and "A" in layer.getbands():
            # Alpha > 3 keeps antialias, soft shadows and glow while removing
            # padding that is effectively invisible.  The source is untouched.
            visible = layer.getchannel("A").point(lambda alpha: 255 if alpha > 3 else 0)
            bounds = visible.getbbox()
            visible.close()
            if bounds is not None and bounds != (0, 0, layer.width, layer.height):
                trimmed = layer.crop(bounds)
                layer.close()
                layer = trimmed
        scale = max(1, settings.image_scale_percent) / 100
        if scale != 1:
            layer = layer.resize(
                (max(1, round(layer.width * scale)), max(1, round(layer.height * scale))),
                Image.Resampling.LANCZOS,
            )
    else:
        font = _load_font(settings)
        text = settings.text or "LobiStitch"
        probe = Image.new("RGBA", (1, 1))
        outline = max(0, settings.outline_width) if settings.outline_enabled else 0
        box = ImageDraw.Draw(probe).textbbox((0, 0), text, font=font, stroke_width=outline)
        width, height = max(1, box[2] - box[0]), max(1, box[3] - box[1])
        padding = max(2, outline + 2)
        layer = Image.new("RGBA", (width + padding * 2, height + padding * 2), (0, 0, 0, 0))
        ImageDraw.Draw(layer).text(
            (padding - box[0], padding - box[1]), text, font=font, fill=_color(settings.text_color, "#FFFFFF"),
            stroke_width=outline, stroke_fill=_color(settings.outline_color, "#000000"),
        )
    if settings.rotation:
        layer = layer.rotate(settings.rotation, expand=True, resample=Image.Resampling.BICUBIC)
    return _set_opacity(layer, settings.opacity)


def watermark_bounds(settings: WatermarkSettings, cached_image: Image.Image | None = None) -> tuple[int, int]:
    """Actual rotated bounding box used both by the smart placer and renderer."""
    layer = watermark_layer(settings, cached_image)
    try:
        return layer.size
    finally:
        layer.close()


def _position(canvas: Image.Image, layer: Image.Image, settings: WatermarkSettings, output_index: int) -> tuple[int, int] | None:
    margin = max(0, settings.margin)
    positions = {
        "top_left": (margin, margin),
        "top_right": (canvas.width - layer.width - margin, margin),
        "bottom_left": (margin, canvas.height - layer.height - margin),
        "bottom_right": (canvas.width - layer.width - margin, canvas.height - layer.height - margin),
        "center": ((canvas.width - layer.width) // 2, (canvas.height - layer.height) // 2),
    }
    if settings.position == "intelligent":
        placement = settings.placement_for(output_index)
        if placement is None:
            return None
        return max(0, min(canvas.width - layer.width, placement.x)), max(0, min(canvas.height - layer.height, placement.y))
    if settings.position == "custom":
        x = round((canvas.width - layer.width) * max(0, min(100, settings.custom_x_percent)) / 100)
        y = round((canvas.height - layer.height) * max(0, min(100, settings.custom_y_percent)) / 100)
    else:
        x, y = positions.get(settings.position, positions["bottom_right"])
    return max(0, x), max(0, y)


def resolved_watermark_placement(
    canvas_size: tuple[int, int], settings: WatermarkSettings | None, output_index: int,
    cached_image: Image.Image | None = None,
) -> WatermarkPlacement | None:
    """Resolve the exact output-relative rectangle used by the shared renderer."""
    if not watermark_applies(settings, output_index):
        return None
    assert settings is not None
    layer = watermark_layer(settings, cached_image)
    try:
        if layer.width <= 1 or layer.height <= 1:
            return None
        canvas = Image.new("RGBA", canvas_size)
        try:
            origin = _position(canvas, layer, settings, output_index)
        finally:
            canvas.close()
        if origin is None:
            return None
        existing = settings.placement_for(output_index)
        if existing is not None:
            return existing
        return WatermarkPlacement(output_index, origin[0], origin[1], layer.width, layer.height, "Fixa", "Posição definida pelo modo atual.")
    finally:
        layer.close()


def apply_watermark(
    image: Image.Image,
    settings: WatermarkSettings | None,
    output_index: int,
    cached_image: Image.Image | None = None,
) -> Image.Image:
    """Return one output with its conventional watermark, without mutating input."""
    if not watermark_applies(settings, output_index):
        return image.copy()
    assert settings is not None
    layer = watermark_layer(settings, cached_image)
    if layer.width <= 1 or layer.height <= 1:
        return image.copy()
    result = image.convert("RGBA")
    origin = _position(result, layer, settings, output_index)
    if origin is None:
        return image.copy()
    if settings.repeat:
        spacing = max(1, settings.repeat_spacing)
        step_x, step_y = layer.width + spacing, layer.height + spacing
        for y in range(origin[1], result.height, step_y):
            for x in range(origin[0], result.width, step_x):
                result.alpha_composite(layer, (x, y))
    else:
        result.alpha_composite(layer, origin)
    if image.mode == "RGB":
        return result.convert("RGB")
    if image.mode == "L":
        return result.convert("L")
    return result
