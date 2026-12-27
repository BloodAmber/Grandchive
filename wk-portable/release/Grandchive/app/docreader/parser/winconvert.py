"""Run a headless converter on its own invisible desktop. Noninteractive by design."""
import ctypes as ct
from ctypes import wintypes as w
import os
from pathlib import Path
import subprocess
import tempfile
import uuid

def convert(argv, cwd, env, timeout):
    kernel=ct.WinDLL("kernel32", use_last_error=True)
    ui=ct.WinDLL("user32", use_last_error=True)
    class SI(ct.Structure):
        _fields_=[("cb",w.DWORD),("reserved",w.LPWSTR),("desktop",w.LPWSTR),("title",w.LPWSTR)]+[
            (x,w.DWORD) for x in ["x","y","xsize","ysize","cx","cy","attr","flags"]]+[
            ("show",w.WORD),("pad",w.WORD),("extra",ct.c_void_p),("stdin",w.HANDLE),("stdout",w.HANDLE),("stderr",w.HANDLE)]
    class PI(ct.Structure):
        _fields_=[("process",w.HANDLE),("thread",w.HANDLE),("pid",w.DWORD),("tid",w.DWORD)]
    def bind(dll,name,result,*args):
        f=getattr(dll,name); f.argtypes=args;f.restype=result;return f
    H=w.HANDLE; W=w.LPCWSTR; P=ct.c_void_p; D=w.DWORD
    create=bind(ui,"CreateDesktopW",H,W,W,P,D,D,P)
    close=bind(ui,"CloseDesktop",w.BOOL,H)
    launch=bind(kernel,"CreateProcessW",w.BOOL,W,w.LPWSTR,P,P,w.BOOL,D,P,W,P,P)
    wait=bind(kernel,"WaitForSingleObject",D,H,D)
    dispose=bind(kernel,"CloseHandle",w.BOOL,H)
    job=bind(kernel,"CreateJobObjectW",H,P,W)(None,None)
    setinfo=bind(kernel,"SetInformationJobObject",w.BOOL,H,ct.c_int,P,D)
    assign=bind(kernel,"AssignProcessToJobObject",w.BOOL,H,H)
    resume=bind(kernel,"ResumeThread",D,H)
    terminate=bind(kernel,"TerminateProcess",w.BOOL,H,D)
    code=bind(kernel,"GetExitCodeProcess",w.BOOL,H,P)
    label="WKConvert"+uuid.uuid4().hex
    desk=create(label,None,None,0,0x01ff,None)
    pi=PI()
    try:
        lim=ct.create_string_buffer(144)
        ct.c_uint32.from_buffer(lim,16).value=0x2000
        if not desk or not job or not setinfo(job,9,lim,144): raise ct.WinError(ct.get_last_error())
        import msvcrt
        stream=tempfile.TemporaryFile()
        empty=open(os.devnull,"rb")
        si=SI();si.cb=ct.sizeof(si);si.desktop=label;si.flags=0x101;si.show=0
        si.stdout=si.stderr=msvcrt.get_osfhandle(stream.fileno())
        si.stdin=msvcrt.get_osfhandle(empty.fileno())
        for handle in [si.stdout,si.stdin]:os.set_handle_inheritable(handle, True)
        block=ct.create_unicode_buffer("\0".join(f"{k}={v}" for k,v in sorted(env.items()))+"\0")
        cmd=ct.create_unicode_buffer(subprocess.list2cmdline(argv))
        if not launch(argv[0],cmd,None,None,True,0x08000404,block,str(cwd),ct.byref(si),ct.byref(pi)):
            raise ct.WinError(ct.get_last_error())
        for handle in [si.stdout,si.stdin]:os.set_handle_inheritable(handle, False)
        empty.close()
        if not assign(job,pi.process) or resume(pi.thread)==0xffffffff:
            terminate(pi.process,1)
            raise ct.WinError(ct.get_last_error())
        if wait(pi.process,int(timeout*1000))!=0: raise RuntimeError("Office conversion timed out")
        status=D();code(pi.process,ct.byref(status))
        stream.seek(0)
        msg=stream.read(2048)
        stream.close()
        return (b"",msg,status.value) if status.value else (msg,b"",0)
    finally:
        if job: dispose(job)
        if pi.process: dispose(pi.process)
        if pi.thread: dispose(pi.thread)
        if desk: close(desk)
