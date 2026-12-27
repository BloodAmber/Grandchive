from pathlib import Path
from zipfile import ZipFile,ZIP_DEFLATED,ZIP_STORED
import sys,time,hashlib,struct
from document_runtime import keep_component
p=Path('release/Grandchive')
outputs=Path(__file__).resolve().parent.parent/'outputs'
version=Path('VERSION').read_text('ascii').strip()
out=outputs/('Grandchive-'+version+'-Windows-x64.zip')
if 'make' not in sys.argv and len(sys.argv)>1:
    out=Path(sys.argv[1]).resolve()
def keep(n):
    n=n.lower()
    if not keep_component(n):return False
    if n.startswith('cache/'):return n.startswith("cache/profile/.duckdb/extensions/") and n.split('/')[-1] in ('excel.duckdb_extension','excel.duckdb_extension.info','spatial.duckdb_extension','spatial.duckdb_extension.info')
    if n.startswith(('data/','logs/','runtime/poi/','runtime/opensearch/logs/','runtime/opensearch/data/','runtime/neo4j/logs/','runtime/neo4j/data/','runtime/neo4j/run/','runtime/office/share/scripts/')):return False
    if n.startswith(('app/docreader/container_entrypoint','app/docreader/makefile','app/docreader/init_token.py','app/docreader/pyproject','app/docreader/readme','app/docreader/.','runtime/opensearch/config/opensearch.keystore','config/models.json.example','config/builtin_models.yaml.example')):return False
    # pip's generated console shims contain the build machine's absolute Python path.
    # DocReader is started as a module and uses the bundled packages directly.
    if n.startswith('runtime/python/lib/site-packages/bin/'):return False
    if '/playwright/driver/' in n and not n.endswith('license'):return False
    if '/speech_recognition/pocketsphinx-data/' in n or '/speech_recognition/flac-' in n or '/cv2/opencv_videoio_ffmpeg' in n:return False
    if any(f in n for f in ['.pyc','__pycache__','__tests__','/tests/','/.pytest_cache/']):return False
    if n.endswith(('.log','.lock','.db','.old','.tmp','.pid','keys.json','.ini.bak','.map','auth.ini')):return False
    return True
def make():
    model_dir=p/'runtime/embedding'
    assert {f.name for f in model_dir.iterdir()} == {'gte','qwen'}
    assert sum(f.stat().st_size for f in (model_dir/'gte').iterdir())<50_000_000
    for rel in ('gte/model.onnx','gte/tokenizer.json','qwen/cpu/wk-embed.exe','qwen/cpu/llama.dll','qwen/cpu/ggml-cpu-x64.dll'):
        assert (model_dir/rel).is_file(),rel
    plugin=model_dir/'qwen/vulkan/ggml-vulkan.dll'
    assert hashlib.sha256(plugin.read_bytes()).hexdigest()=='c0a55876fe674741dbf2990ba9d3da534d5d662dbc224caf2332f54a97aa93af'
    with (model_dir/'qwen/Qwen3-Embedding-0.6B-Q8_0.gguf').open('rb') as gguf:
        digest=hashlib.sha256()
        for chunk in iter(lambda: gguf.read(1024*1024),b''):
            digest.update(chunk)
        assert digest.hexdigest()=='06507c7b42688469c4e7298b0a1e16deff06caf291cf0a5b278c308249c3e439'
    t=time.time()
    with ZipFile(out,'x',compression=ZIP_DEFLATED,compresslevel=5) as z:
        for d in ['data','logs','cache/tmp','runtime/neo4j/plugins','runtime/opensearch/bin']:z.writestr('Grandchive/'+d+'/',b'')
        total=0
        for f in sorted(p.rglob('*')):
            n=f.relative_to(p).as_posix()
            if keep(n) and f.is_file():
                if f.suffix in ['.txt','.yaml','.env','.ini','.conf','.json','.xml','.py','.info'] and f.stat().st_size<3000000 and str(p.resolve()).encode() in f.read_bytes():
                    raise ValueError('absolute path '+n)
                z.write(f,'Grandchive/'+n,compress_type=ZIP_STORED if f.suffix.lower() in ['.zip','.png','.jpg','.jpeg','.woff','.woff2','.gz'] else ZIP_DEFLATED)
                total+=f.stat().st_size
        print('bytes',total,'zip',out.stat().st_size,'elapsed',round(time.time()-t),'files',len(z.filelist),flush=True)
    print('archive',out.stat().st_size,flush=True)
def sha256(file):
    with file.open('rb') as stream:
        digest=hashlib.sha256()
        for buf in iter(lambda:stream.read(1024*1024),b''):
            digest.update(buf)
        return digest.hexdigest()

def entries(z,folder='Grandchive'):
    prefix=folder+'/'
    files={}
    for info in z.infolist():
        name=info.filename
        assert name.startswith(prefix) and '\\' not in name and '..' not in name.split('/') and ':' not in name
        files[name[len(prefix):]]=(info.CRC,info.file_size)
    assert len({n.casefold() for n in files})==len(z.infolist())
    return files

agents={'config/builtin_agents.yaml'}|{'config/prompt_templates/'+s+'.yaml' for s in
    ['system_prompt','agent_system_prompt','intent_prompts','fallback']}
service={'Grandchive.exe','app/Grandchive-service.exe'}
required=agents|service|{'使用说明.txt','app/web/index.html','app/web/favicon.ico','app/web/apple-touch-icon.png','app/web/embed.html'}
retired={'WeKnora.exe','app/WeKnora-lite.exe'}

def verify():
    with ZipFile(out) as z:
        names=entries(z)
        assert required<=names.keys() and not retired.intersection(names)
        assert all(keep_component(n) for n in names)
        assert {'app/docreader/parser/officekit_worker.py', 'app/docreader/parser/anydoc_word.py',
                'app/docreader/parser/office_formats.py',
                'runtime/office/program/mergedlo.dll', 'runtime/python/Lib/site-packages/anydoc/_anydoc.pyd',
                'licenses/licenses/anydoc-MIT.txt'} <= names.keys()
        assert not [n for n in names if n.lower().endswith(('keys.json','auth.ini','.db','.log','.msi','.keystore'))]
        assert not [n for n in names if n.startswith(('data/','logs/')) and not n.endswith('/')]
        assert not [n for n in names if n.startswith('app/web/assets/weknora-')]
        favicon=z.read('Grandchive/app/web/favicon.ico')
        assert favicon==Path('../wk-review/frontend/public/favicon.ico').read_bytes()
        assert Path('launcher.ico').read_bytes()==Path('tray.ico').read_bytes()!=favicon
        binary=z.read('Grandchive/Grandchive.exe')
        assert 'Grandchive.exe'.encode('utf-16le') in binary and version.encode('utf-16le') in binary
        for icon in ('launcher.ico','tray.ico'):
            resource=Path(icon).read_bytes()
            for i in range(struct.unpack_from('<H',resource,4)[0]):
                size,offset=struct.unpack_from('<II',resource,6+i*16+8)
                assert resource[offset:offset+size] in binary
        assert b'<title>Grandchive</title>' in z.read('Grandchive/app/web/index.html')
        assert z.testzip() is None
        print('Full archive CRC OK, longest path',max(len(n) for n in z.namelist()), flush=True)

if __name__=='__main__':
    if 'make' in sys.argv:
        outputs.mkdir(exist_ok=True)
        if out.exists():
            out=out.with_name(out.stem+'-'+time.strftime('%Y%m%d-%H%M%S')+'.zip')
        print('New package',out,flush=True)
        make()
    if 'test' in sys.argv:
        verify()
        print('SHA-256',sha256(out),flush=True)
