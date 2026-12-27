"""Exercise the real packaged launcher in a disposable test copy on Windows x64."""
import ctypes as C
import os
import socket
import struct
import subprocess
import sys
import time
from ctypes import wintypes as W
from pathlib import Path
import requests

base = Path(__file__).resolve().parents[1]
root = Path(sys.argv[1]).resolve()
assert root.parent.parent == base / 'temp' and root.name == 'Grandchive'
assert Path(os.environ['TEMP']).resolve() == base / 'temp'
exe = root/'Grandchive.exe'
ports = [18780, 19270, 19370, 17687, 19771, 19772]
if sys.argv[2:3] == ['--alternate']:
    sys.argv.pop(2)
    exe = root/'Test.exe'
    assert exe.is_file() and (root.parent/'test.go').is_file()
    ports = [port+10000 for port in ports]
    assert '127.0.0.1:28780' in (root.parent/'test.go').read_text('utf8')
server = 'http://127.0.0.1:'+str(ports[0])
http = requests.Session()
http.trust_env = False
user, shell, kernel = C.windll.user32, C.windll.shell32, C.windll.kernel32
user.FindWindowW.restype = W.HWND
user.FindWindowW.argtypes = (W.LPCWSTR, W.LPCWSTR)
user.PostMessageW.argtypes = (W.HWND, W.UINT, W.WPARAM, W.LPARAM)
kernel.GetConsoleWindow.restype = W.HWND
kernel.CreateToolhelp32Snapshot.restype = W.HANDLE

class IconIdentifier(C.Structure):
    _fields_ = [('size',W.DWORD),('hwnd',W.HWND),('uid',W.UINT),('guid',C.c_byte*16)]

class Process(C.Structure):
    _fields_ = [('size',W.DWORD),('usage',W.DWORD),('pid',W.DWORD),('heap',C.c_size_t),
                ('module',W.DWORD),('threads',W.DWORD),('parent',W.DWORD),('priority',W.LONG),
                ('flags',W.DWORD),('exe',W.WCHAR*260)]

def descendants(pid):
    snapshot = W.HANDLE(kernel.CreateToolhelp32Snapshot(2,0))
    proc = Process(C.sizeof(Process))
    children = {}
    try:
        ok = kernel.Process32FirstW(snapshot,C.byref(proc))
        while ok:
            children.setdefault(proc.parent,[]).append((proc.pid,proc.exe))
            ok = kernel.Process32NextW(snapshot,C.byref(proc))
    finally:
        kernel.CloseHandle(snapshot)
    return [(p,n) for h,_ in children.get(pid,[]) for p,n in children.get(h,[])
            if n.lower() in ('java.exe','python.exe','grandchive-service.exe')]

def verify_hidden_consoles(pid):
    workers = descendants(pid)
    assert len(workers) == 4, workers
    # Attach only this disposable helper to the test services. Check the
    # actual console HWND as well as the GUI subsystem of the parent.
    kernel.FreeConsole()
    for worker,name in workers:
        assert kernel.AttachConsole(worker), (worker,name,kernel.GetLastError())
        try:
            console = kernel.GetConsoleWindow()
            assert console and not user.IsWindowVisible(W.HWND(console)), name
        finally:
            kernel.FreeConsole()

def available():
    for port in ports:
        with socket.socket() as s:
            s.bind(('127.0.0.1', port))

def tray(pid):
    hwnd=user.FindWindowW('Grandchive.Portable.Tray','Grandchive')
    if not hwnd:
        return None
    owner = W.DWORD()
    user.GetWindowThreadProcessId(W.HWND(hwnd),C.byref(owner))
    assert owner.value == pid
    assert not user.IsWindowVisible(W.HWND(hwnd))
    ident=IconIdentifier(C.sizeof(IconIdentifier),hwnd,1)
    rect=W.RECT()
    return hwnd if shell.Shell_NotifyIconGetRect(C.byref(ident),C.byref(rect)) >= 0 else None

def run(mode):
    available()
    assert not user.FindWindowW('Grandchive.Portable.Tray','Grandchive')
    print('Start',mode,flush=True)
    with (root.parent/'tray-test.log').open('ab') as log:
        start_at = log.tell()
        proc = subprocess.Popen([exe,'--no-browser'],cwd=root,stdin=subprocess.DEVNULL,stdout=log,stderr=log)
        try:
            for _ in range(100):
                assert proc.poll() is None, proc.returncode
                hwnd = tray(proc.pid)
                if hwnd: break
                time.sleep(.1)
            assert hwnd, 'No tray icon registered with Explorer'
            print('Tray registered, owner window hidden', flush=True)
            if mode == 'during':
                time.sleep(2)
            elif mode != 'early':
                for _ in range(180):
                    assert proc.poll() is None, proc.returncode
                    try:
                        if ('已就绪' in Path(log.name).read_bytes()[start_at:].decode('utf8', 'ignore')
                                and http.get(server+'/health',timeout=2).ok): break
                    except requests.ConnectionError:
                        pass
                    time.sleep(.5)
                else:
                    raise TimeoutError('health')
                assert http.get(server+'/',timeout=5).ok
                probe = subprocess.run([sys.executable, '-B', __file__, root, 'inspect', str(proc.pid)],
                                       creationflags=subprocess.CREATE_NO_WINDOW,stdin=subprocess.DEVNULL,
                                       capture_output=True,timeout=10)
                assert probe.returncode==0, (probe.returncode,probe.stderr)
                print('Four service consoles hidden',flush=True)
                subprocess.run([exe,'--no-browser'],cwd=root,check=True,timeout=6)
                assert tray(proc.pid)==hwnd
                print('Health, UI and duplicate launch OK',flush=True)
            start = time.monotonic()
            if mode == 'stop':
                subprocess.run([exe,'--stop'],cwd=root,check=True,timeout=5)
            else:
                # WM_COMMAND from the tray's "安全退出" item.
                assert user.PostMessageW(hwnd,0x111,3,0)
            assert proc.wait(timeout=90)==0
            assert not user.FindWindowW('Grandchive.Portable.Tray','Grandchive')
            available()
            print(mode,'shutdown in',round(time.monotonic()-start,1),'s, tray removed, ports free',flush=True)
        finally:
            if proc.poll() is None:
                (root/'cache/stop').touch()
                proc.wait(timeout=95)

if __name__=='__main__':
    if sys.argv[2:3] == ['inspect']:
        verify_hidden_consoles(int(sys.argv[3]))
        sys.exit()
    # Verify every PNG frame from the release ICO is in the shipping launcher.
    shipped=(root/'Grandchive.exe').read_bytes()
    favicon=(root/'app/web/favicon.ico').read_bytes()
    assert favicon==(base.parent/'wk-review/frontend/public/favicon.ico').read_bytes()
    ico=(base/'launcher.ico').read_bytes()
    tray_ico=(base/'tray.ico').read_bytes()
    assert tray_ico==ico!=favicon
    for resource in (ico,tray_ico):
        for i in range(struct.unpack_from('<H',resource,4)[0]):
            length,off=struct.unpack_from('<II',resource,6+i*16+8)
            assert resource[off:off+length] in shipped
    assert 'Grandchive.exe'.encode('utf-16le') in shipped
    print('Shipping launcher embeds matching icon frames and Grandchive version resources')
    binary=exe.read_bytes()
    offset=struct.unpack_from('<I',binary,0x3c)[0]
    assert struct.unpack_from('<H',binary,offset+92)[0]==2
    sizes={path:path.stat().st_size for path in (root/'logs').glob('*.log')}
    for mode in sys.argv[2:] or ['menu','stop','early','during']:
        run(mode)
    for path in (root/'logs').glob('*.log'):
        data=path.read_bytes()[sizes.get(path,0):].decode('utf8',errors='ignore')
        assert not any(msg in data for msg in ('AttachConsole:', 'Ctrl+C:', 'Graceful shutdown timed out','panic:')), path
    print('PASS')
