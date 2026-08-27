from types import SimpleNamespace

from PIL import Image

from lobistitch.cut_analysis import choose_cut
from lobistitch.models import ProtectedRegion, SemanticRegion, WatermarkSettings
from lobistitch.protection_map import ProtectionMap, SEMANTIC_SAFETY_MARGIN_PX
from lobistitch.production import watermark_bounds, watermark_geometry
from lobistitch.stitcher import _to_chapter_semantic_region
from lobistitch.watermark_intelligence import candidates_for_output, suggest_placement


def _hard(kind: str, y1: int, y2: int) -> SemanticRegion:
    return SemanticRegion(8, y1, 92, y2, kind, .95, "synthetic", "page.png", {"protection_strength": "hard"})


def _choose(region: SemanticRegion, *, ideal: int = 50, minimum: int = 30, maximum: int = 50):
    image = Image.new("RGB", (100, 100), "white")
    protection = ProtectionMap(width=100, semantic_regions=[region])
    return choose_cut(
        image, ideal, 20, 0, minimum, maximum,
        protected_regions=protection.hard_guard_regions(),
        confirmed_semantic_regions=protection.hard_regions(),
    )


def test_confirmed_balloon_at_centre_or_lower_edge_never_returns_safe_through_mask() -> None:
    centre = _choose(_hard("balloon", 45, 56))
    lower_edge = _choose(_hard("balloon", 40, 50), ideal=50, minimum=30, maximum=50)

    assert centre.status.name.startswith("SAFE")
    assert lower_edge.status.name.startswith("SAFE")
    assert centre.suggested_y < 45 - SEMANTIC_SAFETY_MARGIN_PX
    assert lower_edge.suggested_y < 40 - SEMANTIC_SAFETY_MARGIN_PX


def test_immediately_outside_confirmed_mask_is_review_not_safe() -> None:
    # Rows 40..43 are outside the real mask (44..60), but all are inside its
    # four-pixel guard. The closest one is retained only for human review.
    cut = _choose(_hard("balloon", 44, 60), ideal=43, minimum=40, maximum=43)

    assert cut.status.name.startswith("NEEDS_REVIEW")
    assert not (44 <= cut.suggested_y < 60)


def test_confirmed_text_and_combined_semantics_veto_safe_candidates() -> None:
    text = _choose(_hard("text", 44, 60), ideal=43, minimum=40, maximum=43)
    image = Image.new("RGB", (100, 100), "white")
    protection = ProtectionMap(width=100, semantic_regions=[_hard("text", 44, 60), _hard("balloon", 30, 42)])
    combined = choose_cut(
        image, 50, 20, 0, 30, 50,
        protected_regions=protection.hard_guard_regions(),
        confirmed_semantic_regions=protection.hard_regions(),
    )

    assert text.status.name.startswith("NEEDS_REVIEW")
    assert not combined.status.name.startswith("SAFE")


def test_all_real_semantic_candidates_return_no_safe_line() -> None:
    cut = _choose(_hard("balloon", 20, 80))

    assert cut.status.name == "NEEDS_REVIEW_NO_SAFE_LINE"
    assert cut.search_semantic_blocked_count == cut.search_candidate_count


def test_global_transform_is_shared_by_overlay_protection_and_local_planner_window() -> None:
    source = SemanticRegion(
        20, 10, 80, 30, "balloon", .95, "synthetic", "second.png",
        {"protection_strength": "hard", "mask_polygons": [[[20, 10], [80, 10], [80, 30], [20, 30]]]},
    )
    # Second source starts at y=100; resize halves both axes.
    global_region = _to_chapter_semantic_region(source, .5, .5, 100)
    local_region = _to_chapter_semantic_region(global_region, 1.0, 1.0, -96)
    global_protection = ProtectionMap(width=50, semantic_regions=[global_region]).hard_regions()[0]
    local_protection = ProtectionMap(width=50, semantic_regions=[local_region]).hard_regions()[0]

    assert (global_region.x1, global_region.y1, global_region.x2, global_region.y2) == (10, 105, 40, 115)
    assert global_region.metadata["mask_polygons"][0] == [[10, 105], [40, 105], [40, 115], [10, 115]]
    assert local_region.metadata["mask_polygons"][0] == [[10, 9], [40, 9], [40, 19], [10, 19]]
    assert (local_protection.x1, local_protection.y1 + 96, local_protection.x2, local_protection.y2 + 96) == (
        global_protection.x1, global_protection.y1, global_protection.x2, global_protection.y2,
    )


def test_balloon_near_contextual_junction_or_visual_detail_remains_semantic_specific() -> None:
    image = Image.new("RGB", (100, 100), "white")
    balloon = _hard("balloon", 45, 60)
    protection = ProtectionMap(width=100, semantic_regions=[balloon])
    cut = choose_cut(
        image, 50, 20, 0, 30, 50,
        protected_regions=protection.hard_guard_regions(),
        soft_regions=[
            ProtectedRegion(0, 42, 100, 44, "visual_detail", .55, "heuristic"),
            ProtectedRegion(0, 60, 100, 62, "source_junction", .8, "inherited_edge"),
        ],
        confirmed_semantic_regions=protection.hard_regions(),
    )

    assert not (45 <= cut.suggested_y < 60)
    assert cut.status.name != "HIGH_RISK"


def test_intelligent_watermark_rejects_confirmed_collision_and_immediate_margin() -> None:
    image = Image.new("RGB", (300, 220), "white")
    settings = WatermarkSettings(
        enabled=True, text="SAFE", text_size=30, position="intelligent", margin=12,
        intelligent_region="top_left", intelligent_safety_margin=SEMANTIC_SAFETY_MARGIN_PX,
    )
    geometry = watermark_geometry(settings)
    layer_width, layer_height = geometry.visible_size
    geometry.close()
    # This touches neither the mark nor its real semantic area, but is two
    # pixels from the top-left candidate and must collide with the explicitly
    # configured watermark protection distance.
    near = ProtectedRegion(12 + layer_width + 2, 12, 12 + layer_width + 12, 12 + layer_height, "balloon", .95, "semantic_hard")
    layouts = [SimpleNamespace(start_y=0, end_y=220, output_width=300)]
    candidates = candidates_for_output(image, settings, 0, layouts, {0}, [near])
    top_left = next(candidate for candidate in candidates if (candidate.x, candidate.y) == (12, 12))
    placement = suggest_placement(image, settings, 0, 0, layouts, {0}, [near]).placement

    assert top_left.collision
    assert placement.status in {"Ótima", "Boa", "Aceitável", "Sem posição segura"}
    assert (placement.x, placement.y) != (12, 12) or placement.status == "Sem posição segura"


def test_intelligent_watermark_reports_no_safe_position_when_region_is_covered() -> None:
    image = Image.new("RGB", (300, 220), "white")
    settings = WatermarkSettings(enabled=True, text="SAFE", text_size=30, position="intelligent", margin=12, intelligent_region="top_right")
    layouts = [SimpleNamespace(start_y=0, end_y=220, output_width=300)]
    protected = [ProtectedRegion(120, 0, 300, 120, "text", .95, "semantic_hard")]

    assert suggest_placement(image, settings, 0, 0, layouts, {0}, protected).placement.status == "Sem posição segura"
