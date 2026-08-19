from __future__ import annotations

from pathlib import Path

import pytest
from PIL import Image

from smart_stitch.image_io import load_image_item, load_image_items
from smart_stitch.models import ImageItem, SemanticRegion
from smart_stitch.semantic import SemanticAnalyzer, SemanticCache
from smart_stitch.settings import AppSettings, ProcessingProfile, ResolutionMode, SemanticScope
from smart_stitch.stitcher import (
    CancellationToken, OperationCancelled, build_chapter_plan, compose_images,
    plan_chapter_cuts, plan_cuts,
)


class CountingText:
    detector_id = "counting-text"

    def __init__(self, fingerprint: str = "text-v1") -> None:
        self.calls = 0
        self._fingerprint = fingerprint

    def fingerprint(self) -> str:
        return self._fingerprint

    def detect(self, item, image, cancellation=None):
        self.calls += 1
        return [SemanticRegion(10, 20, 30, 30, "text", 0.75, self.detector_id, str(item.path))]


class CountingBalloon:
    detector_id = "counting-balloon"

    def __init__(self, fingerprint: str = "balloon-v1") -> None:
        self.calls = 0
        self._fingerprint = fingerprint

    def fingerprint(self) -> str:
        return self._fingerprint

    def detect(self, item, image, text_regions, cancellation=None):
        self.calls += 1
        return []


class AdaptiveBalloon:
    detector_id = "adaptive-balloon"
    input_size = 1280

    def __init__(self, ambiguous: bool) -> None:
        self.ambiguous = ambiguous
        self.sizes: list[int] = []

    def fingerprint(self) -> str:
        return self.fingerprint_for(self.input_size)

    def fingerprint_for(self, input_size: int) -> str:
        return f"adaptive:{input_size}"

    def detect(self, item, image, text_regions, cancellation=None):
        return self.detect_at_size(item, image, text_regions, self.input_size, cancellation)

    def detect_at_size(self, item, image, text_regions, input_size, cancellation=None):
        self.sizes.append(input_size)
        reliable = input_size == 1600 or not self.ambiguous
        return [
            SemanticRegion(
                5, 10, 75, 62, "balloon", 0.75 if reliable else 0.40,
                self.detector_id, str(item.path),
                {"strategy": "instance_segmentation", "reliable": reliable,
                 "protection_strength": "hard" if reliable else "soft"},
            )
        ]


def _item(tmp_path: Path, name: str = "page.png") -> ImageItem:
    path = tmp_path / name
    Image.new("RGB", (80, 100), "white").save(path)
    return load_image_item(path)


def test_stage_cache_survives_analyzer_recreation(tmp_path: Path) -> None:
    item = _item(tmp_path)
    cache = SemanticCache(tmp_path / "cache")
    first_text, first_balloon = CountingText(), CountingBalloon()
    first = SemanticAnalyzer(first_text, first_balloon, cache)
    first.analyze(item, Image.open(item.path).copy())

    second_text, second_balloon = CountingText(), CountingBalloon()
    second = SemanticAnalyzer(second_text, second_balloon, cache)
    result = second.analyze(item, Image.open(item.path).copy())

    assert result.from_cache
    assert second_text.calls == 0
    assert second_balloon.calls == 0
    assert second.metrics.cache_hits == 2


def test_balloon_configuration_change_reuses_expensive_text_cache(tmp_path: Path) -> None:
    item = _item(tmp_path)
    cache = SemanticCache(tmp_path / "cache")
    SemanticAnalyzer(CountingText(), CountingBalloon("balloon-v1"), cache).analyze(
        item, Image.open(item.path).copy()
    )
    text, balloon = CountingText(), CountingBalloon("balloon-v2")
    analyzer = SemanticAnalyzer(text, balloon, cache)

    analyzer.analyze(item, Image.open(item.path).copy())

    assert text.calls == 0
    assert balloon.calls == 1
    assert analyzer.metrics.text_cache_hits == 1
    assert analyzer.metrics.balloon_cache_misses == 1


def test_adaptive_balloon_escalates_ambiguous_region_near_cut(tmp_path: Path) -> None:
    item = _item(tmp_path)
    balloon = AdaptiveBalloon(ambiguous=True)
    analyzer = SemanticAnalyzer(
        CountingText(), balloon, adaptive_balloon=True, balloon_fallback_input_size=1600
    )

    result = analyzer.analyze(item, Image.open(item.path).copy(), focus_positions=(50,))

    assert balloon.sizes == [1280, 1600]
    assert analyzer.metrics.balloon_escalations == 1
    assert result.regions[-1].metadata["protection_strength"] == "hard"


def test_adaptive_balloon_keeps_lower_resolution_when_evidence_is_strong(tmp_path: Path) -> None:
    item = _item(tmp_path)
    balloon = AdaptiveBalloon(ambiguous=False)
    analyzer = SemanticAnalyzer(
        CountingText(), balloon, adaptive_balloon=True, balloon_fallback_input_size=1600
    )

    analyzer.analyze(item, Image.open(item.path).copy(), focus_positions=(50,))

    assert balloon.sizes == [1280]
    assert analyzer.metrics.balloon_escalations == 0


def test_adaptive_balloon_does_not_escalate_for_navigation_without_focus(tmp_path: Path) -> None:
    item = _item(tmp_path)
    balloon = AdaptiveBalloon(ambiguous=True)
    analyzer = SemanticAnalyzer(
        CountingText(), balloon, adaptive_balloon=True, balloon_fallback_input_size=1600
    )

    analyzer.analyze(item, Image.open(item.path).copy())

    assert balloon.sizes == [1280]


def test_cancellation_stops_before_adaptive_fallback(tmp_path: Path) -> None:
    item = _item(tmp_path)
    balloon = AdaptiveBalloon(ambiguous=True)
    token = CancellationToken()
    original_detect = balloon.detect_at_size

    def cancel_after_low(*args, **kwargs):
        regions = original_detect(*args, **kwargs)
        token.cancel()
        return regions

    balloon.detect_at_size = cancel_after_low  # type: ignore[method-assign]
    analyzer = SemanticAnalyzer(
        CountingText(), balloon, adaptive_balloon=True, balloon_fallback_input_size=1600
    )

    with pytest.raises(OperationCancelled):
        analyzer.analyze(item, Image.open(item.path).copy(), token, focus_positions=(50,))

    assert balloon.sizes == [1280]


def test_profiles_apply_measured_resource_and_resolution_policies() -> None:
    settings = AppSettings(
        profile=ProcessingProfile.ECONOMY, max_threads=12,
        semantic_scope=SemanticScope.ALL, prefetch_layouts=4,
    )
    assert settings.effective_threads() == 1
    assert settings.effective_scope() is SemanticScope.CUTS
    assert settings.effective_prefetch() == 0
    assert settings.effective_detector_sizes() == (1024, 960)

    settings.profile = ProcessingProfile.BALANCED
    assert settings.effective_threads() == 4
    assert settings.effective_detector_sizes() == (1024, 1280)

    settings.profile = ProcessingProfile.PRECISE
    assert settings.effective_scope() is SemanticScope.ALL
    assert settings.effective_detector_sizes() == (1024, 1600)


def test_manual_resolution_mode_preserves_explicit_values() -> None:
    settings = AppSettings(
        resolution_mode=ResolutionMode.MANUAL,
        ctd_input_size=1024,
        balloon_input_size=1440,
    )
    assert settings.effective_detector_sizes() == (1024, 1440)
    assert not settings.adaptive_balloon_resolution()


def test_local_cut_window_matches_full_composition_result(tmp_path: Path) -> None:
    paths: list[Path] = []
    for index in range(3):
        path = tmp_path / f"{index:03d}.png"
        Image.new("RGB", (80, 120), "white").save(path)
        paths.append(path)
    items, errors = load_image_items(paths)
    assert not errors
    composition = plan_cuts(compose_images(items), maximum_height=200, window_percent=20)
    chapter = plan_chapter_cuts(build_chapter_plan(items), maximum_height=200, window_percent=20)

    assert [cut.suggested_y for cut in chapter.cuts] == [cut.suggested_y for cut in composition.cuts]
    assert chapter.analysis_window_height <= 45  # 40 px search window + line-risk padding
