#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
本地预览站点。

为什么需要它：腾讯地图 GL JS 明确拒绝 file:// 协议，双击 HTML 打开会看不到地图。
这个脚本把项目根目录作为静态站点跑起来，然后自动打开浏览器。

用法：
    在 web/ 目录下执行  python serve.py [端口]
或直接双击项目根目录的「启动网站.command」
"""
import http.server
import os
import socketserver
import sys
import webbrowser

BASE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(BASE)            # city-atlas.html 输出在项目根
SITE = "city-atlas.html"


class QuietHandler(http.server.SimpleHTTPRequestHandler):
    def log_message(self, fmt, *args):  # 静音，避免刷屏
        pass


def main():
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8080
    os.chdir(ROOT)

    if not os.path.exists(SITE):
        raise SystemExit("还没构建站点，先跑：python web/build_site.py")

    # 端口被占用就顺延
    for p in range(port, port + 20):
        try:
            httpd = socketserver.TCPServer(("127.0.0.1", p), QuietHandler)
            break
        except OSError:
            continue
    else:
        raise SystemExit("8080-8099 都被占用了，换一个端口：python serve.py 9000")

    url = f"http://127.0.0.1:{p}/{SITE}"
    print(f"\n  本地预览  {url}")
    print("  按 Ctrl+C 停止\n")
    webbrowser.open(url)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\n  已停止\n")
    finally:
        httpd.server_close()


if __name__ == "__main__":
    main()
