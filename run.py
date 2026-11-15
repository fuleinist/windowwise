"""Start windowwise on http://127.0.0.1:8060."""

from __future__ import annotations

import os

import uvicorn

if __name__ == "__main__":
    port = int(os.environ.get("PORT", "8060"))
    print(f"windowwise running at http://127.0.0.1:{port}")
    uvicorn.run("windowwise.api:app", host="127.0.0.1", port=port, reload=False)