"""Environment configuration loader for Project Echo."""

from __future__ import annotations

import os
from pathlib import Path


BASE_DIR = Path(__file__).resolve().parent.parent
ENV_PATH = BASE_DIR / ".env"


def load_env_file(env_path: Path = ENV_PATH) -> None:
    """Load key=value pairs from .env into os.environ without exposing secret values."""
    if not env_path.exists():
        return
    try:
        for raw_line in env_path.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, val = line.split("=", 1)
            key = key.strip()
            val = val.strip().strip('"').strip("'")
            if key and key not in os.environ:
                os.environ[key] = val
    except OSError:
        pass


load_env_file()


def get_adaption_settings() -> dict[str, str]:
    """Return Adaption API settings loaded from environment / .env."""
    load_env_file()
    return {
        "api_key": os.getenv("ADAPTION_API_KEY", "").strip(),
        "model": (os.getenv("ADAPTION_MODEL") or os.getenv("ECHO_ADAPTION_MODEL") or "qwen3.5-397b").strip(),
        "base_url": os.getenv("ADAPTION_BASE_URL", "https://api.prod.adaptionlabs.ai/api/v1").strip().rstrip("/"),
    }


def mask_secret_in_text(text: str) -> str:
    """Ensure API key never leaks in error messages or logs."""
    api_key = os.getenv("ADAPTION_API_KEY", "").strip()
    if api_key and api_key in text:
        text = text.replace(api_key, "[REDACTED_ADAPTION_KEY]")
    return text
