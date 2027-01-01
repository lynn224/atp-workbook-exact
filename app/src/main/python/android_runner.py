import os
import threading
import sys

def start_server(port=8765):
    def _run():
        try:
            # Import app Flask/WSGI asli dari atp_web
            from atp_web import app as web_mod
            if hasattr(web_mod, "app"):
                web_mod.app.run(host="127.0.0.1", port=port, debug=False, use_reloader=False, threaded=True)
            elif hasattr(web_mod, "create_app"):
                web_mod.create_app().run(host="127.0.0.1", port=port, debug=False, use_reloader=False, threaded=True)
        except Exception as e:
            print(f"ERROR_START_SERVER: {e}", file=sys.stderr)

    t = threading.Thread(target=_run, daemon=True)
    t.start()
    return f"http://127.0.0.1:{port}"
