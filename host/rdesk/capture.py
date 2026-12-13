"""Screen capture, change detection, dirty-rectangle encoding."""

from __future__ import annotations

import io
import time

import mss
import numpy as np
from PIL import Image, ImageDraw

from . import winapi

_MSS = getattr(mss, "MSS", None) or mss.mss  # mss>=10 renamed the factory

try:
    Image.new("RGB", (8, 8)).save(io.BytesIO(), "WEBP")
    HAVE_WEBP = True
except Exception:  # pragma: no cover - depends on the Pillow build
    HAVE_WEBP = False

# Arrow outline in a 16x22 box, roughly the Windows pointer.
_CURSOR = [
    (0, 0),
    (0, 16),
    (4, 12.5),
    (6.5, 19),
    (9.5, 17.6),
    (7, 11.2),
    (11.5, 11.2),
]

PATCH_LIMIT = 0.45   # send a partial update only below this share of the screen
PATCH_PAD = 16       # jpeg works in 16px blocks


class Frame:
    """An encoded update. `x`,`y`,`w`,`h` describe the patch, `sw`,`sh` the screen."""

    __slots__ = ("payload", "x", "y", "w", "h", "sw", "sh", "fmt", "capture_ms", "encode_ms")

    def __init__(self, payload: bytes, x: int, y: int, w: int, h: int, sw: int, sh: int,
                 fmt: str, capture_ms: float, encode_ms: float):
        self.payload = payload
        self.x = x
        self.y = y
        self.w = w
        self.h = h
        self.sw = sw
        self.sh = sh
        self.fmt = fmt
        self.capture_ms = capture_ms
        self.encode_ms = encode_ms

    @property
    def is_patch(self) -> bool:
        return self.x != 0 or self.y != 0 or self.w != self.sw or self.h != self.sh


def _fit(img: Image.Image, max_width: int) -> Image.Image:
    """Downscale, preferring the very fast integer reduce when it lines up."""
    w, h = img.size
    if not max_width or w <= max_width:
        return img
    factor = int(round(w / max_width))
    if factor >= 2 and abs(w / factor - max_width) <= max_width * 0.06:
        return img.reduce(factor)
    height = max(1, int(round(h * max_width / w)))
    return img.resize((max_width, height), Image.BILINEAR)


class Capturer:
    """Stateful screen grabber. Must be used from a single thread."""

    def __init__(self) -> None:
        self._sct = _MSS()
        self._prev: dict[tuple, bytes] = {}
        self._size: dict[tuple, tuple[int, int]] = {}
        self._cursor: tuple[int, int] | None = None

    # -- monitors ---------------------------------------------------------
    def monitors(self) -> list[dict]:
        out = []
        for index, mon in enumerate(self._sct.monitors):
            out.append(
                {
                    "index": index,
                    "left": mon["left"],
                    "top": mon["top"],
                    "width": mon["width"],
                    "height": mon["height"],
                    "primary": index == 1,
                }
            )
        return out

    def monitor_box(self, index: int) -> dict:
        mons = self._sct.monitors
        if index < 0 or index >= len(mons):
            index = 1 if len(mons) > 1 else 0
        return mons[index]

    def cursor(self) -> tuple[int, int]:
        return winapi.cursor_pos()

    def invalidate(self) -> None:
        self._prev.clear()
        self._size.clear()
        self._cursor = None

    # -- capture ----------------------------------------------------------
    def grab(
        self,
        monitor: int = 1,
        max_width: int = 1280,
        quality: int = 60,
        fmt: str = "jpeg",
        draw_cursor: bool = True,
    ) -> Frame | None:
        """Return an encoded update, or None when nothing changed."""
        t0 = time.perf_counter()
        box = self.monitor_box(monitor)
        shot = self._sct.grab(box)
        raw = shot.bgra
        key = (int(box["left"]), int(box["top"]), shot.width, shot.height)

        cursor_now = self.cursor() if draw_cursor else None
        cursor_moved = cursor_now is not None and cursor_now != self._cursor

        prev = self._prev.get(key)
        same = prev is not None and len(prev) == len(raw) and raw == prev
        if same and not cursor_moved:
            return None

        dirty = None if prev is None or len(prev) != len(raw) else _dirty_box(prev, raw, shot.width, shot.height)
        self._prev[key] = raw
        old_cursor = self._cursor
        self._cursor = cursor_now
        t1 = time.perf_counter()

        img = Image.frombytes("RGB", shot.size, raw, "raw", "BGRX")
        img = _fit(img, max_width)
        out_w, out_h = img.size
        scale = out_w / shot.width

        if cursor_now is not None:
            _draw_cursor(img, box, scale, cursor_now)

        if dirty is not None:
            rect = _scale_rect(dirty, scale, out_w, out_h)
            if old_cursor is not None:
                rect = _union(rect, _cursor_rect(old_cursor, box, out_w, out_h, scale))
            if cursor_now is not None:
                rect = _union(rect, _cursor_rect(cursor_now, box, out_w, out_h, scale))
            rect = _pad_clamp(rect, out_w, out_h)
            area = (rect[2] - rect[0]) * (rect[3] - rect[1])
            prev_size = self._size.get(key)
            if 0 < area <= PATCH_LIMIT * out_w * out_h and prev_size == (out_w, out_h):
                patch = img.crop(rect)
                payload = _encode(patch, quality, fmt)
                self._size[key] = (out_w, out_h)
                t2 = time.perf_counter()
                return Frame(payload, rect[0], rect[1], rect[2] - rect[0], rect[3] - rect[1],
                             out_w, out_h, _fmt_name(fmt), (t1 - t0) * 1000.0, (t2 - t1) * 1000.0)

        payload = _encode(img, quality, fmt)
        self._size[key] = (out_w, out_h)
        t2 = time.perf_counter()
        return Frame(payload, 0, 0, out_w, out_h, out_w, out_h,
                     _fmt_name(fmt), (t1 - t0) * 1000.0, (t2 - t1) * 1000.0)


# ---------------------------------------------------------------- helpers
def _fmt_name(fmt: str) -> str:
    return "webp" if str(fmt).lower() == "webp" and HAVE_WEBP else "jpeg"


def _encode(img: Image.Image, quality: int, fmt: str) -> bytes:
    with io.BytesIO() as buf:
        if _fmt_name(fmt) == "webp":
            img.save(buf, "WEBP", quality=int(quality), method=0)
        else:
            img.save(buf, "JPEG", quality=int(quality), optimize=False, subsampling=1)
        return buf.getvalue()


def _dirty_box(prev: bytes, cur: bytes, width: int, height: int) -> tuple[int, int, int, int] | None:
    """Bounding box (x, y, x2, y2) of changed pixels, or None when nothing changed."""
    a = np.frombuffer(prev, dtype=np.uint8)
    b = np.frombuffer(cur, dtype=np.uint8)
    diff = (a != b).reshape(height, width, 4)
    rows = np.flatnonzero(diff.any(axis=(1, 2)))
    if rows.size == 0:
        return None
    cols = np.flatnonzero(diff.any(axis=(0, 2)))
    return int(cols[0]), int(rows[0]), int(cols[-1]) + 1, int(rows[-1]) + 1


def _scale_rect(rect: tuple[int, int, int, int], scale: float, out_w: int, out_h: int):
    x0, y0, x1, y1 = rect
    return (
        max(0, int(x0 * scale) - 1),
        max(0, int(y0 * scale) - 1),
        min(out_w, int(x1 * scale) + 2),
        min(out_h, int(y1 * scale) + 2),
    )


def _cursor_rect(pos: tuple[int, int], box: dict, out_w: int, out_h: int, scale: float):
    x = (pos[0] - box["left"]) * scale
    y = (pos[1] - box["top"]) * scale
    size = max(14.0, min(44.0, out_h * 0.030))
    return (int(x) - 2, int(y) - 2, int(x + size) + 3, int(y + size) + 3)


def _union(a, b):
    return (min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3]))


def _pad_clamp(rect, out_w: int, out_h: int):
    x0, y0, x1, y1 = rect
    x0 = max(0, (x0 // PATCH_PAD) * PATCH_PAD)
    y0 = max(0, (y0 // PATCH_PAD) * PATCH_PAD)
    x1 = min(out_w, ((x1 + PATCH_PAD - 1) // PATCH_PAD) * PATCH_PAD)
    y1 = min(out_h, ((y1 + PATCH_PAD - 1) // PATCH_PAD) * PATCH_PAD)
    return (x0, y0, max(x0 + 1, x1), max(y0 + 1, y1))


def _draw_cursor(img: Image.Image, box: dict, scale: float, pos: tuple[int, int]) -> None:
    x = (pos[0] - box["left"]) * scale
    y = (pos[1] - box["top"]) * scale
    if not (0 <= x < img.width and 0 <= y < img.height):
        return
    size = max(14.0, min(44.0, img.height * 0.030))
    k = size / 16.0
    pts = [(x + px * k, y + py * k) for px, py in _CURSOR]
    draw = ImageDraw.Draw(img)
    draw.polygon(pts, fill=(255, 255, 255), outline=(0, 0, 0), width=max(1, int(size / 14)))
