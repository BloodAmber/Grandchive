"""Nine additional Office formats. Run with the bundle's Python via document_integration.py."""
import io
from pathlib import Path
import sys
from zipfile import ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parent))
from document_parsers import fixtures, parser, read, winconvert, word_sample
from docreader.parser.office_formats import _document_copy
from lxml import etree
from openpyxl import Workbook
from PIL import Image
from pptx import Presentation
from pptx.util import Inches


def package(data, ext):
    """Make real macro-enabled content types with a non-executable binary marker."""
    part, mime = {
        "docm": ("word/document.xml", "ms-word.document.macroEnabled"),
        "pptm": ("ppt/presentation.xml", "ms-powerpoint.presentation.macroEnabled"),
        "xlsm": ("xl/workbook.xml", "ms-excel.sheet.macroEnabled"),
        "xltx": ("xl/workbook.xml", "openxmlformats-officedocument.spreadsheetml.template"),
    }[ext]
    directory, filename = part.split("/")
    rels = f"{directory}/_rels/{filename}.rels"
    output = io.BytesIO()
    macro = ext.endswith("m")
    with ZipFile(io.BytesIO(data)) as src, ZipFile(output, "w") as dst:
        for name in src.namelist():
            blob = src.read(name)
            if name == "[Content_Types].xml":
                root = etree.fromstring(blob)
                main, = [e for e in root if e.get("PartName") == "/" + part]
                main.set("ContentType", "application/vnd." + mime + ".main+xml")
                if macro:
                    etree.SubElement(root, "Override", PartName=f"/{directory}/vbaProject.bin",
                                     ContentType="application/vnd.ms-office.vbaProject")
                blob = etree.tostring(root)
            elif macro and name == rels:
                root = etree.fromstring(blob)
                etree.SubElement(root, "Relationship", Id="rId999", Target="vbaProject.bin",
                                 Type="http://schemas.microsoft.com/office/2006/relationships/vbaProject")
                blob = etree.tostring(root)
            dst.writestr(name, blob)
        if macro:
            dst.writestr(f"{directory}/vbaProject.bin", b"INERTTESTMARKER")
    return output.getvalue()


def slides():
    deck = Presentation()
    for n, color in enumerate(("blue", None, "green", "blue"), 1):
        slide = deck.slides.add_slide(deck.slide_layouts[6])
        slide.shapes.add_textbox(0, 0, Inches(6), Inches(1)).text = f"Waveform{n}"
        slide.notes_slide.notes_text_frame.text = f"ReviewNote{n} 测试结论"
        if color:
            image = io.BytesIO()
            Image.new("RGB", (210, 110), color).save(image, format="PNG")
            slide.shapes.add_picture(image, 0, Inches(2))
    out = io.BytesIO()
    deck.save(out)
    return package(out.getvalue(), "pptm")


def workbook(ext):
    book = Workbook()
    sheet = book.active
    sheet.title = "通信"
    sheet.append(["DID", "线号", "成功率", "校验"])
    sheet.append(["Signal" + ext.upper(), 123, 0.875, "=B2+1"])
    sheet["B2"].number_format = "00000"
    sheet["C2"].number_format = "0.0%"
    sheet.merge_cells("A2:A4")
    sheet["B4"] = "N/A"
    book.create_sheet("扩展")["C7"] = "U0009"
    out = io.BytesIO()
    book.save(out)
    return package(out.getvalue(), ext)


def shared_formula(data):
    """Only the first cell has a cached number and the shared expression."""
    ns = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
    out = io.BytesIO()
    with ZipFile(io.BytesIO(data)) as src, ZipFile(out, "w") as dst:
        for name in src.namelist():
            contents = src.read(name)
            if name == "xl/worksheets/sheet1.xml":
                root = etree.fromstring(contents)
                first = root.find(f".//{ns}c[@r='D2']")
                first.find(ns + "f").attrib.update({"t": "shared", "si": "3", "ref": "D2:D4"})
                first.find(ns + "v").text = "124"
                for n in (3, 4):
                    row = root.find(f".//{ns}row[@r='{n}']")
                    cell = etree.SubElement(row, ns + "c", r=f"D{n}")
                    etree.SubElement(cell, ns + "f", t="shared", si="3")
                contents = etree.tostring(root)
            dst.writestr(name, contents)
    return out.getvalue()


def main(folder):
    samples = {"docm": package(word_sample(), "docm"), "pptm": slides(),
               "xlsm": workbook("xlsm"), "xltx": workbook("xltx"),
               "xlsb": (folder / "probe.xlsb").read_bytes()}
    for ext, name in (("ods", "sheet"), ("odt", "text"), ("odp", "pres"), ("rtf", "handmade-math")):
        samples[ext] = (fixtures / ext / (name + "." + ext)).read_bytes()
    docs = {}
    for ext, data in samples.items():
        name = "probe." + ext
        (folder / name).write_bytes(data)
        d = parser.parse_file_stream(name, ext.upper(), data).document
        assert d.content.strip() and "INERTTESTMARKER" not in d.content
        docs[ext] = d
        print(ext, len(d.content), "characters,", len(d.images), "images,", len(d.source_blocks), "locators")
    for ext in ("docm", "pptm"):
        with ZipFile(io.BytesIO(_document_copy(samples[ext], ext))) as z:
            assert all("vbaproject" not in n.lower() for n in z.namelist())
            assert not any(b"vbaproject" in z.read(n).lower() for n in z.namelist() if n.endswith(".rels"))
    doc = docs["docm"]
    assert len(doc.images) == 2 and doc.content.count("0xF190") == 3
    assert "~~100 ms~~" in doc.content and r"\frac{V}{I}" in doc.content
    assert "~~struck~~" in docs["odt"].content and docs["odt"].images
    assert r"\sqrt" in docs["rtf"].content and r"\frac" in docs["rtf"].content
    assert r"\sqrt{x}" in read("math.odt", (fixtures / "odt/handmade-math.odt").read_bytes()).content
    assert read("图文.rtf", (fixtures / "rtf/text.rtf").read_bytes()).images
    phrase = "诊断数据 车型 0xF190"
    gbk = br"{\rtf1\ansi\ansicpg936\deff0 {\fonttbl{\f0\fnil\fcharset134 SimSun;}}\f0 "
    gbk += b"".join(b"\\'%02x" % i for i in phrase.encode("gbk")) + br"\par}"
    assert phrase in read("中文.rtf", gbk).content
    formulas = read("shared.xlsm", shared_formula(samples["xlsm"])).content
    assert all(value in formulas for value in ("D: 124", "D: =B3+1", "D: =B4+1")), formulas
    for ext in ("xlsm", "xltx"):
        doc = docs[ext]
        assert doc.content.count("Signal" + ext.upper()) == 3
        assert all(token in doc.content for token in ("00123", "87.5%", "=B2+1", "N/A", "U0009")), doc.content
        loc = doc.source_blocks[-1]["locator"]
        assert loc["sheet"] == "扩展" and loc["row_start"] == 7
        header = parser.parse_file("test." + ext, ext, samples[ext], "builtin",
                                   {"xlsx_first_row_as_header": "true", "xlsx_percent_as_text": "false"})
        assert "线号: 00123" in header.content and "成功率: 0.875" in header.content
        assert header.source_blocks[0]["locator"]["row_start"] == 2
    binary = docs["xlsb"]
    assert binary.content.count("BusSignal") == 3 and "00123" in binary.content, binary.content
    assert "U0012" in binary.content and binary.source_blocks[-1]["locator"]["sheet"] == "NETWORK"
    assert "15.5%" in docs["ods"].content and "B: Span two" in docs["ods"].content
    for ext, count in (("pptm", 4), ("odp", 2)):
        doc = docs[ext]
        assert len(doc.source_blocks) == count
        for i, block in enumerate(doc.source_blocks, 1):
            slide = doc.content[block["start"]:block["end"]]
            assert block["locator"]["slide"] == i
            if ext == "pptm":
                assert f"ReviewNote{i}" in slide and f"Waveform{i}" in slide
                assert sum(path in slide for path in doc.images) == (0 if i == 2 else 1)
            else:
                assert ("intro slide." if i == 1 else "mention the table.") in slide
        if ext == "odp":
            assert "| North | 42 |" in doc.content
    assert len(docs["pptm"].images) == 3 and len(set(docs["pptm"].images.values())) == 2
    print("PASS: Office formats, source positions, image placement, notes, GBK, header and percentage overrides")


if __name__ == "__main__":
    try:
        main(Path(sys.argv[1]))
    finally:
        winconvert.shutdown()
