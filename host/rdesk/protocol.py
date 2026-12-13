"""Binary frame framing shared with the Android client.

binary message layout:
    [0:4]  uint32 big endian - length of the JSON header
    [4:4+n] utf-8 JSON header
    [4+n:]  encoded image bytes (webp or jpeg)
"""

from __future__ import annotations

import json
import struct
from typing import Any

HEADER_LEN = 4


def pack_frame(header: dict[str, Any], payload: bytes) -> bytes:
    raw = json.dumps(header, separators=(",", ":")).encode("utf-8")
    return struct.pack(">I", len(raw)) + raw + payload


def unpack_frame(data: bytes) -> tuple[dict[str, Any], bytes]:
    if len(data) < HEADER_LEN:
        raise ValueError("frame too short")
    (size,) = struct.unpack(">I", data[:HEADER_LEN])
    end = HEADER_LEN + size
    if end > len(data):
        raise ValueError("bad header length")
    header = json.loads(data[HEADER_LEN:end].decode("utf-8"))
    return header, data[end:]
