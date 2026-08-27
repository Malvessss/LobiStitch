from __future__ import annotations

from lobistitch.ctd_bridge import _opencv_onnx_source


class _NumpyStub:
    uint8 = object()

    def __init__(self) -> None:
        self.calls: list[tuple[str, object]] = []

    def fromfile(self, path: str, *, dtype: object) -> tuple[str, str]:
        self.calls.append((path, dtype))
        return ("buffer", path)


def test_unicode_checkpoint_path_uses_opencv_buffer_overload() -> None:
    numpy = _NumpyStub()

    source = _opencv_onnx_source(r"C:\Users\Usuário\AppData\Local\LobiStitch\models\ctd.onnx", numpy)

    assert source == ("buffer", r"C:\Users\Usuário\AppData\Local\LobiStitch\models\ctd.onnx")
    assert numpy.calls == [(r"C:\Users\Usuário\AppData\Local\LobiStitch\models\ctd.onnx", numpy.uint8)]


def test_ascii_checkpoint_path_keeps_opencv_filename_overload() -> None:
    numpy = _NumpyStub()
    path = r"C:\LobiStitch\models\ctd.onnx"

    assert _opencv_onnx_source(path, numpy) == path
    assert numpy.calls == []
