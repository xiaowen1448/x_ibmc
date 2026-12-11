"""命令行入口：python -m xibmc [serve]"""

from __future__ import annotations

import argparse

from . import config


def main() -> None:
    parser = argparse.ArgumentParser(prog="xibmc", description="批量带外服务器编排系统")
    parser.add_argument("command", nargs="?", default="serve", choices=["serve"], help="子命令")
    parser.add_argument("--host", default=config.HOST)
    parser.add_argument("--port", type=int, default=config.PORT)
    parser.add_argument("--reload", action="store_true", help="开发模式热重载")
    args = parser.parse_args()

    import uvicorn

    if args.reload:
        uvicorn.run(
            "xibmc.api.app:create_app",
            factory=True,
            host=args.host,
            port=args.port,
            reload=True,
        )
        return

    from .api.app import create_app

    print(f"x_ibmc 控制台: http://{args.host}:{args.port}/")
    uvicorn.run(create_app(), host=args.host, port=args.port)


if __name__ == "__main__":
    main()
