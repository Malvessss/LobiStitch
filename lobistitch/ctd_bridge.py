from __future__ import annotations

import argparse
import json
import os
import sys
from contextlib import redirect_stdout
from pathlib import Path


def _opencv_onnx_source(source: object, numpy: object) -> object:
    """Return an OpenCV-compatible ONNX source without losing Unicode paths.

    OpenCV's Windows filename path still goes through a narrow-character API in
    the runtime used by the CTD.  A checkpoint under a Unicode user-profile
    path therefore exists and passes SHA validation, but cannot be opened by
    ``readNetFromONNX(path)``.  The buffer overload accepts the
    exact same bytes and avoids the filesystem encoding boundary.
    """
    if isinstance(source, (str, os.PathLike)):
        path = os.fspath(source)
        if not path.isascii():
            return numpy.fromfile(path, dtype=numpy.uint8)  # type: ignore[attr-defined]
    return source


def _install_unicode_safe_onnx_loader(cv2: object, numpy: object) -> None:
    """Patch the CTD worker's local OpenCV module before importing upstream code."""
    original = cv2.dnn.readNetFromONNX  # type: ignore[attr-defined]

    def read_net(source: object):
        return original(_opencv_onnx_source(source, numpy))

    cv2.dnn.readNetFromONNX = read_net  # type: ignore[attr-defined]


def main() -> int:
    if hasattr(sys.stdin, "reconfigure"):
        sys.stdin.reconfigure(encoding="utf-8", errors="strict")
        sys.stdout.reconfigure(encoding="utf-8", errors="strict")
        sys.stderr.reconfigure(encoding="utf-8", errors="backslashreplace")
    parser = argparse.ArgumentParser()
    parser.add_argument("--repo", type=Path, required=True)
    parser.add_argument("--model", type=Path, required=True)
    parser.add_argument("--device", default="cpu")
    parser.add_argument("--input-size", type=int, default=1024)
    args = parser.parse_args()
    sys.path.insert(0, str(args.repo))
    try:
        with redirect_stdout(sys.stderr):
            import cv2
            import numpy as np
            import torch

            _install_unicode_safe_onnx_loader(cv2, np)
            from inference import TextDetector

            threads = max(1, int(os.environ.get("LOBISTITCH_MAX_THREADS", os.environ.get("SMART_STITCH_MAX_THREADS", "1"))))
            cv2.setNumThreads(threads)
            torch.set_num_threads(threads)

            detector = TextDetector(str(args.model), input_size=args.input_size, device=args.device, act="leaky")
    except Exception as error:
        print(json.dumps({"error": f"Falha ao carregar comic-text-detector: {error}"}), flush=True)
        return 2

    for line in sys.stdin:
        try:
            request = json.loads(line)
            # cv2.imread may fail on non-ASCII Windows paths. Reading bytes
            # through Python preserves Unicode paths losslessly.
            encoded = np.fromfile(request["path"], dtype=np.uint8)
            image = cv2.imdecode(encoded, cv2.IMREAD_COLOR)
            if image is None:
                raise ValueError("imagem não pôde ser aberta")
            with redirect_stdout(sys.stderr):
                _, _, blocks = detector(image)
            regions = []
            for block in blocks:
                x1, y1, x2, y2 = [int(value) for value in block.xyxy]
                # TextBlock does not preserve the detector probability in all
                # supported CTD revisions. Use an explicit conservative value
                # instead of treating its default `prob=1` as real confidence.
                regions.append({"x1": x1, "y1": y1, "x2": x2, "y2": y2, "confidence": 0.75, "language": getattr(block, "language", "unknown")})
            print(json.dumps({"regions": regions}, ensure_ascii=False), flush=True)
        except Exception as error:
            print(json.dumps({"error": str(error)}, ensure_ascii=False), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
