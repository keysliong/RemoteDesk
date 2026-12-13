"""Public access for the host agent - free tunnels, no account required.

Providers (order used by ``provider="auto"``):

* ``lhr``        - localhost.run over SSH (`https://*.lhr.life`). Needs only the
  OpenSSH client that ships with Windows; the public address is read from the
  service's terminal UI, which is why a pty (pywinpty) is used.
* ``cloudflared``- Cloudflare quick tunnel (`https://*.trycloudflare.com`).
  Best throughput, needs cloudflared.exe and reachable cloudflare API.
* ``ssh``        - serveo.net reverse SSH tunnel (`https://*.serveousercontent.com`).

All of them are free and account-less, and all proxy websockets. None of them is
guaranteed: the agent rotates between providers and keeps retrying.
"""

from __future__ import annotations

import os
import queue
import re
import shutil
import subprocess
import threading
import time
from pathlib import Path

URL_RE = re.compile(
    r"https://[a-zA-Z0-9][a-zA-Z0-9\-.]*\.(?:trycloudflare\.com|serveousercontent\.com|"
    r"lhr\.life|pinggy\.link|ngrok-free\.app|ngrok\.io|loca\.lt|tunnelmole\.net)"
)

# Hosts that appear in logs but are not tunnels.
_NOT_TUNNELS = {
    "api.trycloudflare.com",
    "admin.localhost.run",
    "localhost.run",
    "console.serveo.net",
    "serveo.net",
    "dashboard.ngrok.com",
    "api.ngrok.com",
    "pinggy.io",
    "docs.localhost.run",
}


def parse_tunnel_url(text: str) -> str | None:
    for match in URL_RE.finditer(text):
        url = match.group(0).rstrip(".,);'\"")
        host = url[8:].split("/")[0].lower()
        if host in _NOT_TUNNELS or host.startswith(("api.", "admin.", "docs.")):
            continue
        if host.count(".") < 2:
            continue
        return url
    return None


CREATE_NO_WINDOW = 0x08000000
PROVIDERS = ("lhr", "cloudflared", "ssh")


def find_cloudflared() -> str | None:
    here = Path(__file__).resolve().parent
    for candidate in (
        here.parent / "tools" / "cloudflared.exe",
        here.parent.parent / "tools" / "cloudflared.exe",
    ):
        if candidate.is_file():
            return str(candidate)
    return shutil.which("cloudflared")


def find_ssh() -> str | None:
    found = shutil.which("ssh")
    if found:
        return found
    for candidate in (
        r"C:\Windows\System32\OpenSSH\ssh.exe",
        r"C:\Program Files\OpenSSH\ssh.exe",
    ):
        if Path(candidate).is_file():
            return candidate
    return None


def find_npx() -> str | None:
    return shutil.which("npx") or shutil.which("npx.cmd")


def find_tailscale() -> str | None:
    found = shutil.which("tailscale")
    if found:
        return found
    for candidate in (
        r"C:\Program Files\Tailscale\tailscale.exe",
        r"C:\Program Files (x86)\Tailscale\tailscale.exe",
    ):
        if Path(candidate).is_file():
            return candidate
    return None


def tailscale_ip(timeout: float = 8.0) -> str | None:
    """First IPv4 address of this machine inside the tailnet."""
    exe = find_tailscale()
    if not exe:
        return None
    try:
        out = subprocess.run(
            [exe, "ip", "-4"], capture_output=True, text=True, timeout=timeout,
            creationflags=CREATE_NO_WINDOW,
        )
        for line in (out.stdout or "").splitlines():
            ip = line.strip()
            if ip and ip.count(".") == 3:
                return ip
    except Exception:
        return None
    return None


class Tunnel:
    """Keeps a public URL alive, rotating between providers when one fails."""

    def __init__(
        self,
        port: int,
        provider: str = "auto",
        command: list[str] | None = None,
        on_url=None,
        log=None,
    ) -> None:
        self.port = port
        self.provider = provider
        self.command = command
        self.on_url = on_url or (lambda url: None)
        self.log = log or (lambda msg: None)
        self.url: str | None = None
        self._proc: subprocess.Popen | None = None
        self._pty = None
        self._thread: threading.Thread | None = None
        self._watchdog: threading.Thread | None = None
        self._stop = threading.Event()
        self._unhealthy = 0

    # -- lifecycle --------------------------------------------------------
    def start(self) -> None:
        self._thread = threading.Thread(target=self._run, name="tunnel", daemon=True)
        self._thread.start()
        self._watchdog = threading.Thread(target=self._watch, name="tunnel-watch", daemon=True)
        self._watchdog.start()

    def stop(self) -> None:
        self._stop.set()
        self._kill()

    def _watch(self) -> None:
        """Restart the tunnel when the public address stops answering."""
        import urllib.request

        while not self._stop.wait(25):
            url = self.url
            if not url:
                continue
            try:
                req = urllib.request.Request(url + "/health", headers={"User-Agent": "RemoteDesk-Android"})
                with urllib.request.urlopen(req, timeout=12) as resp:
                    ok = resp.status == 200
            except Exception:
                ok = False
            if ok:
                self._unhealthy = 0
                continue
            self._unhealthy += 1
            if self._unhealthy < 3:
                continue
            self._unhealthy = 0
            self.log("public address stopped answering, restarting tunnel")
            self.url = None
            self._kill()

    def _kill(self) -> None:
        proc = self._proc
        if proc and proc.poll() is None:
            try:
                proc.terminate()
            except Exception:
                pass
        pty = self._pty
        if pty is not None:
            try:
                pty.terminate(force=True)
            except Exception:
                pass

    # -- providers --------------------------------------------------------
    def _providers(self) -> list[str]:
        if self.command and self.provider in ("auto", "custom"):
            return ["custom"]
        if self.provider == "auto":
            return list(PROVIDERS)
        return [self.provider]

    def _command(self, provider: str) -> list[str] | None:
        if provider == "custom":
            if not self.command:
                return None
            return [part.replace("{port}", str(self.port)) for part in self.command]
        if provider == "cloudflared":
            binary = find_cloudflared()
            if not binary:
                return None
            return [binary, "tunnel", "--no-autoupdate", "--url", f"http://127.0.0.1:{self.port}"]
        if provider == "ssh":
            ssh = find_ssh()
            if not ssh:
                return None
            return [
                ssh,
                "-R",
                f"80:127.0.0.1:{self.port}",
                "-o",
                "StrictHostKeyChecking=no",
                "-o",
                "UserKnownHostsFile=NUL",
                "-o",
                "ServerAliveInterval=30",
                "-o",
                "ServerAliveCountMax=3",
                "-o",
                "ExitOnForwardFailure=yes",
                "-o",
                "BatchMode=yes",
                "serveo.net",
            ]
        if provider == "tunnelmole":
            npx = find_npx()
            if not npx:
                return None
            return [npx, "-y", "tunnelmole", str(self.port)]
        return None

    # -- main loop --------------------------------------------------------
    def _run(self) -> None:
        candidates = self._providers()
        index = 0
        failures = 0
        while not self._stop.is_set():
            if index >= len(candidates):
                self.log("all tunnel providers failed, retrying in 30s")
                self._stop.wait(30)
                index = 0
                failures = 0
                continue
            provider = candidates[index]
            got_url = self._run_lhr() if provider == "lhr" else self._run_provider(provider)
            if self._stop.is_set():
                return
            if got_url:
                failures = 0
                self.log(f"{provider} tunnel dropped, reconnecting")
                self._stop.wait(3)
            else:
                failures += 1
                if failures >= 2:
                    index += 1
                    failures = 0
                    if index < len(candidates):
                        self.log(f"{provider} unavailable, switching to {candidates[index]}")
                self._stop.wait(1)

    def _announce(self, url: str) -> bool:
        if url and url != self.url:
            self.url = url
            self.on_url(url)
            return True
        return bool(url)

    # -- localhost.run through a pty -------------------------------------
    def _run_lhr(self) -> bool:
        ssh = find_ssh()
        if not ssh:
            self.log("lhr: ssh client not found")
            return False
        try:
            from winpty import PtyProcess
        except Exception:
            self.log("lhr: pywinpty is not installed (pip install pywinpty)")
            return False

        # pywinpty (ConPTY) cannot start a quoted executable path, and the
        # Windows OpenSSH path has no spaces, so pass it unquoted.
        ssh_path = ssh if " " not in ssh else "ssh"
        cmd = (
            f"{ssh_path} -tt -R 80:127.0.0.1:{self.port} "
            "-o StrictHostKeyChecking=no -o UserKnownHostsFile=NUL "
            "-o ServerAliveInterval=30 -o ConnectTimeout=20 -o BatchMode=yes "
            "nokey@localhost.run"
        )
        self.log("starting localhost.run tunnel ...")
        try:
            pty = PtyProcess.spawn(cmd, dimensions=(40, 140))
        except Exception as exc:
            self.log(f"lhr: cannot start ssh ({exc})")
            return False
        self._pty = pty

        lines: queue.Queue[str] = queue.Queue()
        state = {"eof": False}

        def reader() -> None:
            while True:
                try:
                    chunk = pty.read(65536)
                except EOFError:
                    state["eof"] = True
                    break
                except Exception:
                    state["eof"] = True
                    break
                if not chunk:
                    break
                lines.put(chunk)

        threading.Thread(target=reader, daemon=True).start()

        got_url = False
        buf = ""
        deadline = time.monotonic() + 60
        while not self._stop.is_set():
            try:
                chunk = lines.get(timeout=0.4)
                buf = (buf + chunk)[-30000:]
                if not got_url:
                    found = parse_tunnel_url(buf)
                    if found:
                        got_url = self._announce(found)
            except queue.Empty:
                pass
            if state["eof"]:
                break
            if not got_url and time.monotonic() > deadline:
                self.log("lhr: no public address received")
                break

        self._kill()
        self._pty = None
        return got_url

    # -- subprocess providers --------------------------------------------
    def _run_provider(self, provider: str) -> bool:
        cmd = self._command(provider)
        if not cmd:
            self.log(f"{provider}: not installed or not available")
            return False

        env = dict(os.environ)
        env["TERM"] = "dumb"  # keep server banners plain text

        self.log(f"starting {provider} tunnel ...")
        try:
            self._proc = subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                stdin=subprocess.DEVNULL,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
                env=env,
                creationflags=CREATE_NO_WINDOW,
            )
        except Exception as exc:
            self.log(f"{provider}: failed to start ({exc})")
            return False

        lines: queue.Queue[str] = queue.Queue()
        tail: list[str] = []

        def reader(pipe) -> None:
            for line in pipe:
                lines.put(line)

        read_thread = threading.Thread(target=reader, args=(self._proc.stdout,), daemon=True)
        read_thread.start()

        got_url = False
        deadline = time.monotonic() + 40

        def handle(text_in: str) -> None:
            nonlocal got_url
            text = text_in.strip()
            if not text:
                return
            tail.append(text)
            del tail[:-8]
            found = parse_tunnel_url(text)
            if found and not got_url:
                got_url = self._announce(found)
            elif not got_url:
                self.log(f"{provider}: {text[:180]}")

        while not self._stop.is_set():
            try:
                handle(lines.get(timeout=0.5))
            except queue.Empty:
                pass
            if self._proc.poll() is not None:
                read_thread.join(3.0)
                while True:
                    try:
                        handle(lines.get_nowait())
                    except queue.Empty:
                        break
                break
            if not got_url and time.monotonic() > deadline:
                self.log(f"{provider}: no public address received")
                break

        self._kill()
        try:
            self._proc.wait(timeout=5)
        except Exception:
            pass
        if not got_url and tail:
            self.log(f"{provider}: last output: {tail[-1][:180]}")
        return got_url
