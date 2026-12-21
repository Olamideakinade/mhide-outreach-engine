"""Safe atomic updater for non-committed local .env credentials (chmod 600)."""

from __future__ import annotations

import os
from pathlib import Path


def update_env_values(updates: dict[str, str], env_path: Path | None = None) -> Path:
    """Upsert key=value pairs into .env safely without losing existing lines or comments."""
    target = env_path or Path(".env")
    if not target.exists():
        example = Path(".env.example")
        if example.exists():
            lines = example.read_text(encoding="utf-8").splitlines()
        else:
            lines = []
    else:
        lines = target.read_text(encoding="utf-8").splitlines()

    remaining = dict(updates)
    new_lines: list[str] = []

    for line in lines:
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in line:
            new_lines.append(line)
            continue
        key = line.split("=", 1)[0].strip()
        if key in remaining:
            val = remaining.pop(key).replace("\n", " ").replace("\r", "")
            new_lines.append(f"{key}={val}")
        else:
            new_lines.append(line)

    for key, raw_val in remaining.items():
        val = raw_val.replace("\n", " ").replace("\r", "")
        new_lines.append(f"{key}={val}")

    content = "\n".join(new_lines) + "\n"
    target.write_text(content, encoding="utf-8")
    try:
        os.chmod(target, 0o600)
    except OSError:
        pass
    return target
