"""启动脚本"""

import socket
import sys

import uvicorn
from app.config import get_settings


def _is_port_in_use(host: str, port: int) -> bool:
    """检查端口是否已被占用。"""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            sock.bind((host, port))
            return False
        except OSError:
            return True


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(line_buffering=True)
        sys.stderr.reconfigure(line_buffering=True)

    settings = get_settings()
    host = settings.host if settings.host != "0.0.0.0" else "127.0.0.1"

    if _is_port_in_use(host, settings.port):
        print(f"❌ 端口 {settings.port} 已被占用，请先释放后再启动。", flush=True)
        print("   PowerShell 释放命令:", flush=True)
        print(
            f'   Get-NetTCPConnection -LocalPort {settings.port} | '
            f"ForEach-Object {{ Stop-Process -Id $_.OwningProcess -Force }}",
            flush=True,
        )
        sys.exit(1)

    uvicorn.run(
        "app.api.main:app",
        host=settings.host,
        port=settings.port,
        reload=False,
        access_log=True,
        log_level=settings.log_level.lower(),
    )

