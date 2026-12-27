"""Run with the clean bundle's Python. No user files, network or running API."""
from concurrent.futures import ThreadPoolExecutor
import io
import os
from pathlib import Path
import sys
import tempfile
import time
import zipfile

base = Path(__file__).resolve().parents[1]
fixtures = base.parent / "wk-review/internal/infrastructure/docparser/anydoc/testdata/upstream"
root = Path(sys.executable).resolve().parents[2]
assert (root / "app/docreader/parser/officekit_worker.py").is_file()
assert not (root / "data/keys.json").exists()
tmp = root / "cache/tmp"
tmp.mkdir(exist_ok=True, parents=True)
tempfile.tempdir = str(tmp)
os.environ.update(WEKNORA_ROOT=str(root), TMP=str(tmp), TEMP=str(tmp), TMPDIR=str(tmp))

from docx import Document
from docx.oxml import parse_xml
from PIL import Image
from docreader.parser import anydoc_word, winconvert
from docreader.parser.parser import Parser
from docreader.parser.registry import registry

parser = Parser()


def read(name, data, engine=""):
    return parser.parse_file(name, name.rsplit(".", 1)[1], data, engine)


def word_sample():
    word = Document()
    p = word.add_paragraph("诊断时限 ")
    p.add_run("100 ms").font.strike = True
    p.add_run(" 50 ms").bold = True
    p = word.add_paragraph("Ratio ")
    p._p.append(parse_xml(
        '<m:oMath xmlns:m="http://schemas.openxmlformats.org/officeDocument/2006/math">'
        '<m:f><m:num><m:r><m:t>V</m:t></m:r></m:num>'
        '<m:den><m:r><m:t>I</m:t></m:r></m:den></m:f></m:oMath>'
    ))
    table = word.add_table(rows=4, cols=2)
    table.cell(0, 0).text = "DID"
    table.cell(0, 1).text = "Byte"
    table.cell(1, 0).merge(table.cell(3, 0)).text = "0xF190"
    for n in range(1, 4):
        table.cell(n, 1).text = f"VIN{n}"
    image = io.BytesIO()
    Image.new("RGB", (240, 140), "green").save(image, format="PNG")
    for i in range(2):
        word.add_paragraph(f"Before{i}")
        word.add_picture(image)
        word.add_paragraph(f"After{i}")
    data = io.BytesIO()
    word.save(data)
    return data.getvalue()


def test_word():
    engine, = [e for e in registry.list_engines() if e["name"] == "anydoc"]
    assert engine["available"] and set(engine["file_types"]) == {"doc", "docx", "wps", "docm", "odt", "rtf"}
    source = word_sample()
    doc = read("规范.docx", source)
    assert doc.metadata.get("word_parser") == "anydoc", doc.metadata
    assert "~~100 ms~~" in doc.content and r"\frac{V}{I}" in doc.content
    assert doc.content.count("0xF190") == 3
    assert len(doc.images) == 2
    for i, path in enumerate(doc.images):
        assert doc.content.index(f"Before{i}") < doc.content.index(path) < doc.content.index(f"After{i}")
    assert "word_parser" not in read("规范.docx", source, "builtin").metadata
    native = anydoc_word._native
    try:
        anydoc_word._native = None
        assert read("规范.docx", source, "anydoc").content.count("0xF190") == 3
    finally:
        anydoc_word._native = native
    assert winconvert._worker is None
    print("Word equation, strike, merged DID, repeated images, builtin and fallback OK")


def test_office():
    samples = {ext: (fixtures / ext / name).read_bytes()
               for ext, name in (("doc", "text.doc"), ("ppt", "pres.ppt"), ("xls", "sheet.xls"))}
    assert read("table.xls", samples["xls"]).source_blocks
    assert winconvert._worker is None
    start = time.monotonic()
    ppt = read("报告.ppt", samples["ppt"], "markitdown")
    elapsed = time.monotonic() - start
    assert "| North | 42 |" in ppt.content and "Slide number: 2" in ppt.content
    worker = winconvert._worker
    assert worker.alive()
    assert not list(worker.home.rglob("dump.ini"))
    assert not (worker.home / "task").exists()
    print("First PPT including DLL initialization", round(elapsed, 3), "s")

    def convert(ext):
        data = winconvert.convert_office(samples[ext], ext)
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            expected = {"doc": "word/document.xml", "ppt": "ppt/presentation.xml", "xls": "xl/workbook.xml"}
            assert expected[ext] in archive.namelist()

    with ThreadPoolExecutor(2) as pool:
        list(pool.map(convert, ["xls", "ppt", "doc", "xls"]))
    doc = read("测试.doc", samples["doc"])
    assert doc.metadata.get("word_parser") == "anydoc"
    assert "~~struck~~" in doc.content and doc.images
    assert winconvert._worker is worker
    assert not list(worker.home.rglob("dump.ini"))
    winconvert.shutdown()
    assert not worker.home.exists()

    original = winconvert.TIMEOUT_SECONDS
    try:
        winconvert.TIMEOUT_SECONDS = 0
        try:
            convert("ppt")
        except TimeoutError:
            assert winconvert._worker is None
        else:
            raise AssertionError("Expected a timeout on cold start")
    finally:
        winconvert.TIMEOUT_SECONDS = original
    winconvert.IDLE_SECONDS = 0.3
    convert("ppt")
    home = winconvert._worker.home
    for _ in range(60):
        if not home.exists() and winconvert._worker is None:
            break
        time.sleep(0.1)
    assert not home.exists() and winconvert._worker is None
    print("Concurrent conversions, process reuse, timeout, restart and idle cleanup OK")


if __name__ == "__main__":
    try:
        test_word()
        test_office()
    finally:
        winconvert.shutdown()
