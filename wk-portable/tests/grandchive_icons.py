"""Read the launcher resources without starting the app. Compare icon group IDs and sizes."""
from io import BytesIO
from pathlib import Path
from PIL import Image, ImageDraw
import ctypes as C
import sys
import struct
import zipfile

base=Path(__file__).resolve().parents[1]
assert Path.cwd()==base
root=base/'release/Grandchive'
exe=root/'Grandchive.exe'
if len(sys.argv)>1:
    with zipfile.ZipFile(sys.argv[1]) as z:
        assert z.read('Grandchive/Grandchive.exe')==exe.read_bytes()

def dll_fn(method,result,*params):
    method.restype=result
    method.argtypes=params
    return method

kernel=C.windll.kernel32
p=C.c_void_p
instance=dll_fn(kernel.LoadLibraryExW,p,C.c_wchar_p,p,C.c_uint)(str(exe),None,0x22)
assert instance

def resource(num,kind):
    entry=dll_fn(kernel.FindResourceW,p,p,p,p)(instance,num,kind)
    assert entry
    size=dll_fn(kernel.SizeofResource,C.c_uint,p,p)(instance,entry)
    loaded=dll_fn(kernel.LoadResource,p,p,p)(instance,entry)
    assert size and loaded
    data=dll_fn(kernel.LockResource,p,p)(loaded)
    assert data
    return C.string_at(data,size)

try:
    assert (base/'launcher.ico').read_bytes()==(base/'tray.ico').read_bytes()
    assert (root/'app/web/favicon.ico').read_bytes()!=(base/'launcher.ico').read_bytes()
    for group,file in [(1,'launcher.ico'),(2,'tray.ico')]:
        directory=resource(group,14)
        assert struct.unpack_from('<HHH',directory)==(0,1,10)
        icon=Image.open(base/file)
        actual={}
        for i in range(10):
            w,h,_,_,_,_,size,num=struct.unpack_from('<BBBBHHIH',directory,6+14*i)
            assert w==h
            data=resource(num,3)
            assert len(data)==size
            frame=Image.open(BytesIO(data)).convert('RGBA')
            assert frame.size==(w or 256,h or 256)
            assert icon.ico.getimage(frame.size).convert('RGBA').tobytes()==frame.tobytes()
            actual[frame.width]=frame
        assert set(actual)=={16,20,24,32,40,48,64,96,128,256}
        print('RT_GROUP_ICON',group,file,'verified at',sorted(actual),'px')
finally:
    dll_fn(kernel.FreeLibrary,C.c_int,p)(instance)

preview=Image.new('RGB',(336,128),'#f0f0f0')
ImageDraw.Draw(preview).rectangle((0,0,335,63),fill='#202020')
for y in [32,96]:
    for x,w in zip([32,82,136,198,280],[16,20,24,32,48]):
        preview.paste(actual[w],(x-w//2,y-w//2),actual[w])
preview.save(base.parent/'outputs/Grandchive-Tray.png')
