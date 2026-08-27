"""Stable product identity, legacy fallbacks and safe local-data migration."""

from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path
import shutil
from typing import Any


PRODUCT_NAME = "LobiStitch"
DISPLAY_VERSION = "0.9 Beta 3"
SETTINGS_ORGANIZATION = "LobiStitch"
SETTINGS_APPLICATION = "LobiStitch"
LEGACY_SETTINGS_ORGANIZATION = "SmartStitch"
LEGACY_SETTINGS_APPLICATION = "SmartStitch"
PROJECT_SUFFIX = ".lobistitch"
LEGACY_PROJECT_SUFFIX = ".smartstitch"


def environment_value(name: str, default: str | None = None) -> str | None:
    """Read LOBISTITCH_* first and keep SMART_STITCH_* as a temporary fallback."""
    current = f"LOBISTITCH_{name}"
    legacy = f"SMART_STITCH_{name}"
    return os.environ.get(current, os.environ.get(legacy, default))


def set_environment_value(name: str, value: str) -> None:
    """New code writes only the current identity."""
    os.environ[f"LOBISTITCH_{name}"] = value


def local_app_data_base(base: Path | None = None) -> Path:
    return Path(base or os.environ.get("LOCALAPPDATA", Path.home()))


def local_data_directory(base: Path | None = None) -> Path:
    return local_app_data_base(base) / PRODUCT_NAME


def legacy_local_data_directory(base: Path | None = None) -> Path:
    return local_app_data_base(base) / LEGACY_SETTINGS_APPLICATION


@dataclass(frozen=True)
class LocalDataMigration:
    status: str
    source: Path
    destination: Path
    message: str


def migrate_local_data(base: Path | None = None) -> LocalDataMigration:
    """Copy legacy data atomically when the new root does not yet exist.

    The old directory is intentionally preserved. If both identities exist,
    neither side wins silently; LobiStitch uses its own root and leaves the
    legacy data available for explicit recovery.
    """
    source = legacy_local_data_directory(base)
    destination = local_data_directory(base)
    if destination.exists():
        if source.exists():
            return LocalDataMigration("conflict", source, destination, "As duas pastas existem; nenhuma foi sobrescrita.")
        return LocalDataMigration("current", source, destination, "A pasta LobiStitch já está ativa.")
    if not source.exists():
        return LocalDataMigration("empty", source, destination, "Nenhum dado legado foi encontrado.")
    temporary = destination.with_name(f"{destination.name}.migrating")
    try:
        if temporary.exists():
            shutil.rmtree(temporary)
        shutil.copytree(source, temporary)
        temporary.replace(destination)
        return LocalDataMigration("migrated", source, destination, "Dados legados copiados; a origem foi preservada.")
    except OSError as error:
        if temporary.exists():
            shutil.rmtree(temporary, ignore_errors=True)
        return LocalDataMigration("failed", source, destination, f"Migração não concluída: {error}")


def migrate_settings_store(current: Any, legacy: Any) -> bool:
    """Copy QSettings once, without replacing an already initialized store."""
    if current.allKeys():
        return False
    legacy_keys = list(legacy.allKeys())
    if not legacy_keys:
        return False
    for key in legacy_keys:
        current.setValue(key, legacy.value(key))
    current.setValue("identity/migrated_from_smartstitch", True)
    current.sync()
    return True
