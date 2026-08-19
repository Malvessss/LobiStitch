"""Central dependency policy for project state invalidation."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import IntEnum


class InvalidationLevel(IntEnum):
    NONE = 0
    EXPORT = 1
    WATERMARK = 2
    CUTS = 3
    ANALYSIS = 4
    GEOMETRY = 5


CHANGE_IMPACT: dict[str, InvalidationLevel] = {
    "zoom": InvalidationLevel.NONE, "view": InvalidationLevel.NONE, "overlay": InvalidationLevel.NONE,
    "output_directory": InvalidationLevel.EXPORT, "name_pattern": InvalidationLevel.EXPORT,
    "format": InvalidationLevel.EXPORT, "quality": InvalidationLevel.EXPORT, "compression": InvalidationLevel.EXPORT,
    "watermark_style": InvalidationLevel.WATERMARK, "watermark_position": InvalidationLevel.WATERMARK,
    "maximum_height": InvalidationLevel.CUTS, "search_window": InvalidationLevel.CUTS, "strict_height": InvalidationLevel.CUTS,
    "profile": InvalidationLevel.ANALYSIS, "detector": InvalidationLevel.ANALYSIS,
    "target_width": InvalidationLevel.GEOMETRY, "resize": InvalidationLevel.GEOMETRY,
    "sources": InvalidationLevel.GEOMETRY, "source_order": InvalidationLevel.GEOMETRY,
}


@dataclass
class InvalidationState:
    level: InvalidationLevel = InvalidationLevel.NONE
    reasons: list[str] = field(default_factory=list)

    def mark(self, change: str, reason: str) -> InvalidationLevel:
        level = CHANGE_IMPACT.get(change, InvalidationLevel.EXPORT)
        self.level = max(self.level, level)
        if reason and reason not in self.reasons:
            self.reasons.append(reason)
        return level

    @property
    def analysis_stale(self) -> bool:
        return self.level >= InvalidationLevel.CUTS

    def clear(self) -> None:
        self.level = InvalidationLevel.NONE
        self.reasons.clear()
