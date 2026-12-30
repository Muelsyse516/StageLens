"""启动本机演练台。所有页面、采集和复盘共用同一进程。"""

import argparse
import socket
import webbrowser

import uvicorn

from backend.app import app


def main():
    parser = argparse.ArgumentParser(description="StageLens 演练智镜")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()
    with socket.socket() as sock:
        try:
            sock.bind(("127.0.0.1", args.port))
        except OSError:
            sock.bind(("127.0.0.1", 0))
        url = f"http://127.0.0.1:{sock.getsockname()[1]}/"
        print(f"StageLens · {url}   (Ctrl+C to stop)", flush=True)
        sock.listen()
        if not args.no_browser:
            webbrowser.open(url)
        uvicorn.Server(uvicorn.Config(app, host="127.0.0.1")).run(sockets=[sock])


if __name__ == "__main__":
    main()
