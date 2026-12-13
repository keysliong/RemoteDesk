"""aiohttp server: websocket transport, auth, streaming loop, input dispatch."""

from __future__ import annotations

import asyncio
import collections
import hmac
import json
import logging
import socket
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from aiohttp import WSMsgType, web

from . import __version__, winapi
from .capture import Capturer
from .config import Settings
from .protocol import pack_frame

log = logging.getLogger("rdesk")

ALLOWED_CFG = {"monitor", "max_width", "quality", "fps", "fmt", "draw_cursor"}


class Client:
    def __init__(self, ws: web.WebSocketResponse, remote: str) -> None:
        self.ws = ws
        self.remote = remote
        self.queue: asyncio.Queue[bytes | None] = asyncio.Queue(maxsize=2)
        self.cfg: dict[str, Any] = {}
        self.needs_full = True
        self.bytes_sent = 0
        self.frames_sent = 0
        self.msg_count = 0
        self.msg_window = time.monotonic()
        self.abusive = False

    def offer(self, frame: bytes) -> None:
        if self.queue.full():
            try:
                self.queue.get_nowait()
            except asyncio.QueueEmpty:
                pass
        try:
            self.queue.put_nowait(frame)
        except asyncio.QueueFull:
            pass


class HostServer:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.clients: dict[int, Client] = {}
        self.monitors: list[dict] = []
        self._next_id = 1
        self._capture_pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="capture")
        self._input_pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="input")
        self._capturer: Capturer | None = None
        self._auth_failures = collections.deque(maxlen=200)
        self._blocked_until = 0.0
        self._stream_task: asyncio.Task | None = None
        self._stats_task: asyncio.Task | None = None
        self._last_error = ""

    # ------------------------------------------------------------ capture
    def _ensure_capturer(self) -> Capturer:
        if self._capturer is None:
            self._capturer = Capturer()
        return self._capturer

    async def _monitors(self) -> list[dict]:
        loop = asyncio.get_running_loop()
        mons = await loop.run_in_executor(self._capture_pool, lambda: self._ensure_capturer().monitors())
        self.monitors = mons
        return mons

    # -------------------------------------------------------------- auth
    def _authorised(self, request: web.Request) -> bool:
        now = time.monotonic()
        if now < self._blocked_until:
            return False
        supplied = ""
        header = request.headers.get("Authorization", "")
        if header.lower().startswith("bearer "):
            supplied = header[7:].strip()
        if not supplied:
            supplied = request.query.get("t", "")
        ok = bool(supplied) and hmac.compare_digest(supplied, self.settings.token)
        if not ok:
            self._auth_failures.append(now)
            recent = [t for t in self._auth_failures if now - t < 60]
            if len(recent) >= 12:
                self._blocked_until = now + 90
                log.warning("too many failed auth attempts - new connections blocked for 90s")
        else:
            self._auth_failures.clear()
        return ok

    # ------------------------------------------------------------- routes
    def build_app(self) -> web.Application:
        app = web.Application()
        app.router.add_get("/", self.handle_index)
        app.router.add_get("/health", self.handle_health)
        app.router.add_get("/ws", self.handle_ws)
        return app

    async def handle_index(self, request: web.Request) -> web.Response:
        body = {
            "app": "RemoteDesk host",
            "version": __version__,
            "clients": len(self.clients),
            "monitors": self.monitors,
        }
        return web.json_response(body)

    async def handle_health(self, request: web.Request) -> web.Response:
        return web.Response(text="ok")

    # ---------------------------------------------------------- websocket
    async def handle_ws(self, request: web.Request) -> web.StreamResponse:
        if request.headers.get("Upgrade", "").lower() != "websocket":
            return web.Response(status=400, text="websocket only")
        if not self._authorised(request):
            await asyncio.sleep(0.4)
            return web.Response(status=401, text="unauthorised")

        ws = web.WebSocketResponse(heartbeat=25, max_msg_size=1 << 20, compress=False)
        await ws.prepare(request)

        client = Client(ws, request.remote or "?")
        client.cfg = {
            "monitor": self.settings.monitor,
            "max_width": self.settings.max_width,
            "quality": self.settings.quality,
            "fps": self.settings.fps,
            "fmt": self.settings.image_format,            "draw_cursor": self.settings.draw_cursor,
        }
        cid = self._next_id
        self._next_id += 1
        self.clients[cid] = client
        log.info("client #%s connected from %s (%s total)", cid, client.remote, len(self.clients))

        if not self.monitors:
            await self._monitors()
        if self._stream_task is None or self._stream_task.done():
            self._stream_task = asyncio.create_task(self._stream_loop())
        if self._stats_task is None or self._stats_task.done():
            self._stats_task = asyncio.create_task(self._stats_loop())

        sender = asyncio.create_task(self._sender(client))
        await self._send_json(
            client,
            {
                "t": "hello",
                "version": __version__,
                "host": socket.gethostname(),
                "monitors": self.monitors,
                "cfg": client.cfg,
                "cursor_tracking": True,
            },
        )
        try:
            async for msg in ws:
                if msg.type == WSMsgType.TEXT:
                    await self._on_message(client, msg.data)
                elif msg.type == WSMsgType.BINARY:
                    pass
                elif msg.type in (WSMsgType.ERROR, WSMsgType.CLOSE, WSMsgType.CLOSED):
                    break
        except Exception as exc:  # noqa: BLE001
            log.debug("ws loop ended: %s", exc)
        finally:
            sender.cancel()
            self.clients.pop(cid, None)
            client.offer(None)  # type: ignore[arg-type]
            log.info("client #%s disconnected (%s left)", cid, len(self.clients))
        return ws

    async def _send_json(self, client: Client, payload: dict) -> None:
        try:
            await client.ws.send_str(json.dumps(payload, separators=(",", ":")))
        except Exception:
            pass

    # ----------------------------------------------------------- messages
    async def _on_message(self, client: Client, raw: str) -> None:
        now = time.monotonic()
        client.msg_count += 1
        if now - client.msg_window >= 1.0:
            if client.msg_count > 400:
                client.abusive = True
            client.msg_count = 0
            client.msg_window = now
        if client.abusive:
            return
        try:
            msg = json.loads(raw)
        except Exception:
            return
        kind = msg.get("t")

        if kind == "mouse":
            self._handle_mouse(client, msg)
        elif kind == "key":
            self._handle_key(client, msg)
        elif kind == "text":
            value = str(msg.get("value", ""))[:4000]
            if value:
                await self._in_input(winapi.type_text, value)
        elif kind == "cfg":
            for key in ALLOWED_CFG:
                if key in msg:
                    client.cfg[key] = msg[key]
            client.cfg["fps"] = max(1, min(60, int(client.cfg.get("fps", 25))))
            client.cfg["max_width"] = max(320, min(3840, int(client.cfg.get("max_width", 1280))))
            client.cfg["quality"] = max(10, min(95, int(client.cfg.get("quality", 60))))
            client.needs_full = True
            await self._send_json(client, {"t": "cfg", "cfg": client.cfg})
        elif kind == "clip":
            await self._handle_clip(client, msg)
        elif kind == "refresh":
            client.needs_full = True
        elif kind == "monitors":
            await self._send_json(client, {"t": "monitors", "monitors": await self._monitors()})

    def _monitor_box(self, index: int) -> dict:
        if not self.monitors:
            return {"left": 0, "top": 0, "width": 1920, "height": 1080}
        for mon in self.monitors:
            if mon["index"] == index and index != 0:
                return mon
        return self.monitors[1] if len(self.monitors) > 1 else self.monitors[0]

    def _handle_mouse(self, client: Client, msg: dict) -> None:
        action = msg.get("action", "move")
        box = self._monitor_box(int(client.cfg.get("monitor", 1)))
        if "x" in msg and "y" in msg and action in ("move", "down", "up", "click", "dblclick"):
            nx = max(0.0, min(1.0, float(msg["x"])))
            ny = max(0.0, min(1.0, float(msg["y"])))
            abs_x = int(box["left"] + nx * (box["width"] - 1))
            abs_y = int(box["top"] + ny * (box["height"] - 1))
            winapi.mouse_move(abs_x, abs_y)
        button = str(msg.get("button", "left")).lower()
        if action == "down":
            winapi.mouse_button(button, True)
        elif action == "up":
            winapi.mouse_button(button, False)
        elif action == "click":
            winapi.mouse_click(button)
        elif action == "dblclick":
            winapi.mouse_click(button)
            time.sleep(0.03)
            winapi.mouse_click(button)
        elif action == "wheel":
            delta = int(msg.get("dy", 0))
            if delta:
                winapi.mouse_wheel(max(-1200, min(1200, delta)))
        elif action == "hwheel":
            delta = int(msg.get("dx", 0))
            if delta:
                winapi.mouse_wheel(max(-1200, min(1200, delta)), horizontal=True)

    def _handle_key(self, client: Client, msg: dict) -> None:
        name = str(msg.get("name", ""))
        action = msg.get("action", "press")
        mods = [str(m) for m in msg.get("mods", []) if m]
        for mod in mods:
            winapi.key_event(mod, True)
        try:
            if action == "down":
                winapi.key_event(name, True)
            elif action == "up":
                winapi.key_event(name, False)
            else:
                winapi.key_press(name)
        finally:
            for mod in reversed(mods):
                winapi.key_event(mod, False)

    async def _handle_clip(self, client: Client, msg: dict) -> None:
        action = msg.get("action", "get")
        if action == "set":
            text = str(msg.get("text", ""))[:200000]
            await self._in_input(winapi.set_clipboard_text, text)
        else:
            text = await self._in_input(winapi.get_clipboard_text)
            await self._send_json(client, {"t": "clip", "text": text or ""})

    async def _in_input(self, fn, *args):
        loop = asyncio.get_running_loop()
        return await loop.run_in_executor(self._input_pool, fn, *args)

    # ------------------------------------------------------------- streaming
    async def _stream_loop(self) -> None:
        loop = asyncio.get_running_loop()
        idle_ticks = 0
        while True:
            if not self.clients:
                await asyncio.sleep(0.15)
                continue
            if self._capturer is None:
                self._capturer = Capturer()
            started = time.perf_counter()

            groups: dict[tuple, list[Client]] = {}
            for client in list(self.clients.values()):
                key = (
                    int(client.cfg.get("monitor", 1)),
                    int(client.cfg.get("max_width", 1280)),
                    int(client.cfg.get("quality", 60)),
                    str(client.cfg.get("fmt", "jpeg")),
                    bool(client.cfg.get("draw_cursor", True)),
                )
                groups.setdefault(key, []).append(client)

            min_fps = 25
            produced = False
            for key, members in groups.items():
                mon, max_width, quality, fmt, cursor = key
                if any(c.needs_full for c in members):
                    # force one fresh frame for reconnecting clients
                    await loop.run_in_executor(self._capture_pool, self._capturer.invalidate)
                try:
                    frame = await loop.run_in_executor(
                        self._capture_pool,
                        lambda: self._capturer.grab(  # type: ignore[union-attr]
                            monitor=mon,
                            max_width=max_width,
                            quality=quality,
                            fmt=fmt,
                            draw_cursor=cursor,
                        ),
                    )
                except Exception as exc:  # noqa: BLE001
                    self._last_error = str(exc)
                    log.debug("capture error: %s", exc)
                    await asyncio.sleep(0.2)
                    continue
                if frame is None:
                    continue
                produced = True
                header = {
                    "w": frame.w,
                    "h": frame.h,
                    "x": frame.x,
                    "y": frame.y,
                    "sw": frame.sw,
                    "sh": frame.sh,
                    "fmt": frame.fmt,
                    "mon": mon,
                    "ts": int(time.time() * 1000),
                    "cap_ms": round(frame.capture_ms, 1),
                    "enc_ms": round(frame.encode_ms, 1),
                }
                packed = pack_frame(header, frame.payload)
                for client in members:
                    client.needs_full = False
                    client.offer(packed)
                    min_fps = min(min_fps, int(client.cfg.get("fps", 25)))

            idle_ticks = 0 if produced else idle_ticks + 1
            # Poll slowly while the desktop is static to keep the CPU cool.
            target_fps = min_fps if idle_ticks < 30 else min(10, min_fps)
            elapsed = time.perf_counter() - started
            await asyncio.sleep(max(0.0, 1.0 / max(1, target_fps) - elapsed))

    async def _sender(self, client: Client) -> None:
        try:
            while True:
                item = await client.queue.get()
                if item is None:
                    break
                await client.ws.send_bytes(item)
                client.bytes_sent += len(item)
                client.frames_sent += 1
        except (asyncio.CancelledError, Exception):
            pass

    async def _stats_loop(self) -> None:
        prev: dict[int, tuple[float, int, int]] = {}
        while True:
            await asyncio.sleep(1.0)
            now = time.monotonic()
            for cid, client in list(self.clients.items()):
                p = prev.get(cid)
                if p:
                    dt = max(0.001, now - p[0])
                    fps = (client.frames_sent - p[1]) / dt
                    kbps = (client.bytes_sent - p[2]) / dt / 1024.0
                else:
                    fps = kbps = 0.0
                prev[cid] = (now, client.frames_sent, client.bytes_sent)
                await self._send_json(
                    client,
                    {
                        "t": "stats",
                        "fps": round(fps, 1),
                        "kbps": round(kbps, 1),
                        "clients": len(self.clients),
                        "error": self._last_error,
                    },
                )
            for cid in list(prev):
                if cid not in self.clients:
                    prev.pop(cid, None)


async def run_server(settings: Settings) -> tuple[web.AppRunner, HostServer]:
    server = HostServer(settings)
    app = server.build_app()
    runner = web.AppRunner(app, access_log=None)
    await runner.setup()
    site = web.TCPSite(runner, settings.bind, settings.port)
    await site.start()
    return runner, server
