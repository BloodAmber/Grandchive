"""Build the isolated CPU/Vulkan Qwen worker with the pinned b8280 libraries."""
from pathlib import Path
from zipfile import ZipFile
from hashlib import sha256
import subprocess
import shutil

cache = Path('cache/dual-embed')
pkg = Path('release/Grandchive')
cpu = pkg/'runtime/embedding/qwen/cpu'
cpu.mkdir(exist_ok=True, parents=True)
archive = cache/'llama-b8280-bin-win-cpu-x64.zip'
if sha256(archive.read_bytes()).hexdigest() != '86f6cef9e1d68b2ffe9a553d21f2f0f17f3813a6991f6fa320cfce5d74867418':
    raise RuntimeError('llama.cpp b8280 CPU archive digest mismatch')
with ZipFile(archive) as z:
    for name in ['llama.dll', 'ggml.dll', 'ggml-base.dll', 'libomp140.x86_64.dll',
                 'ggml-cpu-x64.dll','ggml-cpu-sse42.dll','ggml-cpu-sandybridge.dll',
                 'ggml-cpu-haswell.dll','ggml-cpu-alderlake.dll','ggml-cpu-zen4.dll']:
        z.extract(name, cpu)
vulkan = cache/'llama-b8280-bin-win-vulkan-x64.zip'
if sha256(vulkan.read_bytes()).hexdigest() != '4c2b121eba0942b32210311eee0d8251be4194905045527af793e302690eb878':
    raise RuntimeError('llama.cpp b8280 Vulkan archive digest mismatch')
with ZipFile(vulkan) as z:
    for name in ('llama.dll','ggml.dll','ggml-base.dll'):
        if z.read(name) != (cpu/name).read_bytes():
            raise RuntimeError('Vulkan and CPU binaries do not match')
    z.extract('ggml-vulkan.dll',cpu.parent/'vulkan')
shutil.copyfile(cache/'LICENSE', pkg/'licenses/llama.cpp-LICENSE.txt')
gcc = Path.cwd()/'tools/mingw64'
subprocess.run([str(gcc/'bin/gcc.exe'),'-no-canonical-prefixes',
                '-B'+str(gcc/'lib/gcc/x86_64-w64-mingw32/16.2.0')+'/',
                '-B'+str(gcc/'x86_64-w64-mingw32/lib')+'/',
                '-std=gnu17','-O2','-Wall','-Wextra','-Werror','-s','-static-libgcc',
                '-I', str(cache), 'embedding/qwen_worker.c',str(cpu/'llama.dll'),str(cpu/'ggml.dll'),str(cpu/'ggml-base.dll'),
                '-o', str(cpu/'wk-embed.exe')],check=True)
