from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from threading import Event, Timer

import pytest
from PIL import Image, ImageDraw

from lobistitch.image_io import load_image_item, load_image_items
from lobistitch.models import CutStatus, ImageItem, SemanticRegion
from lobistitch.semantic import (
    ComicTextDetectorAdapter,
    DetectorUnavailable,
    FallbackBalloonDetector,
    SemanticAnalyzer,
    SemanticCache,
    TextGuidedBalloonDetector,
    UnavailableTextDetector,
    YoloBalloonSegmentationAdapter,
)
from lobistitch.protection_map import ProtectionMap
from lobistitch.stitcher import CancellationToken, OperationCancelled, build_chapter_plan, plan_chapter_cuts


@dataclass
class FakeTextDetector:
    regions: list[tuple[int, int, int, int, float]]
    calls: int = 0
    detector_id: str = "fake-text"

    def fingerprint(self) -> str:
        return "fake-text:v1"

    def detect(self, item: ImageItem, image: Image.Image, cancellation: CancellationToken | None = None) -> list[SemanticRegion]:
        self.calls += 1
        if cancellation:
            cancellation.raise_if_cancelled()
        return [SemanticRegion(x1, y1, x2, y2, "text", confidence, self.detector_id, str(item.path)) for x1, y1, x2, y2, confidence in self.regions]


@dataclass
class FakeBalloonDetector:
    regions: list[tuple[int, int, int, int, float]]
    detector_id: str = "fake-balloon"

    def fingerprint(self) -> str:
        return "fake-balloon:v1"

    def detect(self, item: ImageItem, image: Image.Image, text_regions: list[SemanticRegion], cancellation: CancellationToken | None = None) -> list[SemanticRegion]:
        return [SemanticRegion(x1, y1, x2, y2, "balloon", confidence, self.detector_id, str(item.path)) for x1, y1, x2, y2, confidence in self.regions]


class CancellingTextDetector(FakeTextDetector):
    def detect(self, item: ImageItem, image: Image.Image, cancellation: CancellationToken | None = None) -> list[SemanticRegion]:
        assert cancellation is not None
        cancellation.cancel()
        return []


class _BrokenStdout:
    def readline(self) -> str:
        raise UnicodeDecodeError("utf-8", b"\xe3", 0, 1, "invalid continuation byte")


class _WritableStdin:
    def write(self, _value: str) -> None:
        pass

    def flush(self) -> None:
        pass


class _BrokenProtocolProcess:
    stdin = _WritableStdin()
    stdout = _BrokenStdout()

    def poll(self) -> None:
        return None

    def terminate(self) -> None:
        pass


class _BlockingStdout:
    def __init__(self) -> None:
        self.released = Event()

    def readline(self) -> str:
        self.released.wait(2)
        return ""


class _BlockingProtocolProcess:
    def __init__(self) -> None:
        self.stdin = _WritableStdin()
        self.stdout = _BlockingStdout()
        self.terminated = False

    def poll(self) -> None:
        return None

    def terminate(self) -> None:
        self.terminated = True
        self.stdout.released.set()


class _JsonStdout:
    def __init__(self, payload: dict[str, object]) -> None:
        self.line = json.dumps(payload) + "\n"

    def readline(self) -> str:
        return self.line


class _JsonProtocolProcess:
    def __init__(self, payload: dict[str, object]) -> None:
        self.stdin = _WritableStdin()
        self.stdout = _JsonStdout(payload)

    def poll(self) -> None:
        return None

    def terminate(self) -> None:
        pass


class UnavailableBalloonDetector:
    detector_id = "unavailable-balloon"

    def fingerprint(self) -> str:
        return self.detector_id

    def detect(self, item: ImageItem, image: Image.Image, text_regions: list[SemanticRegion], cancellation: CancellationToken | None = None) -> list[SemanticRegion]:
        raise DetectorUnavailable("segmentador indisponível")


@dataclass
class MaskBalloonDetector:
    box: tuple[int, int, int, int]
    confidence: float = 0.45
    touches_edge: bool = False
    detector_id: str = "fake-mask-seg"

    def fingerprint(self) -> str:
        return f"{self.detector_id}:v1"

    def detect(self, item: ImageItem, image: Image.Image, text_regions: list[SemanticRegion], cancellation: CancellationToken | None = None) -> list[SemanticRegion]:
        x1, y1, x2, y2 = self.box
        return [SemanticRegion(
            x1, y1, x2, y2, "balloon", self.confidence, self.detector_id, str(item.path),
            {
                "strategy": "instance_segmentation",
                "mask_polygons": [[[x1, y1], [x2, y1], [x2, y2], [x1, y2]]],
                "safety_margin": 5,
                "touches_edge": self.touches_edge,
                "reliable": True,
                "protection_strength": "hard",
            },
        )]


def _item(tmp_path: Path, name: str = "page.png", size: tuple[int, int] = (80, 100)) -> ImageItem:
    tmp_path.mkdir(parents=True, exist_ok=True)
    path = tmp_path / name
    Image.new("RGB", size, "white").save(path)
    return load_image_item(path)


def _chapter_with(item: ImageItem, analyzer: SemanticAnalyzer, window: int = 20):
    chapter = build_chapter_plan([item], semantic_analyzer=analyzer)
    return plan_chapter_cuts(chapter, maximum_height=50, window_percent=window, minimum_segment_height=2)


def test_high_confidence_text_changes_cut_and_is_diagnosed(tmp_path: Path) -> None:
    analyzer = SemanticAnalyzer(FakeTextDetector([(10, 45, 70, 56, 0.9)]), FakeBalloonDetector([]))
    chapter = _chapter_with(_item(tmp_path), analyzer)

    cut = chapter.cuts[0]
    assert cut.status is CutStatus.SAFE_SHIFTED
    assert not cut.semantic_regions[0].crosses(cut.suggested_y)
    assert cut.semantic_status == "available"
    assert "texto" in cut.reason


def test_high_confidence_balloon_is_hard_protection(tmp_path: Path) -> None:
    analyzer = SemanticAnalyzer(FakeTextDetector([]), FakeBalloonDetector([(5, 44, 75, 57, 0.8)]))
    cut = _chapter_with(_item(tmp_path), analyzer).cuts[0]
    # The only free rows are immediately beside the mask. They remain usable
    # for a human, but must not be promoted automatically to SAFE.
    assert cut.status is CutStatus.UNCERTAIN
    assert all(not region.crosses(cut.suggested_y) for region in cut.semantic_regions)


def test_reliable_mask_is_hard_even_below_legacy_balloon_threshold() -> None:
    region = SemanticRegion(
        5, 20, 75, 60, "balloon", 0.45, "mask-seg", "page.png",
        {"strategy": "instance_segmentation", "reliable": True, "protection_strength": "hard"},
    )
    protection = ProtectionMap(width=80, semantic_regions=[region])

    assert protection.hard_semantic_regions() == [region]
    assert protection.soft_regions() == []


def test_cut_avoids_mask_area_below_text_seed(tmp_path: Path) -> None:
    item = _item(tmp_path)
    analyzer = SemanticAnalyzer(
        FakeTextDetector([(25, 30, 55, 40, 0.9)]),
        MaskBalloonDetector((10, 20, 70, 58)),
    )

    cut = _chapter_with(item, analyzer, window=80).cuts[0]

    assert cut.status is CutStatus.SAFE_SHIFTED
    assert cut.suggested_y < 20
    assert not cut.semantic_regions[-1].crosses(cut.suggested_y)


def test_partial_balloon_mask_touching_source_edge_is_strong(tmp_path: Path) -> None:
    item = _item(tmp_path)
    analyzer = SemanticAnalyzer(
        FakeTextDetector([(25, 82, 55, 94, 0.9)]),
        MaskBalloonDetector((10, 70, 70, 100), touches_edge=True),
    )
    chapter = build_chapter_plan([item], semantic_analyzer=analyzer)
    balloon = next(region for region in chapter.semantic_regions if region.kind == "balloon")

    assert balloon.metadata["touches_edge"] is True
    assert balloon in ProtectionMap(width=chapter.width, semantic_regions=[balloon]).hard_semantic_regions()
    assert balloon.metadata["mask_polygons"][0][-1][1] == 100


def test_unavailable_mask_segmenter_keeps_text_guided_fallback(tmp_path: Path) -> None:
    item = _item(tmp_path)
    image = Image.new("RGB", (80, 100), "gray")
    draw = ImageDraw.Draw(image)
    draw.ellipse((10, 18, 70, 62), fill="white", outline="black", width=2)
    draw.rectangle((24, 36, 56, 40), fill="black")
    text = [SemanticRegion(22, 30, 58, 48, "text", 0.9, "fake", str(item.path))]
    detector = FallbackBalloonDetector(UnavailableBalloonDetector())

    regions = detector.detect(item, image, text)

    assert len(regions) == 1
    assert regions[0].detector == "text-guided-balloon-v1"
    assert regions[0].metadata["strategy"] == "text_envelope_contour"
    assert regions[0].metadata["primary_status"] == "unavailable"
    assert regions[0].metadata["fallback_reason"] == "segmentador indisponível"


def test_mask_polygon_scales_with_source_layout(tmp_path: Path) -> None:
    item = _item(tmp_path, size=(80, 100))
    analyzer = SemanticAnalyzer(FakeTextDetector([]), MaskBalloonDetector((10, 20, 70, 60)))

    chapter = build_chapter_plan([item], target_width=40, semantic_analyzer=analyzer)
    balloon = next(region for region in chapter.semantic_regions if region.kind == "balloon")

    assert (balloon.x1, balloon.y1, balloon.x2, balloon.y2) == (5, 10, 35, 30)
    assert balloon.metadata["mask_polygons"][0] == [[5, 10], [35, 10], [35, 30], [5, 30]]


def test_low_confidence_false_positive_is_soft_not_forced_review(tmp_path: Path) -> None:
    analyzer = SemanticAnalyzer(FakeTextDetector([(10, 40, 70, 60, 0.3)]), FakeBalloonDetector([]))
    cut = _chapter_with(_item(tmp_path), analyzer).cuts[0]
    assert cut.status in {CutStatus.SAFE, CutStatus.SAFE_SHIFTED}
    assert cut.status is not CutStatus.NEEDS_REVIEW_NO_SAFE_LINE


def test_semantic_false_negative_falls_back_to_visual_layer(tmp_path: Path) -> None:
    item = _item(tmp_path)
    with Image.open(item.path) as source:
        image = source.copy()
    # A uniform dark band is not visual content by itself.  Draw structured
    # light strokes on it so this remains a real visual-fallback case when
    # semantic detection has a false negative.
    image.paste("black", (0, 47, image.width, 54))
    draw = ImageDraw.Draw(image)
    for x in range(5, image.width, 12):
        draw.line((x, 47, x + 4, 53), fill="white", width=1)
    image.save(item.path)
    item = load_image_item(item.path)
    analyzer = SemanticAnalyzer(FakeTextDetector([]), FakeBalloonDetector([]))
    chapter = _chapter_with(item, analyzer)
    assert chapter.semantic_status == "available"
    assert chapter.cuts[0].status is CutStatus.SAFE_SHIFTED
    assert "conteúdo visual" in chapter.cuts[0].reason


def test_unavailable_detector_uses_existing_fallback(tmp_path: Path) -> None:
    analyzer = SemanticAnalyzer(UnavailableTextDetector(), FakeBalloonDetector([]))
    chapter = _chapter_with(_item(tmp_path), analyzer)
    assert chapter.semantic_status == "unavailable"
    assert chapter.cuts[0].semantic_status == "unavailable"
    assert chapter.cuts[0].status in {CutStatus.SAFE, CutStatus.SAFE_SHIFTED}


def test_dedicated_balloon_masks_remain_available_when_text_detector_is_unavailable(tmp_path: Path) -> None:
    analyzer = SemanticAnalyzer(UnavailableTextDetector(), MaskBalloonDetector((10, 20, 70, 58), confidence=0.8))

    chapter = build_chapter_plan([_item(tmp_path)], semantic_analyzer=analyzer)

    balloons = [region for region in chapter.semantic_regions if region.kind == "balloon"]
    assert chapter.semantic_status == "unavailable"
    assert len(balloons) == 1
    assert balloons[0] in ProtectionMap(chapter.width, semantic_regions=balloons).hard_semantic_regions()


def test_no_semantically_safe_line_requires_review(tmp_path: Path) -> None:
    analyzer = SemanticAnalyzer(FakeTextDetector([(0, 38, 80, 51, 0.95)]), FakeBalloonDetector([]))
    cut = _chapter_with(_item(tmp_path), analyzer).cuts[0]
    assert cut.status is CutStatus.HIGH_RISK
    assert "semanticamente segura" in cut.reason


def test_content_cache_ignores_filename_and_rebinds_source(tmp_path: Path) -> None:
    first = _item(tmp_path, "a.png")
    second_path = tmp_path / "b.png"
    second_path.write_bytes(first.path.read_bytes())
    second = load_image_item(second_path)
    detector = FakeTextDetector([(1, 2, 10, 12, 0.9)])
    analyzer = SemanticAnalyzer(detector, FakeBalloonDetector([]), SemanticCache(tmp_path / "cache"))

    first_result = analyzer.analyze(first, Image.open(first.path).copy())
    second_result = analyzer.analyze(second, Image.open(second.path).copy())

    assert detector.calls == 1
    assert not first_result.from_cache
    assert second_result.from_cache
    assert second_result.regions[0].source_image == str(second.path)


def test_cache_invalidates_when_content_changes(tmp_path: Path) -> None:
    item = _item(tmp_path)
    detector = FakeTextDetector([])
    analyzer = SemanticAnalyzer(detector, FakeBalloonDetector([]), SemanticCache(tmp_path / "cache"))

    analyzer.analyze(item, Image.open(item.path).copy())
    Image.new("RGB", (80, 100), "gray").save(item.path)
    changed = load_image_item(item.path)
    analyzer.analyze(changed, Image.open(changed.path).copy())

    assert detector.calls == 2


def test_cache_invalidates_when_detector_configuration_changes(tmp_path: Path) -> None:
    item = _item(tmp_path)
    first = FakeTextDetector([])
    second = FakeTextDetector([])
    second.detector_id = "fake-text-updated"
    first_analyzer = SemanticAnalyzer(first, FakeBalloonDetector([]), SemanticCache(tmp_path / "cache"))
    second_analyzer = SemanticAnalyzer(second, FakeBalloonDetector([]), SemanticCache(tmp_path / "cache"))
    # The fake exposes the configuration through its fingerprint.
    second.fingerprint = lambda: "fake-text:v2"  # type: ignore[method-assign]

    first_analyzer.analyze(item, Image.open(item.path).copy())
    second_analyzer.analyze(item, Image.open(item.path).copy())

    assert first.calls == 1
    assert second.calls == 1


def test_semantic_analysis_honors_preexisting_cancellation(tmp_path: Path) -> None:
    token = CancellationToken()
    token.cancel()
    analyzer = SemanticAnalyzer(FakeTextDetector([]), FakeBalloonDetector([]))
    with pytest.raises(OperationCancelled):
        analyzer.analyze(_item(tmp_path), Image.new("RGB", (80, 100), "white"), token)


def test_semantic_analysis_honors_cancellation_between_detectors(tmp_path: Path) -> None:
    token = CancellationToken()
    analyzer = SemanticAnalyzer(CancellingTextDetector([]), FakeBalloonDetector([]))
    with pytest.raises(OperationCancelled):
        analyzer.analyze(_item(tmp_path), Image.new("RGB", (80, 100), "white"), token)


def test_adapter_surfaces_protocol_decoding_error_without_hanging(tmp_path: Path) -> None:
    adapter = ComicTextDetectorAdapter(tmp_path / "python.exe", tmp_path / "repo", tmp_path / "model.onnx")
    adapter._process = _BrokenProtocolProcess()  # type: ignore[assignment]

    with pytest.raises(DetectorUnavailable, match="decodificar"):
        adapter.detect(_item(tmp_path), Image.new("RGB", (80, 100), "white"))


def test_balloon_adapter_cancels_external_inference_wait_safely(tmp_path: Path) -> None:
    adapter = YoloBalloonSegmentationAdapter(tmp_path / "python.exe", tmp_path / "model.pt")
    process = _BlockingProtocolProcess()
    adapter._process = process  # type: ignore[assignment]
    token = CancellationToken()
    Timer(0.05, token.cancel).start()

    with pytest.raises(OperationCancelled):
        adapter.detect(_item(tmp_path), Image.new("RGB", (80, 100), "white"), [], token)

    assert process.terminated


@pytest.mark.parametrize(("seeded", "expected_strength"), [(False, "soft"), (True, "hard")])
def test_balloon_adapter_uses_text_seed_to_classify_mask_reliability(tmp_path: Path, seeded: bool, expected_strength: str) -> None:
    adapter = YoloBalloonSegmentationAdapter(tmp_path / "python.exe", tmp_path / "model.pt")
    adapter._process = _JsonProtocolProcess({
        "regions": [{
            "x1": 10, "y1": 20, "x2": 70, "y2": 70,
            "confidence": 0.45, "mask_area": 2000, "fill_ratio": 0.67,
            "touches_edge": False,
            "mask_polygons": [[[10, 20], [70, 20], [70, 70], [10, 70]]],
        }],
    })  # type: ignore[assignment]
    texts = [SemanticRegion(25, 35, 45, 50, "text", 0.9, "fake", "page.png")] if seeded else []

    regions = adapter.detect(_item(tmp_path), Image.new("RGB", (80, 100), "white"), texts)

    assert regions[0].metadata["seeded_by_text"] is seeded
    assert regions[0].metadata["protection_strength"] == expected_strength


def test_many_images_keep_semantic_analysis_per_source_and_stream_outputs(tmp_path: Path) -> None:
    paths = []
    for index in range(60):
        path = tmp_path / f"{index:03d}.png"
        Image.new("RGB", (4, 6), (index % 255, index % 255, index % 255)).save(path)
        paths.append(path)
    items, errors = load_image_items(paths)
    assert not errors
    detector = FakeTextDetector([])
    analyzer = SemanticAnalyzer(detector, FakeBalloonDetector([]), SemanticCache(tmp_path / "cache"))

    chapter = build_chapter_plan(items, semantic_analyzer=analyzer)
    plan_chapter_cuts(chapter, maximum_height=30, window_percent=15, minimum_segment_height=2)
    total_output_height = sum(image.height for image in chapter.iter_output_images())

    assert detector.calls == len(items)
    assert total_output_height == chapter.total_height
    assert chapter.working_set_pixel_bound < chapter.width * chapter.total_height


def test_text_guided_balloon_strategy_rejects_dark_background(tmp_path: Path) -> None:
    item = _item(tmp_path)
    text = [SemanticRegion(20, 30, 60, 50, "text", 0.9, "fake", str(item.path))]
    detector = TextGuidedBalloonDetector()
    assert detector.detect(item, Image.new("RGB", (80, 100), "black"), text) == []


def test_text_guided_balloon_strategy_uses_bright_contoured_envelope(tmp_path: Path) -> None:
    item = _item(tmp_path)
    image = Image.new("RGB", (80, 100), "gray")
    draw = ImageDraw.Draw(image)
    draw.ellipse((10, 18, 70, 62), fill="white", outline="black", width=2)
    draw.rectangle((24, 36, 56, 40), fill="black")
    text = [SemanticRegion(22, 30, 58, 48, "text", 0.9, "fake", str(item.path))]

    balloons = TextGuidedBalloonDetector().detect(item, image, text)

    assert len(balloons) == 1
    assert balloons[0].kind == "balloon"
    assert balloons[0].metadata["strategy"] == "text_envelope_contour"
