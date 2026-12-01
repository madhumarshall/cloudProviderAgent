"""Image helpers: load/encode screenshots for vision models, clipboard capture, and an optional local OCR fallback.

Images are referenced by path in the session history (``"images": [path, ...]`` on a user message) and encoded only when
a request is sent, so session files stay small. Only the most recent image-bearing message is sent to the model on later
iterations; older ones are replaced by a short text note to save tokens.
"""

from __future__ import annotations

import base64
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

IMAGE_EXTS = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".gif": "image/gif", ".webp": "image/webp"}
MAX_IMAGE_BYTES = 5 * 1024 * 1024
VISION_RE = re.compile(r"(gpt-4o|gpt-4\.1|gpt-4-turbo|gpt-5|^o[134]|vision|llava|[-_.]vl\b|qwen.*vl|gemma-?3|pixtral|minicpm|moondream|gemini|claude|llama-?4|kimi-k2\.5|mistral-(small|medium)-3)", re.I)


def is_image_path(p: str | Path) -> bool:
    return Path(p).suffix.lower() in IMAGE_EXTS


def model_supports_vision(model: str) -> bool:
    """Heuristic from the model name (providers do not all expose this); unknown models are treated as text-only."""
    return bool(VISION_RE.search(model or ""))


def load_image(path: str | Path) -> tuple[str, str]:
    """Return ``(mime, base64)``. Raises ValueError with a user-facing message for bad files."""
    p = Path(path)
    if not p.is_file():
        raise ValueError(f"Image not found: {p}")
    mime = IMAGE_EXTS.get(p.suffix.lower())
    if not mime:
        raise ValueError(f"Unsupported image type '{p.suffix}'. Use png, jpg, gif or webp.")
    data = p.read_bytes()
    if len(data) > MAX_IMAGE_BYTES:
        raise ValueError(f"Image is {len(data) // 1024} KB; the limit is {MAX_IMAGE_BYTES // 1024} KB. Crop or resize it.")
    return mime, base64.b64encode(data).decode("ascii")


def active_image_index(messages: list[dict[str, Any]]) -> int:
    """Index of the last user message carrying images (the only one whose images are sent), or -1."""
    for i in range(len(messages) - 1, -1, -1):
        if messages[i].get("role") == "user" and messages[i].get("images"):
            return i
    return -1


def user_parts(messages: list[dict[str, Any]], i: int) -> tuple[str, list[tuple[str, str]], list[str]]:
    """Text, encoded images and warnings for user message ``i``."""
    m = messages[i]
    text, warnings = m["content"], []
    paths = m.get("images") or []
    if not paths:
        return text, [], warnings
    if i != active_image_index(messages):
        return text + f"\n[{len(paths)} earlier image(s) omitted to save tokens]", [], warnings
    images: list[tuple[str, str]] = []
    for p in paths:
        try:
            images.append(load_image(p))
        except ValueError as exc:
            warnings.append(str(exc))
            text += f"\n[image unavailable: {Path(p).name}]"
    return text, images, warnings


def ocr_image(path: str | Path) -> str | None:
    """Text from an image via the local Tesseract program, or None if it is not installed (free, offline)."""
    exe = shutil.which("tesseract")
    if not exe:
        return None
    try:
        out = subprocess.run([exe, str(path), "stdout"], capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return out.stdout.strip() or None


def save_clipboard_image(dest_dir: Path) -> Path | None:
    """Save an image from the Windows clipboard (e.g. a Snipping Tool screenshot) to ``dest_dir``; None if there is none."""
    if sys.platform != "win32":
        return None
    dest_dir.mkdir(parents=True, exist_ok=True)
    out = dest_dir / f"paste-{time.strftime('%Y%m%d-%H%M%S')}.png"
    script = ("Add-Type -AssemblyName System.Windows.Forms; Add-Type -AssemblyName System.Drawing; "
              "$i=[System.Windows.Forms.Clipboard]::GetImage(); if($i -eq $null){exit 3}; "
              f"$i.Save('{out}',[System.Drawing.Imaging.ImageFormat]::Png)")
    exe = shutil.which("powershell") or shutil.which("pwsh")
    if not exe:
        return None
    try:
        r = subprocess.run([exe, "-NoProfile", "-STA", "-Command", script], capture_output=True, timeout=20)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return out if r.returncode == 0 and out.is_file() else None
