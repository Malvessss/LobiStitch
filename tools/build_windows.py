"""Reproducible Windows onedir build for LobiStitch.

Run from the repository with ``python tools/build_windows.py``.  It only
removes its own ``build/windows`` and ``dist/windows`` staging directories.
"""

from __future__ import annotations

import json
import os
import shutil
import sys
import zipfile
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
BUILD = ROOT / "build" / "windows"
DIST_ROOT = ROOT / "dist"
# PyInstaller always writes into this disposable tree.  The audited onedir is
# promoted to ``dist/windows`` only after all build steps have succeeded.
STAGING_DIST = BUILD / "dist"
DIST = DIST_ROOT / "windows"
STAGING_APP = STAGING_DIST / "LobiStitch"
# Backwards-compatible public target used by the bundle-audit unit test.
# Build steps themselves use STAGING_APP until promotion succeeds.
APP = DIST / "LobiStitch"
SOURCE_RUNTIME = ROOT / ".runtime"
ARCHIVE_NAME = "LobiStitch-0.9-beta.3-candidate-windows-x64.zip"


def remove_staging(path: Path) -> None:
    resolved = path.resolve()
    root = ROOT.resolve()
    if root not in resolved.parents:
        raise RuntimeError(f"Staging fora da base oficial: {resolved}")
    if resolved.exists():
        shutil.rmtree(resolved)
    if resolved.exists():
        raise RuntimeError(f"Não foi possível remover o staging anterior: {resolved}")


def copytree(source: Path, destination: Path, ignore: shutil.IgnorePattern | None = None) -> None:
    if not source.is_dir():
        raise RuntimeError(f"Dependência de build ausente: {source}")
    shutil.copytree(source, destination, ignore=ignore)


def strip_worker_runtime(runtime: Path) -> list[str]:
    """Remove somente artefatos comprovadamente de desenvolvimento do staging."""
    removed: list[str] = []
    targets = [
        runtime / "include", runtime / "libs", runtime / "Tools", runtime / "Scripts",
        runtime / "Lib" / "site-packages" / "polars",
        runtime / "Lib" / "site-packages" / "_polars_runtime_32",
    ]
    site = runtime / "Lib" / "site-packages"
    for pattern in ("polars-*.dist-info", "polars_runtime_32-*.dist-info"):
        targets.extend(site.glob(pattern))
    # Importing Torch uses DLL/PYD files, not MSVC link libraries.  These are
    # retained in the source runtime but are not needed by the workers.
    targets.extend((runtime / "Lib" / "site-packages" / "torch" / "lib").glob("*.lib"))
    for target in targets:
        if target.is_dir():
            shutil.rmtree(target)
            removed.append(str(target.relative_to(runtime)))
        elif target.is_file():
            target.unlink()
            removed.append(str(target.relative_to(runtime)))
    for cache in runtime.rglob("__pycache__"):
        shutil.rmtree(cache, ignore_errors=True)
    for artifact in runtime.rglob("*.py[co]"):
        artifact.unlink(missing_ok=True)
    return removed


def copy_worker_assets(app: Path) -> list[str]:
    internal = app / "_internal"
    copytree(SOURCE_RUNTIME / "python311", internal / "worker-python")
    detector = internal / "comic-text-detector"
    copytree(SOURCE_RUNTIME / "comic-text-detector", detector, shutil.ignore_patterns(".git", "__pycache__", "*.pyc", "tests"))
    # ``ignore_patterns`` only sees a basename, so remove the nested sample
    # material explicitly. It is not loaded by the production CTD bridge.
    shutil.rmtree(detector / "data" / "examples", ignore_errors=True)
    return strip_worker_runtime(internal / "worker-python")


def run_pyinstaller() -> None:
    vendor = ROOT / "tools" / "_vendor"
    if not vendor.is_dir():
        raise RuntimeError("PyInstaller ausente. Instale com: python -m pip install --target tools/_vendor pyinstaller==6.18.0")
    sys.path.insert(0, str(vendor))
    from PyInstaller.__main__ import run  # type: ignore[import-not-found]
    original_path = os.environ.get("PATH")
    system_root = Path(os.environ.get("SystemRoot", r"C:\Windows"))
    # PyInstaller resolves transitive DLLs against PATH. Build hosts can add
    # unrelated native toolchains there (Poppler/libheif, for example), which
    # must never become app-local dependencies of the frozen application.
    trusted_path = [Path(sys.executable).resolve().parent, system_root / "System32", system_root]
    os.environ["PATH"] = os.pathsep.join(str(path) for path in trusted_path)
    try:
        run([
            "--noconfirm", "--clean", "--onedir", "--windowed",
            "--name", "LobiStitch",
            "--distpath", str(STAGING_DIST), "--workpath", str(BUILD), "--specpath", str(BUILD),
            "--add-data", f"{ROOT / 'lobistitch' / 'ctd_bridge.py'};lobistitch",
            "--add-data", f"{ROOT / 'lobistitch' / 'balloon_bridge.py'};lobistitch",
            str(ROOT / "main.py"),
        ])
    finally:
        if original_path is None:
            os.environ.pop("PATH", None)
        else:
            os.environ["PATH"] = original_path


def size(path: Path) -> int:
    return sum(file.stat().st_size for file in path.rglob("*") if file.is_file())


def audit_bundle(app: Path | None = None) -> None:
    app = app or APP
    forbidden_names = {"semantic-cache", "recovery", "logs", ".git", ".env"}
    forbidden_models = {"comictextdetector.pt.onnx", "best.pt", "manga109-balloon-yolo11n-seg.pt"}
    internal = app / "_internal"
    foreign_runtime = [
        internal / "icuuc.dll",
        internal / "icudt78.dll",
        internal / "ucrtbase.dll",
        *internal.glob("api-ms-win-*.dll"),
    ]
    for path in foreign_runtime:
        if path.is_file():
            raise RuntimeError(f"Runtime externo contaminou o bundle: {path.relative_to(app)}")
    for path in app.rglob("*"):
        if path.name.casefold() in forbidden_names or path.name.casefold() in forbidden_models:
            raise RuntimeError(f"Artefato mutável ou privado no bundle: {path.relative_to(app)}")
    for path in app.rglob("*"):
        if path.suffix.casefold() not in {".py", ".txt", ".md", ".json", ".ini", ".cfg"}:
            continue
        relative = path.relative_to(app)
        # Third-party package sources can legitimately document generic user
        # directories. Audit application-controlled text rigorously instead.
        if relative.parent != Path(".") and relative.parts[0] != "lobistitch":
            continue
        try:
            content = path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        if "C:\\Projetos\\Smart stitch" in content or "C:\\Projetos\\LobiStitch - Beta Publish" in content:
            raise RuntimeError(f"Referência histórica no bundle: {path.relative_to(app)}")
        if "C:\\Users\\" in content:
            raise RuntimeError(f"Caminho pessoal no bundle: {path.relative_to(app)}")


def make_zip(app: Path) -> Path:
    if not app.is_dir():
        raise RuntimeError(f"Onedir público ausente antes de criar ZIP: {app}")
    target = DIST_ROOT / ARCHIVE_NAME
    if target.exists():
        raise RuntimeError(f"Artefato candidato já existe e não será sobrescrito: {target}")
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
        for file in app.rglob("*"):
            if file.is_file():
                archive.write(file, file.relative_to(DIST))
    return target


def promote_onedir() -> Path:
    """Atomically replace the public onedir only after the audit passes."""
    if not STAGING_APP.is_dir():
        raise RuntimeError(f"Onedir de staging ausente: {STAGING_APP}")
    remove_staging(DIST)
    if DIST.exists():
        raise RuntimeError(f"Destino público ainda existe após limpeza: {DIST}")
    DIST.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(STAGING_DIST), str(DIST))
    app = DIST / "LobiStitch"
    if not app.is_dir():
        raise RuntimeError(f"Promoção do onedir não produziu a aplicação esperada: {app}")
    return app


def build_onedir() -> tuple[list[str], Path]:
    """Produce and audit the onedir tree; archiving is a separate release gate."""
    remove_staging(BUILD)
    run_pyinstaller()
    removed = copy_worker_assets(STAGING_APP)
    for notice in ("LICENSE", "THIRD_PARTY_NOTICES.md"):
        source = ROOT / notice
        if not source.is_file():
            raise RuntimeError(f"Arquivo obrigatório ausente: {notice}")
        shutil.copy2(source, STAGING_APP / notice)
    agpl = SOURCE_RUNTIME / "python311" / "Lib" / "site-packages" / "ultralytics-8.3.253.dist-info" / "licenses" / "LICENSE"
    if not agpl.is_file():
        raise RuntimeError(f"Texto AGPL obrigatório ausente: {agpl}")
    shutil.copy2(agpl, STAGING_APP / "LICENSE-AGPL-3.0.txt")
    audit_bundle(STAGING_APP)
    return removed, promote_onedir()


def main() -> int:
    removed, app = build_onedir()
    zip_path = make_zip(app)
    report = {
        "application": str(app), "unpacked_bytes": size(app), "file_count": sum(1 for item in app.rglob("*") if item.is_file()),
        "zip": str(zip_path), "zip_bytes": zip_path.stat().st_size, "removed_from_worker_runtime": removed,
    }
    # A successful build leaves no reusable PyInstaller work tree behind.
    remove_staging(BUILD)
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
