"""Word imports for Grandchive. Use the local native binding, never hosted OCR."""
from __future__ import annotations

import base64
import io
import logging
import posixpath
import re
import uuid
import zipfile
from urllib.parse import unquote

from lxml import etree

from docreader.models.document import Document
from docreader.parser.base_parser import BaseParser
from docreader.parser.doc_parser import DocParser
from docreader.parser.docx2_parser import Docx2Parser
from docreader.parser.docx_merge import fill_vertical_merged_cells_docx

logger = logging.getLogger(__name__)
_WORD = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_REL = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
_OLE = bytes.fromhex("d0cf11e0a1b11ae1")

try:
    from anydoc import _anydoc as _native
except (ImportError, OSError):
    _native = None


def available(_overrides=None):
    return (_native is not None, "" if _native else "AnyDoc native module unavailable")


def _xml(data):
    return etree.fromstring(data, etree.XMLParser(resolve_entities=False, no_network=True))


def _mark_images(data: bytes):
    """Give ordinary raster images unique locations in the Word text.

    The native Markdown serializer alone emits only alt text for embedded
    images. Substitute placeholders in a temporary DOCX, then restore the
    references after conversion. Unsupported drawings use the existing reader.
    """
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        media = {n for n in z.namelist() if n.startswith("word/media/") and not n.endswith("/")}
        if not media:
            return data, {}
        body = _xml(z.read("word/document.xml"))
        relationships = _xml(z.read("word/_rels/document.xml.rels"))
        paths = {
            rel.get("Id"): posixpath.normpath(posixpath.join("word", unquote(rel.get("Target", "")))).lstrip("/")
            for rel in relationships
            if rel.get("Type", "").endswith("/image") and rel.get("TargetMode") != "External"
        }
        images = {}
        seen = set()
        for node in body.xpath("//*[local-name()='drawing' or local-name()='pict']"):
            refs = node.xpath(".//*[local-name()='blip' or local-name()='imagedata']")
            if not refs:
                continue  # Text boxes and other non-image drawings stay intact.
            if node.getparent().tag != _WORD + "r":
                raise ValueError("Complex drawing layout")
            if len(refs) != 1 or node.find(".//" + _WORD + "txbxContent") is not None:
                raise ValueError("Unsupported drawing")
            ref = refs[0]
            source = paths.get(ref.get(_REL + "embed") or ref.get(_REL + "id"))
            if source not in media or not source.lower().endswith((".png", ".jpeg", ".jpg", ".gif", ".webp", ".bmp")):
                raise ValueError("Unresolved or vector image")
            marker = "GCIMG" + uuid.uuid4().hex
            token = etree.Element(_WORD + "t")
            token.text = marker
            node.getparent().replace(node, token)
            seen.add(source)
            images[marker] = source
        if seen != media:
            raise ValueError("Image outside the main document")
        cache = {path: base64.b64encode(z.read(path)).decode("ascii") for path in seen}
        payload = io.BytesIO()
        with zipfile.ZipFile(payload, "w") as tmp:
            for entry in z.infolist():
                value = (etree.tostring(body, encoding="UTF-8", xml_declaration=True)
                         if entry.filename == "word/document.xml" else z.read(entry))
                tmp.writestr(entry.filename, value, compress_type=entry.compress_type)
        return payload.getvalue(), {
            token: (posixpath.splitext(path)[1].lower(), cache[path]) for token, path in images.items()
        }


class AnyDocWordParser(BaseParser):
    def parse_into_text(self, content: bytes) -> Document:
        if content.startswith(_OLE):
            # The native binary DOC reader does not repeat merged values. Bring
            # it through the same DOCX normalization as modern Word documents.
            converted = DocParser(file_name=self.file_name, file_type=self.file_type).convert_bytes_to_docx(content)
            if not converted:
                raise ValueError("Failed to convert legacy Word document")
            content = converted
        if _native is not None:
            try:
                normalized = fill_vertical_merged_cells_docx(content)
                data, images = _mark_images(normalized)
                text = _native.to_markdown_bytes(data, "docx")
                if not text.strip():
                    raise ValueError("Empty Word result")
                refs = {}
                def restore(match):
                    token = match.group()
                    if token not in images:
                        return token
                    extension, payload = images[token]
                    path = "images/" + token + extension
                    if path in refs:
                        raise ValueError("Duplicate image position")
                    refs[path] = payload
                    return f"![]({path})"

                text = re.sub(r"GCIMG[0-9a-f]{32}", restore, text)
                if len(refs) != len(images):
                    raise ValueError("Lost image position")
                return Document(content=text, images=refs, metadata={"word_parser": "anydoc"})
            except Exception as error:
                logger.warning("Word parser using DocReader fallback (%s)", type(error).__name__)
        return Docx2Parser(file_name=self.file_name, file_type="docx").parse_into_text(content)
