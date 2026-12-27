"""On-demand, serialized LibreOfficeKit worker for the Windows portable bundle."""
import atexit
import ctypes as ct
from ctypes import wintypes as w
import logging
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
import uuid
import zipfile

from .archive_limits import read_converted

log = logging.getLogger(__name__)
IDLE_SECONDS = 60
TIMEOUT_SECONDS = 60
_FORMATS = {"doc": "docx", "wps": "docx", "ppt": "pptx", "dps": "pptx",
            "xls": "xlsx", "xlsx": "xlsx", "et": "xlsx", "ods": "xlsx",
            "odt": "docx", "rtf": "docx", "odp": "pptx", "xlsb": "xlsx"}

# Per-worker settings. No system proxy, application-level proxy or Windows
# profile settings are modified. Crash reporting used to perform DNS lookups
# while starting the first import, even in a completely offline session.
_PREFS = """<?xml version="1.0" encoding="UTF-8"?>
<oor:items xmlns:oor="http://openoffice.org/2001/registry">
<item oor:path="/org.openoffice.Inet/Settings"><prop oor:name="ooInetProxyType" oor:op="fuse"><value>0</value></prop><prop oor:name="ooInetNoProxy" oor:op="fuse"><value></value></prop></item>
<item oor:path="/org.openoffice.Office.Common/Misc"><prop oor:name="CrashReport" oor:op="fuse"><value>false</value></prop></item>
<item oor:path="/org.openoffice.Office.Common/Security/Scripting"><prop oor:name="MacroSecurityLevel" oor:op="fuse"><value>3</value></prop><prop oor:name="DisableMacrosExecution" oor:op="fuse"><value>true</value></prop></item>
<item oor:path="/org.openoffice.Office.Writer/Content/Update"><prop oor:name="Link" oor:op="fuse"><value>2</value></prop></item>
<item oor:path="/org.openoffice.Office.Calc/Content/Update"><prop oor:name="Link" oor:op="fuse"><value>2</value></prop></item>
<item oor:path="/org.openoffice.Office.Jobs/Jobs/org.openoffice.Office.Jobs:Job['UpdateCheck']/Arguments"><prop oor:name="AutoCheckEnabled" oor:op="fuse"><value>false</value></prop></item>
</oor:items>"""


class Startup(ct.Structure):
    _fields_ = [
        ("cb", w.DWORD), ("reserved", w.LPWSTR), ("desktop", w.LPWSTR),
        ("title", w.LPWSTR), ("geometry", w.DWORD * 7), ("flags", w.DWORD),
        ("show", w.WORD), ("pad", w.WORD), ("extra", ct.c_void_p),
        ("stdin", w.HANDLE), ("stdout", w.HANDLE), ("stderr", w.HANDLE),
    ]


class ProcessInfo(ct.Structure):
    _fields_ = [("process", w.HANDLE), ("thread", w.HANDLE),
                ("pid", w.DWORD), ("tid", w.DWORD)]


def _bind(dll, name, result, *args):
    f = getattr(dll, name)
    f.argtypes, f.restype = args, result
    return f


_H, _W, _P, _D = w.HANDLE, w.LPCWSTR, ct.c_void_p, w.DWORD
_kernel = ct.WinDLL("kernel32", use_last_error=True)
_ui = ct.WinDLL("user32", use_last_error=True)
_desktop = _bind(_ui, "CreateDesktopW", _H, _W, _W, _P, _D, _D, _P)
_close_desktop = _bind(_ui, "CloseDesktop", w.BOOL, _H)
_launch = _bind(_kernel, "CreateProcessW", w.BOOL, _W, w.LPWSTR, _P, _P, w.BOOL, _D, _P, _W, _P, _P)
_wait = _bind(_kernel, "WaitForSingleObject", _D, _H, _D)
_close = _bind(_kernel, "CloseHandle", w.BOOL, _H)
_job = _bind(_kernel, "CreateJobObjectW", _H, _P, _W)
_setinfo = _bind(_kernel, "SetInformationJobObject", w.BOOL, _H, ct.c_int, _P, _D)
_assign = _bind(_kernel, "AssignProcessToJobObject", w.BOOL, _H, _H)
_resume = _bind(_kernel, "ResumeThread", _D, _H)
_terminate = _bind(_kernel, "TerminateProcess", w.BOOL, _H, _D)


class _Worker:
    def __init__(self):
        root = Path(os.environ["WEKNORA_ROOT"]).resolve()
        program = root / "runtime/office/program"
        if not (program / "mergedlo.dll").is_file():
            raise RuntimeError("Bundled LibreOfficeKit not found")
        self.info = ProcessInfo()
        self.job = self.desktop = None
        self.temp = tempfile.TemporaryDirectory(prefix="officekit-", dir=root / "cache/tmp",
                                                ignore_cleanup_errors=True)
        self.home = Path(self.temp.name)
        try:
            user = self.home / "profile/user"
            user.mkdir(parents=True)
            (user / "registrymodifications.xcu").write_text(_PREFS, encoding="utf8")
            self._start(program)
        except BaseException:
            self.close()
            raise

    def _start(self, program):
        # Separate desktop and kill-on-close Job Object, as in the original
        # one-shot converter. Do not pass the service environment or handles.
        env = {k: os.environ[k] for k in ("SYSTEMROOT", "WINDIR")}
        for key in ("TEMP", "TMP", "HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA"):
            env[key] = str(self.home)
        env.update(PATH=str(program) + ";" + env["SYSTEMROOT"] + r"\System32",
                   SAL_DISABLESKIA="1", SAL_DISABLE_OPENCL="1", SAL_DISABLE_JAVA="1",
                   SAL_LOK_OPTIONS="unipoll", CrashDumpEnable="false")
        block = ct.create_unicode_buffer("\0".join(f"{k}={v}" for k, v in sorted(env.items())) + "\0")
        script = str(Path(__file__).with_name("officekit_worker.py").resolve())
        args = [sys.executable, "-I", "-B", "-X", "utf8", script]
        cmd = ct.create_unicode_buffer(subprocess.list2cmdline(args))
        si = Startup()
        si.cb, si.flags = ct.sizeof(si), 1
        si.desktop = "GrandchiveOffice" + uuid.uuid4().hex
        self.desktop = _desktop(si.desktop, None, None, 0, 0x01ff, None)
        self.job = _job(None, None)
        # JOBOBJECT_EXTENDED_LIMIT_INFORMATION on Win64.
        limits = ct.create_string_buffer(144)
        _D.from_buffer(limits, 16).value = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        if not self.desktop or not self.job or not _setinfo(self.job, 9, limits, ct.sizeof(limits)):
            raise ct.WinError(ct.get_last_error())
        if not _launch(args[0], cmd, None, None, False, 0x08000404, block, str(self.home),
                       ct.byref(si), ct.byref(self.info)):
            raise ct.WinError(ct.get_last_error())
        if not _assign(self.job, self.info.process) or _resume(self.info.thread) == 0xffffffff:
            error = ct.get_last_error()
            _terminate(self.info.process, 1)
            raise ct.WinError(error)

    def close(self):
        if self.job:
            _close(self.job)
        if self.info.process:
            _wait(self.info.process, 3000)
            _close(self.info.process)
        if self.info.thread:
            _close(self.info.thread)
        if self.desktop:
            _close_desktop(self.desktop)
        self.temp.cleanup()

    def alive(self):
        return _wait(self.info.process, 0) == 258  # WAIT_TIMEOUT

    def convert(self, content, suffix):
        # Publish the request only after the input is closed. The worker
        # acknowledges only after document destruction and file closure.
        task = self.home / "task"
        task.mkdir()
        src = task / ("input." + suffix)
        dst = task / ("result." + _FORMATS[suffix])
        src.write_bytes(content)
        pending = task / "pending"
        pending.write_text(suffix, encoding="ascii")
        pending.replace(task / "request")
        done = task / "done"
        deadline = time.monotonic() + TIMEOUT_SECONDS
        while not done.is_file():
            if _wait(self.info.process, 10) != 258:
                raise RuntimeError("LibreOfficeKit failed to convert the document")
            if time.monotonic() >= deadline:
                raise TimeoutError("LibreOfficeKit conversion timed out")
        if not zipfile.is_zipfile(dst):
            raise ValueError("Invalid OfficeKit output")
        with dst.open("rb") as f:
            data = read_converted(f)
        for file in (src, dst, done):
            file.unlink()
        task.rmdir()
        return data


_lock = threading.Lock()
_worker = None
_timer = None


def _discard():
    global _worker, _timer
    if _timer:
        _timer.cancel()
        _timer = None
    if _worker:
        old, _worker = _worker, None
        old.close()


def shutdown():
    with _lock:
        _discard()


atexit.register(shutdown)


def _idle():
    with _lock:
        if _timer is threading.current_thread():
            _discard()


def convert_office(content: bytes, suffix: str) -> bytes:
    global _worker, _timer
    suffix = suffix.lower().removeprefix(".")
    if suffix not in _FORMATS:
        raise ValueError("Invalid OfficeKit input type")
    with _lock:
        if _timer:
            _timer.cancel()
        try:
            if _worker is None or not _worker.alive():
                _discard()
                _worker = _Worker()
            result = _worker.convert(content, suffix)
            _timer = threading.Timer(IDLE_SECONDS, _idle)
            _timer.daemon = True
            _timer.start()
            return result
        except BaseException:
            _discard()
            raise
