"""Packaged local API entry point for the Windows desktop application."""
import os
import sys
from pathlib import Path

# PyInstaller one-folder builds run with the executable directory as cwd.
if getattr(sys, "frozen", False):
    os.chdir(Path(sys.executable).resolve().parent)

import uvicorn  # noqa: E402

if __name__ == "__main__":
    uvicorn.run(
        "app.main:app",
        host=os.environ.get("GOMROK_HOST", "127.0.0.1"),
        port=int(os.environ.get("GOMROK_PORT", "8765")),
        log_level=os.environ.get("GOMROK_LOG_LEVEL", "warning"),
        access_log=False,
        # No proxy sits in front of the built-in service, so a local program cannot name the client address.
        proxy_headers=False,
    )
