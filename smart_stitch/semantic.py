from __future__ import annotations

import hashlib
import json
import os
import queue
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path
from threading import Lock, Thread
from time import perf_counter
from typing import TYPE_CHECKING, Protocol

from PIL import Image, ImageFilter, ImageStat

from .models import ImageItem, SemanticRegion
if TYPE_CHECKING:
    from .stitcher import CancellationToken


class DetectorUnavailable(RuntimeError):
    pass


class TextRegionDetector(Protocol):
    detector_id: str

    def fingerprint(self) -> str: ...
    def detect(self, item: ImageItem, image: Image.Image, cancellation: CancellationToken | None = None) -> list[SemanticRegion]: ...


class BalloonRegionDetector(Protocol):
    detector_id: str

    def fingerprint(self) -> str: ...
    def detect(self, item: ImageItem, image: Image.Image, text_regions: list[SemanticRegion], cancellation: CancellationToken | None = None) -> list[SemanticRegion]: ...


@dataclass(frozen=True)
class SemanticAnalysis:
    regions: list[SemanticRegion]
    status: str
    from_cache: bool = False
    notes: tuple[str, ...] = ()


@dataclass
class SemanticMetrics:
    text_cache_hits: int = 0
    text_cache_misses: int = 0
    balloon_cache_hits: int = 0
    balloon_cache_misses: int = 0
    ctd_inferences: int = 0
    balloon_inferences: int = 0
    balloon_escalations: int = 0
    ctd_seconds: float = 0.0
    balloon_seconds: float = 0.0
    analyzed_sources: int = 0

    @property
    def cache_hits(self) -> int:
        return self.text_cache_hits + self.balloon_cache_hits

    @property
    def cache_misses(self) -> int:
        return self.text_cache_misses + self.balloon_cache_misses

    def reset(self) -> None:
        for name in self.__dataclass_fields__:
            setattr(self, name, 0.0 if name.endswith("seconds") else 0)

    def as_dict(self) -> dict[str, int | float]:
        return {
            name: round(value, 6) if isinstance(value, float) else value
            for name, value in vars(self).items()
        } | {"cache_hits": self.cache_hits, "cache_misses": self.cache_misses}


class UnavailableTextDetector:
    detector_id = "comic-text-detector-unavailable"

    def fingerprint(self) -> str:
        return self.detector_id

    def detect(self, item: ImageItem, image: Image.Image, cancellation: CancellationToken | None = None) -> list[SemanticRegion]:
        raise DetectorUnavailable("comic-text-detector não configurado; usando apenas as proteções visuais existentes.")


class ComicTextDetectorAdapter:
    """JSON-lines adapter for comic-text-detector in a compatible external Python.

    The GPL detector remains an independent program/environment. Configure it
    with SMART_STITCH_CTD_PYTHON, SMART_STITCH_CTD_REPO and
    SMART_STITCH_CTD_MODEL. The bridge loads the model once per app process.
    """

    detector_id = "comic-text-detector"

    def __init__(self, python_executable: Path, repository: Path, model: Path, device: str = "cpu", input_size: int = 1024) -> None:
        self.python_executable = python_executable
        self.repository = repository
        self.model = model
        self.device = device
        self.input_size = input_size
        self._process: subprocess.Popen[str] | None = None
        self._lock = Lock()
        self._fingerprint: str | None = None

    @classmethod
    def from_environment(cls) -> ComicTextDetectorAdapter | UnavailableTextDetector:
        python_value = os.environ.get("SMART_STITCH_CTD_PYTHON")
        repo_value = os.environ.get("SMART_STITCH_CTD_REPO")
        model_value = os.environ.get("SMART_STITCH_CTD_MODEL")
        if not python_value or not repo_value or not model_value:
            return UnavailableTextDetector()
        return cls(
            Path(python_value),
            Path(repo_value),
            Path(model_value),
            os.environ.get("SMART_STITCH_CTD_DEVICE", "cpu"),
            int(os.environ.get("SMART_STITCH_CTD_INPUT_SIZE", "1024")),
        )

    def fingerprint(self) -> str:
        if self._fingerprint is not None:
            return self._fingerprint
        if not self.model.is_file():
            return f"{self.detector_id}:missing:{self.model}"
        digest = hashlib.sha256()
        with self.model.open("rb") as file:
            for chunk in iter(lambda: file.read(1024 * 1024), b""):
                digest.update(chunk)
        self._fingerprint = f"{self.detector_id}:bridge-v1:{digest.hexdigest()}:{self.device}:{self.input_size}"
        return self._fingerprint

    def close(self) -> None:
        if self._process and self._process.poll() is None:
            self._process.terminate()
        self._process = None

    def _ensure_process(self) -> subprocess.Popen[str]:
        if self._process and self._process.poll() is None:
            return self._process
        if not self.python_executable.is_file() or not self.repository.is_dir() or not self.model.is_file():
            raise DetectorUnavailable("Configuração do comic-text-detector aponta para arquivos inexistentes.")
        bridge = Path(__file__).with_name("ctd_bridge.py")
        environment = os.environ.copy()
        environment["PYTHONIOENCODING"] = "utf-8"
        environment["PYTHONUTF8"] = "1"
        threads = os.environ.get("SMART_STITCH_MAX_THREADS", "1")
        environment["OMP_NUM_THREADS"] = threads
        environment["MKL_NUM_THREADS"] = threads
        self._process = subprocess.Popen(
            [str(self.python_executable), "-X", "utf8", str(bridge), "--repo", str(self.repository), "--model", str(self.model), "--device", self.device, "--input-size", str(self.input_size)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            encoding="utf-8",
            errors="strict",
            env=environment,
            bufsize=1,
            creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
        )
        return self._process

    def _read_response(self, process: subprocess.Popen[str], cancellation: CancellationToken | None) -> str:
        assert process.stdout
        responses: queue.Queue[tuple[str | None, Exception | None]] = queue.Queue(maxsize=1)

        def read_line() -> None:
            try:
                responses.put((process.stdout.readline(), None))
            except Exception as error:
                responses.put((None, error))

        Thread(target=read_line, daemon=True).start()
        while True:
            try:
                response, read_error = responses.get(timeout=0.1)
                if read_error is not None:
                    process.terminate()
                    self._process = None
                    raise DetectorUnavailable(f"Não foi possível decodificar a resposta do detector: {read_error}") from read_error
                return response or ""
            except queue.Empty:
                if cancellation:
                    try:
                        cancellation.raise_if_cancelled()
                    except Exception:
                        process.terminate()
                        self._process = None
                        raise

    def detect(self, item: ImageItem, image: Image.Image, cancellation: CancellationToken | None = None) -> list[SemanticRegion]:
        if cancellation:
            cancellation.raise_if_cancelled()
        with self._lock:
            process = self._ensure_process()
            assert process.stdin and process.stdout
            process.stdin.write(json.dumps({"path": str(item.path)}, ensure_ascii=False) + "\n")
            process.stdin.flush()
            response = self._read_response(process, cancellation)
        if cancellation:
            cancellation.raise_if_cancelled()
        if not response:
            raise DetectorUnavailable("comic-text-detector encerrou sem resposta.")
        try:
            payload = json.loads(response)
        except json.JSONDecodeError as error:
            raise DetectorUnavailable("comic-text-detector retornou uma resposta inválida.") from error
        if "error" in payload:
            raise DetectorUnavailable(str(payload["error"]))
        return [
            SemanticRegion(
                int(region["x1"]), int(region["y1"]), int(region["x2"]), int(region["y2"]),
                "text", float(region.get("confidence", 0.75)), self.detector_id, str(item.path),
                {"language": region.get("language", "unknown")},
            )
            for region in payload.get("regions", [])
        ]


class TextGuidedBalloonDetector:
    """Replaceable approximation: bright envelope around confident text."""

    detector_id = "text-guided-balloon-v1"

    def fingerprint(self) -> str:
        return self.detector_id

    def detect(self, item: ImageItem, image: Image.Image, text_regions: list[SemanticRegion], cancellation: CancellationToken | None = None) -> list[SemanticRegion]:
        if cancellation:
            cancellation.raise_if_cancelled()
        gray = image.convert("L")
        results: list[SemanticRegion] = []
        for text in text_regions:
            width = max(1, text.x2 - text.x1)
            height = max(1, text.y2 - text.y1)
            margin_x = max(6, round(width * 0.45))
            margin_y = max(6, round(height * 0.55))
            x1, y1 = max(0, text.x1 - margin_x), max(0, text.y1 - margin_y)
            x2, y2 = min(image.width, text.x2 + margin_x), min(image.height, text.y2 + margin_y)
            envelope = gray.crop((x1, y1, x2, y2))
            mean = ImageStat.Stat(envelope).mean[0] / 255.0
            extrema = envelope.getextrema()
            contrast = (extrema[1] - extrema[0]) / 255.0
            edges = envelope.filter(ImageFilter.FIND_EDGES)
            if edges.width > 2 and edges.height > 2:
                edges = edges.crop((1, 1, edges.width - 1, edges.height - 1))
            edge_pixels = edges.tobytes()
            edge_density = sum(pixel >= 48 for pixel in edge_pixels) / max(1, len(edge_pixels))
            if mean < 0.62 or contrast < 0.18 or edge_density < 0.01:
                continue
            confidence = min(0.8, text.confidence * (0.65 + 0.2 * mean))
            results.append(
                SemanticRegion(
                    x1,
                    y1,
                    x2,
                    y2,
                    "balloon",
                    confidence,
                    self.detector_id,
                    str(item.path),
                    {"strategy": "text_envelope_contour", "edge_density": round(edge_density, 4)},
                )
            )
        return results


def _point_in_polygon(x: float, y: float, polygon: list[list[float]]) -> bool:
    inside = False
    previous = polygon[-1] if polygon else [0.0, 0.0]
    for current in polygon:
        x1, y1 = previous
        x2, y2 = current
        if (y1 > y) != (y2 > y):
            crossing_x = (x2 - x1) * (y - y1) / max(1e-9, y2 - y1) + x1
            if x < crossing_x:
                inside = not inside
        previous = current
    return inside


def _region_contains_text_seed(region: dict[str, object], text_regions: list[SemanticRegion]) -> bool:
    polygons = region.get("mask_polygons", [])
    if not isinstance(polygons, list):
        polygons = []
    x1, y1, x2, y2 = (int(region[key]) for key in ("x1", "y1", "x2", "y2"))
    for text in text_regions:
        center_x = (text.x1 + text.x2) / 2
        center_y = (text.y1 + text.y2) / 2
        if not (x1 <= center_x <= x2 and y1 <= center_y <= y2):
            continue
        if not polygons or any(_point_in_polygon(center_x, center_y, polygon) for polygon in polygons if len(polygon) >= 3):
            return True
    return False


class YoloBalloonSegmentationAdapter:
    """Persistent external adapter for a dedicated speech-bubble segmenter."""

    detector_id = "mangalens-yolo11n-balloon-seg"

    def __init__(self, python_executable: Path, model: Path, device: str = "cpu", input_size: int = 1600, confidence: float = 0.25, safety_margin: int | None = None) -> None:
        self.python_executable = python_executable
        self.model = model
        self.device = device
        self.input_size = input_size
        self.confidence = confidence
        self.safety_margin = safety_margin
        self._process: subprocess.Popen[str] | None = None
        self._lock = Lock()
        self._fingerprint: str | None = None

    @classmethod
    def from_environment(cls) -> YoloBalloonSegmentationAdapter | None:
        python_value = os.environ.get("SMART_STITCH_BALLOON_PYTHON") or os.environ.get("SMART_STITCH_CTD_PYTHON")
        model_value = os.environ.get("SMART_STITCH_BALLOON_MODEL")
        if not python_value or not model_value:
            return None
        return cls(
            Path(python_value),
            Path(model_value),
            os.environ.get("SMART_STITCH_BALLOON_DEVICE", "cpu"),
            int(os.environ.get("SMART_STITCH_BALLOON_INPUT_SIZE", "1600")),
            float(os.environ.get("SMART_STITCH_BALLOON_CONFIDENCE", "0.25")),
            int(os.environ["SMART_STITCH_BALLOON_SAFETY_MARGIN"]) if "SMART_STITCH_BALLOON_SAFETY_MARGIN" in os.environ else None,
        )

    def fingerprint(self) -> str:
        return self.fingerprint_for(self.input_size)

    def fingerprint_for(self, input_size: int) -> str:
        if self._fingerprint is not None:
            return f"{self._fingerprint}:input={input_size}"
        if not self.model.is_file():
            return f"{self.detector_id}:missing:{self.model}"
        digest = hashlib.sha256()
        with self.model.open("rb") as file:
            for chunk in iter(lambda: file.read(1024 * 1024), b""):
                digest.update(chunk)
        self._fingerprint = f"{self.detector_id}:bridge-v3:{digest.hexdigest()}:{self.device}:{self.confidence}:{self.safety_margin}"
        return f"{self._fingerprint}:input={input_size}"

    def close(self) -> None:
        if self._process and self._process.poll() is None:
            self._process.terminate()
        self._process = None

    def _ensure_process(self) -> subprocess.Popen[str]:
        if self._process and self._process.poll() is None:
            return self._process
        if not self.python_executable.is_file() or not self.model.is_file():
            raise DetectorUnavailable("Configuração do segmentador de balões aponta para arquivos inexistentes.")
        environment = os.environ.copy()
        environment["PYTHONIOENCODING"] = "utf-8"
        environment["PYTHONUTF8"] = "1"
        threads = os.environ.get("SMART_STITCH_MAX_THREADS", "1")
        environment["OMP_NUM_THREADS"] = threads
        environment["MKL_NUM_THREADS"] = threads
        config_directory = self.model.parent / "ultralytics-config"
        config_directory.mkdir(parents=True, exist_ok=True)
        environment.setdefault("YOLO_CONFIG_DIR", str(config_directory))
        # Ultralytics enables optional usage analytics/Sentry when online and
        # sync is enabled in its own settings. LobiStitch is fully local: make
        # the third-party subprocess offline before importing ultralytics.
        environment["YOLO_OFFLINE"] = "true"
        environment["WANDB_MODE"] = "disabled"
        environment["WANDB_DISABLED"] = "true"
        bridge = Path(__file__).with_name("balloon_bridge.py")
        self._process = subprocess.Popen(
            [
                str(self.python_executable), "-X", "utf8", str(bridge),
                "--model", str(self.model), "--device", self.device,
                "--input-size", str(self.input_size), "--confidence", str(self.confidence),
            ],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            text=True, encoding="utf-8", errors="strict", env=environment, bufsize=1,
            creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
        )
        return self._process

    def _read_response(self, process: subprocess.Popen[str], cancellation: CancellationToken | None) -> str:
        assert process.stdout
        responses: queue.Queue[tuple[str | None, Exception | None]] = queue.Queue(maxsize=1)

        def read_line() -> None:
            try:
                responses.put((process.stdout.readline(), None))
            except Exception as error:
                responses.put((None, error))

        Thread(target=read_line, daemon=True).start()
        while True:
            try:
                response, read_error = responses.get(timeout=0.1)
                if read_error is not None:
                    process.terminate()
                    self._process = None
                    raise DetectorUnavailable(f"Não foi possível ler a resposta do segmentador de balões: {read_error}") from read_error
                return response or ""
            except queue.Empty:
                if cancellation:
                    try:
                        cancellation.raise_if_cancelled()
                    except Exception:
                        process.terminate()
                        self._process = None
                        raise

    def detect(self, item: ImageItem, image: Image.Image, text_regions: list[SemanticRegion], cancellation: CancellationToken | None = None) -> list[SemanticRegion]:
        return self.detect_at_size(item, image, text_regions, self.input_size, cancellation)

    def detect_at_size(
        self,
        item: ImageItem,
        image: Image.Image,
        text_regions: list[SemanticRegion],
        input_size: int,
        cancellation: CancellationToken | None = None,
    ) -> list[SemanticRegion]:
        if cancellation:
            cancellation.raise_if_cancelled()
        margin = self.safety_margin if self.safety_margin is not None else max(4, min(16, round(min(image.size) * 0.006)))
        with self._lock:
            process = self._ensure_process()
            assert process.stdin
            process.stdin.write(json.dumps({"path": str(item.path), "safety_margin": margin, "input_size": input_size}, ensure_ascii=False) + "\n")
            process.stdin.flush()
            response = self._read_response(process, cancellation)
        if not response:
            raise DetectorUnavailable("O segmentador de balões encerrou sem resposta.")
        try:
            payload = json.loads(response)
        except json.JSONDecodeError as error:
            raise DetectorUnavailable("O segmentador de balões retornou uma resposta inválida.") from error
        if "error" in payload:
            raise DetectorUnavailable(str(payload["error"]))
        results: list[SemanticRegion] = []
        for raw in payload.get("regions", []):
            confidence = float(raw.get("confidence", 0.0))
            seeded = _region_contains_text_seed(raw, text_regions)
            mask_area = int(raw.get("mask_area", 0))
            fill_ratio = float(raw.get("fill_ratio", 0.0))
            reliable = mask_area >= 64 and fill_ratio >= 0.08 and ((seeded and confidence >= self.confidence) or confidence >= 0.60)
            metadata = {
                "strategy": "instance_segmentation",
                "mask_polygons": raw.get("mask_polygons", []),
                "mask_area": mask_area,
                "fill_ratio": fill_ratio,
                "safety_margin": margin,
                "touches_edge": bool(raw.get("touches_edge", False)),
                "seeded_by_text": seeded,
                "reliable": reliable,
                "protection_strength": "hard" if reliable else "soft",
                "inference_size": input_size,
            }
            results.append(
                SemanticRegion(
                    int(raw["x1"]), int(raw["y1"]), int(raw["x2"]), int(raw["y2"]),
                    "balloon", confidence, self.detector_id, str(item.path), metadata,
                )
            )
        return results


@dataclass
class FallbackBalloonDetector:
    primary: BalloonRegionDetector | None
    fallback: BalloonRegionDetector = field(default_factory=TextGuidedBalloonDetector)
    detector_id: str = "balloon-primary-with-text-fallback"

    def fingerprint(self) -> str:
        primary = self.primary.fingerprint() if self.primary else "unavailable"
        return f"{self.detector_id}:{primary}:{self.fallback.fingerprint()}"

    def fingerprint_for(self, input_size: int) -> str:
        fingerprint_for = getattr(self.primary, "fingerprint_for", None)
        primary = fingerprint_for(input_size) if fingerprint_for else (self.primary.fingerprint() if self.primary else "unavailable")
        return f"{self.detector_id}:{primary}:{self.fallback.fingerprint()}"

    def close(self) -> None:
        close = getattr(self.primary, "close", None)
        if close:
            close()

    def detect(self, item: ImageItem, image: Image.Image, text_regions: list[SemanticRegion], cancellation: CancellationToken | None = None) -> list[SemanticRegion]:
        input_size = getattr(self.primary, "input_size", 0)
        return self.detect_at_size(item, image, text_regions, input_size, cancellation)

    def detect_at_size(
        self,
        item: ImageItem,
        image: Image.Image,
        text_regions: list[SemanticRegion],
        input_size: int,
        cancellation: CancellationToken | None = None,
    ) -> list[SemanticRegion]:
        primary_regions: list[SemanticRegion] = []
        primary_error: str | None = None
        try:
            if self.primary:
                detect_at_size = getattr(self.primary, "detect_at_size", None)
                primary_regions = (
                    detect_at_size(item, image, text_regions, input_size, cancellation)
                    if detect_at_size else self.primary.detect(item, image, text_regions, cancellation)
                )
            else:
                primary_error = "segmentador dedicado não configurado"
        except DetectorUnavailable as error:
            primary_error = str(error)
            primary_regions = []
        uncovered_text = [
            text for text in text_regions
            if not any(region.x1 <= (text.x1 + text.x2) / 2 <= region.x2 and region.y1 <= (text.y1 + text.y2) / 2 <= region.y2 for region in primary_regions)
        ]
        fallback_regions = self.fallback.detect(item, image, uncovered_text, cancellation)
        fallback_status = "unavailable" if primary_error else "available_uncovered_text"
        fallback_regions = [
            SemanticRegion(
                region.x1,
                region.y1,
                region.x2,
                region.y2,
                region.kind,
                region.confidence,
                region.detector,
                region.source_image,
                {
                    **region.metadata,
                    "primary_status": fallback_status,
                    **({"fallback_reason": primary_error} if primary_error else {}),
                },
            )
            for region in fallback_regions
        ]
        return primary_regions + fallback_regions


class SemanticCache:
    schema_version = "semantic-cache-v3-stage"

    def __init__(self, directory: Path) -> None:
        self.directory = directory

    @staticmethod
    def content_hash(path: Path) -> str:
        digest = hashlib.sha256()
        with path.open("rb") as file:
            for chunk in iter(lambda: file.read(1024 * 1024), b""):
                digest.update(chunk)
        return digest.hexdigest()

    def key(self, item: ImageItem, detector_fingerprint: str) -> str:
        return self.key_from_digest(self.content_hash(item.path), detector_fingerprint)

    def key_from_digest(self, content_digest: str, detector_fingerprint: str) -> str:
        material = f"{self.schema_version}:{content_digest}:{detector_fingerprint}"
        return hashlib.sha256(material.encode("utf-8")).hexdigest()

    def load(self, key: str) -> SemanticAnalysis | None:
        path = self.directory / f"{key}.json"
        if not path.is_file():
            return None
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
            regions = [SemanticRegion(**region) for region in payload["regions"]]
            return SemanticAnalysis(regions, payload["status"], True, tuple(payload.get("notes", [])))
        except (OSError, ValueError, KeyError, TypeError):
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass
            return None

    def save(self, key: str, analysis: SemanticAnalysis) -> None:
        self.directory.mkdir(parents=True, exist_ok=True)
        path = self.directory / f"{key}.json"
        temporary = path.with_suffix(".tmp")
        payload = {
            "status": analysis.status,
            "notes": list(analysis.notes),
            "regions": [
                {"x1": r.x1, "y1": r.y1, "x2": r.x2, "y2": r.y2, "kind": r.kind, "confidence": r.confidence, "detector": r.detector, "source_image": r.source_image, "metadata": r.metadata}
                for r in analysis.regions
            ],
        }
        temporary.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        os.replace(temporary, path)


@dataclass
class SemanticAnalyzer:
    text_detector: TextRegionDetector
    balloon_detector: BalloonRegionDetector = field(default_factory=TextGuidedBalloonDetector)
    cache: SemanticCache | None = None
    adaptive_balloon: bool = False
    balloon_fallback_input_size: int = 1600
    metrics: SemanticMetrics = field(default_factory=SemanticMetrics, init=False)
    supports_focus_positions: bool = field(default=True, init=False)

    @property
    def fingerprint(self) -> str:
        return f"{self.text_detector.fingerprint()}:{self.balloon_detector.fingerprint()}"

    def close(self) -> None:
        for detector in (self.text_detector, self.balloon_detector):
            close = getattr(detector, "close", None)
            if close:
                close()

    def process_ids(self) -> list[int]:
        processes: list[subprocess.Popen[str] | None] = [getattr(self.text_detector, "_process", None)]
        primary = getattr(self.balloon_detector, "primary", None)
        processes.append(getattr(primary, "_process", None))
        return [process.pid for process in processes if process is not None and process.poll() is None]

    @staticmethod
    def _rebind(regions: list[SemanticRegion], item: ImageItem) -> list[SemanticRegion]:
        return [
            SemanticRegion(r.x1, r.y1, r.x2, r.y2, r.kind, r.confidence, r.detector, str(item.path), r.metadata)
            for r in regions
        ]

    def _balloon_size(self) -> int:
        primary = getattr(self.balloon_detector, "primary", self.balloon_detector)
        return int(getattr(primary, "input_size", self.balloon_fallback_input_size))

    def _balloon_fingerprint(self, input_size: int) -> str:
        fingerprint_for = getattr(self.balloon_detector, "fingerprint_for", None)
        return fingerprint_for(input_size) if fingerprint_for else self.balloon_detector.fingerprint()

    def _detect_balloons(
        self,
        item: ImageItem,
        image: Image.Image,
        text: list[SemanticRegion],
        input_size: int,
        cancellation: CancellationToken | None,
    ) -> list[SemanticRegion]:
        detect_at_size = getattr(self.balloon_detector, "detect_at_size", None)
        if detect_at_size:
            return detect_at_size(item, image, text, input_size, cancellation)
        return self.balloon_detector.detect(item, image, text, cancellation)

    @staticmethod
    def _needs_balloon_escalation(
        image: Image.Image,
        text: list[SemanticRegion],
        balloons: list[SemanticRegion],
        focus_positions: tuple[int, ...],
    ) -> bool:
        if not focus_positions:
            return False
        dedicated = [region for region in balloons if region.metadata.get("strategy") == "instance_segmentation"]
        reliable = [region for region in dedicated if region.metadata.get("reliable")]
        corridor = 96
        for y in focus_positions:
            nearby_soft = any(
                region.y1 - corridor <= y <= region.y2 + corridor and not region.metadata.get("reliable")
                for region in dedicated
            )
            nearby_text = [region for region in text if region.y1 - corridor <= y <= region.y2 + corridor]
            if nearby_soft:
                return True
            if not nearby_text and not any(region.y1 - corridor <= y <= region.y2 + corridor for region in reliable):
                y1, y2 = max(0, y - corridor), min(image.height, y + corridor + 1)
                if y1 < y2:
                    stripe = image.crop((0, y1, image.width, y2)).convert("L")
                    contrast = ImageStat.Stat(stripe).stddev[0]
                    edges = stripe.filter(ImageFilter.FIND_EDGES)
                    pixels = edges.tobytes()
                    density = sum(pixel >= 48 for pixel in pixels) / max(1, len(pixels))
                    if contrast >= 18 and density >= 0.025:
                        return True
        return False

    def _cached_stage(self, key: str, item: ImageItem, stage: str) -> SemanticAnalysis | None:
        if not self.cache:
            return None
        cached = self.cache.load(key)
        if cached:
            if stage == "text":
                self.metrics.text_cache_hits += 1
            else:
                self.metrics.balloon_cache_hits += 1
            return SemanticAnalysis(self._rebind(cached.regions, item), cached.status, True, cached.notes)
        if stage == "text":
            self.metrics.text_cache_misses += 1
        else:
            self.metrics.balloon_cache_misses += 1
        return None

    def analyze(
        self,
        item: ImageItem,
        image: Image.Image,
        cancellation: CancellationToken | None = None,
        focus_positions: tuple[int, ...] = (),
    ) -> SemanticAnalysis:
        if cancellation:
            cancellation.raise_if_cancelled()
        self.metrics.analyzed_sources += 1
        digest = self.cache.content_hash(item.path) if self.cache else ""
        text_key = self.cache.key_from_digest(digest, f"text:{self.text_detector.fingerprint()}") if self.cache else ""
        text_cached = self._cached_stage(text_key, item, "text") if self.cache else None
        notes: list[str] = []
        if text_cached:
            text = text_cached.regions
            text_available = text_cached.status == "available"
        else:
            started = perf_counter()
            try:
                text = self.text_detector.detect(item, image, cancellation)
                text_available = True
            except DetectorUnavailable as error:
                text = []
                text_available = False
                notes.append(str(error))
            finally:
                self.metrics.ctd_seconds += perf_counter() - started
                self.metrics.ctd_inferences += 1
            if self.cache and text_available:
                self.cache.save(text_key, SemanticAnalysis(text, "available"))
        if cancellation:
            cancellation.raise_if_cancelled()

        def balloon_stage(input_size: int) -> tuple[list[SemanticRegion], bool, bool]:
            fingerprint = f"balloon:{self._balloon_fingerprint(input_size)}:text={self.text_detector.fingerprint()}"
            key = self.cache.key_from_digest(digest, fingerprint) if self.cache else ""
            cached = self._cached_stage(key, item, "balloon") if self.cache else None
            if cached:
                return cached.regions, cached.status == "available", True
            started = perf_counter()
            try:
                regions = self._detect_balloons(item, image, text, input_size, cancellation)
                available = True
            except DetectorUnavailable as error:
                regions = []
                available = False
                notes.append(str(error))
            finally:
                self.metrics.balloon_seconds += perf_counter() - started
                self.metrics.balloon_inferences += 1
            if self.cache and available and text_available:
                self.cache.save(key, SemanticAnalysis(regions, "available"))
            return regions, available, False

        input_size = self._balloon_size()
        balloons, balloons_available, balloons_from_cache = balloon_stage(input_size)
        if cancellation:
            cancellation.raise_if_cancelled()
        if (
            self.adaptive_balloon
            and input_size < self.balloon_fallback_input_size
            and self._needs_balloon_escalation(image, text, balloons, focus_positions)
        ):
            self.metrics.balloon_escalations += 1
            balloons, balloons_available, balloons_from_cache = balloon_stage(self.balloon_fallback_input_size)
        if cancellation:
            cancellation.raise_if_cancelled()
        status = "available" if text_available and balloons_available and not notes else "unavailable"
        combined_cache = bool(text_cached) and balloons_from_cache
        return SemanticAnalysis(text + balloons, status, combined_cache, tuple(notes))


def default_semantic_analyzer(use_cache: bool = True) -> SemanticAnalyzer:
    cache_root = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "SmartStitch" / "semantic-cache"
    balloons = FallbackBalloonDetector(YoloBalloonSegmentationAdapter.from_environment())
    adaptive = os.environ.get("SMART_STITCH_BALLOON_ADAPTIVE", "0") == "1"
    fallback_size = int(os.environ.get("SMART_STITCH_BALLOON_FALLBACK_INPUT_SIZE", "1600"))
    return SemanticAnalyzer(
        ComicTextDetectorAdapter.from_environment(), balloons,
        SemanticCache(cache_root) if use_cache else None,
        adaptive_balloon=adaptive,
        balloon_fallback_input_size=fallback_size,
    )
