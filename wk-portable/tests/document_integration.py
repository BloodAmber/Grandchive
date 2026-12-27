"""Test a clean Grandchive ZIP on alternate ports, including OCR and restart.

Run from wk-portable with buildenv.ps1, a ZIP path and, optionally, a path
to the local synthetic diagnostic document suite (samples/ subdirectory).
"""
from pathlib import Path
import subprocess
import sys
import time
from zipfile import ZipFile

import single_user as s
import dual_package as dual


def stage():
    dual.check_free()
    with ZipFile(sys.argv[1]) as archive:
        archive.extractall(s.test)
    for rel in ["config/portable.env", "config/config.yaml", "config/builtin_models.yaml",
                "config/neo4j.template", "app/local_services.py", "runtime/opensearch/config/opensearch.yml"]:
        f = s.root / rel
        f.write_text(s.localize(f.read_text("utf8")), "utf8", newline="\n")
    s.launcher()
    assert not list((s.root / "runtime/office/program").glob("soffice.*exe"))
    program = s.root / "runtime/python/python.exe"
    subprocess.run([program, "-B", "-X", "utf8", "-u", s.base / "tests/document_parsers.py"],
                   check=True, cwd=s.root, timeout=140)
    subprocess.run([program, "-B", "-X", "utf8", "-c", """
import sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from document_parsers import word_sample
from PIL import Image, ImageDraw, ImageFont
Path('format.docx').write_bytes(word_sample())
image = Image.new('RGB', (1400, 720), 'white')
ImageDraw.Draw(image).text((100, 240), 'BATTERY TEST 73284', font=ImageFont.load_default(size=82), fill='black')
image.save('scan.pdf', resolution=144)
""", s.base / "tests"], cwd=s.test, check=True, timeout=30)


def engines():
    result = s.call("/system/parser-engines")
    assert result["connected"]
    entry, = [e for e in result["data"] if e["Name"] == "anydoc"]
    assert entry["Available"] and set(entry["FileTypes"]) == {"doc", "docx", "wps"}, entry
    print("AnyDoc available once for Word", flush=True)


def upload(files):
    model = dual.models()["gte-small-zh"]
    kb = s.call("/knowledge-bases", json=dict(
        name="解析回归", type="document", embedding_model_id=model["id"],
        indexing_strategy=dict(keyword_enabled=True, vector_enabled=True, graph_enabled=False)))
    path = "/knowledge-bases/" + kb["data"]["id"]
    for f in files:
        s.call(path + "/knowledge/file", files={"file": (f.name, f.read_bytes())})
    for _ in range(125):
        rows = s.call(path + "/knowledge?page=1&page_size=30")["data"]
        if isinstance(rows, dict):
            rows = rows.get("items") or rows.get("list", [])
        states = [r["parse_status"] for r in rows]
        if "failed" in states:
            raise RuntimeError([(r["file_name"], r.get("error_message", "")[:200]) for r in rows])
        if states == ["completed"] * len(files):
            print(len(files), "files indexed", flush=True)
            return path
        time.sleep(1)
    raise TimeoutError(states)


def verify(path, checks):
    for query, expected in checks:
        for _ in range(10):
            hits = s.call(path + "/hybrid-search", json=dict(
                query_text=query, query=query, match_count=20, disable_vector_match=True))["data"] or []
            content = "\n".join(row["content"] for row in hits)
            if all(value in content for value in expected):
                break
            time.sleep(1)
        else:
            raise AssertionError((query, expected, content[:700]))
    print("Keyword retrieval OK", [q for q, _ in checks], flush=True)
    hits = s.call(path + "/hybrid-search", json=dict(
        query_text="诊断时限", query="诊断时限", match_count=10, disable_keywords_match=True))["data"] or []
    assert any("50 ms" in row["content"] for row in hits), hits
    print("Vector retrieval OK", flush=True)


if __name__ == "__main__":
    stage()
    fixtures = s.base.parent / "wk-review/internal/infrastructure/docparser/anydoc/testdata/upstream"
    files = [s.test / "format.docx", s.test / "scan.pdf", fixtures / "doc/text.doc",
             fixtures / "ppt/pres.ppt", fixtures / "xls/sheet.xls"]
    checks = [("诊断时限", ["~~100 ms~~", "50 ms", r"\frac{V}{I}"]),
              ("struck", ["~~struck~~"]), ("North", ["North | 42"]), ("9876543", ["grouped"]),
              ("BATTERY", ["73284"])]
    if len(sys.argv) > 2:
        suite = Path(sys.argv[2]) / "samples"
        files.extend(suite / f for f in ("merge.doc", "table-slides.ppt", "wave-slides.ppt", "diagnostic.xls"))
        checks.extend([("0xF190", ["Byte-02", "00123"]), ("TC-046", ["62 ms", "FAIL-B"]),
                       ("CASE-04", ["复测通过", "NOTE-04"])])
    with s.running():
        uid = s.signin()
        engines()
        path = upload(files)
        verify(path, checks)
    dual.check_free()
    s.client.headers.pop("Authorization", None)
    with s.running():
        assert uid == s.signin()
        engines()
        verify(path, checks)
    dual.check_free()
    print("PASS: archive, import, scan OCR, keyword and vector retrieval, restart")
