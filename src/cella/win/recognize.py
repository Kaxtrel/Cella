"""Recognize ETX line strips and glyph fragments with PP-OCRv6 on ONNX Runtime or OpenVINO."""

from __future__ import annotations

import threading
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image

from cella.core.models import Box, Frame

MODEL = Path(__file__).parent / "models" / "PP-OCRv6_rec_small.onnx"
_HEIGHT, _MIN_WIDTH = 48, 320
_NPU_WIDTHS = (320, 1024, 3200)


class RecognizerUnavailable(RuntimeError):
    pass


class _Cpu:
    def __init__(self) -> None:
        try:
            import onnxruntime as ort

            opts = ort.SessionOptions()
            opts.log_severity_level = 4
            # The arena keeps the peak of the widest strip ever read; without it memory
            # goes back after each read.
            opts.enable_cpu_mem_arena = False
            # On a 4-core CPU, 2 threads read a line as fast as the default 4
            # at half the CPU, and without spinning the threads stop burning ~300 ms of CPU
            # in the second after every read.
            opts.intra_op_num_threads = 2
            opts.add_session_config_entry("session.intra_op.allow_spinning", "0")
            self._session: Any = ort.InferenceSession(
                str(MODEL), sess_options=opts, providers=["CPUExecutionProvider"]
            )
            self.chars = self._session.get_modelmeta().custom_metadata_map["character"].splitlines()
        except Exception as e:
            raise RecognizerUnavailable(f"PP-OCRv6 CPU could not load: {e}") from e

    def infer(self, image: np.ndarray, width: int) -> np.ndarray:
        return self._session.run(None, {"x": _normalize(image, width)[None]})[0][0]


class _Npu:
    def __init__(self) -> None:
        try:
            import openvino as ov
        except ImportError as e:
            raise RecognizerUnavailable("Install cella[npu] for OpenVINO NPU support") from e
        try:
            self._core = ov.Core()
            if "NPU" not in self._core.available_devices:
                raise RecognizerUnavailable("OpenVINO did not find an NPU")
            self._model = self._core.read_model(MODEL)
            self.chars = self._model.get_rt_info(["framework", "character"]).value.splitlines()
        except RecognizerUnavailable:
            raise
        except Exception as e:
            raise RecognizerUnavailable(f"PP-OCRv6 NPU could not load: {e}") from e
        self._requests: dict[int, Any] = {}

    def infer(self, image: np.ndarray, width: int) -> np.ndarray:
        try:
            if width not in self._requests:
                model = self._model.clone()
                model.reshape({"x": [1, 3, _HEIGHT, width]})
                compiled = self._core.compile_model(model, "NPU")
                self._requests[width] = compiled.create_infer_request()
            request = self._requests[width]
            request.infer({"x": _normalize(image, width)[None]})
            return request.get_output_tensor().data[0]
        except Exception as e:
            raise RecognizerUnavailable(f"PP-OCRv6 NPU inference failed: {e}") from e


class Recognizer:
    def __init__(self, device: str = "CPU") -> None:
        self._automatic = device == "AUTO"
        self._npu: _Npu | None = None
        self._cpu: _Cpu | None = None
        if device != "CPU":
            try:
                self._npu = _Npu()
            except RecognizerUnavailable:
                if not self._automatic:
                    raise
        if self._npu is None:
            self._cpu = _Cpu()
            chars = self._cpu.chars
        else:
            chars = self._npu.chars
        # CTC: index 0 is the blank, and the model's last class is a space.
        self._chars = ["", *chars, " "]
        self._busy = threading.Lock()

    def read(self, frame: Frame, boxes: list[Box], margin: float = 0.5) -> list[str]:
        """Text in each box of the frame, in client pixels, read with margin x its height
        around it. Pixel-detected line boxes and grid strips already have room around
        the glyphs, so they use 0 to avoid picking up nearby rows."""
        img = frame.image().convert("RGB")
        crops, indices = [], []
        for index, (x, y, w, h) in enumerate(boxes):
            pad = int(h * margin)
            left, top = max(0, x - pad), max(0, y - pad)
            right, bottom = min(frame.width, x + w + pad), min(frame.height, y + h + pad)
            if left >= right or top >= bottom:
                continue
            crop = img.crop((left, top, right, bottom))
            # Screen text has fewer pixels than the model was trained on.
            crop = crop.resize((crop.width * 2, crop.height * 2), Image.Resampling.BICUBIC)
            # RGB, though PaddleOCR trains on BGR: on the eval screens' 1781 line boxes RGB
            # read 1564 exactly, BGR 1559, and RGB is what verify always fed it.
            crops.append(np.asarray(crop))
            indices.append(index)
        texts = [""] * len(boxes)
        for index, text in zip(indices, self.recognize(crops), strict=True):
            texts[index] = text
        return texts

    def recognize(self, images: list[np.ndarray]) -> list[str]:
        """Text in each image (H x W x 3, uint8)."""
        with self._busy:
            return [self._decode(self._infer(image).argmax(axis=1)) for image in images]

    def _infer(self, image: np.ndarray) -> np.ndarray:
        width = max(_MIN_WIDTH, int(_HEIGHT * image.shape[1] / image.shape[0]))
        if self._npu is not None and width <= _NPU_WIDTHS[-1]:
            bucket = next(size for size in _NPU_WIDTHS if size >= width)
            try:
                return self._npu.infer(image, bucket)
            except RecognizerUnavailable:
                if not self._automatic:
                    raise
                self._npu = None
        # Use the CPU at the original resolution for strips wider than the NPU buckets.
        if self._cpu is None:
            self._cpu = _Cpu()
        return self._cpu.infer(image, width)

    def _decode(self, best: np.ndarray) -> str:
        """Greedy CTC: repeated classes are one character, blanks separate them."""
        keep = np.ones(len(best), dtype=bool)
        keep[1:] = best[1:] != best[:-1]
        return "".join(self._chars[c] for c in best[keep & (best != 0)])


def _normalize(img: np.ndarray, width: int) -> np.ndarray:
    """Scaled to the model's height keeping its aspect, to -1..1, CHW, padded with zeros on
    the right to the model input width."""
    h, w = img.shape[:2]
    resized_w = min(width, int(np.ceil(_HEIGHT * w / h)))
    small = _bilinear(img, _HEIGHT, resized_w)
    out = np.zeros((3, _HEIGHT, width), dtype=np.float32)
    out[:, :, :resized_w] = (small.transpose(2, 0, 1) / 255 - 0.5) / 0.5
    return out


def _bilinear(img: np.ndarray, h: int, w: int) -> np.ndarray:
    """OpenCV's INTER_LINEAR resize of uint8, bit for bit: float32 sample positions, 11-bit
    fixed-point weights, and its SIMD path's rounding. The model is trained on what that
    produces; a float resize differs by 1 on a few percent of pixels, enough to flip a
    character in some terminal rows. Pillow's filters antialias when shrinking."""

    def taps(n_in: int, n_out: int, clamp: bool) -> tuple[np.ndarray, ...]:
        pos = ((np.arange(n_out) + 0.5) * (n_in / n_out) - 0.5).astype(np.float32)
        lo = np.floor(pos).astype(np.intp)
        f = pos - lo.astype(np.float32)
        if clamp:  # OpenCV zeroes the weight at the edges across, not down
            f[lo < 0] = 0
            lo[lo < 0] = 0
            edge = lo >= n_in - 1
            f[edge] = 0
            lo[edge] = n_in - 1
        c0 = np.rint((np.float32(1) - f) * np.float32(2048)).astype(np.int64)
        return np.clip(lo, 0, n_in - 1), np.clip(lo + 1, 0, n_in - 1), c0, 2048 - c0

    y0, y1, b0, b1 = taps(img.shape[0], h, False)
    x0, x1, a0, a1 = taps(img.shape[1], w, True)
    src = img.astype(np.int64)
    rows = src[:, x0] * a0[None, :, None] + src[:, x1] * a1[None, :, None]
    top, bottom = rows[y0] >> 4, rows[y1] >> 4
    v = ((top * b0[:, None, None]) >> 16) + ((bottom * b1[:, None, None]) >> 16)
    return ((v + 2) >> 2).clip(0, 255).astype(np.uint8)
