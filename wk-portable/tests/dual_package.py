"""Portable dual-model verification, alternate ports only. Never operates on installed data."""
import ctypes as C
from ctypes import wintypes as W
import hashlib
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import time
from zipfile import ZipFile
import single_user as s

root = s.root
MODELS = {'Qwen3-Embedding-0.6B':1024, 'gte-small-zh':512}
def check_free():
    for port in s.ports.values():
        with socket.socket() as sock:
            sock.bind(('127.0.0.1', int(port)))

def check_tray():
    user = C.windll.user32
    user.FindWindowExW.argtypes = [W.HWND, W.HWND, W.LPCWSTR, W.LPCWSTR]
    user.FindWindowExW.restype = W.HWND
    kernel = C.windll.kernel32
    kernel.OpenProcess.restype = W.HANDLE
    hwnd = 0
    while True:
        hwnd = user.FindWindowExW(None, hwnd, root.name + '.Portable.Tray', root.name)
        assert hwnd, 'test tray missing'
        pid = W.DWORD()
        user.GetWindowThreadProcessId(W.HWND(hwnd), C.byref(pid))
        handle = W.HANDLE(kernel.OpenProcess(0x1000,0,pid))
        buf = C.create_unicode_buffer(2048)
        size = W.DWORD(2048)
        ok = kernel.QueryFullProcessImageNameW(handle, 0, buf, C.byref(size))
        kernel.CloseHandle(handle)
        if ok and Path(buf.value).resolve() == root/'Test.exe':
            assert not user.IsWindowVisible(W.HWND(hwnd))
            break
    print('Tray window present and hidden, web entry available')
    assert s.client.get(s.origin+'/', timeout=8).status_code == 200

def stage():
    if sys.argv[1]=='release':
        shutil.copytree(s.base/'release'/root.name, root)
    else:
        with ZipFile(sys.argv[1]) as archive:
            assert f'{root.name}/runtime/embedding/model_quantized.onnx' not in archive.namelist()
            assert sum(i.file_size for i in archive.infolist()
                       if i.filename.startswith(f'{root.name}/runtime/embedding/gte/')) < 50_000_000
            archive.extractall(s.test)
        subprocess.run([root/'runtime/python/python.exe','-B','-X','utf8','-u',s.base/'tests/dual_unit.py'],
                       cwd=root,check=True,timeout=260,creationflags=subprocess.CREATE_NO_WINDOW)
    assert hashlib.sha256((root/'runtime/embedding/qwen/Qwen3-Embedding-0.6B-Q8_0.gguf').read_bytes()).hexdigest() == '06507c7b42688469c4e7298b0a1e16deff06caf291cf0a5b278c308249c3e439'
    for rel in ['config/portable.env','config/config.yaml','config/builtin_models.yaml','config/neo4j.template',
                'app/local_services.py','runtime/opensearch/config/opensearch.yml']:
        f=root/rel
        f.write_text(s.localize(f.read_text('utf8')),'utf8',newline='\n')
    s.launcher()
    check_free()

def models():
    models = {m['name']:m for m in s.call('/models')['data'] if m['type']=='Embedding'}
    print('Embeddings', [(n, m['is_default'],m['parameters']['embedding_parameters']['dimension']) for n,m in models.items()])
    assert models.keys() == MODELS.keys()
    for name, m in models.items():
        assert m['parameters']['embedding_parameters']['dimension']==MODELS[name]
        assert m['is_default']==(name=='Qwen3-Embedding-0.6B')
        assert m['status']=='active'
    return models

def seed(name, model):
    kb=s.call('/knowledge-bases',json=dict(name='验证 '+name,type='document',embedding_model_id=model['id'],
              indexing_strategy=dict(keyword_enabled=True,vector_enabled=True,graph_enabled=False)))['data']
    path='/knowledge-bases/'+kb['id']
    assert s.call(path)['data']['embedding_model_id']==model['id']
    for filename, content in [('VIN.txt','车辆识别码 VIN 对应诊断数据标识符 0xF190。使用服务 0x22 读取车架号，固定长度为 17 个字符。'),
                              ('绝缘测试.txt','高压母线绝缘电阻检测，试验环境为室温，绝缘监测功能满足要求。')]:
        s.call(path+'/knowledge/file',files={'file':(filename,content.encode())})
    for _ in range(110):
        rows=s.call(path+'/knowledge?page=1&page_size=10')['data']
        if isinstance(rows,dict):
            rows=rows.get('items') or rows.get('list',[])
        states=[row['parse_status'] for row in rows]
        if 'failed' in states:
            raise RuntimeError([(r['file_name'],r.get('error_message','')[:200]) for r in rows])
        if states==['completed','completed']:
            break
        time.sleep(1)
    else:
        raise RuntimeError(('indexing timed out',states))
    return path

def verify(path):
    for q,kw,vec,target in [('0xF190',True,False,'0xF190'),('车辆识别码如何读取',False,True,'0xF190'),
                            ('高压绝缘电阻检测',True,True,'绝缘')]:
        for _ in range(12):
            rows=s.call(path+'/hybrid-search',json=dict(query_text=q,query=q,match_count=5,
                        disable_vector_match=not vec,disable_keywords_match=not kw))['data'] or []
            if rows and target in rows[0]['content']:
                break
            time.sleep(1)
        else:
            raise AssertionError((q,len(rows),[r['content'][:50] for r in rows]))
    print('Keyword, vector, hybrid retrieval OK',flush=True)

def workers():
    # Only workers belonging to this disposable copy count.
    exe = str(root/'runtime/embedding/qwen/cpu/wk-embed.exe')
    check = "Get-Process -Name wk-embed -ErrorAction SilentlyContinue | Where-Object {$_.Path -eq $env:WK_CHECK_EXE} | ForEach-Object {$_.Id}"
    result = subprocess.run(['powershell.exe','-NoProfile','-Command',check],env=dict(os.environ,WK_CHECK_EXE=exe),
                            creationflags=subprocess.CREATE_NO_WINDOW,stdout=subprocess.PIPE,timeout=10)
    return result.stdout.split()

def check_backend(gpu=True):
    current=(root/'logs/DocReader.log').read_text('utf8',errors='replace').rsplit('\n--- ',1)[-1]
    devices=[line.split('Qwen3 embedding backend=',1)[1] for line in current.splitlines()
             if 'Qwen3 embedding backend=' in line]
    assert devices and all(x.startswith('Vulkan device=' if gpu else 'CPU device=CPU') for x in devices),devices
    if gpu:
        assert 'offloaded 29/29 layers to GPU' in current
        assert 'Vulkan unavailable' not in current
    print('Confirmed backend',devices,flush=True)

if __name__=='__main__':
    stage()
    paths = {}
    with s.running():
        check_tray()
        uid=s.signin()
        table=models()
        assert not workers()
        for name,model in sorted(table.items(),reverse=True):
            print('Import:', name,flush=True)
            paths[name]=seed(name,model)
            verify(paths[name])
            assert len(workers())==int(MODELS[name]==1024)
        search = s.client.get('http://127.0.0.1:29270/weknora_*/_mapping',timeout=10).json()
        print('OpenSearch indices:',list(search))
        dims = {field['dimension'] for spec in search.values() for field in spec['mappings']['properties'].values()
                if field.get('type')=='knn_vector'}
        assert set(MODELS.values()) <= dims,dims
        if '--require-gpu' in sys.argv: check_backend()
    check_free()
    assert not workers()
    with s.running():
        assert uid==s.signin()
        models()
        for name,path in reversed(list(paths.items())):
            print('After restart:',name)
            verify(path)
        if '--require-gpu' in sys.argv: check_backend()
    check_free()
    assert not workers()
    print('PASS: tray, login-free, 2 models, 2 vector sizes, restart, ports, process exit')
