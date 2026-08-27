"""Resolve source and frozen-bundle paths in one place.

The application UI is frozen by PyInstaller, while the semantic bridges keep a
single private Python runtime.  Mutable data never belongs beside the exe.
"""

from __future__ import annotations

from dataclasses import dataclass
import sys
from pathlib import Path


@dataclass(frozen=True)
class RuntimePaths:
    frozen: bool
    application_root: Path
    internal_root: Path
    worker_python: Path
    ctd_repository: Path


def runtime_paths() -> RuntimePaths:
    """Return paths relative to this source tree or the onedir bundle only."""
    frozen = bool(getattr(sys, "frozen", False))
    if frozen:
        application_root = Path(sys.executable).resolve().parent
        internal_root = application_root / "_internal"
    else:
        application_root = Path(__file__).resolve().parents[1]
        internal_root = application_root / ".runtime"
    return RuntimePaths(
        frozen=frozen,
        application_root=application_root,
        internal_root=internal_root,
        worker_python=internal_root / "worker-python" / "python.exe" if frozen else internal_root / "python311" / "python.exe",
        ctd_repository=internal_root / "comic-text-detector",
    )


def package_resource(name: str) -> Path:
    """Return a bridge script that is materialized both in source and onedir."""
    paths = runtime_paths()
    if paths.frozen:
        return paths.internal_root / "lobistitch" / name
    return Path(__file__).with_name(name)
