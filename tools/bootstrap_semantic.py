"""Download only the model files that are not redistributed in the beta ZIP."""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
from pathlib import Path
import sys
from urllib.request import Request, urlopen


ROOT = Path(__file__).resolve().parents[1]
MODELS = ROOT / ".runtime" / "models"


@dataclass(frozen=True)
class Artifact:
    name: str
    filename: str
    url: str
    sha256: str
    expected_size: int


ARTIFACTS = (
    Artifact(
        "comic-text-detector checkpoint",
        "comictextdetector.pt.onnx",
        "https://github.com/zyddnys/manga-image-translator/releases/download/"
        "beta-0.2.1/comictextdetector.pt.onnx",
        "1a86ace74961413cbd650002e7bb4dcec4980ffa21b2f19b86933372071d718f",
        94_669_756,
    ),
    Artifact(
        "Manga109 balloon checkpoint",
        "manga109-balloon-yolo11n-seg.pt",
        "https://huggingface.co/huyvux3005/manga109-segmentation-bubble/resolve/"
        "f9a4108c4955136a810e5e92207972f3fb3a65fd/best.pt",
        "4028152940f7c910f40192f46ede3b3f6c7129e5c76849c324d3564f8ac50198",
        12_003_405,
    ),
)


def _digest(path: Path) -> str:
    sha = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            sha.update(block)
    return sha.hexdigest()


def _valid(path: Path, artifact: Artifact) -> bool:
    return (
        path.is_file()
        and path.stat().st_size == artifact.expected_size
        and _digest(path) == artifact.sha256
    )


def _download(artifact: Artifact) -> None:
    destination = MODELS / artifact.filename
    if _valid(destination, artifact):
        print(f"OK: {artifact.name} já está verificado.")
        return
    temporary = destination.with_suffix(destination.suffix + ".part")
    temporary.unlink(missing_ok=True)
    print(f"Baixando {artifact.name} da fonte oficial...")
    request = Request(artifact.url, headers={"User-Agent": "LobiStitch/0.7.0-beta.1"})
    try:
        with urlopen(request, timeout=60) as response, temporary.open("wb") as output:
            downloaded = 0
            while block := response.read(1024 * 1024):
                output.write(block)
                downloaded += len(block)
                print(f"  {downloaded / 1024 / 1024:.1f} MB", end="\r", flush=True)
        print()
        if not _valid(temporary, artifact):
            raise RuntimeError(f"checksum ou tamanho inválido para {artifact.filename}")
        temporary.replace(destination)
        print(f"OK: {destination.name}")
    finally:
        temporary.unlink(missing_ok=True)


def main() -> int:
    MODELS.mkdir(parents=True, exist_ok=True)
    print("LobiStitch — configuração semântica local")
    print("Os arquivos serão obtidos dos projetos originais e permanecerão neste PC.")
    print("Consulte docs/LICENSE_AUDIT.md antes de redistribuí-los.\n")
    try:
        for artifact in ARTIFACTS:
            _download(artifact)
    except Exception as error:
        print(f"\nFalha: {error}", file=sys.stderr)
        print("Nenhum arquivo parcial será usado.", file=sys.stderr)
        return 1
    print("\nConfiguração concluída.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

