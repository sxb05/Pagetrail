from __future__ import annotations

import os
import sys
from pathlib import Path

import uvicorn

REPO_ROOT = Path(__file__).resolve().parents[2]
BACKEND_DIR = REPO_ROOT / "backend"
BACKEND_APP_DIR = BACKEND_DIR / "app"

RELOAD_EXCLUDES = [
    "*.pyc",
    "*.pyo",
    "*.log",
    "*.sqlite",
    "*.sqlite3",
    "*.db",
    "__pycache__/*",
    "*/__pycache__/*",
    ".pytest_cache/*",
    ".deepeval/*",
    "uploads/*",
    "data/*",
    "frontend/*",
    "node_modules/*",
    ".git/*",
    "*.cache/*",
    "huggingface/*",
    "transformers/*",
]


def get_dev_uvicorn_kwargs(
    *,
    host: str | None = None,
    port: int | None = None,
) -> dict[str, object]:
    """Return Uvicorn development configuration watching only backend/app."""
    return {
        "app": "app.main:app",
        "app_dir": str(BACKEND_DIR),
        "host": host or os.getenv("HOST", "127.0.0.1"),
        "port": port or int(os.getenv("PORT", "8000")),
        "reload": True,
        "reload_dirs": [str(BACKEND_APP_DIR)],
        "reload_excludes": list(RELOAD_EXCLUDES),
        "log_level": os.getenv("LOG_LEVEL", "info"),
    }


def main() -> None:
    if str(BACKEND_DIR) not in sys.path:
        sys.path.insert(0, str(BACKEND_DIR))
    uvicorn.run(**get_dev_uvicorn_kwargs())


if __name__ == "__main__":
    main()

