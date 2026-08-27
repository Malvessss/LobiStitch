from __future__ import annotations

from PIL import Image

from lobistitch.cut_analysis import choose_cut
from lobistitch.models import CutCandidate, CutStatus, InheritedRisk, ProtectedRegion, SemanticRegion, WatermarkSettings
from lobistitch.production import WatermarkImageUnavailableError, apply_watermark, validate_watermark_settings, watermark_applies
from lobistitch.review import ReviewLevel, classify_automatic_cut
from lobistitch.watermark_intelligence import _preferred_region, suggest_placement


def _candidate(*, protected=(), semantic=(), inherited=()) -> CutCandidate:
    return CutCandidate(
        100, 100, None, CutStatus.NEEDS_REVIEW_NO_SAFE_LINE, "Sem linha comprovadamente segura.",
        protected_regions=list(protected), semantic_regions=list(semantic), inherited_risks=list(inherited), risk=.03,
    )


def test_cut_classification_keeps_semantic_crossing_high_but_not_structural_noise() -> None:
    text = _candidate(protected=[ProtectedRegion(0, 96, 80, 105, "text", .9, "semantic_hard")])
    visual = _candidate(protected=[ProtectedRegion(0, 96, 80, 105, "visual_detail", .6, "visual")])
    edge_and_detail = _candidate(
        protected=[ProtectedRegion(0, 96, 80, 105, "visual_detail", .6, "visual")],
        inherited=[InheritedRisk(96, 105, "source_edge_bottom", .8, "Borda detalhada.")],
    )
    ordinary_join = _candidate(inherited=[InheritedRisk(96, 105, "source_junction", .45, "Emenda suspeita em um dos lados.")])
    severe_join = _candidate(inherited=[InheritedRisk(96, 105, "source_junction", .8, "Emenda suspeita nos dois lados.")])
    text_and_edge = _candidate(
        protected=[ProtectedRegion(0, 96, 80, 105, "balloon", .9, "semantic_hard")],
        inherited=[InheritedRisk(96, 105, "source_edge_bottom", .8, "Borda detalhada.")],
    )
    for item in (text, visual, edge_and_detail, ordinary_join, severe_join, text_and_edge):
        classify_automatic_cut(item)

    assert text.status is CutStatus.HIGH_RISK
    assert text_and_edge.status is CutStatus.HIGH_RISK
    assert severe_join.status is CutStatus.HIGH_RISK
    assert visual.status is CutStatus.UNCERTAIN
    assert visual.review_level == ReviewLevel.ELEVATED.value
    assert edge_and_detail.status is CutStatus.UNCERTAIN
    assert ordinary_join.status is CutStatus.UNCERTAIN


def test_near_semantic_risk_is_distance_sensitive_and_safe_alternative_wins() -> None:
    image = Image.new("RGB", (80, 160), "white")
    text = ProtectedRegion(0, 76, 80, 87, "text", .95, "semantic_hard")
    result = choose_cut(image, 80, 24, 0, 40, 80, [text])

    assert result.status is CutStatus.SAFE_SHIFTED
    assert result.suggested_y < 76
    assert result.suggested_y != 80
    assert result.search_ideal_semantic_blocked
    assert result.search_visual_clean_count > 0
    assert result.search_nearest_clean_y == result.suggested_y


def test_confirmed_text_or_balloon_is_always_a_veto_even_with_contextual_evidence() -> None:
    image = Image.new("RGB", (80, 160), "white")
    for kind, soft in (
        ("text", [ProtectedRegion(0, 76, 80, 87, "visual_detail", .55, "visual")]),
        ("balloon", [ProtectedRegion(0, 76, 80, 87, "visual_detail", .55, "visual")]),
        ("balloon", [ProtectedRegion(0, 76, 80, 87, "source_junction", .80, "inherited")]),
    ):
        result = choose_cut(
            image, 80, 24, 0, 40, 80,
            [ProtectedRegion(0, 76, 80, 87, kind, .95, "semantic_hard")], soft,
        )
        assert result.status is CutStatus.SAFE_SHIFTED
        assert result.suggested_y < 76
        assert result.search_semantic_blocked_count > 0


def test_no_safe_candidate_remains_review_when_semantics_cover_the_allowed_window() -> None:
    image = Image.new("RGB", (80, 160), "white")
    result = choose_cut(image, 80, 24, 0, 56, 80, [ProtectedRegion(0, 50, 80, 90, "balloon", .95, "semantic_hard")])
    assert result.status is CutStatus.NEEDS_REVIEW_NO_SAFE_LINE


def test_watermark_schedule_uses_explicit_one_based_inclusive_range() -> None:
    settings = WatermarkSettings(enabled=True, apply_to="range", range_start=2, range_end=20, range_interval=3)
    assert [index + 1 for index in range(20) if watermark_applies(settings, index)] == [2, 5, 8, 11, 14, 17, 20]


def test_missing_image_watermark_has_a_recoverable_domain_error(tmp_path) -> None:
    settings = WatermarkSettings(enabled=True, kind="image", image_path=str(tmp_path / "moved-logo.png"))
    try:
        validate_watermark_settings(settings)
    except WatermarkImageUnavailableError as error:
        assert "não foi encontrada" in str(error)
    else:  # pragma: no cover - makes the regression explicit
        raise AssertionError("A logo ausente deve ser identificada antes da renderização.")


def test_every_intelligent_region_is_a_hard_spatial_constraint() -> None:
    image = Image.new("RGB", (360, 280), "white")
    layouts = [type("Layout", (), {"start_y": 0, "end_y": 280, "output_width": 360})()]
    for region_name in ("top_left", "top_right", "bottom_left", "bottom_right", "left", "right", "free"):
        settings = WatermarkSettings(enabled=True, text="L", text_size=24, opacity=100, position="intelligent", margin=12, intelligent_region=region_name)
        diagnostic = suggest_placement(image, settings, 0, 0, layouts, {0}, [])
        placement = diagnostic.placement
        assert placement.status in {"Ótima", "Boa", "Aceitável"}
        allowed = _preferred_region(image, region_name, settings.margin)
        visible_x, visible_y = placement.x + placement.visible_left, placement.y + placement.visible_top
        assert allowed[0] <= visible_x and allowed[1] <= visible_y
        assert visible_x + placement.visible_width <= allowed[2]
        assert visible_y + placement.visible_height <= allowed[3]


def _visible_box(image: Image.Image) -> tuple[int, int, int, int]:
    bounds = image.convert("RGBA").getchannel("A").getbbox()
    assert bounds is not None
    return bounds


def test_visible_watermark_margins_are_symmetric_for_opaque_trimmed_and_rotated_right(tmp_path) -> None:
    canvas = Image.new("RGBA", (160, 100), (0, 0, 0, 0))
    opaque = tmp_path / "opaque.png"; Image.new("RGBA", (24, 14), (255, 20, 10, 255)).save(opaque)
    padded = tmp_path / "padded.png"
    logo = Image.new("RGBA", (50, 34), (0, 0, 0, 0))
    logo.paste(Image.new("RGBA", (24, 14), (255, 20, 10, 255)), (11, 8)); logo.save(padded)
    for path, trim, rotation in ((opaque, False, 0), (padded, True, 0), (opaque, False, 29)):
        left = apply_watermark(canvas, WatermarkSettings(enabled=True, kind="image", image_path=str(path), trim_transparent=trim, rotation=rotation, opacity=100, margin=9, position="bottom_left"), 0)
        right = apply_watermark(canvas, WatermarkSettings(enabled=True, kind="image", image_path=str(path), trim_transparent=trim, rotation=rotation, opacity=100, margin=9, position="bottom_right"), 0)
        top_right = apply_watermark(canvas, WatermarkSettings(enabled=True, kind="image", image_path=str(path), trim_transparent=trim, rotation=rotation, opacity=100, margin=9, position="top_right"), 0)
        left_box, right_box, top_right_box = _visible_box(left), _visible_box(right), _visible_box(top_right)
        assert left_box[0] == 9
        assert canvas.width - right_box[2] == 9
        assert top_right_box[1] == 9
        assert canvas.width - top_right_box[2] == 9
