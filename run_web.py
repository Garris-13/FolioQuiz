"""Launch the local server and open the ready page; Ctrl+C closes the server."""
import argparse
import socket
import threading
import urllib.request
import time
import webbrowser
import uvicorn
from backend.api.web_server import app

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--port', type=int, default=8871)
    parser.add_argument('--no-browser', action='store_true')
    args=parser.parse_args()
    sock=socket.socket()
    try:
        sock.bind(('127.0.0.1',args.port))
    except OSError:
        sock.close()
        print(f'端口 {args.port} 已被占用。关闭旧服务，或运行 python run_web.py --port 8872。')
        raise SystemExit(1)
    url=f'http://127.0.0.1:{args.port}'
    print(f'课件工作台：{url}\n保留此窗口；按 Ctrl+C 关闭服务。',flush=True)
    def open_ready():
        for _ in range(50):
            try:
                with urllib.request.urlopen(url+'/api/health',timeout=1) as r:
                    if r.status==200: webbrowser.open(url);return
            except OSError:time.sleep(.2)
    if not args.no_browser: threading.Thread(target=open_ready,daemon=True).start()
    try: uvicorn.Server(uvicorn.Config(app,host='127.0.0.1',port=args.port,log_level='info')).run(sockets=[sock])
    finally: sock.close()

if __name__=='__main__':main()
