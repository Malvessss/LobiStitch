"""Conservative smart watermark placement using existing LobiStitch evidence.

No detector lives here.  The caller supplies the already-normalized semantic
and protection regions, plus coverage information for source layouts.  An
unanalysed source is deliberately never treated as an empty/safe area.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from statistics import fmean

from PIL import Image, ImageColor, ImageStat

from .models import ProtectedRegion, SemanticRegion, WatermarkPlacement, WatermarkSettings
from .production import WatermarkGeometry, watermark_geometry, watermark_repeat_origins


@dataclass(frozen=True)
class PlacementDiagnostics:
    placement: WatermarkPlacement
    required_layouts: tuple[int, ...] = ()
    candidates_considered: int = 0


@dataclass(frozen=True)
class _Candidate:
    x: int
    y: int
    width: int
    height: int
    score: float
    collision: bool
    complete_coverage: bool
    layouts: tuple[int, ...]
    raster_x: int
    raster_y: int
    visible_bounds: tuple[int, int, int, int]


def _intersects(a: tuple[int, int, int, int], b: tuple[int, int, int, int]) -> bool:
    return a[0] < b[2] and a[2] > b[0] and a[1] < b[3] and a[3] > b[1]


def _expanded(region: ProtectedRegion, margin: int, offset_y: int) -> tuple[int, int, int, int]:
    return (region.x1 - margin, region.y1 - offset_y - margin, region.x2 + margin, region.y2 - offset_y + margin)


def _origins(width: int, height: int, content_width: int, content_height: int, margin: int) -> list[tuple[int, int]]:
    if content_width > width - margin * 2 or content_height > height - margin * 2:
        return []
    max_x, max_y = width - content_width - margin, height - content_height - margin
    anchors = [(margin, margin), (max_x, margin), (margin, max_y), (max_x, max_y), ((width - content_width) // 2, (height - content_height) // 2)]
    step_x, step_y = max(32, content_width // 2), max(32, content_height // 2)
    for y in range(margin, max_y + 1, step_y):
        for x in range(margin, max_x + 1, step_x):
            anchors.append((x, y))
    return list(dict.fromkeys((max(0, x), max(0, y)) for x, y in anchors))


def _preferred_region(image: Image.Image, name: str, margin: int) -> tuple[int, int, int, int]:
    """Return a meaningful, output-relative region constraint.

    This is intentionally a constraint rather than a weak preference: an
    intelligent watermark requested for a corner must not quietly jump across
    the page.  The zones overlap slightly so a normal-sized mark can still fit
    near their natural boundaries.
    """
    left, top, right, bottom = margin, margin, image.width - margin, image.height - margin
    # Corners and sides are real spatial constraints.  A mark requested in
    # the bottom-left must not end up on the centre boundary merely because
    # that happens to be easier to score.
    top_limit = top + round(max(0, bottom - top) * .40)
    bottom_limit = bottom - round(max(0, bottom - top) * .40)
    left_limit = left + round(max(0, right - left) * .40)
    right_limit = right - round(max(0, right - left) * .40)
    regions = {
        "top_left": (left, top, left_limit, top_limit),
        "top_right": (right_limit, top, right, top_limit),
        "bottom_left": (left, bottom_limit, left_limit, bottom),
        "bottom_right": (right_limit, bottom_limit, right, bottom),
        "left": (left, top, left_limit, bottom),
        "right": (right_limit, top, right, bottom),
        "free": (left, top, right, bottom),
    }
    return regions.get(name, regions["bottom_right"])


def _inside_region(rectangles: list[tuple[int, int, int, int]], region: tuple[int, int, int, int]) -> bool:
    return all(left >= region[0] and top >= region[1] and right <= region[2] and bottom <= region[3] for left, top, right, bottom in rectangles)


def _occupied_rectangles(
    candidate: tuple[int, int], image: Image.Image, geometry: WatermarkGeometry, settings: WatermarkSettings,
) -> list[tuple[int, int, int, int]]:
    """Use exactly the complete instances the shared renderer will compose."""
    if not settings.repeat:
        width, height = geometry.visible_size
        return [(candidate[0], candidate[1], candidate[0] + width, candidate[1] + height)]
    # Candidate coordinates name the visible origin for scoring.  The common
    # renderer takes the raster origin, so convert exactly once at this seam.
    raster_origin = candidate[0] - geometry.visible_bounds[0], candidate[1] - geometry.visible_bounds[1]
    return [geometry.visible_rect(origin) for origin in watermark_repeat_origins(image.size, geometry, raster_origin, settings.repeat_spacing)]


def _complexity(image: Image.Image, rectangles: list[tuple[int, int, int, int]]) -> float:
    values = []
    for left, top, right, bottom in rectangles:
        if right <= left or bottom <= top:
            continue
        values.append(min(1.0, ImageStat.Stat(image.crop((left, top, right, bottom)).convert("L")).var[0] / 2200.0))
    return fmean(values) if values else 1.0


def _contrast(image: Image.Image, rectangles: list[tuple[int, int, int, int]], settings: WatermarkSettings) -> float:
    try:
        color = ImageColor.getrgb(settings.text_color)
    except ValueError:
        color = (255, 255, 255)
    foreground = (0.2126 * color[0] + 0.7152 * color[1] + 0.0722 * color[2]) / 255
    backgrounds = []
    for rectangle in rectangles:
        backgrounds.append(ImageStat.Stat(image.crop(rectangle).convert("L")).mean[0] / 255)
    contrast = abs(foreground - (fmean(backgrounds) if backgrounds else .5))
    # An outline keeps a readable boundary even when the fill contrast is weak.
    return min(1.0, contrast + (.24 if settings.outline_enabled else 0.0))


def _candidate_layouts(rectangles: list[tuple[int, int, int, int]], layouts, segment_start_y: int) -> tuple[int, ...]:
    result = []
    for index, layout in enumerate(layouts):
        layout_rect = (0, layout.start_y - segment_start_y, layout.output_width, layout.end_y - segment_start_y)
        if any(_intersects(rectangle, layout_rect) for rectangle in rectangles):
            result.append(index)
    return tuple(result)


def candidates_for_output(
    image: Image.Image,
    settings: WatermarkSettings,
    segment_start_y: int,
    layouts,
    analyzed_layouts: set[int],
    protection_regions: list[ProtectedRegion],
) -> list[_Candidate]:
    geometry = watermark_geometry(settings)
    try:
        layer_size = geometry.raster_size
        visible_bounds = geometry.visible_bounds
        visible_size = geometry.visible_size
        margin = max(0, settings.margin)
        # The ProtectionMap already contains the confirmed text/balloon
        # geometry.  A zero distance adds *no* extra halo, but it never turns
        # that original protected area off.
        safety_margin = max(0, settings.intelligent_safety_margin)
        candidates = []
        preferred = _preferred_region(image, settings.intelligent_region, margin)
        for origin in _origins(image.width, image.height, *visible_size, margin):
            rectangles = _occupied_rectangles(origin, image, geometry, settings)
            if not rectangles or not _inside_region(rectangles, preferred):
                continue
            collision = any(
                _intersects(rectangle, _expanded(region, safety_margin, segment_start_y))
                for rectangle in rectangles for region in protection_regions
            )
            layouts_used = _candidate_layouts(rectangles, layouts, segment_start_y)
            complete = bool(layouts_used) and all(index in analyzed_layouts for index in layouts_used)
            complexity = _complexity(image, rectangles)
            contrast = _contrast(image, rectangles, settings)
            edge_penalty = min(origin[0], origin[1], image.width - origin[0] - visible_size[0], image.height - origin[1] - visible_size[1]) < margin
            score = contrast * 1.4 + (1 - complexity) * .9 - (.35 if edge_penalty else 0) - (5 if collision else 0) - (2 if not complete else 0)
            candidates.append(_Candidate(origin[0], origin[1], *layer_size, score, collision, complete, layouts_used, origin[0] - visible_bounds[0], origin[1] - visible_bounds[1], visible_bounds))
        return sorted(candidates, key=lambda candidate: candidate.score, reverse=True)
    finally:
        geometry.close()


def suggest_placement(
    image: Image.Image,
    settings: WatermarkSettings,
    output_index: int,
    segment_start_y: int,
    layouts,
    analyzed_layouts: set[int],
    protection_regions: list[ProtectedRegion],
) -> PlacementDiagnostics:
    geometry = watermark_geometry(settings)
    layer_size = geometry.raster_size
    visible_bounds = geometry.visible_bounds
    geometry.close()
    candidates = candidates_for_output(image, settings, segment_start_y, layouts, analyzed_layouts, protection_regions)
    used_fallback = False
    if (not candidates or not any(not candidate.collision for candidate in candidates)) and settings.intelligent_region != "free" and settings.intelligent_allow_outside_region:
        fallback_settings = WatermarkSettings(**{**settings.__dict__, "intelligent_region": "free"})
        fallback_candidates = candidates_for_output(image, fallback_settings, segment_start_y, layouts, analyzed_layouts, protection_regions)
        if fallback_candidates:
            candidates = fallback_candidates
            used_fallback = True
    safe = next((candidate for candidate in candidates if candidate.complete_coverage and not candidate.collision), None)
    if safe:
        quality = "Ótima" if safe.score >= 1.7 else "Boa" if safe.score >= 1.1 else "Aceitável"
        reason = "Área livre de proteção rígida, coberta pela análise semântica e com contraste/complexidade favoráveis."
        if used_fallback:
            reason = "Nenhuma posição coube na região preferida; usada área livre porque o fallback fora da região foi autorizado."
        placement = WatermarkPlacement(output_index, safe.raster_x, safe.raster_y, safe.width, safe.height, quality, reason, safe.score, False, safe.raster_x, safe.raster_y, quality, reason, *safe.visible_bounds)
        return PlacementDiagnostics(placement, candidates_considered=len(candidates))
    review = next((candidate for candidate in candidates if not candidate.collision), candidates[0] if candidates else None)
    if review is None:
        labels = {"top_left": "superior esquerda", "top_right": "superior direita", "bottom_left": "inferior esquerda", "bottom_right": "inferior direita", "left": "esquerda", "right": "direita", "free": "livre"}
        reason = f"Sem posição segura na região {labels.get(settings.intelligent_region, 'selecionada')}; nenhuma posição fora dela foi usada."
        if settings.intelligent_region == "free":
            reason = "A saída é menor que a marca d'água."
        return PlacementDiagnostics(WatermarkPlacement(output_index, 0, 0, layer_size[0], layer_size[1], "Sem posição segura", reason, visible_left=visible_bounds[0], visible_top=visible_bounds[1], visible_right=visible_bounds[2], visible_bottom=visible_bounds[3]), candidates_considered=0)
    reason = "Há candidato visual, mas sua fonte ainda não possui cobertura semântica; revise ou recalcule após a análise sob demanda."
    if review.collision:
        reason = "Nenhuma área livre de proteção rígida foi encontrada dentro da região preferida para a área efetiva da marca d'água."
    status = "Revisar" if not review.collision else "Sem posição segura"
    placement = WatermarkPlacement(output_index, review.raster_x, review.raster_y, review.width, review.height, status, reason, review.score, False, review.raster_x, review.raster_y, status, reason, *review.visible_bounds)
    required = tuple(index for index in review.layouts if index not in analyzed_layouts)
    return PlacementDiagnostics(placement, required, len(candidates))


def consistent_placements(diagnostics: list[PlacementDiagnostics], output_sizes: dict[int, tuple[int, int]]) -> list[PlacementDiagnostics]:
    """Keep only a common relative candidate when every selected output is safe."""
    if not diagnostics or any(item.placement.status not in {"Ótima", "Boa", "Aceitável"} for item in diagnostics):
        return [
            PlacementDiagnostics(
                replace(item.placement, status="Sem posição consistente segura", reason="Não existe posição comum comprovadamente segura em todas as saídas selecionadas."),
                item.required_layouts, item.candidates_considered,
            )
            for item in diagnostics
        ]
    # We do not force an identical pixel coordinate across differently sized outputs.
    # The shared solution is the same relative anchor family (closest of 3x3).
    anchors = {
        (
            round((item.placement.x + item.placement.visible_left) / max(1, output_sizes[item.placement.output_index][0] - item.placement.visible_width), 1),
            round((item.placement.y + item.placement.visible_top) / max(1, output_sizes[item.placement.output_index][1] - item.placement.visible_height), 1),
        )
        for item in diagnostics
    }
    if len(anchors) == 1:
        return diagnostics
    return [
        PlacementDiagnostics(
            replace(item.placement, status="Sem posição consistente segura", reason="As saídas possuem apenas posições seguras diferentes; adapte por saída ou escolha uma posição manual."),
            item.required_layouts, item.candidates_considered,
        )
        for item in diagnostics
    ]
