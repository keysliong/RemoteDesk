"""Persistent configuration for the host agent."""

from __future__ import annotations

import json
import os
import secrets
from dataclasses import asdict, dataclass, field
from pathlib import Path

APP_DIR = Path(os.environ.get("APPDATA") or Path.home()) / "RemoteDesk"
CONFIG_PATH = APP_DIR / "config.json"


def _default_token() -> str:
    # 32 bytes -> 43 chars urlsafe, plenty for a bearer secret.
    return secrets.token_urlsafe(32)


@dataclass
class Settings:
    port: int = 8099
    bind: str = "127.0.0.1"
    token: str = field(default_factory=_default_token)

    # stream defaults (client may override)
    max_width: int = 1280
    quality: int = 60
    fps: int = 25
    monitor: int = 1
    draw_cursor: bool = True
    image_format: str = "jpeg"

    # public access
    use_tunnel: bool = True
    tunnel_provider: str = "auto"  # auto | cloudflared | ssh | custom | off
    tunnel_command: list[str] = field(default_factory=list)

    def save(self) -> None:
        APP_DIR.mkdir(parents=True, exist_ok=True)
        CONFIG_PATH.write_text(
            json.dumps(asdict(self), indent=2, ensure_ascii=False), encoding="utf-8"
        )

    @classmethod
    def load(cls, path: Path = CONFIG_PATH) -> "Settings":
        if not path.exists():
            s = cls()
            s.save()
            return s
        try:
            raw = json.loads(path.read_text(encoding="utf-8-sig"))
        except Exception:
            return cls()
        known = {f for f in cls.__dataclass_fields__}
        return cls(**{k: v for k, v in raw.items() if k in known})
