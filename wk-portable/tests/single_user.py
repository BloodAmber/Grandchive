"""Run from wk-portable after . ./buildenv.ps1. Use only synthetic documents."""
import contextlib
import os
from pathlib import Path
import secrets
import sqlite3
import subprocess
import sys
import tempfile
import time
from zipfile import ZipFile
import requests

base = Path(__file__).resolve().parents[1]
assert base == Path.cwd() and Path(os.environ["TEMP"]).resolve() == base / "temp"
outputs = base.parent / "outputs"
test = Path(tempfile.mkdtemp(prefix="single-user-",dir=base / "temp"))
is_current = len(sys.argv) > 1 and (sys.argv[1] == 'release' or Path(sys.argv[1]).name.startswith('Grandchive-'))
root = test / ('Grandchive' if is_current else 'WeKnora')
print("Test copy", test, flush=True)
ports = {str(port):str(port + 10000) for port in [18780,19270,19370,17687,19771,19772]}
origin = "http://127.0.0.1:" + ports["18780"]
api = origin + "/api/v1"
client = requests.Session()
client.trust_env = False
headers = {"Origin": origin, "X-WeKnora-Portable":"1", "Sec-Fetch-Site":"same-origin"}

def localize(text):
    for a,b in ports.items():
        text = text.replace(a,b)
    return text

def launcher(legacy=False):
    # Test builds use separate ports so an existing installation can stay up.
    sources = base if (root / 'Grandchive.exe').exists() else base / 'baseline-vision-181328'
    source = localize((sources / "start.go").read_text("utf8"))
    if legacy:
        source = "".join(line for line in source.splitlines(True) if not any(
            name in line for name in ("WEKNORA_PORTABLE_SINGLE_USER","WEKNORA_TENANT_SELF_SERVICE_CREATION_ENABLED")))
    (test / "test.go").write_text(source, "utf8")
    (test / "tray_windows.go").write_bytes((sources/"tray_windows.go").read_bytes())
    resource = "launcher_windows_amd64.syso"
    (test/resource).write_bytes((sources/resource).read_bytes())
    subprocess.run(["go.exe","build","-trimpath","-ldflags=-s -w -H=windowsgui","-o",str(root/"Test.exe"),"."],
                   cwd=test,env=dict(os.environ, CGO_ENABLED="0", GO111MODULE="off"),check=True)

@contextlib.contextmanager
def running():
    with (test/"launch.log").open("ab") as log:
        start_at = log.tell()
        proc = subprocess.Popen([root/"Test.exe","--no-browser"],cwd=root,
                                creationflags=subprocess.CREATE_NO_WINDOW, stdout=log,stderr=log)
        try:
            deadline = time.monotonic() + 220
            while time.monotonic() < deadline:
                if proc.poll() is not None:
                    raise RuntimeError("Test launch failed, see "+str(log.name))
                if "已就绪" in Path(log.name).read_bytes()[start_at:].decode("utf8", errors="replace"):
                    assert client.get(origin+"/health",timeout=4).ok
                    break
                try:
                    proc.wait(timeout=.08)
                except subprocess.TimeoutExpired:
                    pass
            else:
                raise TimeoutError("Test startup timed out")
            yield
        finally:
            if proc.poll() is None:
                (root/"cache/stop").touch()
                proc.wait(timeout=95)
            if sys.exc_info()[0] is None:
                assert proc.returncode == 0

def call(path, **kwargs):
    method = client.post if kwargs else client.get
    resp = method(api+path,timeout=80,**kwargs)
    if resp.status_code >= 400:
        raise RuntimeError((path,resp.status_code,resp.text[:160]))
    return resp.json()

def seed():
    # The legacy upgrade test still runs with the original BGE configuration.
    available = call('/models')['data']
    selected = next(m['id'] for m in available if m['type']=='Embedding' and m['is_default'])
    kb = call("/knowledge-bases", json=dict(name="便携验证",type="document",
              embedding_model_id=selected,
              indexing_strategy=dict(keyword_enabled=True,vector_enabled=True,graph_enabled=False)))
    path = "/knowledge-bases/"+kb["data"]["id"]
    call(path+"/knowledge/file",files={"file":("sample.txt","车辆识别码 VIN 诊断编号 0xF190，回归验证。".encode())})
    for _ in range(60):
        rows = call(path+"/knowledge?page=1&page_size=10")["data"]
        if isinstance(rows,dict):
            rows=rows.get("items") or rows.get("list",[])
        if rows and rows[0]["parse_status"]=="completed":
            break
        time.sleep(1)
    else:
        raise RuntimeError("indexing failed")
    return path

def verify(path):
    assert call(path)["data"]["name"]=="便携验证"
    for query,kw in [("0xF190",True),("如何查询汽车的识别码",False)]:
        # Parsing can finish just before the next OpenSearch index refresh.
        for _ in range(15):
            rows=call(path+"/hybrid-search",json=dict(query_text=query,query=query,match_count=10,
                      disable_vector_match=kw,disable_keywords_match=not kw))["data"] or []
            if any("0xF190" in row["content"] for row in rows):
                break
            time.sleep(1)
        else:
            raise AssertionError((query, len(rows)))
    print("Document retrieval OK (keyword and vector)",flush=True)

def signin():
    login=call("/auth/auto-setup",json={},headers=headers)
    client.headers["Authorization"]="Bearer "+login["token"]
    me=call("/auth/me")["data"]
    assert me["user"]["id"]==login["user"]["id"] and len(me["memberships"])==1
    assert not me["capabilities"]["can_create_tenant"]
    return login["user"]["id"]

def web():
    subprocess.run(["node.exe","tests/single_user.cjs",origin],check=True)

def verify_single():
    with sqlite3.connect(root/"data/database/weknora.db") as db:
        for table in ("users","tenants","knowledge_bases"):
            count=db.execute("SELECT COUNT(*) FROM "+table).fetchone()[0]
            assert count==1, (table,count)

def main():
    legacy = "upgrade" in sys.argv
    multi = legacy and "multi" in sys.argv
    if sys.argv[1]=="release":
        import shutil
        shutil.copytree(base/"release"/root.name,root)
    else:
        archive=outputs/"WeKnora-Portable-Windows-x64.zip" if legacy else Path(sys.argv[1])
        with ZipFile(archive) as package:
            package.extractall(test)
    for rel in ["config/portable.env","config/config.yaml","config/builtin_models.yaml","config/neo4j.template",
                "app/local_services.py","runtime/opensearch/config/opensearch.yml"]:
        f=root/rel
        f.write_text(localize(f.read_text("utf8")),"utf8",newline="\n")
    launcher(legacy)
    if legacy:
        with running():
            cred=dict(email="test@example.com",password="Wd!3"+secrets.token_hex(10))
            call("/auth/register",json=dict(cred,username="Fixture"))
            old=call("/auth/login",json=cred)
            uid=old["user"]["id"]
            client.headers["Authorization"]="Bearer "+old["token"]
            path=seed()
            verify(path)
            if multi:
                call("/auth/register",json=dict(email="extra@example.com",username="OtherFixture",
                                                 password="Wd!3"+secrets.token_hex(10)))
        with ZipFile(sys.argv[1]) as patch:
            assert all(n in ("WeKnora/WeKnora.exe","WeKnora/app/WeKnora-lite.exe","WeKnora/使用说明.txt")
                       or n.startswith("WeKnora/app/web/") for n in patch.namelist())
            patch.extractall(test)
        launcher()
        print("Applied update to the old portable build",flush=True)
    if multi:
        client.headers.pop("Authorization",None)
        with running():
            result=client.post(api+"/auth/auto-setup",json={},headers=headers,timeout=10)
            assert result.status_code==409 and not result.json().get("token")
        with sqlite3.connect(root/"data/database/weknora.db") as db:
            assert db.execute("SELECT COUNT(*) FROM users").fetchone()[0]==2
            assert db.execute("SELECT COUNT(*) FROM tenants").fetchone()[0]==2
        print("Multiple workspaces left separate, no automatic selection",flush=True)
        return
    with running():
        if not legacy:
            web()
            uid=signin()
            path=seed()
        else:
            assert uid==signin()
            web()
        verify(path)
        for route in ("login","register","change-password","switch-tenant","register-by-invite","logout"):
            assert client.post(api+"/auth/"+route,json={},timeout=6).status_code==404,route
        assert client.post(api+"/tenants",json={},timeout=6).status_code==404
        print("Single-user UI and route checks passed",flush=True)
    verify_single()
    client.headers.pop("Authorization",None)
    with running():
        assert uid==signin()
        verify(path)
    verify_single()
    print("Restart OK. Same workspace, user, documents and indices.",flush=True)

if __name__=="__main__":
    main()
