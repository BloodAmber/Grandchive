"""Restore only pinned redistributable dependencies from an official clean release ZIP."""
import argparse
import hashlib
import shutil
from pathlib import Path
from zipfile import ZipFile
from document_runtime import install_anydoc, keep_component

BASE = Path(__file__).resolve().parent
DEST = BASE / "release" / "Grandchive"
VERSION = "0.1.00"
EXPECTED = "9ba6ce33c937ef5f877adccbbcda6b06e6b685cd9444d7ce31f5ca00f51aa910"

def restore(archive):
    digest = hashlib.sha256()
    with archive.open('rb') as stream:
        for chunk in iter(lambda: stream.read(1024*1024), b''):
            digest.update(chunk)
    if digest.hexdigest() != EXPECTED:
        raise ValueError(f"Expected the original Grandchive {VERSION} Windows x64 release ZIP")
    if DEST.resolve()!=DEST or (DEST/'data').exists() or (DEST/'logs').exists():
        raise ValueError("Use a fresh development checkout, never a running installation")
    for name in ('cache', 'temp', '../outputs'):
        (BASE/name).mkdir(exist_ok=True)
    count = 0
    prefixes = ('runtime/', 'app/dict/', 'cache/profile/.duckdb/extensions/', 'licenses/licenses/sources/')
    with ZipFile(archive) as z:
        for i in z.infolist():
            if not i.filename.startswith('Grandchive/'):
                raise ValueError('Unexpected archive layout')
            rel = i.filename[len('Grandchive/'):]
            if i.is_dir() or not rel.startswith(prefixes) or not keep_component(rel):
                continue
            if rel.startswith('licenses/') and not rel.endswith('.zip'):
                continue
            target = DEST/rel
            if target.resolve() != target or not target.is_relative_to(DEST):
                raise ValueError('Unexpected output path')
            target.parent.mkdir(parents=True, exist_ok=True)
            if target.exists():
                raise FileExistsError('Use a fresh development checkout: '+str(target))
            with z.open(i) as f, target.open('xb') as output:
                shutil.copyfileobj(f, output, length=1024*1024)
            count += 1
    install_anydoc(DEST)
    print(f'Restored {count} files. Build launcher, backend and web to create the application.')

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('archive',type=Path)
    restore(p.parse_args().archive.resolve())
