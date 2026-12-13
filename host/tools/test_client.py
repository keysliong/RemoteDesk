"""Small diagnostics client: pull frames from the host agent and save them.

Usage:
    python tools/test_client.py --url http://127.0.0.1:8099 --token <TOKEN>
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from rdesk.protocol import unpack_frame  # noqa: E402

try:
    from websockets.asyncio.client import connect
except Exception:  # older websockets
    from websockets import connect  # type: ignore


def ws_url(base: str) -> str:
    base = base.rstrip("/")
    if base.startswith("http://"):
        base = "ws://" + base[7:]
    elif base.startswith("https://"):
        base = "wss://" + base[8:]
    elif not base.startswith(("ws://", "wss://")):
        base = "ws://" + base
    return base + "/ws"


async def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default="http://127.0.0.1:8099")
    ap.add_argument("--token", required=True)
    ap.add_argument("--seconds", type=float, default=5.0)
    ap.add_argument("--out", default="frame")
    ap.add_argument("--move", action="store_true", help="wiggle the mouse")
    args = ap.parse_args()

    url = ws_url(args.url) + "?t=" + args.token
    frames = 0
    total_bytes = 0
    first_header = None
    start = time.monotonic()

    async with connect(url, max_size=16 * 1024 * 1024) as ws:
        deadline = start + args.seconds
        wiggled = False
        while time.monotonic() < deadline:
            try:
                msg = await asyncio.wait_for(ws.recv(), timeout=2.0)
            except asyncio.TimeoutError:
                print("timeout waiting for data")
                break
            if isinstance(msg, bytes):
                header, payload = unpack_frame(msg)
                frames += 1
                total_bytes += len(payload)
                patches = (header.get("x", 0) != 0 or header.get("y", 0) != 0
                           or header.get("w") != header.get("sw") or header.get("h") != header.get("sh"))
                if first_header is None:
                    first_header = header
                    ext = "webp" if header["fmt"] == "webp" else "jpg"
                    path = Path(f"{args.out}.{ext}")
                    path.write_bytes(payload)
                    print(f"hello header: {json.dumps(header)}")
                    print(f"saved first frame -> {path} ({len(payload)} bytes)")
                elif frames % 10 == 0:
                    kind = "patch" if patches else "full"
                    print(f"  #{frames} {kind} {header['w']}x{header['h']}@{header['x']},{header['y']} "
                          f"{len(payload)}B cap={header['cap_ms']}ms enc={header['enc_ms']}ms")
            else:
                data = json.loads(msg)
                if data.get("t") == "hello":
                    print("hello:", json.dumps({k: data[k] for k in ("host", "version", "monitors")}))
                elif data.get("t") == "stats":
                    print(f"stats: {data}")
                if args.move and not wiggled and data.get("t") == "hello":
                    wiggled = True
                    for i in range(10):
                        await ws.send(json.dumps({"t": "mouse", "x": 0.3 + i * 0.03, "y": 0.4, "action": "move"}))
                        await asyncio.sleep(0.05)
                    await ws.send(json.dumps({"t": "mouse", "x": 0.5, "y": 0.5, "action": "click"}))

    elapsed = max(1e-6, time.monotonic() - start)
    print(f"\nframes={frames} in {elapsed:.1f}s -> {frames / elapsed:.1f} fps, {total_bytes / elapsed / 1024:.0f} KB/s")
    return 0 if frames else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
