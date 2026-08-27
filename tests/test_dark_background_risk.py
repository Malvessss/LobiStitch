from PIL import Image, ImageDraw

from lobistitch.cut_analysis import choose_cut, detect_protected_regions, line_risk
from lobistitch.models import CutStatus, InheritedRisk, SemanticRegion
from lobistitch.protection_map import ProtectionMap
from lobistitch.review import classify_automatic_cut


def test_uniform_white_black_and_gray_bands_have_comparable_low_risk() -> None:
    values = [line_risk(Image.new("L", (80, 40), shade), 20) for shade in (255, 0, 128)]

    assert values == [0.0, 0.0, 0.0]
    for shade in (255, 0, 128):
        regions = detect_protected_regions(Image.new("L", (80, 40), shade))
        assert not any(region.crosses(20) for region in regions)


def test_black_sfx_lines_and_texture_stay_visually_risky() -> None:
    sfx = Image.new("L", (100, 40), 0)
    ImageDraw.Draw(sfx).polygon([(8, 20), (28, 16), (48, 22), (68, 17), (90, 23), (14, 24)], fill=255)

    lines = Image.new("L", (100, 40), 0)
    draw = ImageDraw.Draw(lines)
    for x in range(0, 100, 8):
        draw.line((x, 16, x, 24), fill=255, width=2)

    texture = Image.new("L", (100, 40), 0)
    pixels = texture.load()
    for y in range(16, 25):
        for x in range(100):
            pixels[x, y] = 64 if (x + y) % 2 else 0

    for image in (sfx, lines, texture):
        assert line_risk(image, 20) > .12
    assert any(region.crosses(20) for region in detect_protected_regions(sfx))
    assert any(region.crosses(20) for region in detect_protected_regions(lines))


def test_dark_background_cannot_relax_confirmed_text_or_balloon_guard() -> None:
    image = Image.new("L", (100, 100), 0)
    for kind in ("text", "balloon"):
        semantic = SemanticRegion(0, 46, 100, 55, kind, .95, "synthetic", "black.png", {"protection_strength": "hard"})
        protection = ProtectionMap(width=100, semantic_regions=[semantic])
        cut = choose_cut(
            image, ideal_y=50, search_above=4, search_below=0, minimum_y=46, maximum_y=50,
            protected_regions=protection.hard_guard_regions(), confirmed_semantic_regions=protection.hard_regions(),
        )
        assert not cut.status.name.startswith("SAFE")


def test_severe_black_background_junction_remains_high_risk() -> None:
    candidate = choose_cut(Image.new("L", (80, 100), 0), 50, 0, 0, 32, 50)
    candidate.inherited_risks = [InheritedRisk(49, 51, "source_junction", .8, "Emenda suspeita nos dois lados.")]
    candidate.status = CutStatus.NEEDS_REVIEW_NO_SAFE_LINE
    classify_automatic_cut(candidate)

    assert candidate.status is CutStatus.HIGH_RISK
