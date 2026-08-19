from pathlib import Path

from PIL import Image, ImageDraw

from smart_stitch.edge_analysis import detect_source_edge_findings
from smart_stitch.image_io import load_image_items
from smart_stitch.models import CutStatus
from smart_stitch.stitcher import build_chapter_plan, plan_chapter_cuts


def _partial_balloon(side: str, size: tuple[int, int] = (80, 30)) -> Image.Image:
    image = Image.new("RGB", size, "white")
    draw = ImageDraw.Draw(image)
    if side == "top":
        draw.ellipse((25, -8, 55, 8), outline="black", width=3)
    else:
        draw.ellipse((25, size[1] - 8, 55, size[1] + 8), outline="black", width=3)
    return image


def _save_pair(tmp_path: Path, first: Image.Image, second: Image.Image):
    first_path = tmp_path / "001.png"
    second_path = tmp_path / "002.png"
    first.save(first_path)
    second.save(second_path)
    items, errors = load_image_items([first_path, second_path])
    assert not errors
    return items


def test_partial_balloon_at_source_top_is_marked_as_dangerous_edge() -> None:
    findings = detect_source_edge_findings(_partial_balloon("top"))
    assert any(finding.side == "top" for finding in findings)


def test_partial_balloon_at_source_bottom_is_marked_as_dangerous_edge() -> None:
    findings = detect_source_edge_findings(_partial_balloon("bottom"))
    assert any(finding.side == "bottom" for finding in findings)


def test_suspicious_join_is_recorded_between_consecutive_sources(tmp_path: Path) -> None:
    chapter = build_chapter_plan(_save_pair(tmp_path, _partial_balloon("bottom"), _partial_balloon("top")))

    junctions = [risk for risk in chapter.inherited_risks if risk.kind == "source_junction"]
    assert len(junctions) == 1
    assert junctions[0].crosses(30)
    assert "Emenda suspeita" in junctions[0].reason


def test_no_safe_alternative_due_to_dangerous_join_requires_manual_review(tmp_path: Path) -> None:
    chapter = build_chapter_plan(_save_pair(tmp_path, _partial_balloon("bottom"), _partial_balloon("top")))
    chapter = plan_chapter_cuts(chapter, maximum_height=30, window_percent=15, strict_limit=True, minimum_segment_height=2)

    cut = chapter.cuts[0]
    assert cut.status is CutStatus.HIGH_RISK
    assert any(risk.kind == "source_junction" for risk in cut.inherited_risks)
    assert "borda ou emenda perigosa" in cut.reason
    assert all(segment.has_inherited_risk for segment in chapter.segments())
    assert any("Emenda suspeita" in segment.inherited_risk_summary for segment in chapter.segments())


def test_dangerous_join_is_avoided_when_window_contains_a_safe_alternative(tmp_path: Path) -> None:
    chapter = build_chapter_plan(_save_pair(tmp_path, _partial_balloon("bottom"), _partial_balloon("top")))
    chapter = plan_chapter_cuts(chapter, maximum_height=30, window_percent=40, strict_limit=True, minimum_segment_height=2)

    cut = chapter.cuts[0]
    assert cut.status is CutStatus.SAFE_SHIFTED
    assert cut.suggested_y < 23
    assert any(risk.kind == "source_junction" for risk in cut.inherited_risks)
    assert "borda ou emenda perigosa" in cut.reason
