"""Run the standalone, loopback-only relationship graph inspector."""

import argparse
import sqlite3
import sys
import webbrowser
from contextlib import closing
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))

from graph_lab.model import Lab
from graph_lab.server import LabServer


def main():
    parser = argparse.ArgumentParser(description="Chrono Trace 离线图谱验收台")
    parser.add_argument("--local", action="store_true", help="只读应用数据目录内当前微信账号的私聊")
    parser.add_argument("--data-dir", type=Path, default=BACKEND / "data", help="仅在 --local 下使用")
    parser.add_argument("--port", type=int, default=0, help="默认自动选择空闲端口")
    parser.add_argument("--no-open", action="store_true", help="不自动打开浏览器")
    args = parser.parse_args()
    if not 0 <= args.port <= 65535:
        parser.error("端口无效")
    print("正在从本机当前账号只读建图…" if args.local else "正在用虚构私聊建图…", flush=True)
    try:
        lab = Lab(args.data_dir if args.local else None)
    except (OSError, sqlite3.Error, ValueError, TypeError, AttributeError):
        parser.error("无法读取当前账号。请检查数据目录、账号选择和聊天库是否已就绪。")
    with closing(lab.db), LabServer(lab, args.port) as server:
        print(server.url, flush=True)
        print("仅本机可访问。关闭此进程会丢弃所有试验修改。按 Ctrl+C 停止。", flush=True)
        if not args.no_open:
            webbrowser.open(server.url)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
