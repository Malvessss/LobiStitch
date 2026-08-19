from PIL import Image, ImageDraw

from smart_stitch.cut_analysis import choose_cut, detect_protected_regions
from smart_stitch.models import CutStatus, ProtectedRegion


def test_cut_moves_away_from_explicit_protected_region() -> None:
    image = Image.new("RGB", (80, 100), "white")
    protected = [ProtectedRegion(0, 45, 80, 56, "text", 1.0, "test")]
    result = choose_cut(image, ideal_y=50, search_above=12, search_below=12, minimum_y=20, maximum_y=80, protected_regions=protected)
    assert result.status is CutStatus.SAFE_SHIFTED
    assert not protected[0].crosses(result.suggested_y)
    assert 38 <= result.suggested_y <= 62


def test_no_safe_line_is_marked_for_review_instead_of_safe() -> None:
    image = Image.new("RGB", (80, 100), "white")
    protected = [ProtectedRegion(0, 35, 80, 66, "text", 1.0, "test")]
    result = choose_cut(image, ideal_y=50, search_above=15, search_below=15, minimum_y=20, maximum_y=80, protected_regions=protected)
    assert result.suggested_y == 50
    assert result.status is CutStatus.NEEDS_REVIEW_NO_SAFE_LINE


def test_visual_heuristic_marks_dark_text_band_as_protected() -> None:
    image = Image.new("RGB", (100, 100), "white")
    ImageDraw.Draw(image).rectangle((15, 46, 85, 54), fill="black")
    regions = detect_protected_regions(image)
    assert any(region.crosses(50) for region in regions)
    result = choose_cut(image, ideal_y=50, search_above=10, search_below=10, minimum_y=20, maximum_y=80)
    assert result.status is CutStatus.SAFE_SHIFTED
    assert not any(region.crosses(result.suggested_y) for region in regions)
