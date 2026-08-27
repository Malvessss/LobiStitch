from __future__ import annotations

import os
import sys
from collections import Counter
from contextlib import contextmanager
from dataclasses import dataclass, field
from threading import Event, Thread
from time import perf_counter, process_time
from typing import Callable, Iterator


def _windows_rss(pid: int) -> int:
    if sys.platform != "win32":
        return 0
    import ctypes

    class ProcessMemoryCounters(ctypes.Structure):
        _fields_ = [
            ("cb", ctypes.c_ulong), ("PageFaultCount", ctypes.c_ulong),
            ("PeakWorkingSetSize", ctypes.c_size_t), ("WorkingSetSize", ctypes.c_size_t),
            ("QuotaPeakPagedPoolUsage", ctypes.c_size_t), ("QuotaPagedPoolUsage", ctypes.c_size_t),
            ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t), ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
            ("PagefileUsage", ctypes.c_size_t), ("PeakPagefileUsage", ctypes.c_size_t),
        ]

    kernel32 = ctypes.windll.kernel32
    kernel32.OpenProcess.restype = ctypes.c_void_p
    handle = kernel32.OpenProcess(0x1000 | 0x0010, False, pid)
    if not handle:
        return 0
    try:
        counters = ProcessMemoryCounters()
        counters.cb = ctypes.sizeof(counters)
        if ctypes.windll.psapi.GetProcessMemoryInfo(handle, ctypes.byref(counters), counters.cb):
            return int(counters.WorkingSetSize)
        return 0
    finally:
        kernel32.CloseHandle(handle)


def _windows_cpu_seconds(pid: int) -> float:
    if sys.platform != "win32":
        return 0.0
    import ctypes

    kernel32 = ctypes.windll.kernel32
    kernel32.OpenProcess.restype = ctypes.c_void_p
    kernel32.GetProcessTimes.argtypes = [
        ctypes.c_void_p,
        ctypes.POINTER(ctypes.c_ulonglong), ctypes.POINTER(ctypes.c_ulonglong),
        ctypes.POINTER(ctypes.c_ulonglong), ctypes.POINTER(ctypes.c_ulonglong),
    ]
    handle = kernel32.OpenProcess(0x1000, False, pid)
    if not handle:
        return 0.0
    try:
        creation = ctypes.c_ulonglong(); exit_time = ctypes.c_ulonglong()
        kernel = ctypes.c_ulonglong(); user = ctypes.c_ulonglong()
        if kernel32.GetProcessTimes(
            handle, ctypes.byref(creation), ctypes.byref(exit_time), ctypes.byref(kernel), ctypes.byref(user)
        ):
            return (kernel.value + user.value) / 10_000_000
        return 0.0
    finally:
        kernel32.CloseHandle(handle)


class WorkingSetSampler:
    """Low-overhead approximate RSS sampler for the app and direct detectors."""

    def __init__(self, child_pids: Callable[[], list[int]], interval: float = 0.10) -> None:
        self.child_pids = child_pids
        self.interval = interval
        self.peak_bytes = 0
        self.cpu_seconds = 0.0
        self._first_cpu: dict[int, float] = {}
        self._last_cpu: dict[int, float] = {}
        self._stop = Event()
        self._thread: Thread | None = None

    def start(self) -> None:
        if sys.platform != "win32":
            return
        self._thread = Thread(target=self._run, daemon=True)
        self._thread.start()

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                pids = [os.getpid(), *self.child_pids()]
                self.peak_bytes = max(self.peak_bytes, sum(_windows_rss(pid) for pid in set(pids)))
                for pid in set(pids):
                    current = _windows_cpu_seconds(pid)
                    if current > 0:
                        self._first_cpu.setdefault(pid, current)
                        self._last_cpu[pid] = current
            except Exception:
                # Metrics must never make analysis fail; an unavailable sample
                # remains an explicit approximation in the benchmark/report.
                pass
            self._stop.wait(self.interval)

    def close(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=1.0)
        self.cpu_seconds = sum(
            max(0.0, self._last_cpu[pid] - started) for pid, started in self._first_cpu.items()
            if pid in self._last_cpu
        )


@dataclass
class PipelineMetrics:
    profile: str
    total_sources: int
    selected_sources: int = 0
    stage_seconds: dict[str, float] = field(default_factory=dict)
    semantic: dict[str, int | float] = field(default_factory=dict)
    cut_statuses: dict[str, int] = field(default_factory=dict)
    review_levels: dict[str, int] = field(default_factory=dict)
    approximate_peak_rss_bytes: int = 0
    process_cpu_seconds: float = 0.0
    _started: float = field(default_factory=perf_counter, repr=False)
    _cpu_started: float = field(default_factory=process_time, repr=False)

    @contextmanager
    def stage(self, name: str) -> Iterator[None]:
        started = perf_counter()
        try:
            yield
        finally:
            self.stage_seconds[name] = self.stage_seconds.get(name, 0.0) + perf_counter() - started

    def finish(self, cuts, semantic_metrics, sampler: WorkingSetSampler) -> None:
        sampler.close()
        self.stage_seconds["total"] = perf_counter() - self._started
        self.process_cpu_seconds = max(process_time() - self._cpu_started, sampler.cpu_seconds)
        self.semantic = semantic_metrics.as_dict()
        self.cut_statuses = dict(Counter(cut.status.value for cut in cuts))
        self.review_levels = dict(Counter(cut.review_level for cut in cuts))
        self.approximate_peak_rss_bytes = sampler.peak_bytes

    def as_dict(self) -> dict[str, object]:
        return {
            "profile": self.profile,
            "total_sources": self.total_sources,
            "selected_sources": self.selected_sources,
            "stage_seconds": {name: round(value, 6) for name, value in self.stage_seconds.items()},
            "semantic": self.semantic,
            "cut_statuses": self.cut_statuses,
            "review_levels": self.review_levels,
            "approximate_peak_rss_mib": round(self.approximate_peak_rss_bytes / 1_048_576, 1),
            "process_cpu_seconds": round(self.process_cpu_seconds, 6),
            "process_cpu_percent": round(
                100 * self.process_cpu_seconds / max(0.000001, self.stage_seconds.get("total", 0.0)), 1
            ),
        }


def summarize_chapter_metrics(metrics: list[dict[str, object]], page_counts: list[int]) -> dict[str, float | int]:
    """Aggregate reproducible queue throughput without fragile pass/fail limits."""
    total_seconds = sum(float(item.get("stage_seconds", {}).get("total", 0.0)) for item in metrics)  # type: ignore[union-attr]
    total_cpu = sum(float(item.get("process_cpu_seconds", 0.0)) for item in metrics)
    pages = sum(page_counts)
    peak = max((float(item.get("approximate_peak_rss_mib", 0.0)) for item in metrics), default=0.0)
    chapters = len(metrics)
    return {
        "chapters": chapters,
        "pages": pages,
        "total_seconds": round(total_seconds, 6),
        "seconds_per_chapter": round(total_seconds / max(1, chapters), 6),
        "seconds_per_page": round(total_seconds / max(1, pages), 6),
        "process_cpu_seconds": round(total_cpu, 6),
        "process_cpu_percent": round(100 * total_cpu / max(0.000001, total_seconds), 1),
        "peak_rss_mib": round(peak, 1),
    }
