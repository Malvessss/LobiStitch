from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any


class CutStatus(str, Enum):
    SAFE = "SAFE"
    SAFE_SHIFTED = "SAFE_SHIFTED"
    UNCERTAIN = "UNCERTAIN"
    REVIEWED_ACCEPTED = "REVIEWED_ACCEPTED"
    HIGH_RISK = "HIGH_RISK"
    # Legacy analysis results are normalized before a chapter is presented.
    NEEDS_REVIEW_NO_SAFE_LINE = "NEEDS_REVIEW_NO_SAFE_LINE"
    NEEDS_REVIEW_LOW_CONFIDENCE = "NEEDS_REVIEW_LOW_CONFIDENCE"
    MANUAL = "MANUAL"
    ERROR = "ERROR"

    @property
    def user_label(self) -> str:
        return {
            CutStatus.SAFE: "Seguro",
            CutStatus.SAFE_SHIFTED: "Seguro",
            CutStatus.UNCERTAIN: "Revisar",
            CutStatus.REVIEWED_ACCEPTED: "Aceito",
            CutStatus.HIGH_RISK: "Risco alto",
            CutStatus.MANUAL: "Manual",
            CutStatus.ERROR: "Erro",
            CutStatus.NEEDS_REVIEW_NO_SAFE_LINE: "Revisar",
            CutStatus.NEEDS_REVIEW_LOW_CONFIDENCE: "Revisar",
        }[self]


@dataclass(frozen=True)
class ImageItem:
    path: Path
    name: str
    width: int
    height: int
    image_format: str


@dataclass(frozen=True)
class ProtectedRegion:
    x1: int
    y1: int
    x2: int
    y2: int
    kind: str = "visual_detail"
    confidence: float | None = None
    source: str = "heuristic"

    def crosses(self, y: int) -> bool:
        return self.y1 <= y < self.y2


@dataclass(frozen=True)
class InheritedRisk:
    """Risk imported from an original edge or the join between two sources."""

    y1: int
    y2: int
    kind: str
    confidence: float
    reason: str

    def crosses(self, y: int) -> bool:
        return self.y1 <= y < self.y2

    def as_protected_region(self, width: int) -> ProtectedRegion:
        return ProtectedRegion(0, self.y1, width, self.y2, self.kind, self.confidence, "inherited_edge")


@dataclass(frozen=True)
class SemanticRegion:
    """Detector-independent semantic evidence in source or chapter coordinates."""

    x1: int
    y1: int
    x2: int
    y2: int
    kind: str
    confidence: float
    detector: str
    source_image: str
    metadata: dict[str, Any] = field(default_factory=dict, compare=False)

    def crosses(self, y: int) -> bool:
        return self.y1 <= y < self.y2

    def as_protected_region(self, source: str = "semantic") -> ProtectedRegion:
        return ProtectedRegion(self.x1, self.y1, self.x2, self.y2, self.kind, self.confidence, source)


@dataclass
class CutCandidate:
    ideal_y: int
    suggested_y: int
    score: float | None
    status: CutStatus
    reason: str
    protected_regions: list[ProtectedRegion] = field(default_factory=list)
    risk: float | None = None
    inherited_risks: list[InheritedRisk] = field(default_factory=list)
    semantic_regions: list[SemanticRegion] = field(default_factory=list)
    semantic_status: str = "not_requested"
    automatic_y: int | None = None
    automatic_status: CutStatus | None = None
    automatic_score: float | None = None
    automatic_risk: float | None = None
    automatic_reason: str | None = None
    automatic_review_level: str | None = None
    automatic_review_reasons: list[str] | None = None
    manual_max_override: bool = False
    review_level: str = "none"
    review_reasons: list[str] = field(default_factory=list)
    # Search evidence is intentionally compact: it answers calibration
    # questions without persisting every evaluated scanline in a project/CSV.
    search_candidate_count: int = 0
    search_semantic_blocked_count: int = 0
    search_semantic_clear_count: int = 0
    search_visual_clean_count: int = 0
    search_nearest_clean_y: int | None = None
    search_ideal_semantic_blocked: bool = False
    semantic_safety_margin_px: int = 0

    def __post_init__(self) -> None:
        if self.automatic_y is None:
            self.automatic_y = self.suggested_y
        if self.automatic_status is None:
            self.automatic_status = self.status
        if self.automatic_score is None:
            self.automatic_score = self.score
        if self.automatic_risk is None:
            self.automatic_risk = self.risk
        if self.automatic_reason is None:
            self.automatic_reason = self.reason
        if self.automatic_review_level is None:
            self.automatic_review_level = self.review_level
        if self.automatic_review_reasons is None:
            self.automatic_review_reasons = list(self.review_reasons)

    @property
    def displacement(self) -> int:
        """Signed displacement from the desired global Y position."""
        return self.suggested_y - self.ideal_y

    def diagnostic_record(self, index: int) -> dict[str, str | int | float | None]:
        """Return the compact, stable data used during real-page calibration."""
        balloon_masks = [
            region
            for region in self.semantic_regions
            if region.kind == "balloon" and region.metadata.get("strategy") == "instance_segmentation"
        ]
        fallback_reasons = sorted({
            str(region.metadata["fallback_reason"])
            for region in self.semantic_regions
            if region.kind == "balloon" and region.metadata.get("fallback_reason")
        })
        def distance(y1: int, y2: int) -> int:
            if y1 <= self.suggested_y < y2:
                return 0
            return min(abs(self.suggested_y - y1), abs(self.suggested_y - y2))

        text = [region for region in self.semantic_regions if region.kind == "text"]
        balloons = [region for region in self.semantic_regions if region.kind == "balloon"]
        visual = [region for region in self.protected_regions if region.kind == "visual_detail"]
        edges = [risk for risk in self.inherited_risks if risk.kind.startswith("source_edge")]
        joins = [risk for risk in self.inherited_risks if risk.kind == "source_junction"]
        confirmed_balloons = [
            region for region in balloons
            if region.metadata.get("protection_strength") == "hard" or region.confidence >= 0.65
        ]
        confirmed_text = [
            region for region in text
            if region.metadata.get("protection_strength") == "hard" or region.confidence >= 0.55
        ]
        nearby_semantic = [
            region for region in confirmed_text + confirmed_balloons
            if distance(region.y1, region.y2) <= max(32, self.semantic_safety_margin_px)
        ]
        balloon_details = "; ".join(
            f"{region.confidence:.3f}[{region.x1},{region.y1},{region.x2},{region.y2}]"
            f" strategy={region.metadata.get('strategy', 'unknown')}"
            f" strength={region.metadata.get('protection_strength', 'soft')}"
            f" polygons={len(region.metadata.get('mask_polygons', []))}"
            for region in balloons
        )
        return {
            "corte": index,
            "estado": self.status.value,
            "posicao_desejada_y": self.ideal_y,
            "posicao_escolhida_y": self.suggested_y,
            "deslocamento_y": self.displacement,
            "posicao_automatica_y": self.automatic_y,
            "estado_automatico": self.automatic_status.value if self.automatic_status else None,
            "score_automatico": self.automatic_score,
            "risco_automatico": self.automatic_risk,
            "diagnostico_automatico": self.automatic_reason,
            "override_altura_manual": self.manual_max_override,
            "nivel_revisao": self.review_level,
            "motivos_revisao": "; ".join(self.review_reasons),
            "score": self.score,
            "risco": self.risk,
            "riscos_herdados": "; ".join(risk.reason for risk in self.inherited_risks),
            "texto_intersectado": any(region.crosses(self.suggested_y) for region in text),
            "distancia_texto_px": min((distance(region.y1, region.y2) for region in text), default=None),
            "distancia_texto_confirmado_px": min((distance(region.y1, region.y2) for region in confirmed_text), default=None),
            "balao_intersectado": any(region.crosses(self.suggested_y) for region in balloons),
            "distancia_balao_px": min((distance(region.y1, region.y2) for region in balloons), default=None),
            "distancia_balao_confirmado_px": min((distance(region.y1, region.y2) for region in confirmed_balloons), default=None),
            "detalhe_visual_intersectado": any(region.crosses(self.suggested_y) for region in visual),
            "distancia_detalhe_visual_px": min((distance(region.y1, region.y2) for region in visual), default=None),
            "borda_origem_intersectada": any(risk.crosses(self.suggested_y) for risk in edges),
            "emenda_origem_intersectada": any(risk.crosses(self.suggested_y) for risk in joins),
            "distancia_borda_emenda_px": min((distance(risk.y1, risk.y2) for risk in self.inherited_risks), default=None),
            "baloes_confirmados_intersectados": sum(region.crosses(self.suggested_y) for region in confirmed_balloons),
            "mascaras_balao_intersectadas": sum(
                region.crosses(self.suggested_y) and region.metadata.get("strategy") == "instance_segmentation"
                for region in balloons
            ),
            "detalhe_baloes_detectados": balloon_details,
            "candidatos_janela": self.search_candidate_count,
            "candidatos_vetados_semantica": self.search_semantic_blocked_count,
            "candidatos_semantica_livre": self.search_semantic_clear_count,
            "candidatos_visual_limpos": self.search_visual_clean_count,
            "candidato_visual_limpo_mais_proximo_y": self.search_nearest_clean_y,
            "ideal_vetado_semantica": self.search_ideal_semantic_blocked,
            "margem_seguranca_semantica_px": self.semantic_safety_margin_px,
            "regioes_semanticas_proximas": "; ".join(
                f"{region.kind}@{region.confidence:.3f}[{region.x1},{region.y1},{region.x2},{region.y2}]"
                for region in nearby_semantic
            ),
            "regioes_texto": sum(region.kind == "text" for region in self.semantic_regions),
            "regioes_balao": sum(region.kind == "balloon" for region in self.semantic_regions),
            "mascaras_balao_fortes": sum(
                region.kind == "balloon" and region.metadata.get("protection_strength") == "hard"
                for region in self.semantic_regions
            ),
            "baloes_fallback": sum(
                region.kind == "balloon" and region.metadata.get("strategy") != "instance_segmentation"
                for region in self.semantic_regions
            ),
            "baloes_na_borda": sum(
                region.kind == "balloon" and bool(region.metadata.get("touches_edge"))
                for region in self.semantic_regions
            ),
            "confianca_mascara_balao_max": max((region.confidence for region in balloon_masks), default=None),
            "margem_balao_max_px": max((int(region.metadata.get("safety_margin", 0)) for region in balloon_masks), default=None),
            "motivos_fallback_balao": "; ".join(fallback_reasons),
            "confianca_semantica_max": max((region.confidence for region in self.semantic_regions), default=None),
            "detectores_semanticos": "; ".join(sorted({region.detector for region in self.semantic_regions})),
            "regioes_semanticas": "; ".join(
                f"{region.kind}@{region.confidence:.3f}[{region.x1},{region.y1},{region.x2},{region.y2}]"
                for region in self.semantic_regions
            ),
            "status_semantico": self.semantic_status,
            "motivo": self.reason,
        }


@dataclass(frozen=True)
class ExportSettings:
    image_format: str
    quality: int = 90
    compression: int = 6
    name_pattern: str = "lobistitch_{index:03d}"
    existing_policy: str = "increment"
    webp_lossless: bool = False
    png_optimize: bool = True
    watermark: "WatermarkSettings | None" = None


@dataclass(frozen=True)
class WatermarkPlacement:
    """Resolved output-relative position, including an explainable smart decision."""

    output_index: int
    x: int
    y: int
    width: int
    height: int
    status: str = "Manual"
    reason: str = "Posição definida pelo usuário."
    score: float | None = None
    manual: bool = False
    # A manual move is an override, not a new automatic decision.  Keeping the
    # original suggestion makes the editor able to restore it without running
    # semantic inference again.
    automatic_x: int | None = None
    automatic_y: int | None = None
    automatic_status: str | None = None
    automatic_reason: str | None = None
    # Raster origin remains x/y for compatibility.  These insets identify the
    # non-transparent content inside that transformed raster, so interaction
    # and diagnostics can use the same visible geometry as composition.
    visible_left: int = 0
    visible_top: int = 0
    visible_right: int | None = None
    visible_bottom: int | None = None

    @property
    def visible_width(self) -> int:
        return max(1, (self.visible_right if self.visible_right is not None else self.width) - self.visible_left)

    @property
    def visible_height(self) -> int:
        return max(1, (self.visible_bottom if self.visible_bottom is not None else self.height) - self.visible_top)


@dataclass(frozen=True)
class WatermarkSettings:
    """Conventional output watermark; positioning is always output-relative."""

    enabled: bool = False
    kind: str = "text"  # text | image
    text: str = "LobiStitch"
    font_path: str = ""
    text_size: int = 32
    text_color: str = "#FFFFFF"
    outline_enabled: bool = False
    outline_color: str = "#000000"
    outline_width: int = 2
    image_path: str = ""
    image_scale_percent: int = 100
    trim_transparent: bool = True
    opacity: int = 55
    rotation: int = 0
    position: str = "bottom_right"
    margin: int = 24
    custom_x_percent: int = 50
    custom_y_percent: int = 50
    repeat: bool = False
    repeat_spacing: int = 180
    apply_to: str = "all"  # all | selected | range (one-based inclusive range)
    selected_outputs: tuple[int, ...] = ()  # zero-based output indexes
    range_start: int = 1
    range_end: int = 1
    range_interval: int = 1
    intelligent_safety_margin: int = 20
    intelligent_consistent: bool = False
    intelligent_region: str = "bottom_right"
    intelligent_allow_outside_region: bool = False
    snap_enabled: bool = True
    snap_tolerance: int = 8
    placements: tuple[WatermarkPlacement, ...] = ()

    def placement_for(self, output_index: int) -> WatermarkPlacement | None:
        return next((placement for placement in self.placements if placement.output_index == output_index), None)
