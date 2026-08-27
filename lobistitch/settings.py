from __future__ import annotations

import os
import shutil
from dataclasses import dataclass
from enum import Enum
from pathlib import Path

from .identity import local_data_directory, set_environment_value


class ProcessingProfile(str, Enum):
    ECONOMY = "Econômico"
    # Compatibility alias for settings/tests written before MVP 0.3.2.
    FAST = "Econômico"
    BALANCED = "Equilibrado"
    PRECISE = "Preciso"


class SemanticScope(str, Enum):
    CUTS = "Próxima aos cortes"
    ALL = "Capítulo inteiro"


class ResolutionMode(str, Enum):
    AUTO = "Automática por perfil"
    MANUAL = "Manual"


@dataclass
class AppSettings:
    profile: ProcessingProfile = ProcessingProfile.BALANCED
    use_cache: bool = True
    max_threads: int = max(1, min(4, os.cpu_count() or 1))
    semantic_scope: SemanticScope = SemanticScope.CUTS
    prefetch_layouts: int = 0
    resolution_mode: ResolutionMode = ResolutionMode.AUTO
    ctd_input_size: int = 1024
    balloon_input_size: int = 1600
    detector_device: str = "cpu"
    default_height: int = 8000
    search_window_percent: int = 15
    strict_height: bool = True
    safety_margin: int = 8
    unsafe_policy: str = "Revisão manual"
    manual_override_policy: str = "Confirmar"
    default_zoom: int = 100
    initial_view: str = "Comparação"
    wheel_scrolls: bool = True
    show_text: bool = True
    show_balloons: bool = True
    show_inherited: bool = True
    show_protection: bool = False
    export_format: str = "PNG"
    export_quality: int = 90
    png_compression: int = 6
    webp_lossless: bool = False
    png_optimize: bool = True
    production_preset: str = "Personalizado"
    default_output_width: int = 0
    allow_upscale: bool = False
    resize_quality: str = "Alta"
    resize_filter: str = "lanczos"
    watermark_enabled: bool = False
    watermark_kind: str = "text"
    watermark_text: str = "LobiStitch"
    watermark_font_path: str = ""
    watermark_text_size: int = 32
    watermark_text_color: str = "#FFFFFF"
    watermark_outline_enabled: bool = False
    watermark_outline_color: str = "#000000"
    watermark_outline_width: int = 2
    watermark_image_path: str = ""
    watermark_image_scale: int = 100
    watermark_trim_transparent: bool = True
    watermark_opacity: int = 55
    watermark_rotation: int = 0
    watermark_position: str = "bottom_right"
    watermark_margin: int = 24
    watermark_custom_x: int = 50
    watermark_custom_y: int = 50
    watermark_repeat: bool = False
    watermark_repeat_spacing: int = 180
    watermark_apply_to: str = "all"
    watermark_range_start: int = 1
    watermark_range_end: int = 1
    watermark_range_interval: int = 1
    watermark_intelligent_margin: int = 20
    watermark_intelligent_consistent: bool = False
    watermark_intelligent_region: str = "bottom_right"
    watermark_intelligent_allow_outside_region: bool = False
    watermark_snap_enabled: bool = True
    watermark_snap_tolerance: int = 8
    watermark_show_analysis: bool = False
    output_directory: str = ""
    name_pattern: str = "lobistitch_{index:03d}"
    existing_policy: str = "Incrementar"
    review_export_policy: str = "Seguir perfil"
    auto_advance_review: bool = True

    def effective_scope(self) -> SemanticScope:
        if self.profile is ProcessingProfile.ECONOMY:
            return SemanticScope.CUTS
        if self.profile is ProcessingProfile.PRECISE:
            return SemanticScope.ALL
        return self.semantic_scope

    def effective_prefetch(self) -> int:
        if self.profile is ProcessingProfile.ECONOMY:
            return 0
        if self.profile is ProcessingProfile.PRECISE:
            return 10_000
        return self.prefetch_layouts

    def effective_threads(self) -> int:
        requested = max(1, self.max_threads)
        if self.profile is ProcessingProfile.ECONOMY:
            return 1
        if self.profile is ProcessingProfile.BALANCED:
            return min(4, requested)
        return requested

    def effective_detector_sizes(self) -> tuple[int, int]:
        if self.resolution_mode is ResolutionMode.MANUAL:
            return self.ctd_input_size, self.balloon_input_size
        # The official CTD ONNX checkpoint has a fixed 1024x1024 graph. Lower
        # values fail at runtime, so only the balloon model is profile-adaptive.
        balloon = {
            ProcessingProfile.ECONOMY: 960,
            ProcessingProfile.BALANCED: 1280,
            ProcessingProfile.PRECISE: 1600,
        }[self.profile]
        return 1024, balloon

    def adaptive_balloon_resolution(self) -> bool:
        return self.resolution_mode is ResolutionMode.AUTO and self.profile is not ProcessingProfile.PRECISE

    def apply_runtime_environment(self) -> None:
        ctd_size, balloon_size = self.effective_detector_sizes()
        set_environment_value("MAX_THREADS", str(self.effective_threads()))
        set_environment_value("CTD_INPUT_SIZE", str(ctd_size))
        set_environment_value("BALLOON_INPUT_SIZE", str(balloon_size))
        set_environment_value("BALLOON_FALLBACK_INPUT_SIZE", "1600")
        set_environment_value("BALLOON_ADAPTIVE", "1" if self.adaptive_balloon_resolution() else "0")
        set_environment_value("CTD_DEVICE", self.detector_device)
        set_environment_value("BALLOON_DEVICE", self.detector_device)
        set_environment_value("BALLOON_SAFETY_MARGIN", str(max(0, self.safety_margin)))


def semantic_cache_directory() -> Path:
    return local_data_directory() / "semantic-cache"


def clear_semantic_cache() -> int:
    directory = semantic_cache_directory()
    if not directory.exists():
        return 0
    files = sum(1 for path in directory.rglob("*") if path.is_file())
    shutil.rmtree(directory)
    return files


def semantic_cache_size() -> tuple[int, int]:
    directory = semantic_cache_directory()
    if not directory.is_dir():
        return 0, 0
    files = [path for path in directory.rglob("*") if path.is_file()]
    total = 0
    for path in files:
        try:
            total += path.stat().st_size
        except OSError:
            pass
    return len(files), total


def load_settings(store) -> AppSettings:  # QSettings-compatible, kept testable without Qt.
    settings = AppSettings()

    def value(name: str, default, cast=None):
        raw = store.value(name, default)
        try:
            return cast(raw) if cast else raw
        except (TypeError, ValueError):
            return default

    def bounded(name: str, default: int, minimum: int, maximum: int) -> int:
        return max(minimum, min(maximum, value(name, default, int)))

    def enum_value(enum_type, name: str, default):
        try:
            return enum_type(value(name, default.value))
        except ValueError:
            return default

    def choice(name: str, default: str, allowed: set[str]) -> str:
        candidate = str(value(name, default))
        return candidate if candidate in allowed else default

    profile_value = value("processing/profile", settings.profile.value)
    if profile_value == "Rápido":
        profile_value = ProcessingProfile.ECONOMY.value
    try:
        settings.profile = ProcessingProfile(profile_value)
    except ValueError:
        settings.profile = ProcessingProfile.BALANCED
    settings.use_cache = value("processing/cache", settings.use_cache, lambda v: str(v).lower() in {"1", "true"})
    settings.max_threads = bounded("processing/threads", settings.max_threads, 1, 32)
    settings.semantic_scope = enum_value(SemanticScope, "processing/scope", settings.semantic_scope)
    settings.prefetch_layouts = bounded("processing/prefetch", settings.prefetch_layouts, 0, 10)
    settings.resolution_mode = enum_value(ResolutionMode, "processing/resolution_mode", settings.resolution_mode)
    settings.ctd_input_size = 1024
    settings.balloon_input_size = bounded("processing/balloon_size", settings.balloon_input_size, 640, 2560)
    # The shipped runtime is CPU-only. Older QSettings can contain `cuda:0`
    # from development builds, but must never advertise an unavailable device.
    settings.detector_device = "cpu"
    settings.default_height = bounded("cut/height", settings.default_height, 64, 100000)
    settings.search_window_percent = bounded("cut/window", settings.search_window_percent, 1, 40)
    settings.strict_height = value("cut/strict", settings.strict_height, lambda v: str(v).lower() in {"1", "true"})
    settings.safety_margin = bounded("cut/margin", settings.safety_margin, 0, 64)
    settings.manual_override_policy = choice("cut/override", settings.manual_override_policy, {"Confirmar", "Bloquear"})
    settings.default_zoom = bounded("view/zoom", settings.default_zoom, 25, 400)
    settings.initial_view = choice("view/initial", settings.initial_view, {"Original", "Saídas", "Comparação"})
    for field_name, key in (("show_text", "text"), ("show_balloons", "balloons"), ("show_inherited", "inherited"), ("show_protection", "protection")):
        setattr(settings, field_name, value(f"view/{key}", getattr(settings, field_name), lambda v: str(v).lower() in {"1", "true"}))
    settings.export_format = choice("export/format", settings.export_format, {"PNG", "JPG", "WEBP"})
    settings.export_quality = bounded("export/quality", settings.export_quality, 1, 100)
    settings.png_compression = bounded("export/png", settings.png_compression, 0, 9)
    settings.webp_lossless = value("export/webp_lossless", settings.webp_lossless, lambda v: str(v).lower() in {"1", "true"})
    settings.png_optimize = value("export/png_optimize", settings.png_optimize, lambda v: str(v).lower() in {"1", "true"})
    settings.production_preset = choice("production/preset", settings.production_preset, {"Personalizado", "Alta qualidade", "Compacto", "Lossless"})
    settings.default_output_width = bounded("production/width", settings.default_output_width, 0, 20000)
    settings.allow_upscale = value("production/upscale", settings.allow_upscale, lambda v: str(v).lower() in {"1", "true"})
    settings.resize_quality = choice("production/resize_quality", settings.resize_quality, {"Rápida", "Padrão", "Alta"})
    settings.resize_filter = choice("production/resize_filter", settings.resize_filter, {"lanczos", "bicubic", "bilinear", "nearest"})
    settings.watermark_enabled = value("watermark/enabled", settings.watermark_enabled, lambda v: str(v).lower() in {"1", "true"})
    settings.watermark_kind = str(value("watermark/kind", settings.watermark_kind))
    settings.watermark_text = str(value("watermark/text", settings.watermark_text))
    settings.watermark_font_path = str(value("watermark/font", settings.watermark_font_path))
    settings.watermark_text_size = value("watermark/text_size", settings.watermark_text_size, int)
    settings.watermark_text_color = str(value("watermark/text_color", settings.watermark_text_color))
    settings.watermark_outline_enabled = value("watermark/outline_enabled", settings.watermark_outline_enabled, lambda v: str(v).lower() in {"1", "true"})
    settings.watermark_outline_color = str(value("watermark/outline_color", settings.watermark_outline_color))
    settings.watermark_outline_width = value("watermark/outline_width", settings.watermark_outline_width, int)
    settings.watermark_image_path = str(value("watermark/image", settings.watermark_image_path))
    settings.watermark_image_scale = value("watermark/image_scale", settings.watermark_image_scale, int)
    settings.watermark_trim_transparent = value("watermark/trim_transparent", settings.watermark_trim_transparent, lambda v: str(v).lower() in {"1", "true"})
    settings.watermark_opacity = value("watermark/opacity", settings.watermark_opacity, int)
    settings.watermark_rotation = value("watermark/rotation", settings.watermark_rotation, int)
    settings.watermark_position = str(value("watermark/position", settings.watermark_position))
    settings.watermark_margin = value("watermark/margin", settings.watermark_margin, int)
    settings.watermark_custom_x = value("watermark/custom_x", settings.watermark_custom_x, int)
    settings.watermark_custom_y = value("watermark/custom_y", settings.watermark_custom_y, int)
    settings.watermark_repeat = value("watermark/repeat", settings.watermark_repeat, lambda v: str(v).lower() in {"1", "true"})
    settings.watermark_repeat_spacing = value("watermark/repeat_spacing", settings.watermark_repeat_spacing, int)
    settings.watermark_apply_to = str(value("watermark/apply_to", settings.watermark_apply_to))
    settings.watermark_range_start = value("watermark/range_start", settings.watermark_range_start, int)
    settings.watermark_range_end = value("watermark/range_end", settings.watermark_range_end, int)
    settings.watermark_range_interval = value("watermark/range_interval", settings.watermark_range_interval, int)
    settings.watermark_intelligent_margin = value("watermark/intelligent_margin", settings.watermark_intelligent_margin, int)
    settings.watermark_intelligent_consistent = value("watermark/intelligent_consistent", settings.watermark_intelligent_consistent, lambda v: str(v).lower() in {"1", "true"})
    settings.watermark_intelligent_region = str(value("watermark/intelligent_region", settings.watermark_intelligent_region))
    settings.watermark_intelligent_allow_outside_region = value("watermark/intelligent_allow_outside_region", settings.watermark_intelligent_allow_outside_region, lambda v: str(v).lower() in {"1", "true"})
    settings.watermark_snap_enabled = value("watermark/snap_enabled", settings.watermark_snap_enabled, lambda v: str(v).lower() in {"1", "true"})
    settings.watermark_snap_tolerance = value("watermark/snap_tolerance", settings.watermark_snap_tolerance, int)
    settings.watermark_show_analysis = value("watermark/show_analysis", settings.watermark_show_analysis, lambda v: str(v).lower() in {"1", "true"})
    settings.output_directory = str(value("export/directory", settings.output_directory))
    settings.name_pattern = str(value("export/pattern", settings.name_pattern))
    settings.existing_policy = choice("export/existing", settings.existing_policy, {"Incrementar", "Falhar"})
    settings.review_export_policy = choice(
        "review/export_policy", settings.review_export_policy,
        {"Seguir perfil", "Confirmar uma vez", "Exigir revisão individual"},
    )
    settings.auto_advance_review = value(
        "review/auto_advance", settings.auto_advance_review,
        lambda v: str(v).lower() in {"1", "true"},
    )
    return settings


def save_settings(store, settings: AppSettings) -> None:
    values = {
        "processing/profile": settings.profile.value, "processing/cache": settings.use_cache,
        "processing/threads": settings.max_threads, "processing/scope": settings.semantic_scope.value,
        "processing/prefetch": settings.prefetch_layouts, "processing/resolution_mode": settings.resolution_mode.value,
        "processing/ctd_size": settings.ctd_input_size,
        "processing/balloon_size": settings.balloon_input_size, "processing/device": settings.detector_device,
        "cut/height": settings.default_height, "cut/window": settings.search_window_percent,
        "cut/strict": settings.strict_height, "cut/margin": settings.safety_margin,
        "cut/override": settings.manual_override_policy, "view/zoom": settings.default_zoom,
        "view/initial": settings.initial_view, "view/text": settings.show_text,
        "view/balloons": settings.show_balloons, "view/inherited": settings.show_inherited,
        "view/protection": settings.show_protection, "export/format": settings.export_format,
        "export/quality": settings.export_quality, "export/png": settings.png_compression,
        "export/webp_lossless": settings.webp_lossless, "export/png_optimize": settings.png_optimize,
        "production/preset": settings.production_preset, "production/width": settings.default_output_width,
        "production/upscale": settings.allow_upscale, "production/resize_quality": settings.resize_quality,
        "production/resize_filter": settings.resize_filter,
        "watermark/enabled": settings.watermark_enabled, "watermark/kind": settings.watermark_kind,
        "watermark/text": settings.watermark_text, "watermark/font": settings.watermark_font_path,
        "watermark/text_size": settings.watermark_text_size, "watermark/image": settings.watermark_image_path,
        "watermark/text_color": settings.watermark_text_color, "watermark/outline_enabled": settings.watermark_outline_enabled,
        "watermark/outline_color": settings.watermark_outline_color, "watermark/outline_width": settings.watermark_outline_width,
        "watermark/image_scale": settings.watermark_image_scale, "watermark/opacity": settings.watermark_opacity,
        "watermark/trim_transparent": settings.watermark_trim_transparent,
        "watermark/rotation": settings.watermark_rotation, "watermark/position": settings.watermark_position,
        "watermark/margin": settings.watermark_margin, "watermark/custom_x": settings.watermark_custom_x,
        "watermark/custom_y": settings.watermark_custom_y, "watermark/repeat": settings.watermark_repeat,
        "watermark/repeat_spacing": settings.watermark_repeat_spacing, "watermark/apply_to": settings.watermark_apply_to,
        "watermark/range_start": settings.watermark_range_start, "watermark/range_end": settings.watermark_range_end,
        "watermark/range_interval": settings.watermark_range_interval,
        "watermark/intelligent_margin": settings.watermark_intelligent_margin,
        "watermark/intelligent_consistent": settings.watermark_intelligent_consistent,
        "watermark/intelligent_region": settings.watermark_intelligent_region,
        "watermark/intelligent_allow_outside_region": settings.watermark_intelligent_allow_outside_region,
        "watermark/snap_enabled": settings.watermark_snap_enabled,
        "watermark/snap_tolerance": settings.watermark_snap_tolerance,
        "watermark/show_analysis": settings.watermark_show_analysis,
        "export/directory": settings.output_directory, "export/pattern": settings.name_pattern,
        "export/existing": settings.existing_policy,
        "review/export_policy": settings.review_export_policy,
        "review/auto_advance": settings.auto_advance_review,
    }
    for key, value in values.items():
        store.setValue(key, value)
