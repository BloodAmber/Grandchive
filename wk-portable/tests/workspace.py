"""Synthetic workspace checks in an isolated portable copy on alternate ports."""
import os,sys,shutil,time,subprocess,uuid,sqlite3
from pathlib import Path
import dual_package as d
import single_user as s

def restore(p):
    assert p.resolve().is_relative_to(s.test.resolve()) and p.name.startswith("RecycleProbe-")
    # Match both the GUID name and its original directory. Only invoke the
    # restore verb for the unique test object. Never empty the Recycle Bin.
    code=r'''
$ErrorActionPreference="Stop"
$shell=New-Object -ComObject Shell.Application
$bin=$shell.NameSpace(10)
$target=$env:WK_RESTORE
for($i=0;$i -lt 30;$i++){
    if(Test-Path -LiteralPath $target){exit 0}
    $found=@($bin.Items() | Where-Object {
        $bin.GetDetailsOf($_,1) -eq [IO.Path]::GetDirectoryName($target) -and
        $bin.GetDetailsOf($_,0) -in @([IO.Path]::GetFileName($target),[IO.Path]::GetFileNameWithoutExtension($target))
    })
    if($found.Count -eq 1){
        $found[0].InvokeVerb("undelete")
        for($j=0;$j -lt 50;$j++){
            if(Test-Path -LiteralPath $target){exit 0}
            Start-Sleep -Milliseconds 100
        }
        throw "Restore did not finish"
    }
    Start-Sleep -Milliseconds 200
}
throw "No unique matching test item"
'''
    subprocess.run(['powershell.exe','-NoProfile','-NonInteractive','-Command',code],check=True,timeout=24,
      env=dict(os.environ,WK_RESTORE=str(p)),creationflags=subprocess.CREATE_NO_WINDOW)
    assert p.exists()

def op(action='status',fail=False,**args):
    result=s.call(kb+'/knowledge/workspace',json=dict(action=action,**args),headers=s.headers)
    assert bool(result.get('success'))!=fail,(action,result)
    return result.get('data')

def wait(check,limit=45):
    for _ in range(limit*2):
        t=op()
        if check(t): return t
        time.sleep(.5)
    raise AssertionError(t)

def find(name,folder='',status='completed'):
    return lambda t: next((i for i in t['files'] if i['name']==name and i['folder']==folder and i['status']==status),None)

def test():
    t=op()
    root=Path(t['root'])
    assert root==s.root/'data/workspace/便携验证' and not t['issue'],t
    x=root/'sample.txt'
    assert '0xF190' in x.read_text('utf8')
    id=find(x.name)(t)['id']
    print('New KB + upload OK')
    for p in ['../escape','C:/wrong','bad.','a//b','a\\b','.weknora-sync','NUL','hidden:bad']:
        op('mkdir',fail=True,path=p)
    op('mkdir',path='项目')
    op('mkdir',path='项目/报告')
    op('mkdir',path='项目/规范')
    op('move',path='项目/报告',target='项目/规范',fail=True)
    op('move',path='项目',target='项目/报告/子目录',fail=True)
    op('move',path=x.name,ids=[id],target='项目/报告/诊断.txt')
    op('move',path='项目/报告',target='报告')
    assert (root/'报告/诊断.txt').is_file() and not x.exists()
    assert find('诊断.txt','报告')(op())['id']==id
    print('UI folder & file moves, collision and path guards OK')
    (root/'报告').rename(root/'试验')
    (root/'试验/诊断.txt').rename(root/'试验/测试.txt')
    t=wait(find('测试.txt','试验'))
    assert find('测试.txt','试验')(t)['id']==id
    a=root/'试验/测试.txt'
    b=root/'项目/规范/副本.txt'
    b.write_bytes(a.read_bytes())
    (root/'~$临时.docx').write_bytes(b'ignored')
    (root/'ignore.bin').write_bytes(b'ignored')
    t=wait(find('副本.txt','项目/规范'))
    assert len(t['files'])==2,t
    assert find('副本.txt','项目/规范')(t)['id']!=id
    print('Explorer rename, duplicate bytes, temporary/unsupported files OK')
    a.write_text('软件版本标识 0xF195，请求服务 0x22。','utf8')
    for _ in range(60):
        rows=s.call(kb+'/hybrid-search',json=dict(query_text='0xF195',query='0xF195',match_count=5,disable_vector_match=True,disable_keywords_match=False))['data'] or []
        if any('0xF195' in r['content'] for r in rows): break
        time.sleep(.5)
    else: raise AssertionError(op())
    assert find(a.name,'试验')(op())['id']==id
    print('Changed file reindexed under the same ID')
    marker=root/'.weknora-sync'
    hold=root/'.marker-hold'
    marker.rename(hold)
    try:
        op('sync',fail=True)
        assert op()['issue'] and len(op()['files'])==2
    finally: hold.rename(marker)
    op('sync')
    assert not op()['issue']
    print('Missing marker safely pauses, then recovers')
    if '--recycle' in sys.argv:
        for directory in [True,False]:
            name='RecycleProbe-'+uuid.uuid4().hex+('' if directory else '.txt')
            probe=root/name
            if directory:
                probe.mkdir()
                item=probe/'资料.txt'
                (probe/'hidden.bin').write_bytes(b'non-indexed')
            else: item=probe
            contents='可恢复的合成回收站样例 '+name
            item.write_text(contents,'utf8')
            t=wait(find(item.name,name if directory else ''))
            args=dict(path=name)
            if not directory:args['ids']=[find(name)(t)['id']]
            op('recycle',token='stale',fail=True,**args)
            info=op('inspect',**args)
            assert info['count']==(2 if directory else 1)
            if directory:
                (probe/'hidden.bin').write_bytes(b'changed')
                op('recycle',token=info['token'],fail=True,**args)
                info=op('inspect',**args)
            print('Recycle sample',probe,flush=True)
            try:
                op('recycle',token=info['token'],**args)
                assert not probe.exists() and len(op()['files'])==2
            finally:
                if not probe.exists():restore(probe)
            assert item.read_text('utf8')==contents
            if directory:assert (probe/'hidden.bin').read_bytes()==b'changed'
            wait(find(item.name,name if directory else ''))
            probe.rename(s.test/name)
            wait(lambda t:len(t['files'])==2)
            print('Windows bin + exact restore + external removal OK',name)
    b.rename(s.test/'removed.txt')
    wait(lambda t:len(t['files'])==1)
    if '--ui' in sys.argv:
        subprocess.run(['node.exe','tests/workspace.cjs',s.origin,kb,str(s.test)],check=True,timeout=160)
    return id

if __name__=='__main__':
    d.stage()
    print('Staged',flush=True)
    with s.running():
        uid=s.signin()
        d.check_tray()
        if '--graph' in sys.argv:
            subprocess.run(['powershell.exe','-NoProfile','-File','dev.ps1','test-workspace'],
                env=dict(os.environ,WK_GRAPH_TEST_ROOT=str(s.root)),check=True,timeout=120)
        kb=s.seed()
        id=test()
        paths={}
        if '--models' in sys.argv:
            for name,model in sorted(d.models().items(),reverse=True):
                paths[name]=d.seed(name,model)
                d.verify(paths[name])
            mappings=s.client.get('http://127.0.0.1:29270/weknora_*/_mapping',timeout=10).json()
            assert set(d.MODELS.values())<={field['dimension'] for spec in mappings.values()
              for field in spec['mappings']['properties'].values() if field.get('type')=='knn_vector'}
    d.check_free()
    assert not d.workers()
    src=s.root/'data/workspace/便携验证/试验/测试.txt'
    src.rename(src.with_name('重启.txt'))
    with s.running():
        assert s.signin()==uid
        for p in paths.values(): d.verify(p)
        assert find('重启.txt','试验')(wait(find('重启.txt','试验')))['id']==id
        print('Restart sync OK')
    d.check_free()
    assert not d.workers()
    print('Workspace integration passed')
