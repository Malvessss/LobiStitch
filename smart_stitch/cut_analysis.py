from __future__ import annotations

from collections.abc import Iterable

from PIL import Image

from .models import CutCandidate, CutStatus, ProtectedRegion

_SAFE_RISK = 0.12


def calculate_ideal_limit(segment_start: int, maximum_height: int, total_height: int) -> int:
    """Return the preferred global Y limit for the current segment."""
    return min(segment_start + maximum_height, total_height)


def generate_candidates(ideal_y: int, above: int, below: int, minimum_y: int, maximum_y: int) -> list[int]:
    low = max(minimum_y, ideal_y - above)
    high = min(maximum_y, ideal_y + below)
    return list(range(low, high + 1)) if low <= high else []


def detect_protected_regions(image: Image.Image) -> list[ProtectedRegion]:
    """Mark horizontally dense/contrasty visual bands as protected.

    This deliberately conservative heuristic does not claim to identify text or
    balloons. It only says that a horizontal band visibly contains information.
    """
    gray = image.convert("L")
    width, height = gray.size
    protected_rows: list[bool] = []
    for y in range(height):
        pixels = gray.crop((0, y, width, y + 1)).tobytes()
        mean = sum(pixels) / max(1, width) / 255.0
        contrast = (max(pixels) - min(pixels)) / 255.0 if pixels else 0.0
        dark_fraction = sum(pixel < 80 for pixel in pixels) / max(1, width)
        # White/near-uniform backgrounds are candidates for a safe cut. Dark,
        # varied or high-contrast rows are treated as visual content.
        protected_rows.append(dark_fraction >= 0.08 or contrast >= 0.28 or mean <= 0.35)

    regions: list[ProtectedRegion] = []
    start: int | None = None
    for y, protected in enumerate(protected_rows + [False]):
        if protected and start is None:
            start = y
        elif not protected and start is not None:
            regions.append(
                ProtectedRegion(
                    x1=0,
                    y1=max(0, start - 1),
                    x2=width,
                    y2=min(height, y + 1),
                    kind="visual_detail",
                    confidence=0.55,
                )
            )
            start = None
    return regions


def line_risk(image: Image.Image, y: int, band_radius: int = 2) -> float:
    """Estimate local visual complexity on a 0..1 scale around a cut line."""
    gray = image if image.mode == "L" else image.convert("L")
    width, height = gray.size
    top = max(0, y - band_radius)
    bottom = min(height, y + band_radius + 1)
    band = gray.crop((0, top, width, bottom))
    pixels = band.tobytes()
    if not pixels:
        return 1.0
    mean = sum(pixels) / len(pixels)
    variance = sum((pixel - mean) ** 2 for pixel in pixels) / len(pixels)
    contrast = min(1.0, variance**0.5 / 96.0)
    dark_fraction = sum(pixel < 80 for pixel in pixels) / len(pixels)
    # A plain dark band is still unsafe even when it has no internal edges.
    darkness = max(0.0, (120.0 - mean) / 120.0)
    return min(1.0, 0.50 * contrast + 0.35 * dark_fraction + 0.15 * darkness)


def _crossed_regions(y: int, regions: Iterable[ProtectedRegion]) -> list[ProtectedRegion]:
    return [region for region in regions if region.crosses(y)]


def choose_cut(
    image: Image.Image,
    ideal_y: int,
    search_above: int,
    search_below: int,
    minimum_y: int,
    maximum_y: int,
    protected_regions: list[ProtectedRegion] | None = None,
    soft_regions: list[ProtectedRegion] | None = None,
) -> CutCandidate:
    """Choose the safest nearby line, or honestly return a review-needed cut."""
    regions = protected_regions if protected_regions is not None else detect_protected_regions(image)
    soft = soft_regions or []
    candidates = generate_candidates(ideal_y, search_above, search_below, minimum_y, maximum_y)
    safe: list[tuple[float, float, int]] = []
    for y in candidates:
        crossed = _crossed_regions(y, regions)
        risk = line_risk(image, y)
        if not crossed and risk <= _SAFE_RISK:
            distance = abs(y - ideal_y) / max(1, max(search_above, search_below))
            semantic_penalty = sum((region.confidence or 0.0) * 0.15 for region in soft if region.crosses(y))
            safe.append((risk * 0.7 + distance * 0.3 + semantic_penalty, risk, y))

    nearby = [region for region in regions if region.y1 <= max(candidates, default=ideal_y) and region.y2 >= min(candidates, default=ideal_y)]
    if not safe:
        return CutCandidate(
            ideal_y=ideal_y,
            suggested_y=ideal_y,
            score=None,
            status=CutStatus.NEEDS_REVIEW_NO_SAFE_LINE,
            reason="Nenhuma linha de baixo risco foi encontrada dentro da janela permitida.",
            protected_regions=nearby,
            risk=line_risk(image, ideal_y),
        )
    score, risk, selected_y = min(safe, key=lambda entry: (entry[0], abs(entry[2] - ideal_y)))
    status = CutStatus.SAFE if selected_y == ideal_y else CutStatus.SAFE_SHIFTED
    reason = "Linha de baixo risco próxima ao limite ideal."
    if status is CutStatus.SAFE_SHIFTED:
        reason = "Linha de baixo risco deslocada do limite ideal para evitar conteúdo visual."
    return CutCandidate(ideal_y, selected_y, score, status, reason, nearby, risk)
