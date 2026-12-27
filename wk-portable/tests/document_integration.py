"""Test a clean Grandchive ZIP on alternate ports, including OCR and restart.

Run from wk-portable with buildenv.ps1, frontend dependencies, a ZIP path and, optionally, a path
to the local synthetic diagnostic document suite (samples/ subdirectory).
"""
from pathlib import Path
import subprocess
import sys
import time
from zipfile import ZipFile

import single_user as s
import dual_package as dual


FORMAT_CHECKS = {
    "docm": ("诊断时限", ["~~100 ms~~", "50 ms", r"\frac{V}{I}"]),
    "pptm": ("ReviewNote4", ["Waveform4", "ReviewNote4"]),
    "xlsm": ("SignalXLSM", ["00123", "87.5%", "=B2+1"]),
    "xltx": ("SignalXLTX", ["00123", "87.5%", "=B2+1"]),
    "xlsb": ("BusSignal", ["00123", "U0012"]),
    "ods": ("Percent", ["15.5%"]),
    "odt": ("struck", ["~~struck~~"]),
    "odp": ("mention", ["North | 42", "Second slide notes mention the table."]),
    "rtf": ("roots", [r"\sqrt", r"\frac"]),
}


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
    # SheetJS in the frontend toolchain writes actual BIFF12 records.
    subprocess.run(["node.exe", "-e", """
const xlsx = require('xlsx')
const book = xlsx.utils.book_new()
const sheet = xlsx.utils.aoa_to_sheet([['编号', '值'], ['BusSignal', 42], [], [null, '00123']])
sheet['!merges'] = [xlsx.utils.decode_range('A2:A4')]
xlsx.utils.book_append_sheet(book, sheet, '诊断')
xlsx.utils.book_append_sheet(book, xlsx.utils.aoa_to_sheet([['DTC', 'U0012']]), 'NETWORK')
xlsx.writeFile(book, process.argv[1], {bookType: 'xlsb'})
""", s.test / "probe.xlsb"], cwd=s.base.parent / "wk-review/frontend", check=True, timeout=30)
    subprocess.run([program, "-B", "-X", "utf8", "-u", s.base / "tests/document_formats.py", s.test],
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
    assert entry["Available"] and set(entry["FileTypes"]) == {"doc", "docx", "wps", "docm", "odt", "rtf"}, entry
    available = {e["Name"]: set(e["FileTypes"]) for e in result["data"] if e["Available"]}
    assert FORMAT_CHECKS.keys() <= available["builtin"], available
    assert {"pptm", "odp"} <= available["markitdown"], available
    print("All nine formats advertised by available engines", flush=True)


def upload(files, name="解析回归", sync=False):
    model = dual.models()["gte-small-zh"]
    kb = s.call("/knowledge-bases", json=dict(
        name=name, type="document", embedding_model_id=model["id"],
        indexing_strategy=dict(keyword_enabled=True, vector_enabled=True, graph_enabled=False)))
    path = "/knowledge-bases/" + kb["data"]["id"]
    workspace = path + "/knowledge/workspace"

    def status(cursor=None):
        result = s.call(workspace, json={"action": "status", "cursor": cursor}, headers=s.headers)
        assert result.get("success") and result["data"]["cursor"], result
        return result["data"]

    snapshot = status()
    if sync:
        root = Path(snapshot["root"])
        assert root.resolve() == (s.root / "data/workspace" / name).resolve()
        folder = root / "子目录"
        folder.mkdir()
        # A stalled writer must not trigger import, even after a directory notification.
        started = time.monotonic()
        contents = files[0].read_bytes()
        with (folder / files[0].name).open("xb") as writer:
            writer.write(contents[:100])
            writer.flush()
            while not snapshot["pending"]:
                snapshot = status(snapshot["cursor"])
                assert time.monotonic() - started < 8, snapshot
            assert not snapshot["files"] and not snapshot["issue"], snapshot
            writer.write(contents[100:])
        print("Open writer deferred, status notification in", round(time.monotonic()-started, 3), "s", flush=True)
        for f in files[1:]:
            (folder / f.name).write_bytes(f.read_bytes())
    else:
        for f in files:
            s.call(path + "/knowledge/file", files={"file": (f.name, f.read_bytes())})
    deadline = time.monotonic() + 125
    while time.monotonic() < deadline:
        previous = snapshot["cursor"]
        snapshot = status(previous)
        assert previous != snapshot["cursor"], "workspace event missing for 20 seconds"
        states = [r["status"] for r in snapshot["files"]]
        if "failed" in states:
            rows = s.call(path + "/knowledge?page=1&page_size=30")["data"]
            if isinstance(rows, dict):
                rows = rows.get("items") or rows.get("list", [])
            raise RuntimeError([(r["file_name"], r.get("error_message", "")[:200]) for r in rows])
        if states == ["completed"] * len(files):
            print(name, len(files), "files parsed", flush=True)
            return path
    raise TimeoutError(states)


def verify_formats(path):
    rows = s.call(path + "/knowledge?page=1&page_size=30")["data"]
    if isinstance(rows, dict):
        rows = rows.get("items") or rows.get("list", [])
    ids = {r["file_name"].split(".")[-1].lower(): r["id"] for r in rows}
    assert ids.keys() == FORMAT_CHECKS.keys(), ids
    for ext, (query, expected) in FORMAT_CHECKS.items():
        deadline = time.monotonic() + 6
        while time.monotonic() < deadline:
            hits = s.call(path + "/hybrid-search", json=dict(
                query_text=query, query=query, match_count=30, disable_vector_match=True))["data"] or []
            matches = [h for h in hits if h["knowledge_id"] == ids[ext]]
            body = "\n".join(h["content"] for h in matches)
            if matches and all(token in body for token in expected):
                break
            time.sleep(.1)
        else:
            raise AssertionError((ext, query, expected, body[:800]))
        locators = [loc for h in matches for loc in h.get("source_locators") or []]
        if ext in ("xlsm", "xltx", "xlsb", "ods"):
            assert any(loc.get("sheet") and loc.get("row_start") for loc in locators), (ext, locators)
        if ext in ("pptm", "odp"):
            page = 4 if ext == "pptm" else 2
            assert any(loc.get("slide") == page for loc in locators), (ext, locators)
    hits = s.call(path + "/hybrid-search", json=dict(
        query_text="诊断时限", query="诊断时限", match_count=15, disable_keywords_match=True))["data"] or []
    assert any(h["knowledge_id"] == ids["docm"] and "50 ms" in h["content"] for h in hits)
    print("Office retrieval by file ID, row and slide locations, DOCM vector search OK", flush=True)


def verify(path, checks):
    for query, expected in checks:
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            hits = s.call(path + "/hybrid-search", json=dict(
                query_text=query, query=query, match_count=20, disable_vector_match=True))["data"] or []
            content = "\n".join(row["content"] for row in hits)
            if all(value in content for value in expected):
                break
            time.sleep(.1)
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
        cases = [s.test / ("probe." + ext) for ext in FORMAT_CHECKS]
        imported = upload(cases, "格式上传")
        verify_formats(imported)
        synced = upload(cases, "格式同步", sync=True)
        verify_formats(synced)
    dual.check_free()
    s.client.headers.pop("Authorization", None)
    with s.running():
        assert uid == s.signin()
        engines()
        verify(path, checks)
        verify_formats(imported)
        verify_formats(synced)
    dual.check_free()
    print("PASS: archive, import, scan OCR, keyword and vector retrieval, restart")
