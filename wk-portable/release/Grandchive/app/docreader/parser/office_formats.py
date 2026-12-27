"""Portable adapters for Office containers, OpenDocument and rich text.

Keep the original for storage/preview. Only parser inputs are normalized.
"""
import io
import logging
import re
from zipfile import ZipFile

from lxml import etree

from docreader.models.document import Document
from docreader.parser import anydoc_word
from docreader.parser.base_parser import BaseParser
from docreader.parser.docx2_parser import Docx2Parser
from docreader.parser.excel_parser import ExcelParser
from docreader.parser.markitdown_parser import MarkitdownParser

logger = logging.getLogger(__name__)
_OFFICE = "urn:oasis:names:tc:opendocument:xmlns:"
_NS = {name: _OFFICE + name + ":1.0" for name in ("office", "presentation", "text")}
_NS["draw"] = _OFFICE + "drawing:1.0"
_SLIDE = re.compile(r"(?m)^<!-- Slide number: (\d+) -->[ \t]*$")
_MAIN = {
    "docm": ("word/document.xml", "wordprocessingml.document"),
    "pptm": ("ppt/presentation.xml", "presentationml.presentation"),
}


def _convert(content, fmt):
    from docreader.parser.winconvert import convert_office
    return convert_office(content, fmt)


def _native_text(content, fmt):
    text = anydoc_word._native.to_markdown_bytes(content, fmt)
    if not text.strip():
        raise ValueError("No readable text in " + fmt)
    return Document(content=text, metadata={"office_parser": "anydoc", "format": fmt})


def _xml(data):
    return etree.fromstring(data, etree.XMLParser(resolve_entities=False, no_network=True))


def _document_copy(content, ext):
    # python-pptx and python-docx require a standard main part MIME type.
    # Neither reader runs VBA. Discard embedded VBA parts in this memory copy.
    part, kind = _MAIN[ext]
    with ZipFile(io.BytesIO(content)) as src:
        if part not in src.namelist():
            raise ValueError("Missing Office main part for " + ext)
        root = _xml(src.read("[Content_Types].xml"))
        found = False
        for entry in list(root):
            if entry.get("PartName") == "/" + part:
                entry.set("ContentType", "application/vnd.openxmlformats-officedocument." + kind + ".main+xml")
                found = True
            elif "vbaproject" in entry.get("ContentType", "").lower():
                root.remove(entry)
        if not found:
            raise ValueError("Missing Office main content type")
        out = io.BytesIO()
        with ZipFile(out, "w") as dest:
            for info in src.infolist():
                name = info.filename
                if name.lower().split("/")[-1].startswith("vbaproject"):
                    continue
                if name == "[Content_Types].xml":
                    blob = etree.tostring(root, encoding="utf8", xml_declaration=True)
                elif name.endswith(".rels"):
                    rels = _xml(src.read(info))
                    for rel in list(rels):
                        if "vbaproject" in rel.get("Type", "").lower():
                            rels.remove(rel)
                    blob = etree.tostring(rels, encoding="utf8", xml_declaration=True)
                else:
                    blob = src.read(info)
                dest.writestr(name, blob, compress_type=info.compress_type)
    return out.getvalue()


def _odf_xml(content, typ):
    with ZipFile(io.BytesIO(content)) as z:
        root = _xml(z.read("content.xml"))
    body = root.find("office:body/office:" + typ, _NS)
    if body is None:
        raise ValueError("Mismatched or encrypted OpenDocument file")
    return body


class OfficeWordParser(BaseParser):
    use_anydoc = False

    def parse_into_text(self, content):
        ft = self.file_type
        native = self.use_anydoc and anydoc_word._native is not None
        if ft == "docm":
            data = _document_copy(content, ft)
        else:
            if ft == "odt":
                body = _odf_xml(content, "text")
                complex_layout = bool(body.xpath(".//draw:image | .//*[local-name()='covered-table-cell']",
                                                 namespaces=_NS))
            elif ft == "rtf" and content.lstrip().startswith(b"{\\rtf"):
                # Math previews are redundant bitmaps, not document figures.
                figures = content.count(b"\\pict") > content.count(b"\\mmathPict")
                complex_layout = figures or bool(re.search(rb"\\(?:object|clvmgf|clvmrg|ansicpg9\d\d)\b", content))
            else:
                raise ValueError("Invalid rich-text document")
            # Native math preserves LaTeX. DOCX normalization keeps inline
            # pictures and repeats vertically merged identifiers across rows.
            if native and not complex_layout:
                try:
                    return _native_text(content, ft)
                except (anydoc_word._native.ConvertError, ValueError):
                    logger.info("Trying OfficeKit for %s", ft)
            try:
                data = _convert(content, ft)
            except (RuntimeError, TimeoutError, ValueError):
                if not native or not complex_layout:
                    raise
                return _native_text(content, ft)
        reader = anydoc_word.AnyDocWordParser if native else Docx2Parser
        return reader(file_name=self.file_name, file_type="docx").parse(data)


class NativeOfficeWordParser(OfficeWordParser):
    use_anydoc = True


def _preserve_sheet_values(content):
    """Keep zero-padded identifiers and uncached expressions without running VBA."""
    from openpyxl.formula.tokenizer import TokenizerError
    from openpyxl.formula.translate import Translator, TranslatorError

    ns = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
    changes = {}
    with ZipFile(io.BytesIO(content)) as z:
        widths = {}
        if "xl/styles.xml" in z.namelist():
            styles = _xml(z.read("xl/styles.xml"))
            masks = {item.get("numFmtId"): len(item.get("formatCode"))
                     for item in styles.findall(ns + "numFmts/" + ns + "numFmt")
                     if re.fullmatch(r"0{2,32}", item.get("formatCode", ""))}
            for i, xf in enumerate(styles.findall(ns + "cellXfs/" + ns + "xf")):
                if xf.get("numFmtId") in masks:
                    widths[str(i)] = masks[xf.get("numFmtId")]
        for name in z.namelist():
            if not name.startswith("xl/worksheets/") or not name.endswith(".xml"):
                continue
            sheet = z.read(name)
            if not widths and b"<f" not in sheet and b":f" not in sheet:
                continue
            root = _xml(sheet)
            changed = False
            if widths:
                for cell in root.iter(ns + "c"):
                    width = widths.get(cell.get("s", "0"))
                    if not width or cell.get("t", "n") != "n":
                        continue
                    value = cell.find(ns + "v")
                    if value is not None and re.fullmatch(r"[0-9]+(?:\.0+)?", value.text or ""):
                        cell.set("t", "str")
                        value.text = value.text.split(".")[0].zfill(width)
                        changed = True
            shared = {}
            for formula in root.iter(ns + "f"):
                cell = formula.getparent()
                if cell.tag != ns + "c":
                    continue
                expr = formula.text
                group = formula.get("si") if formula.get("t") == "shared" else None
                if group is not None and expr and cell.get("r"):
                    shared[group] = (expr, cell.get("r"))
                if cell.get("t", "n") != "n":
                    continue
                value = cell.find(ns + "v")
                if value is not None and value.text:
                    continue
                # A shared formula is stored only in its first cell. Translate
                # relative references for each missing result, never calculate.
                if not expr and group in shared and cell.get("r"):
                    template, origin = shared[group]
                    try:
                        expr = Translator("=" + template, origin=origin).translate_formula(cell.get("r"))[1:]
                    except (TokenizerError, TranslatorError, ValueError, TypeError, IndexError):
                        logger.warning("Cannot translate shared formula at %s", cell.get("r"))
                if not expr:
                    continue
                if value is None:
                    value = etree.SubElement(cell, ns + "v")
                cell.set("t", "str")
                value.text = "=" + expr
                changed = True
            if changed:
                changes[name] = etree.tostring(root, encoding="UTF-8", xml_declaration=True)
        if not changes:
            return content
        out = io.BytesIO()
        with ZipFile(out, "w") as dest:
            for entry in z.infolist():
                data = changes.get(entry.filename) or z.read(entry)
                dest.writestr(entry.filename, data, compress_type=entry.compress_type)
        return out.getvalue()


class OfficeSheetParser(ExcelParser):
    def parse_into_text(self, content):
        ft = self.file_type
        if ft == "ods":
            _odf_xml(content, "spreadsheet")
        else:
            with ZipFile(io.BytesIO(content)) as z:
                part = "xl/workbook.bin" if ft == "xlsb" else "xl/workbook.xml"
                if part not in z.namelist():
                    raise ValueError("Missing workbook part for " + ft)
                # Some non-Excel writers omit the package manifest. OfficeKit
                # waits for format selection, but AnyDoc can read BIFF12 directly.
                if ft == "xlsb" and "[Content_Types].xml" not in z.namelist():
                    if anydoc_word._native is None:
                        raise ValueError("Missing XLSB content types")
                    return _native_text(content, "xlsx")
        # Keep workbook coordinates through the existing merged-cell and
        # row locator pipeline. Read XML workbooks directly without VBA.
        if ft in ("ods", "xlsb"):
            # A text-only fallback can silently drop columns and row numbers.
            # Surface conversion failures so the file can be retried.
            content = _convert(content, ft)
        content = _preserve_sheet_values(content)
        return ExcelParser(
            file_name=self.file_name, file_type="xlsx",
            xlsx_first_row_as_header=self.xlsx_first_row_as_header,
            xlsx_percent_as_text=True if self.xlsx_percent_as_text is None else self.xlsx_percent_as_text,
        ).parse(content)


def _slide_notes(body):
    text = "{" + _NS["text"] + "}"
    notes = []
    for page in body.findall("draw:page", _NS):
        lines = []
        for p in page.findall("presentation:notes//text:p", _NS):
            for element in p.iter():
                if element.tag == text + "s":
                    count = element.get(text + "c", "1")
                    element.text = " " * min(256, int(count) if count.isdecimal() and len(count) < 6 else 1)
                elif element.tag == text + "tab":
                    element.text = "\t"
                elif element.tag == text + "line-break":
                    element.text = "\n"
            line = "".join(p.itertext()).strip()
            if line:
                lines.append(line)
        notes.append(lines)
    return notes


class OfficeSlidesParser(BaseParser):
    def parse_into_text(self, content):
        notes = None
        if self.file_type == "pptm":
            pptx = _document_copy(content, "pptm")
        else:
            notes = _slide_notes(_odf_xml(content, "presentation"))
            pptx = _convert(content, "odp")
        doc = MarkitdownParser(file_name=self.file_name, file_type="pptx").parse(pptx)
        headers = list(_SLIDE.finditer(doc.content))
        numbers = [int(h[1]) for h in headers]
        if not headers or numbers != list(range(1, len(headers) + 1)):
            raise ValueError("Could not confirm slide order")
        if notes is not None and len(numbers) != len(notes):
            raise ValueError("OpenDocument slide count changed during conversion")

        # Impress can omit speaker notes in the PPTX export. Restore only
        # missing lines on the corresponding slide, never append a global list.
        text = []
        start = 0
        for index, marker in enumerate(headers):
            end = headers[index + 1].start() if index + 1 < len(headers) else len(doc.content)
            slide = doc.content[marker.start():end].rstrip()
            if notes:
                exported = {s.strip() for s in slide.partition("### Notes:")[2].splitlines()}
                missing = [line for line in notes[index] if line not in exported]
                if missing:
                    if "### Notes:" not in slide:
                        slide += "\n\n### Notes:"
                    slide += "\n" + "\n".join(missing)
            text.append(slide)
            doc.source_blocks.append({"start": start, "end": start + len(slide),
                                      "locator": {"type": "slide", "slide": index + 1}})
            start += len(slide) + 2
        doc.content = "\n\n".join(text)
        return doc
