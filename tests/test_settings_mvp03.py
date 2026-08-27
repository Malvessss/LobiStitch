from pathlib import Path

from lobistitch.settings import (
    AppSettings, ProcessingProfile, SemanticScope, clear_semantic_cache,
    load_settings, save_settings,
)


class _Store:
    def __init__(self) -> None:
        self.values = {}

    def value(self, key, default=None):
        return self.values.get(key, default)

    def setValue(self, key, value) -> None:
        self.values[key] = value


def test_processing_profiles_change_semantic_scope_and_prefetch_rationally() -> None:
    settings = AppSettings(profile=ProcessingProfile.FAST, semantic_scope=SemanticScope.ALL, prefetch_layouts=4)
    assert settings.effective_scope() is SemanticScope.CUTS
    assert settings.effective_prefetch() == 0

    settings.profile = ProcessingProfile.BALANCED
    assert settings.effective_scope() is SemanticScope.ALL
    assert settings.effective_prefetch() == 4

    settings.profile = ProcessingProfile.PRECISE
    settings.semantic_scope = SemanticScope.CUTS
    assert settings.effective_scope() is SemanticScope.ALL
    assert settings.effective_prefetch() == 10_000


def test_settings_round_trip_preserves_processing_cut_view_and_export_values() -> None:
    store = _Store()
    expected = AppSettings(
        profile=ProcessingProfile.PRECISE, use_cache=False, max_threads=2,
        semantic_scope=SemanticScope.ALL, prefetch_layouts=3, ctd_input_size=1024,
        balloon_input_size=1280, detector_device="cpu", default_height=5000,
        search_window_percent=20, strict_height=False, safety_margin=12,
        manual_override_policy="Bloquear", default_zoom=125, initial_view="Original",
        show_text=False, export_format="WEBP", export_quality=86, png_compression=4,
        output_directory="C:/saida", name_pattern="cap_{index:02d}", existing_policy="Falhar",
        review_export_policy="Exigir revisão individual", auto_advance_review=False,
    )
    save_settings(store, expected)

    actual = load_settings(store)

    assert actual == expected


def test_clear_cache_removes_only_semantic_cache_directory(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    cache = tmp_path / "LobiStitch" / "semantic-cache"
    cache.mkdir(parents=True)
    (cache / "one.json").write_text("{}", encoding="utf-8")
    sibling = tmp_path / "LobiStitch" / "keep.txt"
    sibling.write_text("keep", encoding="utf-8")

    assert clear_semantic_cache() == 1
    assert not cache.exists()
    assert sibling.read_text(encoding="utf-8") == "keep"


def test_settings_round_trip_preserves_production_and_watermark_values() -> None:
    store = _Store()
    expected = AppSettings(
        export_format="WEBP", export_quality=92, png_compression=8, webp_lossless=True,
        png_optimize=False, production_preset="Lossless", default_output_width=1080,
        allow_upscale=True, resize_quality="Alta", resize_filter="lanczos",
        watermark_enabled=True, watermark_kind="image", watermark_text="Créditos",
        watermark_font_path="C:/font.ttf", watermark_text_size=44, watermark_text_color="#AA11CC",
        watermark_outline_enabled=True, watermark_outline_color="#112233", watermark_outline_width=5,
        watermark_image_path="C:/logo.png",
        watermark_image_scale=135, watermark_trim_transparent=False,
        watermark_opacity=61, watermark_rotation=-17,
        watermark_position="custom", watermark_margin=19, watermark_custom_x=31,
        watermark_custom_y=74, watermark_repeat=True, watermark_repeat_spacing=220,
        watermark_apply_to="selected", watermark_intelligent_margin=27,
        watermark_intelligent_consistent=True, watermark_snap_enabled=False,
        watermark_snap_tolerance=13, watermark_show_analysis=True,
    )
    save_settings(store, expected)
    assert load_settings(store) == expected


def test_invalid_legacy_settings_fall_back_to_safe_cpu_and_bounded_values() -> None:
    store = _Store()
    store.values.update({
        "processing/profile": "Turbo",
        "processing/threads": "-8",
        "processing/scope": "Tudo sempre",
        "processing/resolution_mode": "Livre",
        "processing/ctd_size": "12",
        "processing/balloon_size": "99999",
        "processing/device": "cuda:0",
        "cut/height": "0",
        "cut/window": "999",
        "view/zoom": "4",
        "export/quality": "120",
        "export/png": "-2",
        "production/width": "-99",
        "view/initial": "Painel perdido",
        "export/format": "TIFF",
        "production/resize_quality": "Ultra",
    })

    actual = load_settings(store)

    assert actual.profile is ProcessingProfile.BALANCED
    assert actual.max_threads == 1
    assert actual.semantic_scope is SemanticScope.CUTS
    assert actual.ctd_input_size == 1024
    assert actual.balloon_input_size == 2560
    assert actual.detector_device == "cpu"
    assert actual.default_height == 64
    assert actual.search_window_percent == 40
    assert actual.default_zoom == 25
    assert actual.export_quality == 100
    assert actual.png_compression == 0
    assert actual.default_output_width == 0
    assert actual.initial_view == "Comparação"
    assert actual.export_format == "PNG"
    assert actual.resize_quality == "Alta"
