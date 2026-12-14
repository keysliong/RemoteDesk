"""Entry point for the RemoteDesk host agent."""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import signal
import subprocess
import sys
import urllib.request

from rdesk.config import APP_DIR, Settings
from rdesk.server import run_server
from rdesk.tunnel import Tunnel, find_cloudflared, find_ssh, tailscale_ip

BANNER = r"""
  ____                     _      ____            _
 |  _ \ ___ _ __ ___   ___ | | ___|  _ \  ___  ___| | __
 | |_) / _ \ '_ ` _ \ / _ \| |/ _ \ | | |/ _ \/ __| |/ /
 |  _ <  __/ | | | | | (_) | |  __/ |_| |  __/\__ \   <
 |_| \_\___|_| |_| |_|\___/|_|\___|____/ \___||___/_|\_\
"""

PID_FILE = APP_DIR / "agent.pid"


def say(text: str = "") -> None:
    print(text, flush=True)


def _setup_console() -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]
        except Exception:
            pass


def parse_args(argv: list[str]) -> argparse.Namespace:
    p = argparse.ArgumentParser(description="RemoteDesk host agent")
    p.add_argument("--port", type=int)
    p.add_argument("--bind")
    p.add_argument("--token")
    p.add_argument("--monitor", type=int, help="monitor index, 1 = primary")
    p.add_argument("--max-width", type=int)
    p.add_argument("--quality", type=int)
    p.add_argument("--fps", type=int)
    p.add_argument("--no-cursor", action="store_true")
    p.add_argument("--no-tunnel", action="store_true", help="do not publish a public address")
    p.add_argument("--tailscale", action="store_true",
                   help="listen on the Tailscale address only, no public tunnel")
    p.add_argument("--tunnel", choices=["auto", "lhr", "cloudflared", "ssh", "tunnelmole", "custom", "off"],
                   help="tunnel provider")
    p.add_argument("--tunnel-command", help="custom tunnel command, {port} is substituted")
    p.add_argument("--rotate-token", action="store_true", help="generate a new access token")
    p.add_argument("--no-takeover", action="store_true",
                   help="do not stop a previous instance that still holds the port")
    p.add_argument("-v", "--verbose", action="store_true")
    return p.parse_args(argv)


# --------------------------------------------------------------- port help
def _probe(host: str, port: int) -> str | None:
    """Name of the app answering on this address, or None."""
    try:
        with urllib.request.urlopen(f"http://{host}:{port}/", timeout=2.5) as resp:
            data = json.loads(resp.read().decode("utf-8", "replace"))
            return str(data.get("app", ""))
    except Exception:
        return None


def _run_console(args: list[str]) -> str:
    """Run a console tool, tolerating the OEM code page."""
    try:
        out = subprocess.run(
            args, capture_output=True, timeout=10,
        ).stdout
        return out.decode("utf-8", "replace") if out else ""
    except Exception:
        return ""


def _listening_pids(port: int) -> list[int]:
    pids: list[int] = []
    for line in _run_console(["netstat", "-ano", "-p", "TCP"]).splitlines():
        parts = line.split()
        if len(parts) >= 5 and parts[1].endswith(f":{port}") and parts[3].upper() == "LISTENING":
            try:
                pids.append(int(parts[4]))
            except ValueError:
                pass
    return pids


def _is_python(pid: int) -> bool:
    out = _run_console(["tasklist", "/FI", f"PID eq {pid}", "/FO", "CSV", "/NH"]).strip()
    return out.lower().startswith('"python')


def _stop_pid(pid: int) -> bool:
    try:
        kernel32 = __import__("ctypes").windll.kernel32
        PROCESS_TERMINATE = 0x0001
        handle = kernel32.OpenProcess(PROCESS_TERMINATE, False, pid)
        if not handle:
            return False
        ok = bool(kernel32.TerminateProcess(handle, 1))
        kernel32.CloseHandle(handle)
        return ok
    except Exception:
        try:
            os.kill(pid, signal.SIGTERM)
            return True
        except Exception:
            return False


async def _start_server(settings: Settings, allow_takeover: bool):
    """Start aiohttp, taking over from a previous agent on the same port."""
    try:
        return await run_server(settings)
    except OSError as exc:
        busy = getattr(exc, "winerror", None) == 10048 or exc.errno in (48, 98, 10048)
        if not busy:
            raise

    if _probe(settings.bind, settings.port) != "RemoteDesk host":
        say(f"  [!] Порт {settings.port} занят другим приложением.")
        say(f"      Запустите с другим портом:  python run.py --port {settings.port + 1}")
        say("      или закройте программу, которая его держит.")
        raise SystemExit(2)

    if not allow_takeover:
        say(f"  [i] RemoteDesk уже запущен на {settings.bind}:{settings.port}.")
        say("      Используйте то окно агента или запустите с другим --port.")
        raise SystemExit(0)

    pids: list[int] = []
    try:
        if PID_FILE.exists():
            pids.append(int(PID_FILE.read_text(encoding="utf-8").strip()))
    except Exception:
        pass
    pids += [p for p in _listening_pids(settings.port) if _is_python(p)]
    pids = list(dict.fromkeys(pids))

    if not pids:
        say(f"  [!] Порт {settings.port} занят, но остановить прошлый агент не удалось.")
        say("      Закройте старое окно агента и запустите снова.")
        raise SystemExit(2)

    say(f"  [i] RemoteDesk уже запущен — останавливаю прошлый экземпляр (PID {', '.join(map(str, pids))})")
    for pid in pids:
        _stop_pid(pid)

    for _ in range(40):
        await asyncio.sleep(0.2)
        try:
            return await run_server(settings)
        except OSError:
            continue

    say("  [!] Не удалось освободить порт — закройте прошлое окно агента вручную.")
    raise SystemExit(2)


async def async_main(args: argparse.Namespace) -> int:
    settings = Settings.load()
    if args.port:
        settings.port = args.port
    if args.bind:
        settings.bind = args.bind
    if args.token:
        settings.token = args.token
    if args.monitor is not None:
        settings.monitor = args.monitor
    if args.max_width:
        settings.max_width = args.max_width
    if args.quality:
        settings.quality = args.quality
    if args.fps:
        settings.fps = args.fps
    if args.no_cursor:
        settings.draw_cursor = False
    if args.tailscale:
        settings.bind = "tailscale"
        settings.use_tunnel = False
    if args.no_tunnel:
        settings.use_tunnel = False
    if args.tunnel:
        settings.tunnel_provider = args.tunnel
        settings.use_tunnel = args.tunnel != "off"
    if args.tunnel_command:
        settings.tunnel_command = args.tunnel_command.split()
        settings.tunnel_provider = "custom"
        settings.use_tunnel = True
    if args.rotate_token or not settings.token:
        settings.token = Settings().token
    settings.save()  # keeps "tailscale" as the stored preference

    if settings.bind == "tailscale":
        ip = tailscale_ip()
        if ip:
            settings.bind = ip
        else:
            say("  [!] Tailscale address not found - is Tailscale installed and logged in?")
            say("      falling back to localhost. Run: tailscale up")
            settings.bind = "127.0.0.1"

    say(BANNER)
    runner, server = await _start_server(settings, allow_takeover=not args.no_takeover)
    try:
        PID_FILE.parent.mkdir(parents=True, exist_ok=True)
        PID_FILE.write_text(str(os.getpid()), encoding="utf-8")
    except Exception:
        pass

    say(f"  host      : {os.environ.get('COMPUTERNAME', 'this pc')}")
    say(f"  listening : http://{settings.bind}:{settings.port}")
    say(f"  token     : {settings.token}")
    say()

    tunnel: Tunnel | None = None
    if settings.use_tunnel:
        def on_url(url: str) -> None:
            say()
            say("  " + "=" * 63)
            say(f"  ADDRESS : {url}")
            say(f"  TOKEN   : {settings.token}")
            say(f"  LINK    : {url}#{settings.token}")
            say("  " + "=" * 63)
            say("  Paste LINK into the Android app (address field). Ctrl+C to stop.")
            say()

        providers = settings.tunnel_provider
        if providers == "auto":
            notes = []
            if not find_cloudflared():
                notes.append("cloudflared not found -> ssh")
            if not find_ssh():
                notes.append("ssh not found -> cloudflared only")
            if notes:
                say("  [i] " + "; ".join(notes))
        tunnel = Tunnel(
            port=settings.port,
            provider=providers,
            command=settings.tunnel_command or None,
            on_url=on_url,
            log=lambda m: say(f"  [tunnel] {m}"),
        )
        tunnel.start()
        say("  waiting for a public address ...")
    else:
        say("  tunnel disabled - direct address below")
        if settings.bind not in ("127.0.0.1", "0.0.0.0"):
            link = f"http://{settings.bind}:{settings.port}#{settings.token}"
            say()
            say("  " + "=" * 63)
            say(f"  ADDRESS : http://{settings.bind}:{settings.port}")
            say(f"  TOKEN   : {settings.token}")
            say(f"  LINK    : {link}")
            say("  " + "=" * 63)
            say("  Paste LINK into the Android app. Ctrl+C to stop.")
            say()

    try:
        while True:
            await asyncio.sleep(3600)
    except (KeyboardInterrupt, asyncio.CancelledError):
        pass
    finally:
        say("\nshutting down ...")
        if tunnel:
            tunnel.stop()
        await runner.cleanup()
        try:
            if PID_FILE.exists() and PID_FILE.read_text(encoding="utf-8").strip() == str(os.getpid()):
                PID_FILE.unlink()
        except Exception:
            pass
    return 0


def main(argv: list[str] | None = None) -> int:
    _setup_console()
    args = parse_args(argv if argv is not None else sys.argv[1:])
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="  [%(levelname)s] %(message)s",
    )
    try:
        return asyncio.run(async_main(args))
    except KeyboardInterrupt:
        return 130
    except OSError as exc:
        say(f"\n  [!] {exc}")
        say("      Проверьте, что порт свободен, или укажите другой: --port <номер>")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
