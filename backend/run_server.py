"""Cloud Run / Procfile entrypoint reading PORT dynamically and preloading glibc-2.14 libsqlite3."""

import ctypes
import os
from pathlib import Path

_syslib_dir = Path(__file__).resolve().parent / "vendor" / "_syslibs"
for _lib_name in ("libmozsqlite3.so", "libsqlite3.so.0"):
    _lib_path = _syslib_dir / _lib_name
    if _lib_path.exists():
        try:
            ctypes.CDLL(str(_lib_path), mode=ctypes.RTLD_GLOBAL)
        except OSError:
            pass

import uvicorn  # noqa: E402

if __name__ == "__main__":
    port = int(os.environ.get("PORT", "8080"))
    uvicorn.run("app.main:app", host="0.0.0.0", port=port)
