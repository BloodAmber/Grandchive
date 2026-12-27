"""Local embedding engines. All calls are serialized by the reader's HTTPServer."""
import logging
import os
from pathlib import Path
import struct
import subprocess
import threading
import time

import numpy as np

ROOT = Path(os.environ['WEKNORA_ROOT'])
MODELS = ROOT / 'runtime/embedding'
QWEN = 'Qwen3-Embedding-0.6B'
GTE = 'gte-small-zh'
DIMENSIONS = {QWEN: 1024, GTE: 512}
PROMPT = ('Instruct: Given a search query, retrieve relevant passages from technical '
          'documents that answer the query\nQuery: ')


def unit(v):
    norm = np.linalg.norm(v)
    if not np.isfinite(norm) or norm < 1e-8:
        raise ValueError('Invalid vector')
    return v / norm


class GTEEncoder:
    def __init__(self):
        import onnxruntime as ort
        from tokenizers import Tokenizer
        folder = MODELS/'gte'
        opt = ort.SessionOptions()
        opt.intra_op_num_threads = 2
        opt.inter_op_num_threads = 1
        self.model = ort.InferenceSession(str(folder/'model.onnx'), opt, providers=['CPUExecutionProvider'])
        self.tokenizer = Tokenizer.from_file(str(folder/'tokenizer.json'))
        self.tokenizer.no_padding()
        self.tokenizer.enable_truncation(512, stride=32)

    def encode(self, text, kind):
        tokens = self.tokenizer.encode(text)
        combined = np.zeros(DIMENSIONS[GTE], dtype=np.float32)
        used = 0
        for seq in [tokens, *tokens.overflowing]:
            ids = np.asarray([seq.ids], dtype=np.int64)
            cls = self.model.run(['cls'], {'input_ids': ids})[0][0]
            combined += unit(cls) * max(1, len(seq.ids) - (34 if used else 2))
            used += len(seq.ids)
        return unit(combined), used

    def close(self):
        self.model = self.tokenizer = None


class QwenEncoder:
    """Vulkan runs in a disposable worker. CPU never loads a GPU driver."""
    def __init__(self, allow_vulkan=True):
        self.proc = None
        self.device = None
        self.failed_vulkan = False
        self.vulkan = (allow_vulkan and self._automatic() and
                       (MODELS/'qwen/vulkan/ggml-vulkan.dll').is_file() and
                       (Path(os.environ['SystemRoot'])/'System32/vulkan-1.dll').is_file())

    @staticmethod
    def _automatic():
        try:
            policy = (ROOT/'config/embedding-device.txt').read_text(encoding='utf-8-sig').strip().lower()
        except FileNotFoundError:
            return True
        except (OSError, UnicodeError):
            logging.warning('Cannot read embedding-device.txt, using CPU')
            return False
        if policy not in ('auto', 'cpu'):
            logging.warning('Expected auto or cpu in embedding-device.txt, using CPU')
        return policy == 'auto'

    def _start(self):
        folder = MODELS/'qwen/cpu'
        env = {k: os.environ[k] for k in ('SystemRoot', 'WINDIR', 'TEMP', 'TMP', 'USERPROFILE',
                                            'LOCALAPPDATA', 'APPDATA', 'HOME') if k in os.environ}
        env['PATH'] = os.pathsep.join((str(ROOT/'runtime/python'), str(Path(env['SystemRoot'])/'System32')))
        command = [str(folder/'wk-embed.exe')]
        if self.vulkan:
            command.append('--vulkan')
            env['__GL_SHADER_DISK_CACHE_PATH'] = str(ROOT/'cache/profile')
        self.proc = subprocess.Popen(command, cwd=folder, env=env,
                                     creationflags=subprocess.CREATE_NO_WINDOW,
                                     stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        self.device = None

    def encode(self, text, kind):
        data = ((PROMPT if kind == 'query' else '') + text).encode('utf8')
        if len(data) > 8 * 1024 * 1024:
            raise ValueError('Embedding input exceeds worker limit')
        try:
            return self._request(data)
        except (OSError, RuntimeError, ValueError) as exc:
            if not self.vulkan:
                raise
            # Replay exactly this input with the original tokenizer and Q8 file.
            # The slot remembers a broken driver across model swaps and idle unloads.
            self.failed_vulkan = True
            self.close()
            self.vulkan = False
            logging.warning('Qwen3 Vulkan unavailable (%s). Retrying on CPU until service restart.', exc)
            return self._request(data)

    def _request(self, data):
        if self.proc is None:
            self._start()
        proc = self.proc
        # Bound a hung GPU initialization and leave time for the CPU retry.
        timer = threading.Timer(45 if self.vulkan else 175, proc.kill)
        timer.daemon = True
        timer.start()
        try:
            device = self.device
            if device is None and self.vulkan:
                hello = proc.stdout.readline(300)
                if not hello.startswith(b'WK-VK1 ') or not hello.endswith(b'\n'):
                    raise RuntimeError(f'Vulkan initialization failed (status {proc.poll()})')
                device = hello[7:].decode('utf8', 'replace').strip()
                if not device:
                    raise RuntimeError('Vulkan worker returned no device')
            proc.stdin.write(struct.pack('<I', len(data)) + data)
            proc.stdin.flush()
            size = 4 + DIMENSIONS[QWEN] * 4
            raw = proc.stdout.read(size)
            if len(raw) != size:
                raise RuntimeError(f'Qwen worker stopped (status {proc.poll()})')
            used, = struct.unpack_from('<I', raw)
            if used < 1 or used > 2 * len(data) + 1:
                raise RuntimeError('Invalid token count')
            embedding = unit(np.frombuffer(raw, dtype='<f4', offset=4))
            if self.device is None:
                self.device = device if self.vulkan else 'CPU'
                logging.info('Qwen3 embedding backend=%s device=%s',
                             'Vulkan' if self.vulkan else 'CPU', self.device)
            return embedding, used
        finally:
            timer.cancel()

    def close(self):
        proc, self.proc = self.proc, None
        if proc is None:
            return
        try:
            proc.stdin.close()
        except OSError:
            pass
        try:
            proc.wait(timeout=4)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()
        proc.stdout.close()


class EmbeddingSlot:
    """One active engine, one private worker at most, no model loaded on startup."""
    def __init__(self):
        self.name = self.encoder = None
        self.last_use = 0
        self.allow_vulkan = True

    def release(self):
        if self.encoder is not None:
            if self.name == QWEN and self.encoder.failed_vulkan:
                self.allow_vulkan = False
            self.encoder.close()
            logging.info('Unloaded local embedding %s', self.name)
        self.name = self.encoder = None

    def idle(self):
        if self.encoder is not None and time.monotonic() - self.last_use >= 180:
            self.release()

    def batch(self, name, kind, items):
        if name not in DIMENSIONS:
            raise ValueError('Unknown local embedding model')
        if name != self.name:
            self.release()
            self.encoder = QwenEncoder(self.allow_vulkan) if name == QWEN else GTEEncoder()
            self.name = name
            logging.info('Loaded local embedding %s', name)
        try:
            data = []
            total = 0
            for i, text in enumerate(items):
                vec, count = self.encoder.encode(text, kind)
                if vec.shape != (DIMENSIONS[name],):
                    raise ValueError('Unexpected vector dimension')
                total += count
                data.append(dict(object='embedding', index=i, embedding=vec.tolist()))
            self.last_use = time.monotonic()
            return dict(object='list', model=name, data=data, usage=dict(prompt_tokens=total, total_tokens=total))
        except Exception:
            self.release()
            raise
