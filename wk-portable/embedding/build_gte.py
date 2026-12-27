"""Export the pinned thenlper/gte-small-zh BERT checkpoint as a single-sequence ONNX encoder.
The service never pads or concatenates inputs. Use CLS before the BERT pooler.
"""
from pathlib import Path
import hashlib
import json
import shutil
import sys

BASE = Path(__file__).absolute().parents[1]
CACHE = BASE / 'cache/dual-embed'
OUT = BASE / 'release/Grandchive/runtime/embedding/gte'
sys.path.insert(0, str(CACHE / 'build'))

import numpy as np
import onnx
from onnx import TensorProto as T, helper as h, numpy_helper
import onnxruntime as ort
from onnxruntime.quantization import quantize_dynamic, QuantType
from safetensors.numpy import load_file


def checked(filename, digest):
    path = CACHE / filename
    if hashlib.sha256(path.read_bytes()).hexdigest() != digest:
        raise RuntimeError('Unexpected GTE input: ' + filename)
    return path


def export(weights, quantize_vocab):
    nodes, tensors = [], []

    def constant(name, data, dtype=np.float32):
        tensors.append(numpy_helper.from_array(np.asarray(data, dtype=dtype), name))
        return name

    def op(kind, *inputs, **kwargs):
        name = kind + '_' + str(len(nodes))
        nodes.append(h.make_node(kind, list(inputs), [name], name=name, **kwargs))
        return name

    def norm(x, key):
        return op('LayerNormalization', x, constant(key+'.weight', weights[key+'.weight']),
                  constant(key+'.bias', weights[key+'.bias']), epsilon=1e-12, axis=-1)

    def linear(x, key):
        w = constant(key+'.weight', weights[key+'.weight'].T)
        return op('Add', op('MatMul', x, w), constant(key+'.bias', weights[key+'.bias']))

    zero = constant('zero', 0, np.int64)
    one = constant('one', 1, np.int64)
    positions = op('Range', zero, op('Gather', op('Shape', 'input_ids'), one), one)
    pos = op('Gather', constant('position', weights['embeddings.position_embeddings.weight']), positions)
    token_type = constant('segment', weights['embeddings.token_type_embeddings.weight'][0])
    vocab = weights['embeddings.word_embeddings.weight'].astype(np.float32)
    if quantize_vocab:
        # Quantize per word and dequantize only the rows selected for this text.
        scales = np.maximum(np.abs(vocab).max(axis=1, keepdims=True) / 127, 1e-10)
        rows = op('Gather', constant('tokens', np.rint(vocab/scales), np.int8), 'input_ids')
        word = op('Mul', op('Cast', rows, to=T.FLOAT), op('Gather', constant('scales', scales), 'input_ids'))
    else:
        word = op('Gather', constant('tokens', vocab), 'input_ids')
    x = norm(op('Add', op('Add', word, token_type), pos), 'embeddings.LayerNorm')
    heads = constant('heads', [1, -1, 8, 64], np.int64)
    hidden = constant('hidden', [1, -1, 512], np.int64)
    scale = constant('scale', 1/8)
    half = constant('half', .5)
    unit = constant('unit', 1.)
    sqrt2 = constant('sqrt2', np.sqrt(2))
    for layer in range(6):
        prefix = f'encoder.layer.{layer}.'
        def project(name, axes):
            p = linear(x, prefix + 'attention.self.' + name)
            return op('Transpose', op('Reshape', p, heads), perm=axes)
        q = project('query', [0,2,1,3])
        k = project('key', [0,2,3,1])
        v = project('value', [0,2,1,3])
        scores = op('Softmax', op('Mul', op('MatMul', q, k), scale), axis=-1)
        joined = op('Reshape', op('Transpose', op('MatMul', scores, v), perm=[0,2,1,3]), hidden)
        x = norm(op('Add', x, linear(joined, prefix+'attention.output.dense')), prefix+'attention.output.LayerNorm')
        ff = linear(x, prefix+'intermediate.dense')
        gelu = op('Mul', op('Mul', ff, half), op('Add', unit, op('Erf', op('Div', ff, sqrt2))))
        x = norm(op('Add', x, linear(gelu, prefix+'output.dense')), prefix+'output.LayerNorm')
    nodes.append(h.make_node('Gather', [x, zero], ['cls'], axis=1, name='cls'))
    graph = h.make_graph(nodes, 'gte-small-zh', [h.make_tensor_value_info('input_ids', T.INT64, [1,'length'])],
                         [h.make_tensor_value_info('cls', T.FLOAT, [1,512])], tensors)
    model = h.make_model(graph, opset_imports=[h.make_opsetid('', 17)])
    onnx.checker.check_model(model)
    return model


def main():
    source = checked('model.safetensors', '08045028316ab4071f5e2b2926acdb36a8c21ffc4fe709991e1171650ec61281')
    tokenizer = checked('tokenizer.json', '8e8184f15735871c9ce79b8b4a9b55c4daa10fe0f7aa8aa41c71ea90c045b523')
    assert json.loads(tokenizer.read_bytes())['normalizer']['lowercase']
    weights = load_file(str(source))
    # ONNX's native Windows shape inference needs an ASCII file argument.
    stage = CACHE.relative_to(Path.cwd())/'gte-packed.onnx'
    target = stage.with_name('gte-int8.onnx')
    onnx.save(export(weights, True), str(stage))
    quantize_dynamic(str(stage), str(target), op_types_to_quantize=['MatMul'], per_channel=True,
                     weight_type=QuantType.QInt8, extra_options={'MatMulConstBOnly': True})
    onnx.checker.check_model(str(target))
    assert target.stat().st_size + tokenizer.stat().st_size < 50_000_000
    opt = ort.SessionOptions()
    opt.intra_op_num_threads = 2
    reference = ort.InferenceSession(export(weights, False).SerializeToString(), opt, providers=['CPUExecutionProvider'])
    packed = ort.InferenceSession(str(target), opt, providers=['CPUExecutionProvider'])
    for n in (3, 19, 123, 512):
        ids = [[101, *np.random.default_rng(n).integers(1000, 9000, n-2), 102]]
        inp = {'input_ids':np.array(ids, dtype=np.int64)}
        a, b = (m.run(None, inp)[0][0] for m in (reference, packed))
        cosine = (a @ b) / np.linalg.norm(a) / np.linalg.norm(b)
        print('GTE export check, tokens, FP/INT8 cosine:', n, cosine)
        assert cosine > .95
    OUT.mkdir(exist_ok=True, parents=True)
    shutil.copyfile(target, OUT/'model.onnx')
    shutil.copyfile(tokenizer, OUT/'tokenizer.json')
    print('GTE bytes', sum(p.stat().st_size for p in OUT.iterdir()))


if __name__ == '__main__':
    main()
