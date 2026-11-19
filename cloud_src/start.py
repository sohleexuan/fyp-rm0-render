"""Render terminates TLS and forwards HTTP to this single application process."""
import os

import uvicorn

from cloud_db import local_history_config


if __name__ == "__main__":
    origin = os.environ.get("FYP_ADMIN_ORIGIN") or os.environ.get("RENDER_EXTERNAL_URL")
    if not origin:
        raise SystemExit("FYP_ADMIN_ORIGIN is required")
    os.environ["FYP_ADMIN_ORIGIN"] = origin.rstrip("/")
    host = "127.0.0.1" if local_history_config() is not None else "0.0.0.0"
    uvicorn.run("cloud_app:create_app", factory=True, host=host,
                port=int(os.environ.get("PORT", "10000")), workers=1,
                proxy_headers=False, access_log=False, lifespan="on")
