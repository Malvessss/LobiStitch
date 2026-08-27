from __future__ import annotations

import hashlib
from pathlib import Path

from PIL import Image, ImageDraw

from lobistitch.export import export_composition
from lobistitch.image_io import load_image_items
from lobistitch.models import ExportSettings, WatermarkSettings
from lobistitch.project import build_payload, cut_from_record, load_project, save_payload
from lobistitch.stitcher import CutEditHistory, build_chapter_plan, plan_chapter_cuts


def _digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_complete_local_smoke_survives_save_reopen_watermark_and_export(tmp_path: Path) -> None:
    source_dir = tmp_path / "fontes"; source_dir.mkdir()
    paths = []
    for index in range(5):
        image = Image.new("RGB", (96, 180), "white")
        draw = ImageDraw.Draw(image)
        draw.rectangle((8, 18, 88, 150), fill=(40 + index * 25, 70, 110))
        path = source_dir / f"página {index + 1:03d}.png"
        image.save(path)
        paths.append(path)
    original_hashes = {path: _digest(path) for path in paths}
    items, errors = load_image_items(paths)
    assert not errors

    chapter = plan_chapter_cuts(
        build_chapter_plan(items), maximum_height=300, window_percent=15,
        strict_limit=True, minimum_segment_height=16,
    )
    assert chapter.cuts
    history = CutEditHistory(chapter)
    first = chapter.cuts[0]
    history.move(0, first.suggested_y + 1, minimum_segment_height=16)

    project = tmp_path / "trabalho.lobistitch"
    payload = build_payload(
        project_path=project, sources=items,
        planning={"target_width": 96, "maximum_height": 300, "window_percent": 15},
        cuts=chapter.cuts, production={"format": "PNG"},
        watermark={"enabled": True, "kind": "text", "text": "LobiStitch"},
        placements=[], interface={"view": 1, "selected_output": 0},
    )
    save_payload(project, payload)
    reopened = load_project(project)
    restored = build_chapter_plan(reopened.items)
    restored.cuts = [cut_from_record(record) for record in reopened.payload["cuts"]]
    assert restored.cuts[0].suggested_y == chapter.cuts[0].suggested_y
    assert restored.cuts[0].status == chapter.cuts[0].status

    output = tmp_path / "export"; output.mkdir()
    watermark = WatermarkSettings(
        enabled=True, kind="text", text="LobiStitch", text_size=14,
        opacity=75, position="bottom_right", margin=4,
    )
    report = export_composition(restored, output, ExportSettings("PNG", watermark=watermark))
    assert len(report) == restored.segment_count
    assert all(path.exists() and path.stat().st_size > 0 for path in report)
    assert original_hashes == {path: _digest(path) for path in paths}
