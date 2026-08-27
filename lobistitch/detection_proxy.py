"""Experimental reduced-resolution detector input; never alters originals."""

from __future__ import annotations

from dataclasses import replace

from PIL import Image

from .models import ImageItem, SemanticRegion
from .semantic import SemanticAnalysis, SemanticAnalyzer
from .stitcher import CancellationToken


SUPPORTED_PROXY_SCALES = (1.0, 0.75, 0.5)


def proxy_size(width: int, height: int, scale: float) -> tuple[int, int]:
    if scale not in SUPPORTED_PROXY_SCALES:
        raise ValueError("Escala experimental deve ser 1.0, 0.75 ou 0.5.")
    return max(1, round(width * scale)), max(1, round(height * scale))


def remap_region(region: SemanticRegion, scale_x: float, scale_y: float) -> SemanticRegion:
    return replace(
        region,
        x1=round(region.x1 / scale_x), y1=round(region.y1 / scale_y),
        x2=round(region.x2 / scale_x), y2=round(region.y2 / scale_y),
        metadata={**region.metadata, "experimental_proxy_scale": scale_x},
    )


def _iou(first: SemanticRegion, second: SemanticRegion) -> float:
    left, top = max(first.x1, second.x1), max(first.y1, second.y1)
    right, bottom = min(first.x2, second.x2), min(first.y2, second.y2)
    intersection = max(0, right - left) * max(0, bottom - top)
    first_area = max(0, first.x2 - first.x1) * max(0, first.y2 - first.y1)
    second_area = max(0, second.x2 - second.x1) * max(0, second.y2 - second.y1)
    return intersection / max(1, first_area + second_area - intersection)


def compare_region_sets(reference: list[SemanticRegion], candidate: list[SemanticRegion]) -> dict[str, float | int]:
    """Quality evidence for proxy experiments, independent from wall time."""
    matched = 0
    for expected in reference:
        if any(actual.kind == expected.kind and _iou(expected, actual) >= 0.5 for actual in candidate):
            matched += 1
    by_kind = {}
    for kind in ("text", "balloon"):
        expected = [region for region in reference if region.kind == kind]
        found = sum(
            any(actual.kind == kind and _iou(region, actual) >= 0.5 for actual in candidate)
            for region in expected
        )
        by_kind[f"{kind}_recall"] = round(found / max(1, len(expected)), 4) if expected else 1.0
    return {
        "reference_regions": len(reference), "candidate_regions": len(candidate),
        "region_recall": round(matched / max(1, len(reference)), 4) if reference else 1.0,
        **by_kind,
    }


def analyze_with_proxy(
    analyzer: SemanticAnalyzer,
    item: ImageItem,
    image: Image.Image,
    scale: float,
    cancellation: CancellationToken | None = None,
    focus_positions: tuple[int, ...] = (),
) -> SemanticAnalysis:
    """Run the existing detectors on a proxy and restore original coordinates.

    This is intentionally opt-in benchmark infrastructure. CTD already has a
    fixed 1024 graph and the balloon detector already resizes internally, so
    production does not use an extra downscale without measured quality data.
    """
    width, height = proxy_size(image.width, image.height, scale)
    if (width, height) == image.size:
        return analyzer.analyze(item, image, cancellation, focus_positions)
    proxy = image.resize((width, height), Image.Resampling.BILINEAR)
    proxy_item = replace(item, width=width, height=height)
    scaled_focus = tuple(round(value * height / image.height) for value in focus_positions)
    result = analyzer.analyze(proxy_item, proxy, cancellation, scaled_focus)
    sx, sy = width / image.width, height / image.height
    return SemanticAnalysis(
        [remap_region(region, sx, sy) for region in result.regions],
        result.status, result.from_cache,
        (*result.notes, f"Experimento proxy {scale:.0%}; coordenadas restauradas para o original."),
    )
