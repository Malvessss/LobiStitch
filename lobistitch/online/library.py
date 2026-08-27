from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from .models import OnlineChapter, OnlineTitle, PinnedTitleRecord


class PinnedLibrary:
    """Small LobiStitch-owned cache; Suwayomi remains source of content truth."""
    def __init__(self, path: Path) -> None: self.path = path
    def _read(self) -> dict[str, dict[str, object]]:
        try: return json.loads(self.path.read_text(encoding="utf8")).get("pins", {})
        except (OSError, ValueError, TypeError): return {}
    @staticmethod
    def _key(title: OnlineTitle) -> str: return f"{title.source_id}:{title.canonical_url or title.title_id}"
    @staticmethod
    def _title(value: dict[str, object]) -> OnlineTitle:
        fields = {name: str(value.get(name, "")) for name in OnlineTitle.__dataclass_fields__ if name != "aliases"}
        raw_aliases = value.get("aliases", [])
        fields["aliases"] = tuple(str(alias) for alias in raw_aliases) if isinstance(raw_aliases, list) else ()
        return OnlineTitle(**fields)
    def _write(self, pins: dict[str, dict[str, object]]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temp = self.path.with_suffix(".part")
        temp.write_text(json.dumps({"format_version": 2, "pins": pins}, ensure_ascii=False, indent=2), encoding="utf8")
        temp.replace(self.path)
    def list(self) -> tuple[OnlineTitle, ...]:
        return tuple(self._title(value) for _, value in sorted(self._read().items()))
    def records(self) -> tuple[PinnedTitleRecord, ...]:
        records: list[PinnedTitleRecord] = []
        for _, value in sorted(self._read().items()):
            records.append(PinnedTitleRecord(
                self._title(value), str(value.get("latest_known_chapter", "")), int(value.get("chapter_count", 0) or 0),
                str(value.get("refreshed_at", "")), str(value.get("last_imported_chapter_id", "")),
                str(value.get("last_imported_chapter_name", "")), str(value.get("last_imported_at", "")),
            ))
        return tuple(records)
    def pin(self, title: OnlineTitle) -> None:
        pins = self._read(); key = self._key(title); existing = pins.get(key, {})
        pins[key] = {**existing, **title.payload()}; self._write(pins)
    def unpin(self, title: OnlineTitle) -> None:
        pins = self._read(); pins.pop(self._key(title), None); self._write(pins)
    def record_refresh(self, title: OnlineTitle, chapters: tuple[OnlineChapter, ...]) -> None:
        pins = self._read(); key = self._key(title)
        if key not in pins: return
        latest = chapters[-1].name if chapters else ""
        pins[key].update({"latest_known_chapter": latest, "chapter_count": len(chapters), "refreshed_at": datetime.now(timezone.utc).isoformat()})
        self._write(pins)
    def record_import(self, title: OnlineTitle, chapter: OnlineChapter) -> None:
        pins = self._read(); key = self._key(title)
        if key not in pins: return
        pins[key].update({"last_imported_chapter_id": chapter.chapter_id, "last_imported_chapter_name": chapter.name, "last_imported_at": datetime.now(timezone.utc).isoformat()})
        self._write(pins)
