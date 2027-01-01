import json
import socket
import threading
import traceback
import sys

LAST_ERROR = None

def _install_pydantic_v2_shim():
    import pydantic
    if not hasattr(pydantic.BaseModel, "model_validate"):
        pydantic.BaseModel.model_validate = classmethod(lambda cls, obj, *a, **kw: cls.parse_obj(obj))
    if not hasattr(pydantic.BaseModel, "model_validate_json"):
        pydantic.BaseModel.model_validate_json = classmethod(lambda cls, data, *a, **kw: cls.parse_raw(data))

    # 1. field_validator -> validator
    if not hasattr(pydantic, "field_validator"):
        def field_validator(*fields, mode="after", check_fields=None, **kwargs):
            pre = (mode == "before")
            always = kwargs.pop("always", False)
            return pydantic.validator(
                *fields,
                pre=pre,
                always=always,
                check_fields=bool(check_fields) if check_fields is not None else False,
                allow_reuse=True,
            )
        pydantic.field_validator = field_validator

    # 2. model_validator(mode="after") -> root_validator(skip_on_failure=True)
    # Di Pydantic v2, fungsi menerima (self) bukan (cls, values)
    if not hasattr(pydantic, "model_validator"):
        def model_validator(*, mode="after", **kwargs):
            if mode == "before":
                return pydantic.root_validator(pre=True, allow_reuse=True)
            def _decorator(fn):
                def _wrapper(cls, values):
                    obj = cls.construct(**values)
                    res = fn(obj)
                    if res is not None and hasattr(res, "__dict__"):
                        return {k: v for k, v in res.__dict__.items() if not k.startswith("_")}
                    return values
                return pydantic.root_validator(pre=False, skip_on_failure=True, allow_reuse=True)(_wrapper)
            return _decorator
        pydantic.model_validator = model_validator

    # 3. ConfigDict -> dict
    if not hasattr(pydantic, "ConfigDict"):
        pydantic.ConfigDict = dict

    # 4. model_dump -> dict() + konversi mode="json"
    if not hasattr(pydantic.BaseModel, "model_dump"):
        def _model_dump(self, *, mode="python", exclude_none=False, by_alias=False, **kwargs):
            if mode == "json":
                raw = self.json(exclude_none=exclude_none, by_alias=by_alias, **kwargs)
                return json.loads(raw)
            return self.dict(exclude_none=exclude_none, by_alias=by_alias, **kwargs)
        pydantic.BaseModel.model_dump = _model_dump

    # 6. model_copy -> copy()
    if not hasattr(pydantic.BaseModel, "model_copy"):
        def _model_copy(self, *, update=None, deep=False):
            return self.copy(update=update, deep=deep)
        pydantic.BaseModel.model_copy = _model_copy

    # 5. model_dump_json -> json()
    if not hasattr(pydantic.BaseModel, "model_dump_json"):
        def _model_dump_json(self, *, indent=None, exclude_none=False, by_alias=False, **kwargs):
            return self.json(indent=indent, exclude_none=exclude_none, by_alias=by_alias, **kwargs)
        pydantic.BaseModel.model_dump_json = _model_dump_json

def is_port_open(port):
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.5):
            return True
    except OSError:
        return False

def start_server(port=8765, data_dir=None):
    global LAST_ERROR
    import os
    os.umask(0o000)

    if data_dir:
        jobs_dir = os.path.join(data_dir, "data", "jobs")
        tmp_dir = os.path.join(data_dir, "tmp")
        os.makedirs(jobs_dir, mode=0o777, exist_ok=True)
        os.makedirs(tmp_dir, mode=0o777, exist_ok=True)
        try:
            os.chmod(data_dir, 0o777)
            os.chmod(jobs_dir, 0o777)
            os.chmod(tmp_dir, 0o777)
        except OSError:
            pass
        os.environ["ATP_WEB_JOB_DIR"] = jobs_dir
        os.environ["TMPDIR"] = tmp_dir
        os.environ["HOME"] = data_dir
        os.chdir(data_dir)

    # Jika server sudah berjalan di background (misal habis tekan Back/keluar),
    # langsung pakai kembali tanpa menyalakan thread Uvicorn baru.
    if is_port_open(port):
        LAST_ERROR = None
        return f"http://127.0.0.1:{port}"

    LAST_ERROR = None

    def _run():
        global LAST_ERROR
        try:
            _install_pydantic_v2_shim()
            import uvicorn
            from atp_web import app as web_mod

            if hasattr(web_mod, "app"):
                asgi_app = web_mod.app
            elif hasattr(web_mod, "create_app"):
                asgi_app = web_mod.create_app()
            else:
                LAST_ERROR = "Tidak menemukan 'app' atau 'create_app' di atp_web.app"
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
