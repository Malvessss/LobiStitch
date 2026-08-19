from __future__ import annotations

import argparse
import json
import os
import sys
from contextlib import redirect_stdout
from pathlib import Path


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
            from inference import TextDetector

            threads = max(1, int(os.environ.get("SMART_STITCH_MAX_THREADS", "1")))
            cv2.setNumThreads(threads)
            torch.set_num_threads(threads)

            detector = TextDetector(str(args.model), input_size=args.input_size, device=args.device, act="leaky")
    except Exception as error:
        print(json.dumps({"error": f"Falha ao carregar comic-text-detector: {error}"}), flush=True)
        return 2

    for line in sys.stdin:
        try:
            request = json.loads(line)
            # cv2.imread may fail on non-ASCII Windows paths. Reading the bytes
            # through Python keeps paths with non-ASCII characters lossless.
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
