from __future__ import annotations

import json
from pathlib import Path

from lobistitch.online.keiyoushi_catalog import KeiyoushiCatalog, load_catalog


def _payload() -> dict:
    return {"extensionList": {"extensions": [{"name": "MangaDex", "packageName": "pkg.dex", "versionName": "1.2", "resources": {"iconUrl": "https://icons/dex.png"}, "sources": [{"id": "1", "name": "MangaDex PT", "language": "pt-BR", "homeUrl": "https://dex"}, {"id": "2", "name": "MangaDex All", "language": "all", "homeUrl": "https://dex"}]}]}}


def test_official_catalog_fixture_indexes_package_and_source_ids() -> None:
    catalog = KeiyoushiCatalog.from_payload(_payload())
    assert catalog.raw_extension_count == 1
    assert not catalog.skipped
    assert catalog.by_package["pkg.dex"]["name"] == "MangaDex"
    assert catalog.by_package["pkg.dex"]["iconUrl"] == "https://icons/dex.png"
    assert catalog.by_source_id["1"]["language"] == "pt-BR"
    assert catalog.by_source_id["2"]["packageName"] == "pkg.dex"


def test_catalog_records_only_explicit_invalid_missing_and_duplicate_package_exclusions() -> None:
    catalog = KeiyoushiCatalog.from_payload({"extensionList": {"extensions": [
        {"name": "Válida", "packageName": "pkg.valid"},
        "registro inválido",
        {"name": "Sem pacote"},
        {"name": "Duplicada", "packageName": "pkg.valid"},
    ]}})
    assert catalog.raw_extension_count == 4
    assert list(catalog.by_package) == ["pkg.valid"]
    assert catalog.skipped == {"registro inválido": 1, "packageName ausente": 1, "packageName duplicado": 1}


def test_catalog_uses_fresh_cache_without_network(tmp_path: Path, monkeypatch) -> None:
    cache = tmp_path / "state" / "keiyoushi-index.json"; cache.parent.mkdir(parents=True); cache.write_text(json.dumps(_payload()), encoding="utf8")
    monkeypatch.setattr("lobistitch.online.keiyoushi_catalog.urllib.request.urlopen", lambda *_args, **_kwargs: (_ for _ in ()).throw(AssertionError("cache deveria evitar rede")))
    assert load_catalog(tmp_path).by_package["pkg.dex"]["versionName"] == "1.2"
