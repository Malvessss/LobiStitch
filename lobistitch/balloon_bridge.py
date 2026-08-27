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
    parser.add_argument("--model", type=Path, required=True)
    parser.add_argument("--device", default="cpu")
    parser.add_argument("--input-size", type=int, default=1600)
    parser.add_argument("--confidence", type=float, default=0.25)
    args = parser.parse_args()
    try:
        with redirect_stdout(sys.stderr):
            import cv2
            import numpy as np
            import torch
            from ultralytics import YOLO

            threads = max(1, int(os.environ.get("LOBISTITCH_MAX_THREADS", os.environ.get("SMART_STITCH_MAX_THREADS", "1"))))
            cv2.setNumThreads(threads)
            torch.set_num_threads(threads)
            model = YOLO(str(args.model), task="segment")
    except Exception as error:
        print(json.dumps({"error": f"Falha ao carregar o segmentador de balões: {error}"}, ensure_ascii=False), flush=True)
        return 2

    for line in sys.stdin:
        try:
            request = json.loads(line)
            encoded = np.fromfile(request["path"], dtype=np.uint8)
            image = cv2.imdecode(encoded, cv2.IMREAD_COLOR)
            if image is None:
                raise ValueError("imagem não pôde ser aberta")
            height, width = image.shape[:2]
            input_size = max(320, int(request.get("input_size", args.input_size)))
            with redirect_stdout(sys.stderr):
                runtime_root = Path(os.environ.get("YOLO_CONFIG_DIR", args.model.parent))
                prediction = model.predict(
                    image,
                    device=args.device,
                    imgsz=input_size,
                    conf=args.confidence,
                    verbose=False,
                    save=False,
                    project=str(runtime_root / "runs"),
                    name="predict",
                    exist_ok=True,
                )[0]
            regions = []
            if prediction.masks is not None and prediction.boxes is not None:
                margin = max(0, int(request.get("safety_margin", 0)))
                kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (margin * 2 + 1, margin * 2 + 1)) if margin else None
                confidences = prediction.boxes.conf.detach().cpu().numpy()
                for mask_tensor, confidence in zip(prediction.masks.data, confidences):
                    mask = mask_tensor.detach().cpu().numpy()
                    mask = cv2.resize(mask, (width, height), interpolation=cv2.INTER_LINEAR)
                    binary = (mask >= 0.5).astype(np.uint8)
                    if kernel is not None:
                        binary = cv2.dilate(binary, kernel, iterations=1)
                    ys, xs = np.where(binary > 0)
                    if not len(xs):
                        continue
                    contours, _ = cv2.findContours(binary, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
                    polygons = []
                    for contour in contours:
                        if cv2.contourArea(contour) < 4:
                            continue
                        epsilon = max(1.0, 0.002 * cv2.arcLength(contour, True))
                        polygon = cv2.approxPolyDP(contour, epsilon, True).reshape(-1, 2)
                        if len(polygon) >= 3:
                            polygons.append([[int(x), int(y)] for x, y in polygon])
                    if not polygons:
                        continue
                    x1, x2 = int(xs.min()), int(xs.max()) + 1
                    y1, y2 = int(ys.min()), int(ys.max()) + 1
                    area = int(binary.sum())
                    bbox_area = max(1, (x2 - x1) * (y2 - y1))
                    regions.append({
                        "x1": x1, "y1": y1, "x2": x2, "y2": y2,
                        "confidence": float(confidence), "mask_polygons": polygons,
                        "mask_area": area, "fill_ratio": area / bbox_area,
                        "touches_edge": x1 == 0 or y1 == 0 or x2 >= width or y2 >= height,
                    })
            print(json.dumps({"regions": regions}, ensure_ascii=False), flush=True)
        except Exception as error:
            print(json.dumps({"error": str(error)}, ensure_ascii=False), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
