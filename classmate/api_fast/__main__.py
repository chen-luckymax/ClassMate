"""Run the B1 local API: ``python -m classmate.api_fast --port 8788``."""

from __future__ import annotations

import argparse

import uvicorn

from ..config import Settings
from ..observability import configure_file_logging


def main() -> None:
    parser = argparse.ArgumentParser(description="ClassMate local API")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8788)
    parser.add_argument("--log-level", default="info")
    args = parser.parse_args()
    if args.host not in {"127.0.0.1", "localhost", "::1"}:
        raise SystemExit("ClassMate API 只允许绑定本机回环地址")
    settings = Settings.from_env()
    configure_file_logging(settings.data_dir / "logs" / "api.jsonl")
    uvicorn.run("classmate.api_fast.app:app", host=args.host, port=args.port, log_level=args.log_level)


if __name__ == "__main__":
    main()