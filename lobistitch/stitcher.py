from __future__ import annotations

from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from threading import Event
from time import perf_counter

from PIL import Image

from .cut_analysis import calculate_ideal_limit, choose_cut, detect_protected_regions, line_risk
from .edge_analysis import SourceEdgeFinding, detect_source_edge_findings, is_suspicious_join
from .models import CutCandidate, CutStatus, ImageItem, InheritedRisk, ProtectedRegion, SemanticRegion
from .protection_map import ProtectionMap, SEMANTIC_SAFETY_MARGIN_PX
from .production import resample_filter
from .review import classify_automatic_cut
from .semantic import SemanticAnalyzer

ProgressCallback = Callable[[int, str], None]


class OperationCancelled(Exception):
    """Raised only at safe checkpoints in a long local operation."""


class MaximumHeightOverrideRequired(ValueError):
    """A manual edit is valid geometrically but exceeds the configured height."""


class CutSafety(str, Enum):
    SAFE = "safe"
    RISK = "risk"
    HARD_PROTECTION = "hard_protection"


@dataclass
class CancellationToken:
    _event: Event = field(default_factory=Event, init=False, repr=False)

    def cancel(self) -> None:
        self._event.set()

    def raise_if_cancelled(self) -> None:
        if self._event.is_set():
            raise OperationCancelled("Operação cancelada pelo usuário.")


@dataclass
class Composition:
    image: Image.Image
    cuts: list[CutCandidate]
    source_paths: list[Path]

    @property
    def total_height(self) -> int:
        return self.image.height

    @property
    def segment_count(self) -> int:
        return len(self.cuts) + 1

    def output_images(self) -> list[Image.Image]:
        boundaries = [0, *(cut.suggested_y for cut in self.cuts), self.image.height]
        return [self.image.crop((0, top, self.image.width, bottom)) for top, bottom in zip(boundaries, boundaries[1:])]

    def iter_output_images(self, cancellation: CancellationToken | None = None) -> Iterator[Image.Image]:
        for image in self.output_images():
            if cancellation:
                cancellation.raise_if_cancelled()
            yield image


@dataclass(frozen=True)
class SourceLayout:
    item: ImageItem
    start_y: int
    end_y: int
    output_width: int
    output_height: int
    resize_filter: str = "lanczos"


@dataclass(frozen=True)
class OutputSegment:
    index: int
    start_y: int
    end_y: int
    ending_cut: CutCandidate | None
    inherited_risks: tuple[InheritedRisk, ...] = ()

    @property
    def height(self) -> int:
        return self.end_y - self.start_y

    @property
    def has_inherited_risk(self) -> bool:
        return bool(self.inherited_risks)

    @property
    def inherited_risk_summary(self) -> str:
        return "; ".join(risk.reason for risk in self.inherited_risks)


@dataclass
class ChapterPlan:
    """A virtual chapter: layouts and cut metadata, never a full bitmap."""

    layouts: list[SourceLayout]
    width: int
    total_height: int
    mode: str
    source_paths: list[Path]
    requested_target_width: int | None = None
    effective_target_width: int | None = None
    allow_upscale: bool = False
    resize_filter_name: str = "lanczos"
    cuts: list[CutCandidate] = field(default_factory=list)
    inherited_risks: list[InheritedRisk] = field(default_factory=list)
    semantic_regions: list[SemanticRegion] = field(default_factory=list)
    protection_regions: list[ProtectedRegion] = field(default_factory=list)
    semantic_status: str = "not_requested"
    semantic_notes: list[str] = field(default_factory=list)
    analysis_window_height: int = 0
    semantic_analyzed_layouts: set[int] = field(default_factory=set)
    semantic_layout_status: dict[int, str] = field(default_factory=dict)
    semantic_scope: str = "not_requested"
    performance_metrics: dict[str, object] = field(default_factory=dict)

    @property
    def segment_count(self) -> int:
        return len(self.cuts) + 1

    @property
    def working_set_pixel_bound(self) -> int:
        """Conservative pixel bound independent of complete chapter height.

        Rendering holds one decoded source plus one output or analysis region.
        This is intentionally a planning metric, not an OS memory measurement.
        """
        largest_source = max((layout.output_width * layout.output_height for layout in self.layouts), default=0)
        largest_region = max((segment.height for segment in self.segments()), default=0) * self.width
        analysis_region = self.analysis_window_height * self.width
        return largest_source * 3 + max(largest_region, analysis_region) * 2

    def geometry_diagnostic(self) -> dict[str, object]:
        """Inspectable geometry trace; independent from UI zoom and tile pixmaps."""
        return {
            "requested_target_width": self.requested_target_width,
            "effective_target_width": self.effective_target_width,
            "chapter_width": self.width,
            "allow_upscale": self.allow_upscale,
            "resize_filter": self.resize_filter_name,
            "layouts": [
                {
                    "source": layout.item.name,
                    "original_size": (layout.item.width, layout.item.height),
                    "transformed_size": (layout.output_width, layout.output_height),
                    "resize_factor": layout.output_width / layout.item.width,
                    "global_y": (layout.start_y, layout.end_y),
                }
                for layout in self.layouts
            ],
            "cuts": [cut.suggested_y for cut in self.cuts],
        }

    def segments(self) -> list[OutputSegment]:
        boundaries = [0, *(cut.suggested_y for cut in self.cuts), self.total_height]
        return [
            OutputSegment(
                index,
                start_y,
                end_y,
                self.cuts[index] if index < len(self.cuts) else None,
                tuple(risk for risk in self.inherited_risks if risk.crosses(start_y) or risk.crosses(end_y)),
            )
            for index, (start_y, end_y) in enumerate(zip(boundaries, boundaries[1:]))
        ]

    def render_segment(self, index: int, cancellation: CancellationToken | None = None, progress: ProgressCallback | None = None) -> Image.Image:
        segments = self.segments()
        if not 0 <= index < len(segments):
            raise IndexError("Saída inexistente.")
        segment = segments[index]
        return self.render_region(segment.start_y, segment.end_y, cancellation, progress)

    def iter_output_images(self, cancellation: CancellationToken | None = None, progress: ProgressCallback | None = None) -> Iterator[Image.Image]:
        segments = self.segments()
        for index, segment in enumerate(segments, start=1):
            if cancellation:
                cancellation.raise_if_cancelled()
            yield self.render_region(segment.start_y, segment.end_y, cancellation)
            if progress:
                progress(round(index * 100 / len(segments)), f"Montando saída {index} de {len(segments)}")

    def render_region(
        self,
        start_y: int,
        end_y: int,
        cancellation: CancellationToken | None = None,
        progress: ProgressCallback | None = None,
    ) -> Image.Image:
        if not 0 <= start_y < end_y <= self.total_height:
            raise ValueError("Região virtual inválida.")
        background = (0, 0, 0, 0) if self.mode == "RGBA" else (255, 255, 255)
        region = Image.new(self.mode, (self.width, end_y - start_y), background)
        affected = [layout for layout in self.layouts if layout.start_y < end_y and layout.end_y > start_y]
        for index, layout in enumerate(affected, start=1):
            if cancellation:
                cancellation.raise_if_cancelled()
            source = _load_prepared_image(layout)
            if source.size != (layout.output_width, layout.output_height):
                raise AssertionError("A fonte preparada divergiu da geometria registrada no layout.")
            local_start = max(start_y, layout.start_y) - layout.start_y
            local_end = min(end_y, layout.end_y) - layout.start_y
            cropped = source.crop((0, local_start, layout.output_width, local_end)).convert(self.mode)
            destination_y = max(start_y, layout.start_y) - start_y
            if self.mode == "RGBA":
                region.alpha_composite(cropped, (0, destination_y))
            else:
                region.paste(cropped, (0, destination_y))
            if progress:
                progress(round(index * 100 / len(affected)), f"Lendo imagem {index} de {len(affected)}")
        if region.width != self.width:
            raise AssertionError("O raster da região divergiu da largura lógica do capítulo.")
        return region

    def layout_at(self, global_y: int) -> int:
        for index, layout in enumerate(self.layouts):
            if layout.start_y <= global_y < layout.end_y:
                return index
        return max(0, len(self.layouts) - 1)

def _has_alpha(image: Image.Image) -> bool:
    return "A" in image.getbands() or "transparency" in image.info


def _prepare_image(item: ImageItem, target_width: int | None, allow_upscale: bool, resize_filter_name: str = "lanczos") -> Image.Image:
    with Image.open(item.path) as source:
        image = source.copy()
    if target_width and image.width != target_width and (image.width > target_width or allow_upscale):
        height = round(image.height * target_width / image.width)
        image = image.resize((target_width, height), resample_filter(resize_filter_name))
    return image


def _prepared_dimensions(item: ImageItem, target_width: int | None, allow_upscale: bool) -> tuple[int, int]:
    if target_width and item.width != target_width and (item.width > target_width or allow_upscale):
        return target_width, round(item.height * target_width / item.width)
    return item.width, item.height


def _effective_target_width(items: list[ImageItem], target_width: int | None, allow_upscale: bool) -> int | None:
    """Resolve a única largura de produção antes de criar qualquer layout.

    A implementação anterior mantinha fontes menores quando upscale estava
    bloqueado, mas ainda criava um canvas com a largura solicitada. Isso deixava
    pixels brancos no capítulo e, por consequência, na exportação. Ao bloquear
    upscale, a normalização é limitada à menor fonte: fontes maiores reduzem e
    fontes menores nunca são ampliadas.
    """
    if not target_width:
        return None
    return target_width if allow_upscale else min(target_width, *(item.width for item in items))


def _load_prepared_image(layout: SourceLayout) -> Image.Image:
    with Image.open(layout.item.path) as source:
        image = source.copy()
    if image.size != (layout.output_width, layout.output_height):
        image = image.resize((layout.output_width, layout.output_height), resample_filter(layout.resize_filter))
    return image


def _transform_semantic_metadata(metadata: dict[str, object], scale_x: float, scale_y: float, offset_y: int) -> dict[str, object]:
    transformed = dict(metadata)
    polygons = metadata.get("mask_polygons")
    if isinstance(polygons, list):
        transformed["mask_polygons"] = [
            [[round(float(point[0]) * scale_x), offset_y + round(float(point[1]) * scale_y)] for point in polygon]
            for polygon in polygons
            if isinstance(polygon, list)
        ]
    if "safety_margin" in metadata:
        transformed["safety_margin"] = round(float(metadata["safety_margin"]) * max(scale_x, scale_y))
    return transformed


def _to_chapter_semantic_region(
    region: SemanticRegion,
    scale_x: float,
    scale_y: float,
    offset_y: int,
) -> SemanticRegion:
    """Use one rounded source-to-global transform for planner and overlay."""
    return SemanticRegion(
        round(region.x1 * scale_x),
        offset_y + round(region.y1 * scale_y),
        round(region.x2 * scale_x),
        offset_y + round(region.y2 * scale_y),
        region.kind,
        region.confidence,
        region.detector,
        region.source_image,
        _transform_semantic_metadata(region.metadata, scale_x, scale_y, offset_y),
    )


def build_chapter_plan(
    items: list[ImageItem],
    target_width: int | None = None,
    allow_upscale: bool = False,
    progress: ProgressCallback | None = None,
    cancellation: CancellationToken | None = None,
    semantic_analyzer: SemanticAnalyzer | None = None,
    resize_filter_name: str = "lanczos",
    timings: dict[str, float] | None = None,
) -> ChapterPlan:
    """Read only metadata and one source at a time to build a virtual chapter."""
    if not items:
        raise ValueError("Importe ao menos uma imagem antes de analisar.")
    effective_target_width = _effective_target_width(items, target_width, allow_upscale)
    output_width = effective_target_width or max(item.width for item in items)
    layouts: list[SourceLayout] = []
    offset_y = 0
    has_alpha = False
    inherited_risks: list[InheritedRisk] = []
    semantic_regions: list[SemanticRegion] = []
    semantic_statuses: list[str] = []
    semantic_notes: list[str] = []
    previous_bottom: SourceEdgeFinding | None = None
    total_items = len(items)
    for index, item in enumerate(items, start=1):
        if cancellation:
            cancellation.raise_if_cancelled()
        if progress:
            progress(round((index - 1) * 40 / total_items), f"Analisando imagem {index} de {total_items}")
        prepared_width, prepared_height = _prepared_dimensions(item, effective_target_width, allow_upscale)
        io_started = perf_counter()
        with Image.open(item.path) as source:
            has_alpha = has_alpha or _has_alpha(source)
        layout = SourceLayout(item, offset_y, offset_y + prepared_height, prepared_width, prepared_height, resize_filter_name)
        if effective_target_width is not None and prepared_width != output_width:
            raise AssertionError("A normalização de largura criou um layout incompatível com o canvas do capítulo.")
        layouts.append(layout)
        image = _load_prepared_image(layout)
        if timings is not None:
            timings["source_io_and_resize"] = timings.get("source_io_and_resize", 0.0) + perf_counter() - io_started
        edge_started = perf_counter()
        findings = {finding.side: finding for finding in detect_source_edge_findings(image)}
        image.close()
        guard = min(8, max(2, prepared_height // 4))
        top = findings.get("top")
        bottom = findings.get("bottom")
        if top:
            inherited_risks.append(
                InheritedRisk(
                    max(0, layout.start_y - guard),
                    layout.start_y + guard + 1,
                    "source_edge_top",
                    top.confidence,
                    top.reason,
                )
            )
        if bottom:
            inherited_risks.append(
                InheritedRisk(
                    layout.end_y - guard,
                    layout.end_y + guard + 1,
                    "source_edge_bottom",
                    bottom.confidence,
                    bottom.reason,
                )
            )
        suspicious, confidence, reason = is_suspicious_join(previous_bottom, top)
        if suspicious:
            inherited_risks.append(
                InheritedRisk(
                    layout.start_y - guard,
                    layout.start_y + guard + 1,
                    "source_junction",
                    confidence,
                    reason,
                )
            )
        previous_bottom = bottom
        if timings is not None:
            timings["edge_heuristic"] = timings.get("edge_heuristic", 0.0) + perf_counter() - edge_started
        if semantic_analyzer:
            with Image.open(item.path) as original:
                semantic = semantic_analyzer.analyze(item, original.copy(), cancellation)
            semantic_statuses.append(semantic.status)
            semantic_notes.extend(semantic.notes)
            scale_x = prepared_width / item.width
            scale_y = prepared_height / item.height
            semantic_regions.extend(
                _to_chapter_semantic_region(region, scale_x, scale_y, offset_y)
                for region in semantic.regions
            )
        offset_y += prepared_height
        if progress:
            progress(round(index * 40 / total_items), f"Imagem {index} de {total_items} concluída")
    semantic_status = "not_requested"
    if semantic_analyzer:
        semantic_status = "available" if semantic_statuses and all(status == "available" for status in semantic_statuses) else "unavailable"
    chapter = ChapterPlan(
        layouts=layouts,
        width=output_width,
        total_height=offset_y,
        mode="RGBA" if has_alpha else "RGB",
        source_paths=[item.path for item in items],
        requested_target_width=target_width,
        effective_target_width=effective_target_width,
        allow_upscale=allow_upscale,
        resize_filter_name=resize_filter_name,
        inherited_risks=inherited_risks,
        semantic_regions=semantic_regions,
        semantic_status=semantic_status,
        semantic_notes=list(dict.fromkeys(semantic_notes)),
        semantic_analyzed_layouts=set(range(len(layouts))) if semantic_analyzer else set(),
        semantic_layout_status={index: status for index, status in enumerate(semantic_statuses)},
        semantic_scope="all" if semantic_analyzer else "not_requested",
    )
    chapter.protection_regions = ProtectionMap(
        width=chapter.width,
        semantic_regions=chapter.semantic_regions,
        inherited_risks=chapter.inherited_risks,
    ).hard_regions()
    return chapter


def semantic_layout_indices(
    chapter: ChapterPlan,
    maximum_height: int,
    window_percent: int,
    scope: str = "cuts",
    prefetch_layouts: int = 0,
) -> list[int]:
    """Choose source images relevant to candidate cut windows.

    The visual plan must already exist for cut-focused operation. Navigation
    never calls this function and therefore never starts detector inference.
    """
    if scope == "all":
        return list(range(len(chapter.layouts)))
    window = max(1, round(maximum_height * window_percent / 100))
    selected: set[int] = set()
    for cut in chapter.cuts:
        minimum_y = max(0, cut.ideal_y - window)
        maximum_y = min(chapter.total_height, cut.ideal_y + window)
        for index, layout in enumerate(chapter.layouts):
            if layout.start_y < maximum_y and layout.end_y > minimum_y:
                selected.add(index)
    expanded = set(selected)
    for index in selected:
        for neighbor in range(max(0, index - prefetch_layouts), min(len(chapter.layouts), index + prefetch_layouts + 1)):
            expanded.add(neighbor)
    return sorted(expanded)


def analyze_chapter_semantics(
    chapter: ChapterPlan,
    analyzer: SemanticAnalyzer,
    layout_indices: list[int],
    progress: ProgressCallback | None = None,
    cancellation: CancellationToken | None = None,
) -> ChapterPlan:
    """Analyze selected sources and merge normalized regions into a virtual chapter."""
    requested = sorted(set(layout_indices) - chapter.semantic_analyzed_layouts)
    if not requested:
        chapter.semantic_scope = "partial" if len(chapter.semantic_analyzed_layouts) < len(chapter.layouts) else "all"
        return chapter
    statuses: list[str] = []
    notes: list[str] = []
    for position, index in enumerate(requested, start=1):
        if cancellation:
            cancellation.raise_if_cancelled()
        layout = chapter.layouts[index]
        with Image.open(layout.item.path) as original:
            focus_positions = tuple(sorted({
                min(
                    layout.item.height - 1,
                    max(0, round((global_y - layout.start_y) * layout.item.height / layout.output_height)),
                )
                for cut in chapter.cuts
                for global_y in (cut.ideal_y, cut.suggested_y)
                if layout.start_y <= global_y <= layout.end_y
            }))
            if getattr(analyzer, "supports_focus_positions", False):
                semantic = analyzer.analyze(layout.item, original.copy(), cancellation, focus_positions)
            else:
                semantic = analyzer.analyze(layout.item, original.copy(), cancellation)
        statuses.append(semantic.status)
        chapter.semantic_layout_status[index] = semantic.status
        notes.extend(semantic.notes)
        scale_x = layout.output_width / layout.item.width
        scale_y = layout.output_height / layout.item.height
        source_path = str(layout.item.path)
        chapter.semantic_regions = [region for region in chapter.semantic_regions if region.source_image != source_path]
        chapter.semantic_regions.extend(
            _to_chapter_semantic_region(region, scale_x, scale_y, layout.start_y)
            for region in semantic.regions
        )
        chapter.semantic_analyzed_layouts.add(index)
        if progress:
            progress(round(position * 100 / len(requested)), f"Semântica {position} de {len(requested)}")
    chapter.semantic_notes = list(dict.fromkeys(chapter.semantic_notes + notes))
    complete = len(chapter.semantic_analyzed_layouts) == len(chapter.layouts)
    chapter.semantic_scope = "all" if complete else "partial"
    chapter.semantic_status = "available" if chapter.semantic_layout_status and all(status == "available" for status in chapter.semantic_layout_status.values()) else "unavailable"
    chapter.protection_regions = ProtectionMap(
        width=chapter.width,
        semantic_regions=chapter.semantic_regions,
        inherited_risks=chapter.inherited_risks,
    ).hard_regions()
    return chapter


def compose_images(
    items: list[ImageItem], target_width: int | None = None, allow_upscale: bool = False,
    resize_filter_name: str = "lanczos",
) -> Composition:
    if not items:
        raise ValueError("Importe ao menos uma imagem antes de analisar.")
    effective_target_width = _effective_target_width(items, target_width, allow_upscale)
    prepared = [_prepare_image(item, effective_target_width, allow_upscale, resize_filter_name) for item in items]
    width = effective_target_width or max(image.width for image in prepared)
    if effective_target_width is not None and any(image.width != width for image in prepared):
        raise AssertionError("A composição recebeu imagens com largura incompatível após normalização.")
    alpha = any(_has_alpha(image) for image in prepared)
    mode = "RGBA" if alpha else "RGB"
    background = (0, 0, 0, 0) if alpha else (255, 255, 255)
    canvas = Image.new(mode, (width, sum(image.height for image in prepared)), background)
    y = 0
    for image in prepared:
        converted = image.convert(mode)
        if mode == "RGBA":
            canvas.alpha_composite(converted, (0, y))
        else:
            canvas.paste(converted, (0, y))
        y += image.height
    return Composition(canvas, [], [item.path for item in items])


def plan_cuts(
    composition: Composition,
    maximum_height: int,
    window_percent: int = 15,
    strict_limit: bool = True,
    minimum_segment_height: int = 32,
) -> Composition:
    if maximum_height <= minimum_segment_height:
        raise ValueError("A altura máxima deve ser maior que o tamanho mínimo do segmento.")
    image = composition.image
    cuts: list[CutCandidate] = []
    start = 0
    window = max(1, round(maximum_height * window_percent / 100))
    while image.height - start > maximum_height:
        ideal = calculate_ideal_limit(start, maximum_height, image.height)
        min_y = start + minimum_segment_height
        max_y = ideal if strict_limit else min(image.height - minimum_segment_height, ideal + window)
        candidate = choose_cut(
            image=image,
            ideal_y=ideal,
            search_above=window,
            search_below=0 if strict_limit else window,
            minimum_y=min_y,
            maximum_y=max_y,
        )
        # A review-needed cut stays provisional at the exact limit. It is never
        # presented as safe, and the UI requires a manual choice before export.
        classify_automatic_cut(candidate)
        candidate.automatic_status = candidate.status
        candidate.automatic_reason = candidate.reason
        candidate.automatic_risk = candidate.risk
        candidate.automatic_review_level = candidate.review_level
        candidate.automatic_review_reasons = list(candidate.review_reasons)
        cuts.append(candidate)
        start = candidate.suggested_y
        if start <= 0 or start >= image.height:
            raise RuntimeError("Plano de corte inválido.")
    composition.cuts = cuts
    return composition


def _translate_candidate(candidate: CutCandidate, offset_y: int) -> CutCandidate:
    return CutCandidate(
        ideal_y=candidate.ideal_y + offset_y,
        suggested_y=candidate.suggested_y + offset_y,
        score=candidate.score,
        status=candidate.status,
        reason=candidate.reason,
        protected_regions=[
            ProtectedRegion(
                region.x1,
                region.y1 + offset_y,
                region.x2,
                region.y2 + offset_y,
                region.kind,
                region.confidence,
                region.source,
            )
            for region in candidate.protected_regions
        ],
        risk=candidate.risk,
        inherited_risks=[
            InheritedRisk(
                risk.y1 + offset_y,
                risk.y2 + offset_y,
                risk.kind,
                risk.confidence,
                risk.reason,
            )
            for risk in candidate.inherited_risks
        ],
        search_candidate_count=candidate.search_candidate_count,
        search_semantic_blocked_count=candidate.search_semantic_blocked_count,
        search_semantic_clear_count=candidate.search_semantic_clear_count,
        search_visual_clean_count=candidate.search_visual_clean_count,
        search_nearest_clean_y=(candidate.search_nearest_clean_y + offset_y if candidate.search_nearest_clean_y is not None else None),
        search_ideal_semantic_blocked=candidate.search_ideal_semantic_blocked,
        semantic_safety_margin_px=candidate.semantic_safety_margin_px,
    )


def plan_chapter_cuts(
    chapter: ChapterPlan,
    maximum_height: int,
    window_percent: int = 15,
    strict_limit: bool = True,
    minimum_segment_height: int = 32,
    progress: ProgressCallback | None = None,
    cancellation: CancellationToken | None = None,
) -> ChapterPlan:
    """Analyze only the local candidate window for each virtual cut."""
    if maximum_height <= minimum_segment_height:
        raise ValueError("A altura máxima deve ser maior que o tamanho mínimo do segmento.")
    cuts: list[CutCandidate] = []
    start = 0
    window = max(1, round(maximum_height * window_percent / 100))
    while chapter.total_height - start > maximum_height:
        if cancellation:
            cancellation.raise_if_cancelled()
        ideal = calculate_ideal_limit(start, maximum_height, chapter.total_height)
        minimum_y = start + minimum_segment_height
        maximum_y = ideal if strict_limit else min(chapter.total_height - minimum_segment_height, ideal + window)
        # `line_risk` reads two rows around each candidate. The padded virtual
        # region preserves the same local inputs without materializing a chapter.
        # `choose_cut` never evaluates rows above ideal-window (nor below the
        # strict ideal). Rendering from the segment start made work grow with
        # the output height without changing a single candidate or score.
        candidate_start = max(minimum_y, ideal - window)
        analysis_start = max(0, candidate_start - 2)
        analysis_end = min(chapter.total_height, maximum_y + 3)
        analysis_image = chapter.render_region(analysis_start, analysis_end, cancellation)
        inherited = [
            risk
            for risk in chapter.inherited_risks
            if risk.y1 <= maximum_y and risk.y2 >= minimum_y
        ]
        semantic = [
            region
            for region in chapter.semantic_regions
            if region.y1 <= maximum_y + SEMANTIC_SAFETY_MARGIN_PX
            and region.y2 >= minimum_y - SEMANTIC_SAFETY_MARGIN_PX
        ]
        local_inherited = [
            InheritedRisk(risk.y1 - analysis_start, risk.y2 - analysis_start, risk.kind, risk.confidence, risk.reason)
            for risk in inherited
        ]
        # Keep the box and instance-mask polygon in the same local reference
        # while the planner evaluates its rendered window.
        local_semantic = [
            _to_chapter_semantic_region(region, 1.0, 1.0, -analysis_start)
            for region in semantic
        ]
        protection_map = ProtectionMap(
            width=chapter.width,
            visual_regions=detect_protected_regions(analysis_image),
            semantic_regions=local_semantic,
            inherited_risks=local_inherited,
        )
        candidate = choose_cut(
            image=analysis_image,
            ideal_y=ideal - analysis_start,
            search_above=window,
            search_below=0 if strict_limit else window,
            minimum_y=minimum_y - analysis_start,
            maximum_y=maximum_y - analysis_start,
            # The same confirmed semantic geometry shown in the overlay is
            # guarded by only a few rows for automatic scanlines.  Texture,
            # source edges and joins remain in `soft_regions`.
            protected_regions=protection_map.hard_guard_regions(),
            soft_regions=protection_map.soft_regions(),
            confirmed_semantic_regions=protection_map.hard_regions(),
        )
        # Keep every finding for diagnostics and overlays.  `choose_cut` saw
        # only confirmed semantics as hard protection; this list must not be
        # interpreted as a second hard-protection channel.
        candidate.protected_regions = protection_map.diagnostic_regions()
        semantic_influenced = any(
            region.crosses(ideal - analysis_start) and not region.crosses(candidate.suggested_y)
            for region in local_semantic
        )
        semantic_margin_influenced = bool(
            protection_map.semantic_near(ideal - analysis_start)
            and not protection_map.semantic_crossings(ideal - analysis_start)
            and not protection_map.semantic_near(candidate.suggested_y)
        )
        has_hard_semantic = bool(protection_map.hard_semantic_regions())
        candidate.semantic_safety_margin_px = SEMANTIC_SAFETY_MARGIN_PX if has_hard_semantic else 0
        candidate = _translate_candidate(candidate, analysis_start)
        candidate.inherited_risks = inherited
        candidate.semantic_regions = semantic
        candidate.semantic_status = chapter.semantic_status
        local_selected_y = candidate.suggested_y - analysis_start
        confirmed_crossing = protection_map.semantic_crossings(local_selected_y)
        confirmed_near = protection_map.semantic_near(local_selected_y)
        # This is a production rule, not only an assertion: no later review
        # normalization can leave a confirmed semantic intersection as SAFE.
        if candidate.status in {CutStatus.SAFE, CutStatus.SAFE_SHIFTED} and confirmed_crossing:
            candidate.status = CutStatus.NEEDS_REVIEW_NO_SAFE_LINE
            candidate.score = None
            kinds = ", ".join(sorted({region.kind for region in confirmed_crossing}))
            candidate.reason = f"Corte automático vetado: a linha intersecta {kinds} confirmado."
        elif candidate.status in {CutStatus.SAFE, CutStatus.SAFE_SHIFTED} and confirmed_near:
            candidate.status = CutStatus.NEEDS_REVIEW_NO_SAFE_LINE
            candidate.score = None
            kinds = ", ".join(sorted({region.kind for region in confirmed_near}))
            candidate.reason = f"Corte automático rebaixado: está dentro da margem de segurança de {kinds} confirmado."
        if confirmed_crossing and candidate.status in {CutStatus.SAFE, CutStatus.SAFE_SHIFTED}:
            raise AssertionError("Um corte automático seguro não pode atravessar texto ou balão confirmado.")
        if has_hard_semantic and candidate.status is CutStatus.NEEDS_REVIEW_NO_SAFE_LINE:
            candidate.reason = "Nenhuma linha visual e semanticamente segura foi encontrada; o mapa inclui texto ou balão na janela permitida."
        elif semantic_influenced and candidate.displacement:
            kinds_present = {region.kind for region in semantic}
            kinds = "texto e balão" if kinds_present >= {"text", "balloon"} else {"text": "texto", "balloon": "balão"}.get(semantic[0].kind, semantic[0].kind)
            candidate.reason = f"Linha deslocada para evitar região semântica de {kinds}."
        elif semantic_margin_influenced and candidate.displacement:
            candidate.reason = "Linha deslocada para respeitar a margem de segurança de texto ou balão confirmado."
        elif inherited and candidate.status is CutStatus.NEEDS_REVIEW_NO_SAFE_LINE:
            candidate.reason = "Nenhuma linha segura foi encontrada: borda ou emenda perigosa herdada da origem ocupa a janela permitida."
        elif inherited and candidate.displacement:
            candidate.reason = "Linha deslocada para não expor uma borda ou emenda perigosa herdada da origem."
        classify_automatic_cut(candidate)
        candidate.automatic_y = candidate.suggested_y
        candidate.automatic_status = candidate.status
        candidate.automatic_score = candidate.score
        candidate.automatic_risk = candidate.risk
        candidate.automatic_reason = candidate.reason
        candidate.automatic_review_level = candidate.review_level
        candidate.automatic_review_reasons = list(candidate.review_reasons)
        cuts.append(candidate)
        start = candidate.suggested_y
        chapter.analysis_window_height = max(chapter.analysis_window_height, analysis_image.height)
        analysis_image.close()
        if progress:
            percent = 40 + round(60 * start / chapter.total_height)
            progress(min(100, percent), f"Analisando corte {len(cuts)}")
        if start <= 0 or start >= chapter.total_height:
            raise RuntimeError("Plano de corte inválido.")
    chapter.cuts = cuts
    combined_protection = chapter.protection_regions + [
        region
        for candidate in cuts
        for region in candidate.protected_regions
    ]
    chapter.protection_regions = list(
        {
            (region.x1, region.y1, region.x2, region.y2, region.kind, region.confidence, region.source): region
            for region in combined_protection
        }.values()
    )
    if progress:
        progress(100, "Análise concluída")
    return chapter


def set_manual_cut(
    composition: Composition | ChapterPlan,
    index: int,
    y: int,
    minimum_segment_height: int = 32,
    maximum_height: int | None = None,
    allow_height_override: bool = False,
) -> None:
    if not 0 <= index < len(composition.cuts):
        raise IndexError("Corte inexistente.")
    previous = 0 if index == 0 else composition.cuts[index - 1].suggested_y
    total_height = composition.image.height if isinstance(composition, Composition) else composition.total_height
    following = total_height if index == len(composition.cuts) - 1 else composition.cuts[index + 1].suggested_y
    if not previous + minimum_segment_height <= y <= following - minimum_segment_height:
        raise ValueError("O corte manual criaria um segmento vazio ou pequeno demais.")
    exceeds_maximum = maximum_height is not None and (y - previous > maximum_height or following - y > maximum_height)
    if exceeds_maximum and not allow_height_override:
        raise MaximumHeightOverrideRequired("A posição preserva a continuidade, mas faz uma saída ultrapassar a altura máxima.")
    candidate = composition.cuts[index]
    candidate.suggested_y = y
    candidate.status = CutStatus.MANUAL
    candidate.score = None
    if isinstance(composition, Composition):
        candidate.risk = line_risk(composition.image, y)
        safety = None
    else:
        risk_start = max(0, y - 2)
        risk_end = min(composition.total_height, y + 3)
        risk_image = composition.render_region(risk_start, risk_end)
        try:
            candidate.risk = line_risk(risk_image, y - risk_start)
        finally:
            risk_image.close()
        hard = ProtectionMap(composition.width, semantic_regions=composition.semantic_regions).hard_semantic_regions()
        severe_join = any(
            risk.crosses(y) and risk.kind == "source_junction" and (risk.confidence >= .70 or "dois lados" in risk.reason.casefold())
            for risk in composition.inherited_risks
        )
        safety = CutSafety.HARD_PROTECTION if any(region.crosses(y) for region in hard) or severe_join else None
    candidate.reason = (
        "Posição definida manualmente pelo usuário; a linha atravessa proteção rígida por decisão explícita."
        if safety is CutSafety.HARD_PROTECTION
        else "Posição definida manualmente pelo usuário."
    )
    candidate.manual_max_override = exceeds_maximum
    candidate.review_level = "high" if safety is CutSafety.HARD_PROTECTION else "none"
    candidate.review_reasons = [candidate.reason] if safety is CutSafety.HARD_PROTECTION else []


def accept_suggested_cut(
    composition: Composition | ChapterPlan,
    index: int,
    accept_high_risk: bool = False,
) -> None:
    if not 0 <= index < len(composition.cuts):
        raise IndexError("Corte inexistente.")
    candidate = composition.cuts[index]
    if candidate.status not in {CutStatus.UNCERTAIN, CutStatus.HIGH_RISK}:
        raise ValueError("Somente uma sugestão incerta ou de risco alto pode ser aceita sem alteração.")
    if candidate.status is CutStatus.HIGH_RISK and not accept_high_risk:
        raise ValueError("Um corte de risco alto exige confirmação explícita antes de ser aceito.")
    if candidate.automatic_y is None or candidate.suggested_y != candidate.automatic_y:
        raise ValueError("A posição atual não corresponde mais à sugestão automática.")
    candidate.status = CutStatus.REVIEWED_ACCEPTED
    if accept_high_risk:
        candidate.review_level = "high"
        candidate.review_reasons = [
            *candidate.review_reasons,
            "Risco alto confirmado explicitamente pelo usuário.",
        ]
        candidate.reason = "Posição automática aceita após revisão humana, com risco alto confirmado explicitamente."
    else:
        candidate.reason = "Posição automática aceita após revisão humana."


def restore_automatic_cut(composition: Composition | ChapterPlan, index: int) -> None:
    if not 0 <= index < len(composition.cuts):
        raise IndexError("Corte inexistente.")
    candidate = composition.cuts[index]
    if candidate.automatic_y is None or candidate.automatic_status is None:
        raise ValueError("O corte não possui uma sugestão automática restaurável.")
    candidate.suggested_y = candidate.automatic_y
    candidate.status = candidate.automatic_status
    candidate.score = candidate.automatic_score
    candidate.risk = candidate.automatic_risk
    candidate.reason = candidate.automatic_reason or "Sugestão automática restaurada."
    candidate.manual_max_override = False
    candidate.review_level = candidate.automatic_review_level or "none"
    candidate.review_reasons = list(candidate.automatic_review_reasons or [])


@dataclass(frozen=True)
class _CutState:
    suggested_y: int
    status: CutStatus
    score: float | None
    risk: float | None
    reason: str
    manual_max_override: bool
    review_level: str
    review_reasons: tuple[str, ...]


def _cut_state(candidate: CutCandidate) -> _CutState:
    return _CutState(
        candidate.suggested_y, candidate.status, candidate.score, candidate.risk,
        candidate.reason, candidate.manual_max_override, candidate.review_level,
        tuple(candidate.review_reasons),
    )


def _apply_cut_state(candidate: CutCandidate, state: _CutState) -> None:
    candidate.suggested_y = state.suggested_y
    candidate.status = state.status
    candidate.score = state.score
    candidate.risk = state.risk
    candidate.reason = state.reason
    candidate.manual_max_override = state.manual_max_override
    candidate.review_level = state.review_level
    candidate.review_reasons = list(state.review_reasons)


@dataclass(frozen=True)
class _CutEdit:
    index: int
    before: _CutState
    after: _CutState


class CutEditHistory:
    """Small command history; edits only mutate one boundary and two derived segments."""

    def __init__(self, chapter: ChapterPlan) -> None:
        self.chapter = chapter
        self._undo: list[_CutEdit] = []
        self._redo: list[_CutEdit] = []

    @property
    def can_undo(self) -> bool:
        return bool(self._undo)

    @property
    def can_redo(self) -> bool:
        return bool(self._redo)

    def move(
        self,
        index: int,
        y: int,
        minimum_segment_height: int = 32,
        maximum_height: int | None = None,
        allow_height_override: bool = False,
    ) -> None:
        before = _cut_state(self.chapter.cuts[index])
        set_manual_cut(self.chapter, index, y, minimum_segment_height, maximum_height, allow_height_override)
        self._undo.append(_CutEdit(index, before, _cut_state(self.chapter.cuts[index])))
        self._redo.clear()

    def restore(self, index: int) -> None:
        before = _cut_state(self.chapter.cuts[index])
        restore_automatic_cut(self.chapter, index)
        self._undo.append(_CutEdit(index, before, _cut_state(self.chapter.cuts[index])))
        self._redo.clear()

    def accept(self, index: int, accept_high_risk: bool = False) -> None:
        before = _cut_state(self.chapter.cuts[index])
        accept_suggested_cut(self.chapter, index, accept_high_risk)
        self._undo.append(_CutEdit(index, before, _cut_state(self.chapter.cuts[index])))
        self._redo.clear()

    def undo(self) -> int | None:
        if not self._undo:
            return None
        edit = self._undo.pop()
        _apply_cut_state(self.chapter.cuts[edit.index], edit.before)
        self._redo.append(edit)
        return edit.index

    def redo(self) -> int | None:
        if not self._redo:
            return None
        edit = self._redo.pop()
        _apply_cut_state(self.chapter.cuts[edit.index], edit.after)
        self._undo.append(edit)
        return edit.index


def evaluate_cut_position(chapter: ChapterPlan, y: int) -> CutSafety:
    """Explain editor feedback using existing protection and visual signals."""
    hard_semantic = ProtectionMap(chapter.width, semantic_regions=chapter.semantic_regions).hard_semantic_regions()
    severe_join = any(
        risk.crosses(y) and risk.kind == "source_junction" and (risk.confidence >= .70 or "dois lados" in risk.reason.casefold())
        for risk in chapter.inherited_risks
    )
    if any(region.crosses(y) for region in hard_semantic) or severe_join:
        return CutSafety.HARD_PROTECTION
    soft = ProtectionMap(chapter.width, semantic_regions=chapter.semantic_regions, inherited_risks=chapter.inherited_risks).soft_regions()
    if any(region.crosses(y) for region in soft):
        return CutSafety.RISK
    start = max(0, y - 2)
    end = min(chapter.total_height, y + 3)
    if start >= end:
        return CutSafety.RISK
    window = chapter.render_region(start, end)
    try:
        local_y = y - start
        protected = detect_protected_regions(window)
        if any(region.crosses(local_y) for region in protected):
            return CutSafety.RISK
        return CutSafety.RISK if line_risk(window, local_y) > 0.18 else CutSafety.SAFE
    finally:
        window.close()
