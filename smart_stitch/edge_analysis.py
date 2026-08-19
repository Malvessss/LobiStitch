from __future__ import annotations

from dataclasses import dataclass

from PIL import Image


@dataclass(frozen=True)
class SourceEdgeFinding:
    side: str
    confidence: float
    reason: str


def _edge_signal(image: Image.Image, side: str, band_height: int) -> tuple[float, float, float]:
    gray = image.convert("L")
    width, height = gray.size
    band_height = min(max(1, band_height), height)
    if side == "top":
        band = gray.crop((0, 0, width, band_height))
        edge = gray.crop((0, 0, width, min(3, height)))
    else:
        band = gray.crop((0, height - band_height, width, height))
        edge = gray.crop((0, max(0, height - 3), width, height))
    band_pixels = band.tobytes()
    edge_pixels = edge.tobytes()
    if not edge_pixels:
        return 0.0, 0.0, 0.0
    dark_fraction = sum(pixel < 96 for pixel in edge_pixels) / len(edge_pixels)
    contrast = (max(edge_pixels) - min(edge_pixels)) / 255.0
    band_dark_fraction = sum(pixel < 96 for pixel in band_pixels) / max(1, len(band_pixels))
    return dark_fraction, contrast, band_dark_fraction


def detect_source_edge_findings(image: Image.Image, band_height: int = 12) -> list[SourceEdgeFinding]:
    """Detect only strong visual signs that content reaches an image boundary.

    This is not a semantic balloon or text detector. It looks for dark/contrasty
    outlines touching an outer edge, including common partial-white-balloon
    cases where only the outline is visible at the crop boundary.
    """
    findings: list[SourceEdgeFinding] = []
    for side, label in (("top", "topo"), ("bottom", "base")):
        dark_fraction, contrast, band_dark_fraction = _edge_signal(image, side, band_height)
        strong_outline = dark_fraction >= 0.025 and contrast >= 0.20
        detailed_edge = contrast >= 0.45 and band_dark_fraction >= 0.012
        if strong_outline or detailed_edge:
            confidence = min(0.9, 0.45 + dark_fraction * 2.0 + contrast * 0.35)
            findings.append(
                SourceEdgeFinding(
                    side=side,
                    confidence=confidence,
                    reason=f"Indício visual de conteúdo truncado na {label} da imagem de origem.",
                )
            )
    return findings


def is_suspicious_join(previous_bottom: SourceEdgeFinding | None, next_top: SourceEdgeFinding | None) -> tuple[bool, float, str]:
    """Treat joins with edge content as risky; both edges increase confidence."""
    if previous_bottom and next_top:
        return True, max(previous_bottom.confidence, next_top.confidence), "Emenda suspeita: há indícios de conteúdo truncado nos dois lados da junção."
    if previous_bottom or next_top:
        finding = previous_bottom or next_top
        assert finding is not None
        return True, finding.confidence, "Emenda suspeita: há indício de conteúdo truncado em um dos lados da junção."
    return False, 0.0, ""
