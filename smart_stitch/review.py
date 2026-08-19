from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

from .models import CutCandidate, CutStatus
from .settings import ProcessingProfile


class ReviewLevel(str, Enum):
    NONE = "none"
    LOW = "low"
    ELEVATED = "elevated"
    HIGH = "high"


class ReviewFilter(str, Enum):
    ALL = "Todos"
    NEEDS_ATTENTION = "Revisar"
    HIGH_RISK = "Risco alto"
    ACCEPTED = "Aceitos"
    MANUAL = "Manuais"
    SAFE = "Seguros"


class ReviewExportPolicy(str, Enum):
    PROFILE = "Seguir perfil"
    CONFIRM_ONCE = "Confirmar uma vez"
    REQUIRE_INDIVIDUAL = "Exigir revisão individual"


@dataclass(frozen=True)
class ReviewSummary:
    safe: int = 0
    uncertain_low: int = 0
    uncertain_elevated: int = 0
    reviewed_accepted: int = 0
    reviewed_accepted_high: int = 0
    manual: int = 0
    high_risk: int = 0
    errors: int = 0

    @property
    def uncertain(self) -> int:
        return self.uncertain_low + self.uncertain_elevated

    @property
    def pending(self) -> int:
        return self.uncertain + self.high_risk + self.errors


@dataclass(frozen=True)
class ExportReviewDecision:
    allowed: bool
    confirmation_required: bool
    summary: ReviewSummary
    blockers: tuple[int, ...]
    uncertain: tuple[int, ...]
    explanation: str


def classify_automatic_cut(candidate: CutCandidate) -> CutCandidate:
    """Separate lack of proof from evidence that the proposed line is dangerous."""
    legacy_uncertain = candidate.status in {
        CutStatus.NEEDS_REVIEW_NO_SAFE_LINE,
        CutStatus.NEEDS_REVIEW_LOW_CONFIDENCE,
    }
    hard_crossings = [region for region in candidate.protected_regions if region.crosses(candidate.suggested_y)]
    semantic_crossings = [region for region in candidate.semantic_regions if region.crosses(candidate.suggested_y)]
    inherited_crossings = [risk for risk in candidate.inherited_risks if risk.crosses(candidate.suggested_y)]
    def distance_to_line(y1: int, y2: int) -> int:
        if y1 <= candidate.suggested_y < y2:
            return 0
        return min(abs(candidate.suggested_y - y1), abs(candidate.suggested_y - y2))

    hard_distance = min(
        (distance_to_line(region.y1, region.y2) for region in candidate.protected_regions),
        default=1_000_000,
    )
    semantic_distance = min(
        (distance_to_line(region.y1, region.y2) for region in candidate.semantic_regions),
        default=1_000_000,
    )
    inherited_distance = min(
        (distance_to_line(risk.y1, risk.y2) for risk in candidate.inherited_risks),
        default=1_000_000,
    )
    reasons: list[str] = []
    if hard_crossings:
        kinds = ", ".join(sorted({region.kind for region in hard_crossings}))
        reasons.append(f"A linha atravessa proteção rígida ({kinds}).")
    if semantic_crossings:
        kinds = ", ".join(sorted({region.kind for region in semantic_crossings}))
        reasons.append(f"Há evidência semântica sobre a linha ({kinds}).")
    if inherited_crossings:
        reasons.append("A linha coincide com borda ou emenda perigosa da origem.")

    if legacy_uncertain and (hard_crossings or inherited_crossings):
        candidate.status = CutStatus.HIGH_RISK
        candidate.review_level = ReviewLevel.HIGH.value
        candidate.review_reasons = reasons
    elif legacy_uncertain:
        candidate.status = CutStatus.UNCERTAIN
        # Several independent pieces of existing evidence define the review
        # level. None of them alone is promoted to false certainty or danger.
        high_confidence_nearby = any(
            region.confidence >= .70 and distance_to_line(region.y1, region.y2) <= 64
            for region in candidate.semantic_regions
        )
        visual_attention = candidate.risk is not None and candidate.risk >= .18
        displaced_far = abs(candidate.displacement) >= max(48, round(max(1, candidate.ideal_y) * .05))
        elevated = (
            hard_distance <= 32 or semantic_distance <= 32 or inherited_distance <= 32
            or high_confidence_nearby or visual_attention or displaced_far
            or candidate.semantic_status == "unavailable"
        )
        candidate.review_level = (ReviewLevel.ELEVATED if elevated else ReviewLevel.LOW).value
        if hard_distance <= 32:
            reasons.append(f"A proteção rígida mais próxima está a {hard_distance} px, sem cruzar a linha.")
        elif semantic_distance <= 32 or high_confidence_nearby:
            reasons.append("Há texto ou balão próximo, mas nenhuma proteção rígida confirmada cruza a linha.")
        if inherited_distance <= 32:
            reasons.append("Há borda ou emenda sinalizada próxima, sem cruzamento confirmado na linha.")
        if visual_attention:
            reasons.append("A heurística visual atribuiu risco que merece conferência.")
        if displaced_far:
            reasons.append("A posição ficou distante do limite ideal dentro da janela de procura.")
        if candidate.semantic_status == "unavailable":
            reasons.append("A camada semântica não estava totalmente disponível.")
        if not reasons:
            reasons.append("A análise visual não comprovou uma linha de baixo risco, mas não detectou proteção rígida atravessada.")
        candidate.review_reasons = reasons
    elif candidate.status in {CutStatus.SAFE, CutStatus.SAFE_SHIFTED}:
        candidate.review_level = ReviewLevel.NONE.value
        candidate.review_reasons = []
    return candidate


def summarize_review(cuts: list[CutCandidate]) -> ReviewSummary:
    values = dict(safe=0, uncertain_low=0, uncertain_elevated=0, reviewed_accepted=0, reviewed_accepted_high=0, manual=0, high_risk=0, errors=0)
    for cut in cuts:
        if cut.status in {CutStatus.SAFE, CutStatus.SAFE_SHIFTED}:
            values["safe"] += 1
        elif cut.status is CutStatus.UNCERTAIN:
            key = "uncertain_low" if cut.review_level == ReviewLevel.LOW.value else "uncertain_elevated"
            values[key] += 1
        elif cut.status is CutStatus.REVIEWED_ACCEPTED:
            values["reviewed_accepted"] += 1
            if cut.review_level == ReviewLevel.HIGH.value:
                values["reviewed_accepted_high"] += 1
        elif cut.status is CutStatus.MANUAL:
            values["manual"] += 1
        elif cut.status is CutStatus.HIGH_RISK:
            values["high_risk"] += 1
        else:
            values["errors"] += 1
    return ReviewSummary(**values)


def matches_filter(cut: CutCandidate, selected: ReviewFilter) -> bool:
    if selected is ReviewFilter.ALL:
        return True
    if selected is ReviewFilter.NEEDS_ATTENTION:
        return cut.status in {CutStatus.UNCERTAIN, CutStatus.HIGH_RISK, CutStatus.ERROR}
    if selected is ReviewFilter.HIGH_RISK:
        return cut.status is CutStatus.HIGH_RISK
    if selected is ReviewFilter.ACCEPTED:
        return cut.status is CutStatus.REVIEWED_ACCEPTED
    if selected is ReviewFilter.MANUAL:
        return cut.status is CutStatus.MANUAL
    return cut.status in {CutStatus.SAFE, CutStatus.SAFE_SHIFTED}


def review_indices(cuts: list[CutCandidate], high_risk_only: bool = False) -> list[int]:
    target = {CutStatus.HIGH_RISK} if high_risk_only else {CutStatus.UNCERTAIN, CutStatus.HIGH_RISK, CutStatus.ERROR}
    return [index for index, cut in enumerate(cuts) if cut.status in target]


def adjacent_review_index(cuts: list[CutCandidate], current: int, direction: int, high_risk_only: bool = False) -> int | None:
    indices = review_indices(cuts, high_risk_only)
    if not indices:
        return None
    if current not in indices:
        return indices[0] if direction >= 0 else indices[-1]
    position = indices.index(current)
    target = position + (1 if direction >= 0 else -1)
    return indices[target] if 0 <= target < len(indices) else None


def evaluate_export_review(
    cuts: list[CutCandidate],
    profile: ProcessingProfile,
    policy: ReviewExportPolicy = ReviewExportPolicy.PROFILE,
) -> ExportReviewDecision:
    summary = summarize_review(cuts)
    blockers = tuple(index for index, cut in enumerate(cuts) if cut.status in {CutStatus.HIGH_RISK, CutStatus.ERROR})
    uncertain = tuple(index for index, cut in enumerate(cuts) if cut.status is CutStatus.UNCERTAIN)
    accepted_high = tuple(
        index for index, cut in enumerate(cuts)
        if cut.status is CutStatus.REVIEWED_ACCEPTED and cut.review_level == ReviewLevel.HIGH.value
    )
    if blockers:
        return ExportReviewDecision(False, False, summary, blockers, uncertain, "Há corte de risco alto ou com erro; revise-o antes de exportar.")
    if not uncertain:
        if accepted_high:
            return ExportReviewDecision(
                True, True, summary, (), (),
                "Há corte(s) de risco alto aceito(s) explicitamente; confirme a exportação final.",
            )
        return ExportReviewDecision(True, False, summary, (), (), "Todos os cortes estão seguros ou possuem decisão humana.")

    effective = policy
    if policy is ReviewExportPolicy.PROFILE:
        effective = {
            ProcessingProfile.ECONOMY: ReviewExportPolicy.PROFILE,
            ProcessingProfile.BALANCED: ReviewExportPolicy.CONFIRM_ONCE,
            ProcessingProfile.PRECISE: ReviewExportPolicy.REQUIRE_INDIVIDUAL,
        }[profile]
    if effective is ReviewExportPolicy.REQUIRE_INDIVIDUAL:
        return ExportReviewDecision(False, False, summary, uncertain, uncertain, "Este perfil exige revisar ou ajustar cada corte incerto.")
    if effective is ReviewExportPolicy.PROFILE:  # Econômico: only low uncertainty can pass.
        elevated = tuple(index for index in uncertain if cuts[index].review_level != ReviewLevel.LOW.value)
        if elevated:
            return ExportReviewDecision(False, False, summary, elevated, uncertain, "O perfil Econômico permite somente incertezas de baixo risco; há itens que exigem atenção maior.")
        detail = " Há também risco alto aceito explicitamente." if accepted_high else ""
        return ExportReviewDecision(True, True, summary, (), uncertain, "O perfil Econômico permite estas incertezas de baixo risco após uma confirmação única." + detail)
    detail = " Há também risco alto aceito explicitamente." if accepted_high else ""
    return ExportReviewDecision(True, True, summary, (), uncertain, "Cortes incertos podem ser exportados após uma confirmação única." + detail)
