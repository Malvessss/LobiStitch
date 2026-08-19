from __future__ import annotations

from dataclasses import dataclass, field

from .models import InheritedRisk, ProtectedRegion, SemanticRegion

_HIGH_CONFIDENCE = {"text": 0.55, "balloon": 0.65}


@dataclass
class ProtectionMap:
    """Normalized evidence with hard and soft semantics kept distinct."""

    width: int = 1
    visual_regions: list[ProtectedRegion] = field(default_factory=list)
    semantic_regions: list[SemanticRegion] = field(default_factory=list)
    inherited_risks: list[InheritedRisk] = field(default_factory=list)

    def hard_semantic_regions(self) -> list[SemanticRegion]:
        return [
            region
            for region in self.semantic_regions
            if region.metadata.get("protection_strength") == "hard"
            or region.confidence >= _HIGH_CONFIDENCE.get(region.kind, 1.0)
        ]

    def hard_regions(self) -> list[ProtectedRegion]:
        regions = list(self.visual_regions)
        regions.extend(risk.as_protected_region(self.width) for risk in self.inherited_risks)
        regions.extend(
            region.as_protected_region("semantic_hard")
            for region in self.hard_semantic_regions()
        )
        return regions

    def soft_regions(self) -> list[ProtectedRegion]:
        return [
            region.as_protected_region("semantic_soft")
            for region in self.semantic_regions
            if region.metadata.get("protection_strength") != "hard"
            and 0.20 <= region.confidence < _HIGH_CONFIDENCE.get(region.kind, 1.0)
        ]

    def semantic_near(self, minimum_y: int, maximum_y: int) -> list[SemanticRegion]:
        return [region for region in self.semantic_regions if region.y1 <= maximum_y and region.y2 >= minimum_y]
