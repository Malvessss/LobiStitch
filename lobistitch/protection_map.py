from __future__ import annotations

from dataclasses import dataclass, field

from .models import InheritedRisk, ProtectedRegion, SemanticRegion

_HIGH_CONFIDENCE = {"text": 0.55, "balloon": 0.65}
# A scanline is discrete while detector masks and their resize transform are
# rounded.  Four logical pixels protect the immediate edge without turning a
# whole visual band, source edge or junction into hard protection.
SEMANTIC_SAFETY_MARGIN_PX = 4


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
        """Regions a cut must never cross automatically.

        Visual texture and inherited source-edge/junction findings are valuable
        *context*, but are not semantic proof.  Treating them as hard made a
        simple image seam indistinguishable from detected text or a balloon.
        """
        return [
            region.as_protected_region("semantic_hard")
            for region in self.hard_semantic_regions()
        ]

    def hard_guard_regions(self, margin: int = SEMANTIC_SAFETY_MARGIN_PX) -> list[ProtectedRegion]:
        """Return the small exclusion envelope used by automatic decisions.

        The original semantic boxes remain the canonical geometry used by the
        overlay and diagnostics.  This envelope only accounts for integer
        scanlines landing immediately outside a transformed mask boundary.
        """
        guard = max(0, margin)
        return [
            ProtectedRegion(
                max(0, region.x1 - guard),
                max(0, region.y1 - guard),
                min(self.width, region.x2 + guard),
                region.y2 + guard,
                region.kind,
                region.confidence,
                "semantic_guard",
            )
            for region in self.hard_regions()
        ]

    def semantic_crossings(self, y: int) -> list[SemanticRegion]:
        """Confirmed text/balloons whose real geometry contains ``y``."""
        return [region for region in self.hard_semantic_regions() if region.crosses(y)]

    def semantic_near(self, y: int, margin: int = SEMANTIC_SAFETY_MARGIN_PX) -> list[SemanticRegion]:
        """Confirmed text/balloons at or immediately beside a scanline."""
        guard = max(0, margin)
        return [
            region for region in self.hard_semantic_regions()
            if region.y1 - guard <= y < region.y2 + guard
        ]

    def soft_regions(self) -> list[ProtectedRegion]:
        semantic = [
            region.as_protected_region("semantic_soft")
            for region in self.semantic_regions
            if region.metadata.get("protection_strength") != "hard"
            and 0.20 <= region.confidence < _HIGH_CONFIDENCE.get(region.kind, 1.0)
        ]
        return semantic + list(self.visual_regions) + [
            risk.as_protected_region(self.width) for risk in self.inherited_risks
        ]

    def diagnostic_regions(self) -> list[ProtectedRegion]:
        """All evidence for overlays/diagnostics, without changing hardness."""
        return self.hard_regions() + self.soft_regions()

    def semantic_in_range(self, minimum_y: int, maximum_y: int) -> list[SemanticRegion]:
        return [region for region in self.semantic_regions if region.y1 <= maximum_y and region.y2 >= minimum_y]
