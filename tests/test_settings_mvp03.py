from dataclasses import asdict
from pathlib import Path

from smart_stitch.settings import (
    AppSettings, ProcessingProfile, SemanticScope, clear_semantic_cache,
    create_settings_store, load_settings, save_settings,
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
        semantic_scope=SemanticScope.ALL, prefetch_layouts=3, ctd_input_size=768,
        balloon_input_size=1280, detector_device="cuda:0", default_height=5000,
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
    cache = tmp_path / "SmartStitch" / "semantic-cache"
    cache.mkdir(parents=True)
    (cache / "one.json").write_text("{}", encoding="utf-8")
    sibling = tmp_path / "SmartStitch" / "keep.txt"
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


def test_portable_settings_start_with_clean_public_defaults_and_ignore_legacy_store(tmp_path: Path, monkeypatch) -> None:
    """Portable mode is file-local, never the registry-backed SmartStitch store."""
    portable_data = tmp_path / "LobiStitch" / "data"
    monkeypatch.setenv("LOBISTITCH_PORTABLE", "1")
    monkeypatch.setenv("LOBISTITCH_PORTABLE_DATA", str(portable_data))

    store = create_settings_store()
    settings = load_settings(store)

    assert Path(store.fileName()) == portable_data / "settings.ini"
    assert settings.watermark_enabled is False
    assert settings.watermark_image_path == ""
    assert settings.watermark_kind == "text"
    assert all(
        not isinstance(value, str) or not Path(value).is_absolute()
        for value in asdict(AppSettings()).values()
    )
