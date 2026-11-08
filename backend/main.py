"""兼容入口（compat alias）— 生产入口是 main_slim_v2.py。

生产部署（launchd plist：backend/ai.openclaw.agent-system-3021.plist）以
`./venv/bin/uvicorn main_slim_v2:app --host 0.0.0.0 --port 3021` 启动，
工作目录为 backend/。本文件仅为兼容别名：`from main import app` 与
`main_slim_v2.app` 是同一对象（已验证 identity），供测试与旧命令引用。
请勿在本文件中新增路由或逻辑。
"""
from __future__ import annotations

import os

from main_slim_v2 import app


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(
        app,
        host="0.0.0.0",
        port=int(os.getenv("API_PORT", os.getenv("PORT", "3021"))),
    )
