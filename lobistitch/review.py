from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

from .models import CutCandidate, CutStatus
from .protection_map import ProtectionMap, SEMANTIC_SAFETY_MARGIN_PX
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
    hard_crossings = [
        region for region in candidate.protected_regions
        if region.crosses(candidate.suggested_y)
        and (region.source == "semantic_hard" or (region.kind in {"text", "balloon"} and region.source != "semantic_soft"))
    ]
    confirmed_semantic = ProtectionMap(semantic_regions=candidate.semantic_regions).hard_semantic_regions()
    confirmed_crossings = [region for region in confirmed_semantic if region.crosses(candidate.suggested_y)]
    soft_semantic_crossings = [
        region for region in candidate.semantic_regions
        if region.crosses(candidate.suggested_y) and region not in confirmed_semantic
    ]
    inherited_crossings = [risk for risk in candidate.inherited_risks if risk.crosses(candidate.suggested_y)]
    severe_inherited = [
        risk for risk in inherited_crossings
        if risk.kind == "source_junction" and (risk.confidence >= .70 or "dois lados" in risk.reason.casefold())
    ]
    def distance_to_line(y1: int, y2: int) -> int:
        if y1 <= candidate.suggested_y < y2:
            return 0
        return min(abs(candidate.suggested_y - y1), abs(candidate.suggested_y - y2))

    # Keep this aggregate distance only for the existing review-level rule.
    # It intentionally preserves the classification behavior.  It must never
    # be described to the user as a rigid protection because it can be a
    # visual-detail or source-edge diagnostic region.
    diagnostic_distance = min(
        (distance_to_line(region.y1, region.y2) for region in candidate.protected_regions),
        default=1_000_000,
    )
    confirmed_distance = min(
        (distance_to_line(region.y1, region.y2) for region in confirmed_semantic),
        default=1_000_000,
    )
    guard_distance = min(
        (
            0
            if region.y1 - SEMANTIC_SAFETY_MARGIN_PX <= candidate.suggested_y < region.y2 + SEMANTIC_SAFETY_MARGIN_PX
            else min(
                abs(candidate.suggested_y - (region.y1 - SEMANTIC_SAFETY_MARGIN_PX)),
                abs(candidate.suggested_y - (region.y2 + SEMANTIC_SAFETY_MARGIN_PX)),
            )
            for region in confirmed_semantic
        ),
        default=1_000_000,
    )
    visual_distance = min(
        (distance_to_line(region.y1, region.y2) for region in candidate.protected_regions if region.kind == "visual_detail"),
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
        reasons.append(f"A linha atravessa proteção rígida semântica confirmada ({kinds}).")
    if confirmed_crossings:
        kinds = ", ".join(sorted({region.kind for region in confirmed_crossings}))
        reasons.append(f"Há texto ou balão confirmado sobre a linha ({kinds}).")
    elif soft_semantic_crossings:
        kinds = ", ".join(sorted({region.kind for region in soft_semantic_crossings}))
        reasons.append(f"Há evidência semântica ainda não confirmada sobre a linha ({kinds}).")
    if severe_inherited:
        reasons.append("A linha coincide com uma emenda de alto risco herdada da origem.")
    elif inherited_crossings:
        reasons.append("A linha coincide com uma borda ou emenda da origem; o indício isolado exige revisão, não prova de corte ruim.")

    # A detected hard semantic region is proof.  An inherited junction is
    # promoted only when both sides provide strong edge evidence.  Texture,
    # isolated source borders and ordinary seams remain review evidence.
    if hard_crossings or severe_inherited:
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
            diagnostic_distance <= 32 or semantic_distance <= 32 or inherited_distance <= 16
            or high_confidence_nearby or visual_attention or displaced_far
            or candidate.semantic_status == "unavailable"
        )
        candidate.review_level = (ReviewLevel.ELEVATED if elevated else ReviewLevel.LOW).value
        if confirmed_distance <= 32:
            if guard_distance == 0:
                reasons.append(
                    f"A linha está dentro da guarda semântica de {SEMANTIC_SAFETY_MARGIN_PX} px "
                    "de texto ou balão confirmado, sem cruzar a região real."
                )
            else:
                reasons.append(
                    f"Texto ou balão confirmado mais próximo está a {confirmed_distance} px, sem cruzar a linha."
                )
        elif semantic_distance <= 32 or high_confidence_nearby:
            reasons.append("Há texto ou balão próximo, mas nenhuma proteção rígida confirmada cruza a linha.")
        if inherited_distance <= 16:
            reasons.append(f"Há borda ou emenda contextual a {inherited_distance} px, sem proteção semântica cruzada.")
        if visual_distance <= 32:
            reasons.append("Há detalhe visual contextual sobre ou próximo à linha; ele não é proteção rígida.")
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
