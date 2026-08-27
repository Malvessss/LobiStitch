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
        contrast = (max(pixels) - min(pixels)) / 255.0 if pixels else 0.0
        # Uniformity is independent of luminance: an empty black, gray or
        # white row is not visual detail by itself.  Only contrast/structure
        # is contextual evidence here; semantic protections are handled
        # separately by ProtectionMap.
        protected_rows.append(contrast >= 0.28)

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
    # Risk measures local visual variation, not absolute luminance.  A plain
    # black band has the same zero risk as an equally uniform gray or white
    # band; dark artwork still produces variance/contrast and remains risky.
    return min(1.0, variance**0.5 / 96.0)


def _crossed_regions(y: int, regions: Iterable[ProtectedRegion]) -> list[ProtectedRegion]:
    return [region for region in regions if region.crosses(y)]


def _distance_to_region(y: int, region: ProtectedRegion) -> int:
    if region.crosses(y):
        return 0
    return min(abs(y - region.y1), abs(y - region.y2))


def choose_cut(
    image: Image.Image,
    ideal_y: int,
    search_above: int,
    search_below: int,
    minimum_y: int,
    maximum_y: int,
    protected_regions: list[ProtectedRegion] | None = None,
    soft_regions: list[ProtectedRegion] | None = None,
    confirmed_semantic_regions: list[ProtectedRegion] | None = None,
) -> CutCandidate:
    """Choose the safest nearby line, or honestly return a review-needed cut."""
    regions = protected_regions if protected_regions is not None else detect_protected_regions(image)
    # The default visual bands are still part of the legacy fallback decision,
    # but they must not be reported as semantic vetoes.  In the incremental
    # planner `regions` contains only confirmed text/balloon protections.
    semantic_regions = confirmed_semantic_regions if confirmed_semantic_regions is not None else [
        region for region in regions if region.kind in {"text", "balloon"}
    ]
    soft = soft_regions or []
    candidates = generate_candidates(ideal_y, search_above, search_below, minimum_y, maximum_y)
    safe: list[tuple[float, float, int]] = []
    guard_only: list[tuple[float, float, int]] = []
    semantic_blocked = 0
    semantic_clear = 0
    for y in candidates:
        crossed = _crossed_regions(y, regions)
        semantic_crossed = _crossed_regions(y, semantic_regions)
        if semantic_crossed:
            semantic_blocked += 1
        else:
            semantic_clear += 1
        risk = line_risk(image, y)
        if not crossed and risk <= _SAFE_RISK:
            distance = abs(y - ideal_y) / max(1, max(search_above, search_below))
            # Soft evidence is distance-sensitive.  It should lead the search
            # away from a nearby seam/detail but never veto a clean line the
            # way a confirmed semantic mask does.
            context_penalty = sum(
                (region.confidence or 0.35) * .10 * max(0.0, 1 - _distance_to_region(y, region) / 40)
                for region in soft
            )
            safe.append((risk * 0.7 + distance * 0.3 + context_penalty, risk, y))
        elif crossed and not semantic_crossed and risk <= _SAFE_RISK:
            # This line is visually clean and outside the real mask, but is
            # inside its small anti-rounding guard.  Keep it only as an
            # explicitly review-needed fallback; never promote it to SAFE.
            distance = abs(y - ideal_y) / max(1, max(search_above, search_below))
            guard_only.append((risk * 0.7 + distance * 0.3, risk, y))

    nearby = [region for region in regions if region.y1 <= max(candidates, default=ideal_y) and region.y2 >= min(candidates, default=ideal_y)]
    if not safe and guard_only:
        score, risk, selected_y = min(guard_only, key=lambda entry: (entry[0], abs(entry[2] - ideal_y)))
        return CutCandidate(
            ideal_y=ideal_y,
            suggested_y=selected_y,
            score=score,
            status=CutStatus.NEEDS_REVIEW_LOW_CONFIDENCE,
            reason="A linha livre mais próxima está dentro da margem de segurança semântica; revise antes de aceitar.",
            protected_regions=nearby,
            risk=risk,
            search_candidate_count=len(candidates),
            search_semantic_blocked_count=semantic_blocked,
            search_semantic_clear_count=semantic_clear,
            search_visual_clean_count=0,
            search_nearest_clean_y=selected_y,
            search_ideal_semantic_blocked=bool(_crossed_regions(ideal_y, semantic_regions)),
        )
    if not safe:
        return CutCandidate(
            ideal_y=ideal_y,
            suggested_y=ideal_y,
            score=None,
            status=CutStatus.NEEDS_REVIEW_NO_SAFE_LINE,
            reason="Nenhuma linha de baixo risco foi encontrada dentro da janela permitida.",
            protected_regions=nearby,
            risk=line_risk(image, ideal_y),
            search_candidate_count=len(candidates),
            search_semantic_blocked_count=semantic_blocked,
            search_semantic_clear_count=semantic_clear,
            search_visual_clean_count=0,
            search_nearest_clean_y=None,
            search_ideal_semantic_blocked=bool(_crossed_regions(ideal_y, semantic_regions)),
        )
    score, risk, selected_y = min(safe, key=lambda entry: (entry[0], abs(entry[2] - ideal_y)))
    status = CutStatus.SAFE if selected_y == ideal_y else CutStatus.SAFE_SHIFTED
    reason = "Linha de baixo risco próxima ao limite ideal."
    if status is CutStatus.SAFE_SHIFTED:
        reason = "Linha de baixo risco deslocada do limite ideal para evitar conteúdo visual."
    return CutCandidate(
        ideal_y, selected_y, score, status, reason, nearby, risk,
        search_candidate_count=len(candidates),
        search_semantic_blocked_count=semantic_blocked,
        search_semantic_clear_count=semantic_clear,
        search_visual_clean_count=len(safe),
        search_nearest_clean_y=min((entry[2] for entry in safe), key=lambda y: (abs(y - ideal_y), y)),
        search_ideal_semantic_blocked=bool(_crossed_regions(ideal_y, semantic_regions)),
    )
