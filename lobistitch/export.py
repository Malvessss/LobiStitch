from __future__ import annotations

import csv
import logging
import os
import tempfile
import time
from collections.abc import Callable
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path

from PIL import Image

from .models import ExportSettings
from .production import WatermarkPlacementUnavailableError, apply_watermark, resolved_watermark_placement, validate_watermark_settings, watermark_applies
from .stitcher import CancellationToken, ChapterPlan, Composition


_DIAGNOSTIC_COLUMNS = [
    "corte",
    "estado",
    "posicao_desejada_y",
    "posicao_escolhida_y",
    "deslocamento_y",
    "posicao_automatica_y",
    "estado_automatico",
    "score_automatico",
    "risco_automatico",
    "diagnostico_automatico",
    "override_altura_manual",
    "nivel_revisao",
    "motivos_revisao",
    "score",
    "risco",
    "riscos_herdados",
    "texto_intersectado",
    "distancia_texto_px",
    "distancia_texto_confirmado_px",
    "balao_intersectado",
    "distancia_balao_px",
    "distancia_balao_confirmado_px",
    "detalhe_visual_intersectado",
    "distancia_detalhe_visual_px",
    "borda_origem_intersectada",
    "emenda_origem_intersectada",
    "distancia_borda_emenda_px",
    "baloes_confirmados_intersectados",
    "mascaras_balao_intersectadas",
    "detalhe_baloes_detectados",
    "candidatos_janela",
    "candidatos_vetados_semantica",
    "candidatos_semantica_livre",
    "candidatos_visual_limpos",
    "candidato_visual_limpo_mais_proximo_y",
    "ideal_vetado_semantica",
    "margem_seguranca_semantica_px",
    "regioes_semanticas_proximas",
    "regioes_texto",
    "regioes_balao",
    "mascaras_balao_fortes",
    "baloes_fallback",
    "baloes_na_borda",
    "confianca_mascara_balao_max",
    "margem_balao_max_px",
    "motivos_fallback_balao",
    "confianca_semantica_max",
    "detectores_semanticos",
    "regioes_semanticas",
    "status_semantico",
    "motivo",
]
logger = logging.getLogger(__name__)


def _next_output_path(directory: Path, index: int, extension: str, source_paths: set[Path], settings: ExportSettings) -> Path:
    try:
        stem = settings.name_pattern.format(index=index)
    except (KeyError, ValueError) as error:
        raise ValueError("A convenção de nomes deve aceitar {index}, por exemplo lobistitch_{index:03d}.") from error
    if not stem or Path(stem).name != stem:
        raise ValueError("A convenção de nomes não pode conter pastas.")
    attempt = 0
    while True:
        suffix = "" if attempt == 0 else f"_{attempt:02d}"
        candidate = directory / f"{stem}{suffix}{extension}"
        if candidate.resolve() not in source_paths and not candidate.exists():
            return candidate
        if candidate.exists() and settings.existing_policy == "error":
            raise FileExistsError(f"O arquivo já existe: {candidate.name}")
        attempt += 1


@dataclass(frozen=True)
class ExportReport:
    """Successful export result, kept iterable for compatibility with the old API."""

    paths: list[Path]
    total_bytes: int
    duration_seconds: float
    watermarked_indexes: tuple[int, ...] = ()

    def __iter__(self):
        return iter(self.paths)

    def __len__(self) -> int:
        return len(self.paths)

    def __getitem__(self, index: int) -> Path:
        return self.paths[index]


@dataclass(frozen=True)
class SizeEstimate:
    lower_bytes: int
    upper_bytes: int
    sample_bytes: int


def _save_options(settings: ExportSettings) -> tuple[str, dict[str, object]]:
    fmt = settings.image_format.upper()
    if fmt == "JPG":
        return "JPEG", {"quality": settings.quality, "optimize": True}
    if fmt == "WEBP":
        options: dict[str, object] = {"method": 6, "lossless": settings.webp_lossless}
        if not settings.webp_lossless:
            options["quality"] = settings.quality
        return "WEBP", options
    if fmt == "PNG":
        return "PNG", {"compress_level": settings.compression, "optimize": settings.png_optimize}
    raise ValueError(f"Formato de exportação não suportado: {settings.image_format}")


def export_composition(
    composition: Composition | ChapterPlan,
    directory: str | Path,
    settings: ExportSettings,
    progress: Callable[[int, str], None] | None = None,
    cancellation: CancellationToken | None = None,
) -> ExportReport:
    output_directory = Path(directory).resolve()
    if not output_directory.is_dir():
        raise ValueError("Selecione uma pasta de saída existente.")
    image_format, options = _save_options(settings)
    validate_watermark_settings(settings.watermark)
    extension = ".jpg" if image_format == "JPEG" else f".{image_format.lower()}"
    source_paths = {path.resolve() for path in composition.source_paths}
    pending: list[tuple[Path, Path]] = []
    finalized: list[Path] = []
    start_time = time.monotonic()
    watermark_image: Image.Image | None = None
    watermarked_indexes: list[int] = []
    expected_width = composition.width if isinstance(composition, ChapterPlan) else composition.image.width
    try:
        total_outputs = composition.segment_count
        for index, image in enumerate(composition.iter_output_images(cancellation), start=1):
            if cancellation:
                cancellation.raise_if_cancelled()
            if image.width != expected_width:
                raise AssertionError(
                    f"A saída {index} possui largura {image.width}, mas o capítulo lógico possui largura {expected_width}."
                )
            output_path = _next_output_path(output_directory, index, extension, source_paths, settings)
            if settings.watermark and settings.watermark.kind == "image" and settings.watermark.image_path and watermark_image is None:
                with Image.open(settings.watermark.image_path) as source:
                    watermark_image = source.convert("RGBA")
            watermark_expected = watermark_applies(settings.watermark, index - 1)
            if watermark_expected and settings.watermark and settings.watermark.position == "intelligent":
                placement = resolved_watermark_placement(image.size, settings.watermark, index - 1, watermark_image)
                if placement is None:
                    raise WatermarkPlacementUnavailableError(
                        f"A saída {index} não possui uma posição inteligente segura e renderizável; recalcule ou defina uma posição manual."
                    )
            export_image = apply_watermark(image, settings.watermark, index - 1, watermark_image)
            if watermark_expected:
                watermarked_indexes.append(index - 1)
            if export_image.width != expected_width:
                raise AssertionError("A transformação de produção alterou a largura da saída.")
            if image_format == "JPEG" and export_image.mode in {"RGBA", "LA"}:
                matte = Image.new("RGB", export_image.size, (255, 255, 255))
                matte.paste(export_image, mask=export_image.getchannel("A"))
                export_image = matte
            elif image_format == "JPEG":
                export_image = export_image.convert("RGB")
            fd, temp_name = tempfile.mkstemp(prefix=f".{output_path.stem}_", suffix=extension, dir=output_directory)
            os.close(fd)
            temporary_path = Path(temp_name)
            pending.append((temporary_path, output_path))
            export_image.save(temporary_path, format=image_format, **options)
            if progress:
                progress(round(index * 90 / total_outputs), f"Codificando saída {index} de {total_outputs}")

        for index, (temporary_path, output_path) in enumerate(pending, start=1):
            if cancellation:
                cancellation.raise_if_cancelled()
            os.replace(temporary_path, output_path)
            finalized.append(output_path)
            if progress:
                progress(90 + round(index * 10 / total_outputs), f"Finalizando saída {index} de {total_outputs}")
        if progress:
            progress(100, "Exportação concluída")
        report = ExportReport(finalized, sum(path.stat().st_size for path in finalized), time.monotonic() - start_time, tuple(watermarked_indexes))
        logger.info("Exportação concluída: arquivos=%d bytes=%d duração=%.3fs", len(report.paths), report.total_bytes, report.duration_seconds)
        return report
    except Exception as error:
        for temporary_path, _ in pending:
            temporary_path.unlink(missing_ok=True)
        for output_path in finalized:
            output_path.unlink(missing_ok=True)
        logger.exception("Exportação falhou; temporários e saídas desta operação foram removidos")
        if isinstance(error, OSError) and getattr(error, "errno", None) == 28:
            raise OSError("Não há espaço suficiente para concluir a exportação. Temporários desta operação foram removidos; arquivos anteriores permanecem intactos.") from error
        raise
    finally:
        if watermark_image is not None:
            watermark_image.close()


def estimate_export_size(
    composition: Composition | ChapterPlan,
    settings: ExportSettings,
    cancellation: CancellationToken | None = None,
) -> SizeEstimate:
    """Cheap, bounded estimate based on a short first-output stripe.

    It encodes at most 512 output rows and deliberately does not watermark or
    inspect all outputs. The range makes this approximation explicit.
    """
    if composition.segment_count < 1:
        return SizeEstimate(0, 0, 0)
    if cancellation:
        cancellation.raise_if_cancelled()
    image = composition.render_segment(0, cancellation) if isinstance(composition, ChapterPlan) else next(composition.iter_output_images(cancellation))
    try:
        sample_height = min(512, image.height)
        sample = image.crop((0, 0, image.width, sample_height))
        try:
            image_format, options = _save_options(settings)
            if image_format == "JPEG" and sample.mode in {"RGBA", "LA"}:
                matte = Image.new("RGB", sample.size, "white")
                matte.paste(sample, mask=sample.getchannel("A"))
                sample = matte
            elif image_format == "JPEG":
                sample = sample.convert("RGB")
            buffer = BytesIO()
            sample.save(buffer, format=image_format, **options)
            sample_bytes = buffer.tell()
        finally:
            sample.close()
        total_pixels = sum(segment.height * composition.width for segment in composition.segments()) if isinstance(composition, ChapterPlan) else composition.image.width * composition.image.height
        estimated = max(1, round(sample_bytes * total_pixels / (image.width * sample_height)))
        return SizeEstimate(round(estimated * 0.75), round(estimated * 1.25), sample_bytes)
    finally:
        image.close()


def export_cut_diagnostics(composition: Composition | ChapterPlan, path: str | Path) -> Path:
    """Write calibration records as CSV without touching source images."""
    output_path = Path(path).resolve()
    if output_path.suffix.casefold() != ".csv":
        raise ValueError("O diagnóstico deve ser exportado em um arquivo .csv.")
    if output_path.resolve() in {source.resolve() for source in composition.source_paths}:
        raise ValueError("O diagnóstico não pode substituir uma imagem de origem.")
    output_path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary_name = tempfile.mkstemp(prefix=f".{output_path.stem}_", suffix=".csv", dir=output_path.parent)
    os.close(fd)
    temporary_path = Path(temporary_name)
    try:
        with temporary_path.open("w", encoding="utf-8-sig", newline="") as file:
            writer = csv.DictWriter(file, fieldnames=_DIAGNOSTIC_COLUMNS)
            writer.writeheader()
            for index, cut in enumerate(composition.cuts, start=1):
                writer.writerow(cut.diagnostic_record(index))
        os.replace(temporary_path, output_path)
    except Exception:
        temporary_path.unlink(missing_ok=True)
        raise
    return output_path
