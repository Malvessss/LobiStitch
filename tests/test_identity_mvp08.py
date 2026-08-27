from __future__ import annotations

import importlib
from pathlib import Path

from lobistitch.identity import (
    environment_value, legacy_local_data_directory, local_data_directory,
    migrate_local_data, migrate_settings_store,
)


class _Store:
    def __init__(self, values: dict[str, object] | None = None) -> None:
        self.values = dict(values or {})
        self.synced = False

    def allKeys(self):
        return list(self.values)

    def value(self, key, default=None):
        return self.values.get(key, default)

    def setValue(self, key, value) -> None:
        self.values[key] = value

    def sync(self) -> None:
        self.synced = True


def test_lobistitch_is_the_only_application_package() -> None:
    package = importlib.import_module("lobistitch")
    root = Path(package.__file__).resolve().parent.parent
    assert package.__name__ == "lobistitch"
    assert not (root / "smart_stitch").exists()


def test_environment_prefers_current_name_and_falls_back_to_legacy(monkeypatch) -> None:
    monkeypatch.delenv("LOBISTITCH_CTD_MODEL", raising=False)
    monkeypatch.setenv("SMART_STITCH_CTD_MODEL", "legacy.onnx")
    assert environment_value("CTD_MODEL") == "legacy.onnx"
    monkeypatch.setenv("LOBISTITCH_CTD_MODEL", "current.onnx")
    assert environment_value("CTD_MODEL") == "current.onnx"


def test_local_data_uses_lobistitch_and_safely_copies_legacy_data(tmp_path: Path) -> None:
    legacy = legacy_local_data_directory(tmp_path)
    legacy.mkdir()
    (legacy / "recovery").mkdir()
    (legacy / "recovery" / "work.smartstitch").write_text("keep", encoding="utf-8")

    result = migrate_local_data(tmp_path)

    current = local_data_directory(tmp_path)
    assert result.status == "migrated"
    assert current.name == "LobiStitch"
    assert (current / "recovery" / "work.smartstitch").read_text(encoding="utf-8") == "keep"
    assert (legacy / "recovery" / "work.smartstitch").exists()


def test_local_data_conflict_never_overwrites_either_directory(tmp_path: Path) -> None:
    legacy = legacy_local_data_directory(tmp_path)
    current = local_data_directory(tmp_path)
    legacy.mkdir(); current.mkdir()
    (legacy / "settings.ini").write_text("old", encoding="utf-8")
    (current / "settings.ini").write_text("new", encoding="utf-8")

    result = migrate_local_data(tmp_path)

    assert result.status == "conflict"
    assert (legacy / "settings.ini").read_text(encoding="utf-8") == "old"
    assert (current / "settings.ini").read_text(encoding="utf-8") == "new"


def test_qsettings_migration_is_one_time_and_never_overwrites_current_values() -> None:
    legacy = _Store({"view/zoom": 125, "watermark/text": "legado"})
    current = _Store()
    assert migrate_settings_store(current, legacy)
    assert current.values["view/zoom"] == 125
    assert current.values["identity/migrated_from_smartstitch"] is True
    assert current.synced

    initialized = _Store({"view/zoom": 90})
    assert not migrate_settings_store(initialized, legacy)
    assert initialized.values == {"view/zoom": 90}
