"""Start a local demo; restart preserves data. Reset must be explicitly enabled."""

import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ["QMS_MODE"] = "demo"
os.environ.setdefault("QMS_ALLOW_RESET", "1")
os.environ.setdefault("RESET_ON_START", "0")

if __name__ == "__main__":
    import uvicorn

    uvicorn.run("app.main:app", host="127.0.0.1", port=8010, access_log=True)
