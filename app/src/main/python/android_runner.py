import socket
import threading
import traceback
import sys

LAST_ERROR = None

def is_port_open(port):
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.5):
            return True
    except OSError:
        return False

def start_server(port=8765):
    global LAST_ERROR
    LAST_ERROR = None

    def _run():
        global LAST_ERROR
        try:
            import uvicorn
            from atp_web import app as web_mod

            if hasattr(web_mod, "app"):
                asgi_app = web_mod.app
            elif hasattr(web_mod, "create_app"):
                asgi_app = web_mod.create_app()
            else:
                LAST_ERROR = f"Tidak menemukan 'app' atau 'create_app' di atp_web.app"
                return

            uvicorn.run(asgi_app, host="127.0.0.1", port=port, log_level="warning")
        except Exception:
            LAST_ERROR = traceback.format_exc()
            print(LAST_ERROR, file=sys.stderr)

    t = threading.Thread(target=_run, daemon=True)
    t.start()
    return f"http://127.0.0.1:{port}"

def get_status(port=8765):
    if LAST_ERROR:
        return "ERROR:" + LAST_ERROR
    if is_port_open(port):
        return "READY"
    return "WAITING"
