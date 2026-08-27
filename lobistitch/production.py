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


@dataclass(frozen=True)
class ResizeAssessment:
    original_width: int
    target_width: int
    scale: float
    extreme: bool
    reason: str


@dataclass
class WatermarkGeometry:
    """One transformed raster and its pre-opacity visible-alpha geometry."""

    layer: Image.Image
    visible_bounds: tuple[int, int, int, int]

    @property
    def raster_size(self) -> tuple[int, int]: return self.layer.size
    @property
    def visible_size(self) -> tuple[int, int]:
        left, top, right, bottom = self.visible_bounds
        return max(1, right - left), max(1, bottom - top)

    def close(self) -> None: self.layer.close()

    def visible_rect(self, origin: tuple[int, int]) -> tuple[int, int, int, int]:
        """Return the output-relative rectangle occupied by visible pixels."""
        left, top, right, bottom = self.visible_bounds
        return origin[0] + left, origin[1] + top, origin[0] + right, origin[1] + bottom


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
    if settings.apply_to == "all":
        return True
    if settings.apply_to == "selected":
        return output_index in settings.selected_outputs
    if settings.apply_to == "range":
        # The interface deliberately speaks in output numbers (1, 2, 3), while
        # the renderer uses zero-based indexes.  Keep that boundary here.
        number = output_index + 1
        start = max(1, settings.range_start)
        end = max(start, settings.range_end)
        return start <= number <= end and (number - start) % max(1, settings.range_interval) == 0
    return False


def validate_watermark_settings(settings: WatermarkSettings | None) -> None:
    if not settings or not settings.enabled:
        return
    if settings.kind == "image":
        if not settings.image_path:
            raise WatermarkImageUnavailableError("A marca d'água de imagem está ativada, mas nenhuma imagem foi selecionada.")
        if not Path(settings.image_path).is_file():
            raise WatermarkImageUnavailableError(f"A imagem da marca d'água não foi encontrada: {settings.image_path}")
        try:
            with Image.open(settings.image_path) as source:
                image = source.convert("RGBA")
        except OSError as error:
            raise WatermarkImageUnavailableError("A imagem de marca d'água não pôde ser aberta.") from error
        try:
            if image.getchannel("A").getbbox() is None:
                raise WatermarkImageContentError("A imagem de marca d'água não possui conteúdo visível.")
        finally:
            image.close()
    if settings.repeat and settings.repeat_spacing < 1:
        raise ValueError("O espaçamento da marca d'água repetida deve ser maior que zero.")


class WatermarkImageUnavailableError(ValueError):
    """A configured logo is absent; callers can offer a recovery action."""


class WatermarkImageContentError(ValueError):
    """An image mark exists but has no visible alpha content."""


class WatermarkPlacementUnavailableError(ValueError):
    """Visible watermark content cannot fit in the requested output."""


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


def _watermark_layer(settings: WatermarkSettings, cached_image: Image.Image | None = None, *, apply_opacity: bool = True) -> Image.Image:
    if settings.kind == "image":
        if cached_image is None:
            if settings.enabled or settings.image_path:
                # Bounds may be requested by the editor before the mark is
                # applied.  Never let Pillow leak a raw FileNotFoundError.
                if settings.enabled:
                    validate_watermark_settings(settings)
                elif not Path(settings.image_path).is_file():
                    raise WatermarkImageUnavailableError(f"A imagem da marca d'água não foi encontrada: {settings.image_path}")
            if not settings.image_path:
                return Image.new("RGBA", (1, 1))
            with Image.open(settings.image_path) as source:
                cached_image = source.convert("RGBA")
        layer = cached_image.copy()
        if "A" in layer.getbands() and layer.getchannel("A").getbbox() is None:
            layer.close()
            raise WatermarkImageContentError("A imagem de marca d'água não possui conteúdo visível.")
        if settings.trim_transparent and "A" in layer.getbands():
            # Trim and anchoring intentionally share the same definition of
            # visible alpha.  The source remains untouched.
            bounds = watermark_visible_bounds(layer)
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
    return _set_opacity(layer, settings.opacity) if apply_opacity else layer


def watermark_layer(settings: WatermarkSettings, cached_image: Image.Image | None = None) -> Image.Image:
    """Rendered watermark raster.  Geometry callers should use watermark_geometry."""
    return _watermark_layer(settings, cached_image)


def watermark_geometry(settings: WatermarkSettings, cached_image: Image.Image | None = None) -> WatermarkGeometry:
    """Build the exact transformed raster and bounds used by both preview/export.

    Bounds are deliberately measured before global opacity: 0% opacity hides
    pixels but must not move the mark, its anchor, hitbox or semantic area.
    """
    base = _watermark_layer(settings, cached_image, apply_opacity=False)
    try:
        bounds = watermark_visible_bounds(base)
        layer = _set_opacity(base, settings.opacity)
    finally:
        base.close()
    return WatermarkGeometry(layer, bounds)


def watermark_bounds(settings: WatermarkSettings, cached_image: Image.Image | None = None) -> tuple[int, int]:
    """Actual rotated bounding box used both by the smart placer and renderer."""
    geometry = watermark_geometry(settings, cached_image)
    try:
        return geometry.raster_size
    finally:
        geometry.close()


def watermark_visible_bounds(layer: Image.Image) -> tuple[int, int, int, int]:
    """Return the non-transparent content box of an already-rendered layer.

    Rotation and text padding create transparent pixels around the raster.  A
    fixed margin is a *visible-content* margin, not a margin from that
    temporary transparent canvas.
    """
    if "A" in layer.getbands():
        alpha = layer.getchannel("A")
        try:
            maximum = alpha.getextrema()[1]
            if maximum:
                # Ignore alpha residue equivalent to <= 3/255 while keeping
                # the rule stable after the user's global opacity is applied.
                threshold = max(0, round(maximum * 3 / 255))
                if threshold:
                    visible = alpha.point(lambda value: 255 if value > threshold else 0)
                    try:
                        bounds = visible.getbbox()
                    finally:
                        visible.close()
                else:
                    bounds = alpha.getbbox()
                if bounds is not None:
                    return bounds
        finally:
            alpha.close()
    return 0, 0, layer.width, layer.height


def _anchored_origin(
    canvas_size: tuple[int, int], layer: Image.Image, position: str, margin: int,
    custom_x_percent: int = 50, custom_y_percent: int = 50,
    visible_bounds: tuple[int, int, int, int] | None = None,
) -> tuple[int, int]:
    """Resolve all conventional anchors from the same visible geometry."""
    canvas_width, canvas_height = canvas_size
    left, top, right, bottom = visible_bounds or watermark_visible_bounds(layer)
    visible_width, visible_height = max(1, right - left), max(1, bottom - top)
    positions = {
        "top_left": (margin - left, margin - top),
        "top_right": (canvas_width - visible_width - margin - left, margin - top),
        "bottom_left": (margin - left, canvas_height - visible_height - margin - top),
        "bottom_right": (canvas_width - visible_width - margin - left, canvas_height - visible_height - margin - top),
        "center": ((canvas_width - visible_width) // 2 - left, (canvas_height - visible_height) // 2 - top),
    }
    if position == "custom":
        x = round((canvas_width - visible_width) * max(0, min(100, custom_x_percent)) / 100) - left
        y = round((canvas_height - visible_height) * max(0, min(100, custom_y_percent)) / 100) - top
    else:
        x, y = positions.get(position, positions["bottom_right"])

    # The layer itself may hang outside only where it is transparent.  Clamp
    # against the visible box so the composited artwork stays inside output.
    minimum_x, maximum_x = -left, canvas_width - right
    minimum_y, maximum_y = -top, canvas_height - bottom
    if maximum_x < minimum_x:
        x = (minimum_x + maximum_x) // 2
    else:
        x = max(minimum_x, min(maximum_x, x))
    if maximum_y < minimum_y:
        y = (minimum_y + maximum_y) // 2
    else:
        y = max(minimum_y, min(maximum_y, y))
    return x, y


def _clamp_visible_origin(
    canvas_size: tuple[int, int], visible_bounds: tuple[int, int, int, int], origin: tuple[int, int],
) -> tuple[int, int] | None:
    """Keep visible artwork in canvas; transparent raster may legally hang out."""
    canvas_width, canvas_height = canvas_size
    left, top, right, bottom = visible_bounds
    minimum_x, maximum_x = -left, canvas_width - right
    minimum_y, maximum_y = -top, canvas_height - bottom
    if maximum_x < minimum_x or maximum_y < minimum_y:
        return None
    return max(minimum_x, min(maximum_x, origin[0])), max(minimum_y, min(maximum_y, origin[1]))


def clamp_watermark_origin(
    canvas_size: tuple[int, int], settings: WatermarkSettings, x: int, y: int,
    cached_image: Image.Image | None = None,
) -> tuple[int, int] | None:
    """Clamp a stored raster origin by its visible content, not transparent padding."""
    geometry = watermark_geometry(settings, cached_image)
    try:
        return _clamp_visible_origin(canvas_size, geometry.visible_bounds, (x, y))
    finally:
        geometry.close()


def watermark_repeat_origins(
    canvas_size: tuple[int, int], geometry: WatermarkGeometry, origin: tuple[int, int], spacing: int,
) -> tuple[tuple[int, int], ...]:
    """Return only complete repeated instances, using the canonical visible box.

    The renderer must never compose a clipped last copy while the intelligent
    scorer reasons about a different rectangle.  Transparent raster padding is
    allowed outside the canvas; visible content is not.
    """
    width, height = canvas_size
    left, top, right, bottom = geometry.visible_bounds
    step_x = geometry.raster_size[0] + max(1, spacing)
    step_y = geometry.raster_size[1] + max(1, spacing)
    origins: list[tuple[int, int]] = []
    for y in range(origin[1], height, step_y):
        for x in range(origin[0], width, step_x):
            if x + left >= 0 and y + top >= 0 and x + right <= width and y + bottom <= height:
                origins.append((x, y))
    return tuple(origins)


def _position(canvas: Image.Image, geometry: WatermarkGeometry, settings: WatermarkSettings, output_index: int) -> tuple[int, int] | None:
    margin = max(0, settings.margin)
    if settings.position == "intelligent":
        placement = settings.placement_for(output_index)
        # An automatic diagnostic is not an instruction to render.  In
        # particular, a "Sem posição segura" candidate may carry coordinates
        # purely to explain why it was rejected.  Rendering it used to turn a
        # correctly detected CTD/balloon collision into an exported overlap.
        if placement is None or (not placement.manual and placement.status not in {"Ótima", "Boa", "Aceitável"}):
            return None
        origin = (placement.x, placement.y)
        # Smart/manual placements are persisted decisions.  Do not silently
        # clamp an old one into a new semantic area after an appearance/output
        # change: require a fresh decision instead.
        return origin if _clamp_visible_origin((canvas.width, canvas.height), geometry.visible_bounds, origin) == origin else None
    origin = _anchored_origin(
        (canvas.width, canvas.height), geometry.layer, settings.position, margin,
        settings.custom_x_percent, settings.custom_y_percent, geometry.visible_bounds,
    )
    return _clamp_visible_origin((canvas.width, canvas.height), geometry.visible_bounds, origin)


def watermark_placement_geometry(
    canvas_size: tuple[int, int], settings: WatermarkSettings | None, output_index: int,
    cached_image: Image.Image | None = None,
) -> WatermarkPlacement | None:
    """Resolve the canonical raster origin plus visible bounds for one output."""
    if not watermark_applies(settings, output_index):
        return None
    assert settings is not None
    geometry = watermark_geometry(settings, cached_image)
    try:
        canvas = Image.new("RGBA", canvas_size)
        try:
            origin = _position(canvas, geometry, settings, output_index)
        finally:
            canvas.close()
        if origin is None:
            return None
        existing = settings.placement_for(output_index)
        status = existing.status if settings.position == "intelligent" and existing is not None else "Fixa"
        reason = existing.reason if settings.position == "intelligent" and existing is not None else "Posição definida pelo modo atual."
        return WatermarkPlacement(
            output_index, origin[0], origin[1], *geometry.raster_size, status, reason,
            *( (existing.score, existing.manual, existing.automatic_x, existing.automatic_y, existing.automatic_status, existing.automatic_reason) if existing else (None, False, None, None, None, None) ),
            *geometry.visible_bounds,
        )
    finally:
        geometry.close()


def resolved_watermark_placement(
    canvas_size: tuple[int, int], settings: WatermarkSettings | None, output_index: int,
    cached_image: Image.Image | None = None,
) -> WatermarkPlacement | None:
    """Resolve the exact output-relative rectangle used by the shared renderer."""
    return watermark_placement_geometry(canvas_size, settings, output_index, cached_image)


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
    geometry = watermark_geometry(settings, cached_image)
    layer = geometry.layer
    if layer.width <= 1 or layer.height <= 1:
        geometry.close(); return image.copy()
    result = image.convert("RGBA")
    origin = _position(result, geometry, settings, output_index)
    if origin is None:
        geometry.close()
        if settings.position == "intelligent":
            return image.copy()
        if settings.kind == "image":
            raise WatermarkPlacementUnavailableError(
                "A marca d'água visível não cabe nesta saída; reduza a escala ou escolha uma saída maior."
            )
        return image.copy()
    if settings.repeat:
        for repeated_origin in watermark_repeat_origins(result.size, geometry, origin, settings.repeat_spacing):
            result.alpha_composite(layer, repeated_origin)
    else:
        result.alpha_composite(layer, origin)
    geometry.close()
    if image.mode == "RGB":
        return result.convert("RGB")
    if image.mode == "L":
        return result.convert("L")
    return result
