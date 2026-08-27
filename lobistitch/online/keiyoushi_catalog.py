"""Cached presentation metadata from Keiyoushi's published ``index.json``.

This never participates in extension installation: Suwayomi remains the
authority for operational state and its protobuf store remains unchanged.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path
import time
import urllib.request
from typing import Any

from ..stitcher import CancellationToken
from .models import OnlineError, OnlineErrorCode


INDEX_JSON_URL = "https://raw.githubusercontent.com/keiyoushi/extensions/repo/index.json"
_MAX_AGE_SECONDS = 7 * 24 * 60 * 60


@dataclass(frozen=True)
class KeiyoushiCatalog:
    by_package: dict[str, dict[str, Any]]
    by_source_id: dict[str, dict[str, Any]]
    raw_extension_count: int = 0
    skipped: dict[str, int] = field(default_factory=dict)

    @classmethod
    def from_payload(cls, payload: object) -> "KeiyoushiCatalog":
        extensions = payload.get("extensionList", {}).get("extensions", []) if isinstance(payload, dict) else []
        raw = extensions if isinstance(extensions, list) else []
        by_package: dict[str, dict[str, Any]] = {}
        by_source_id: dict[str, dict[str, Any]] = {}
        skipped: dict[str, int] = {}
        for extension in raw:
            if not isinstance(extension, dict):
                skipped["registro inválido"] = skipped.get("registro inválido", 0) + 1
                continue
            package = str(extension.get("packageName") or "")
            if not package:
                skipped["packageName ausente"] = skipped.get("packageName ausente", 0) + 1
                continue
            if package in by_package:
                skipped["packageName duplicado"] = skipped.get("packageName duplicado", 0) + 1
                continue
            sources = [source for source in extension.get("sources", []) if isinstance(source, dict)]
            normalized = {
                "packageName": package,
                "name": str(extension.get("name") or ""),
                "versionName": str(extension.get("versionName") or ""),
                "iconUrl": str((extension.get("resources") or {}).get("iconUrl") or "") if isinstance(extension.get("resources"), dict) else "",
                "sources": tuple(sources),
            }
            by_package[package] = normalized
            for source in sources:
                source_id = str(source.get("id") or "")
                if source_id:
                    by_source_id[source_id] = {**source, "packageName": package, "extensionName": normalized["name"], "iconUrl": normalized["iconUrl"]}
        return cls(by_package, by_source_id, len(raw), skipped)


def load_catalog(root: Path, *, force: bool = False, cancellation: CancellationToken | None = None) -> KeiyoushiCatalog:
    cache = root / "state" / "keiyoushi-index.json"

    def cached() -> KeiyoushiCatalog | None:
        try:
            return KeiyoushiCatalog.from_payload(json.loads(cache.read_text(encoding="utf8")))
        except (OSError, ValueError):
            return None

    if cancellation:
        cancellation.raise_if_cancelled()
    if cache.is_file() and not force and time.time() - cache.stat().st_mtime <= _MAX_AGE_SECONDS:
        result = cached()
        if result is not None:
            return result
    try:
        request = urllib.request.Request(INDEX_JSON_URL, headers={"Accept": "application/json", "User-Agent": "LobiStitch/0.10"})
        with urllib.request.urlopen(request, timeout=30) as response:
            data = response.read()
        if cancellation:
            cancellation.raise_if_cancelled()
        payload = json.loads(data.decode("utf8"))
        result = KeiyoushiCatalog.from_payload(payload)
        if not result.by_package:
            raise ValueError("extensionList.extensions ausente ou vazio")
        cache.parent.mkdir(parents=True, exist_ok=True)
        part = cache.with_suffix(".part")
        part.write_bytes(data)
        os.replace(part, cache)
        return result
    except Exception as error:
        fallback = cached()
        if fallback is not None:
            return fallback
        raise OnlineError(OnlineErrorCode.STORE_UNAVAILABLE, "Não foi possível obter o catálogo visual das extensões.", detail=str(error)) from error
