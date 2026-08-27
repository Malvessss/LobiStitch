"""Reproducible source benchmark for LobiStitch 0.11.

Example:
    python tools/benchmark_multichapter.py D:/Obra --counts 1,5,10

No threshold is asserted. The JSON is intended for before/after comparison on
the same machine and dataset.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from PIL import Image

from lobistitch.chapters import discover_chapter_directories, load_local_chapter_directories
from lobistitch.detection_proxy import SUPPORTED_PROXY_SCALES, analyze_with_proxy, compare_region_sets
from lobistitch.model_manager import configure_semantic_environment
from lobistitch.performance import PipelineMetrics, WorkingSetSampler, summarize_chapter_metrics
from lobistitch.protection_map import ProtectionMap
from lobistitch.semantic import default_semantic_analyzer
from lobistitch.stitcher import analyze_chapter_semantics, build_chapter_plan, plan_chapter_cuts, semantic_layout_indices


def analyze_document(document, analyzer, maximum_height: int) -> dict[str, object]:
    analyzer.metrics.reset()
    metrics = PipelineMetrics("benchmark", len(document.items))
    sampler = WorkingSetSampler(analyzer.process_ids)
    sampler.start()
    try:
        with metrics.stage("layout_and_edges"):
            layout_timings = {}
            plan = build_chapter_plan(document.items, timings=layout_timings)
            metrics.stage_seconds.update(layout_timings)
        with metrics.stage("provisional_cuts"):
            plan_chapter_cuts(plan, maximum_height)
        indices = semantic_layout_indices(plan, maximum_height, 15, "cuts", 0)
        metrics.selected_sources = len(indices)
        with metrics.stage("semantic_total"):
            analyze_chapter_semantics(plan, analyzer, indices)
        with metrics.stage("protection_map"):
            plan.protection_regions = ProtectionMap(plan.width, semantic_regions=plan.semantic_regions, inherited_risks=plan.inherited_risks).hard_regions()
        with metrics.stage("final_cuts"):
            plan_chapter_cuts(plan, maximum_height)
        with metrics.stage("finalization"):
            metrics.finish(plan.cuts, analyzer.metrics, sampler)
        return metrics.as_dict()
    finally:
        sampler.close()


def proxy_experiment(document, analyzer) -> list[dict[str, object]]:
    if not document.items:
        return []
    item = document.items[0]
    rows = []
    with Image.open(item.path) as source:
        original = source.copy()
    baseline = None
    for scale in SUPPORTED_PROXY_SCALES:
        analyzer.metrics.reset()
        result = analyze_with_proxy(analyzer, item, original, scale)
        if baseline is None:
            baseline = list(result.regions)
        rows.append({
            "scale": scale, "regions": len(result.regions), "status": result.status,
            "ctd_seconds": round(analyzer.metrics.ctd_seconds, 6),
            "balloon_seconds": round(analyzer.metrics.balloon_seconds, 6),
            "ctd_inferences": analyzer.metrics.ctd_inferences,
            "balloon_inferences": analyzer.metrics.balloon_inferences,
            "quality_vs_100": compare_region_sets(baseline, list(result.regions)),
        })
    return rows


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("root", type=Path)
    parser.add_argument("--counts", default="1,5,10")
    parser.add_argument("--maximum-height", type=int, default=8000)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    directories = discover_chapter_directories(args.root)
    documents, errors = load_local_chapter_directories(directories)
    if errors:
        raise SystemExit("\n".join(errors))
    if not documents:
        raise SystemExit("Nenhum capítulo válido encontrado.")
    configure_semantic_environment()
    analyzer = default_semantic_analyzer(use_cache=False)
    try:
        counts = [max(1, int(value)) for value in args.counts.split(",")]
        # Analyze each chapter once. The 1/5/10 measurements are prefix
        # aggregates of the same deterministic sequential queue, so rerunning
        # chapters already measured would add cost without adding evidence.
        measured = documents[:max(counts)]
        metrics = [analyze_document(document, analyzer, args.maximum_height) for document in measured]
        queue_results = []
        for count in counts:
            selected = measured[:count]
            queue_results.append({
                "requested": count,
                **summarize_chapter_metrics(metrics[:count], [item.page_count for item in selected]),
            })
        payload = {
            "dataset": str(args.root.resolve()),
            "available_chapters": len(documents),
            "queue": queue_results,
            "proxy_experiment_first_page": proxy_experiment(documents[0], analyzer),
            "note": "CTD já redimensiona para grafo fixo 1024 e balões já usam input adaptativo; proxy extra permanece experimental.",
        }
    finally:
        analyzer.close()
    encoded = json.dumps(payload, ensure_ascii=False, indent=2)
    if args.output:
        args.output.write_text(encoded + "\n", encoding="utf-8")
    else:
        print(encoded)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
