"""Render terminates TLS and forwards HTTP to this single application process."""
import os

import uvicorn


if __name__ == "__main__":
    origin = os.environ.get("FYP_ADMIN_ORIGIN") or os.environ.get("RENDER_EXTERNAL_URL")
    if not origin:
        raise SystemExit("FYP_ADMIN_ORIGIN is required")
    os.environ["FYP_ADMIN_ORIGIN"] = origin.rstrip("/")
    uvicorn.run("cloud_app:create_app", factory=True, host="0.0.0.0",
                port=int(os.environ.get("PORT", "10000")), workers=1,
                proxy_headers=False, access_log=False, lifespan="on")
