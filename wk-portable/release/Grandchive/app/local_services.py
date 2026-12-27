"""Portable offline inference, sharing the reader's ONNX Runtime installation."""
import base64, hmac, json, os, threading, logging, io, re
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from functools import lru_cache
import numpy as np
from portable_embedding import DIMENSIONS, EmbeddingSlot


class EmbeddingServer(HTTPServer):
    request_queue_size = 16

    def __init__(self, *args):
        super().__init__(*args)
        self.slot = EmbeddingSlot()
        self.ready = threading.Event()

    def service_actions(self):
        self.slot.idle()

    def server_close(self):
        if hasattr(self, 'slot'):
            self.slot.release()
        super().server_close()


class Encoder(BaseHTTPRequestHandler):
    def log_message(self,*args):pass
    def do_GET(self):
        if self.path != '/health':
            return self.send_error(404)
        self.send_response(200 if self.server.ready.is_set() else 503)
        self.send_header('Content-Length', '0')
        self.end_headers()
    def setup(self):
        super().setup()
        self.connection.settimeout(10)
    def answer(self,data):
        b=json.dumps(data,separators=(',',':')).encode()
        self.send_response(200)
        self.send_header('Content-Type','application/json')
        self.send_header('Content-Length',str(len(b)))
        self.end_headers()
        self.wfile.write(b)
    def do_POST(self):
        if self.path.rstrip('/')!='/v1/embeddings':return self.send_error(404)
        if not hmac.compare_digest(self.headers.get("Authorization",""),"Bearer "+os.environ["WK_EMBED_KEY"]):return self.send_error(401)
        try:
            n=int(self.headers.get('Content-Length','0'))
            if not 0<n<=8*1024**2: return self.send_error(413)
            req=json.loads(self.rfile.read(n))
            if not isinstance(req, dict):
                return self.send_error(400)
            name = req.get('model')
            kind = req.get('input_type', 'document')
            items = req.get('input')
            if isinstance(items, str):
                items = [items]
            if (not isinstance(name, str) or name not in DIMENSIONS or kind not in ('document', 'query')
                    or req.get('dimensions', DIMENSIONS[name]) != DIMENSIONS[name]
                    or not isinstance(items, list) or not 1 <= len(items) <= 1024
                    or not all(isinstance(t, str) for t in items)):
                return self.send_error(400)
        except (json.JSONDecodeError, UnicodeError, ValueError):
            return self.send_error(400)
        try:
            response = self.server.slot.batch(name, kind, items)
        except Exception:
            logging.exception("Local embedding failed")
            return self.send_error(500)
        self.answer(response)


def serve():
    server=EmbeddingServer(('127.0.0.1',19772),Encoder)
    threading.Thread(target=server.serve_forever,daemon=True).start()
    return server
lock=threading.Lock()
@lru_cache(1)
def engine():
    from rapidocr import RapidOCR
    return RapidOCR(params={'EngineConfig.onnxruntime.intra_op_num_threads':2,'EngineConfig.onnxruntime.inter_op_num_threads':1})
def recognize(blob):
    from PIL import Image
    try:
        with lock, Image.open(io.BytesIO(blob)) as img:
            if img.width*img.height>50000000:return ''
            img.thumbnail((2400,2400))
            a=engine()(np.asarray(img.convert('RGB'))[:,:,::-1].copy())
            return '\n'.join(a.txts or ())
    except Exception as e:
        logging.warning('OCR skipped: %s',type(e).__name__)
        return ''
def ocr_document(doc,ft):
    if ft not in ('pdf','png','jpg','jpeg','bmp','webp','tiff'):return
    body=doc.content or ''
    # Keep native page text and original image references; append OCR only for image-only pages.
    if ft=='pdf' and re.sub(r'!\[[^\]]*\]\([^\)]*\)','',body).strip() and not doc.metadata.get('scanned_page_count'):return
    for ref,content in (doc.images or {}).items():
        if ft=='pdf' and doc.metadata.get('scanned_page_count') and '_page_' not in ref:continue
        t=recognize(base64.b64decode(content))
        if not t.strip():continue
        start=len(doc.content)+2
        doc.content+='\n\n'+t
        page=re.search(r'(?:_page_|_p)(\d+)',ref)
        if ft=='pdf' and page:
            doc.source_blocks.append({'start':start,'end':start+len(t),'locator':{'type':'pdf','page':int(page[1]),'mapping':'exact'}})

def ocr_stream(stream):
    import tempfile
    from docreader.parser.stream import StreamedImage
    if not stream.document.metadata.get("scanned_page_count") and stream.document.metadata.get("image_source_type")!="scanned_pdf":return
    # Headers are sent before the first image in ReadStream. Spool, one page at a time.
    prior=stream._cleanup
    cache=tempfile.TemporaryDirectory()
    refs=[]
    def clean():
        try:cache.cleanup()
        finally:
            if prior:prior()
    stream._cleanup=clean
    try:
        for i,img in enumerate(stream.images):
            p=Path(cache.name)/str(i)
            p.write_bytes(img.image_data)
            refs.append((img.ref_path,p))
            doc=stream.document
            t=recognize(img.image_data)
            if t:
                page=re.search(r'_page_(\d+)',img.ref_path)
                start=len(doc.content)+2
                doc.content+='\n\n'+t
                if page:
                    doc.source_blocks.append({'start':start,'end':start+len(t),'locator':{'type':'pdf','page':int(page[1]),'mapping':'exact'}})
        stream.images=(StreamedImage(ref,p.read_bytes()) for ref,p in refs)
    except BaseException:
        stream.close()
        raise

