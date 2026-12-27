"""Private Windows converter. Runs on the isolated desktop created by winconvert.

The OfficeKit Windows event loop owns both documentLoad and saveAs. Calling
them from the parent's RPC thread can deadlock Impress (VCL's SolarMutex).
This module runs as a script in the bundled Python, without importing DocReader.
"""

import ctypes as ct
import os
from pathlib import Path
import sys
import time

P = ct.c_void_p
S = ct.c_char_p
Destroy = ct.CFUNCTYPE(None, P)
Load = ct.CFUNCTYPE(P, P, S)
Save = ct.CFUNCTYPE(ct.c_int, P, S, S, S)
Poll = ct.CFUNCTYPE(ct.c_int, P, ct.c_int)
Wake = ct.CFUNCTYPE(None, P)
RunLoop = ct.CFUNCTYPE(None, P, Poll, Wake, P)

# Stable prefix of the LibreOfficeKit C ABI (LibreOffice 26.2).
class OfficeAPI(ct.Structure):
    _fields_ = [
        ("size", ct.c_size_t), ("destroy", Destroy), ("load", Load),
        ("throughSignDocument", P * 10), ("run_loop", RunLoop),
    ]


class DocumentAPI(ct.Structure):
    _fields_ = [("size", ct.c_size_t), ("destroy", Destroy), ("save", Save)]


def api(handle, interface):
    if not handle:
        raise RuntimeError("LibreOfficeKit returned an empty handle")
    table = ct.cast(handle, ct.POINTER(ct.POINTER(interface)))[0].contents
    if table.size < ct.sizeof(interface):
        raise RuntimeError("Unsupported LibreOfficeKit ABI")
    return table


def convert(office, kit, folder, suffix):
    # The calling process supplies only a format. Paths are always local.
    target = {
        "doc": "docx", "wps": "docx", "ppt": "pptx", "dps": "pptx",
        "xls": "xlsx", "et": "xlsx", "ods": "xlsx", "xlsx": "xlsx",
        "odt": "docx", "rtf": "docx", "odp": "pptx", "xlsb": "xlsx",
    }[suffix]
    source = folder / ("input." + suffix)
    output = folder / ("result." + target)
    handle = office.load(kit, source.as_uri().encode("ascii"))
    doc = api(handle, DocumentAPI)
    try:
        if not doc.save(handle, output.as_uri().encode("ascii"), target.encode("ascii"), None):
            raise RuntimeError("OfficeKit export failed")
    finally:
        doc.destroy(handle)


def main():
    ct.windll.kernel32.SetErrorMode(0x8003)
    home = Path.cwd()
    program = Path(__file__).resolve().parents[3] / "runtime/office/program"
    with os.add_dll_directory(str(program)):
        lib = ct.CDLL(str(program / "mergedlo.dll"))
        init = lib.libreofficekit_hook_2
        init.argtypes = [S, S]
        init.restype = P
        kit = init(str(program).encode("utf-8"), (home / "profile").as_uri().encode("ascii"))
        office = api(kit, OfficeAPI)
        task = home / "task"
        request = task / "request"
        busy = False

        def dispatch():
            nonlocal busy
            # Loading a document can itself pump messages.
            if busy or not request.is_file():
                return
            busy = True
            try:
                suffix = request.read_text("ascii")
                request.unlink()
                convert(office, kit, task, suffix)
                (task / "done").touch()
            except BaseException:
                # Fail closed on an invalid document or native error. The parent
                # owns the job and discards its entire private working directory.
                os._exit(2)
            finally:
                busy = False

        @ct.WINFUNCTYPE(None, P, ct.c_uint, ct.c_size_t, ct.c_uint)
        def on_timer(*unused):
            dispatch()

        @Poll
        def poll(data, timeout_us):
            dispatch()
            if timeout_us:
                time.sleep(0.02 if timeout_us < 0 else min(0.02, timeout_us / 1e6))
            return 0

        @Wake
        def wake(data):
            pass

        # On Windows VCL uses the Win32 queue even in unipoll mode.
        if not ct.windll.user32.SetTimer(None, 0, 25, on_timer):
            raise ct.WinError()
        office.run_loop(kit, poll, wake, None)


if __name__ == "__main__":
    main()
