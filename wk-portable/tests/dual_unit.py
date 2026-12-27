"""Run with the extracted runtime Python in a disposable WeKnora directory."""
import json
import http.client
import os
from pathlib import Path
import secrets
import threading
import time

os.environ['WEKNORA_ROOT'] = str(Path.cwd())
os.environ['WK_EMBED_KEY'] = secrets.token_hex(32)
import numpy as np
from local_services import EmbeddingServer, Encoder
from portable_embedding import QWEN, GTE, DIMENSIONS

def request(model, texts, kind='document', expect=200, auth=True):
    conn = http.client.HTTPConnection('127.0.0.1', server.server_port, timeout=150)
    body = json.dumps(dict(input=texts, input_type=kind, model=model),ensure_ascii=False).encode()
    conn.request('POST','/v1/embeddings',body,{'Authorization':'Bearer '+os.environ['WK_EMBED_KEY']} if auth else {})
    r = conn.getresponse()
    raw = r.read()
    conn.close()
    assert r.status == expect, (r.status, raw[:80])
    if expect != 200:
        return
    data = json.loads(raw)
    assert data['model'] == model
    assert [t['index'] for t in data['data']] == list(range(len(texts)))
    v = np.array([item['embedding'] for item in data['data']])
    assert v.shape == (len(texts),DIMENSIONS[model])
    assert np.allclose(np.linalg.norm(v,axis=1), 1., atol=1.e-5)
    return v

if __name__ == '__main__':
    with EmbeddingServer(('127.0.0.1',0),Encoder) as server:
        thread=threading.Thread(target=server.serve_forever,daemon=True)
        thread.start()
        try:
            request(GTE,['x'],auth=False,expect=401)
            request('unknown',['x'],expect=400)
            assert server.slot.encoder is None
            for model in [GTE,QWEN,GTE,QWEN]:
                texts=['0xF190','0xF191','VIN 车辆识别码', '电驱动系统绝缘性能测试。'*190, '0xF190']
                vec=request(model,texts)
                assert not np.allclose(vec[0],vec[1])
                assert vec[0]@vec[4]>.9999
                if model == QWEN:
                    proc=server.slot.encoder.proc
                    assert not np.allclose(vec[2],request(model,[texts[2]],'query')[0])
                elif 'proc' in globals():
                    assert proc.poll()==0
                print(model,'batch, token windows, shape, normalization and worker swap OK',flush=True)
            server.slot.last_use=time.monotonic()-181
            for _ in range(30):
                if server.slot.encoder is None: break
                time.sleep(.2)
            assert server.slot.encoder is None and proc.poll()==0
            print('Idle unload and authorization OK',flush=True)
        finally:
            server.shutdown()
            thread.join()
