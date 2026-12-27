"""Pinned Windows x64 document dependencies for the portable edition."""
import hashlib
import io
from pathlib import Path
from urllib.request import urlopen
from zipfile import ZipFile

WHEEL = "https://files.pythonhosted.org/packages/b4/0a/076843657e46c8f4039ea397ea7b8907a04af41f3d0668bb437f9056c119/firecrawl_anydoc-0.2.5-cp310-abi3-win_amd64.whl"
SHA256 = "1b4db5b51ffc7e9d115841c421107ba51039379b12e69c1b66572cb6213aced1"

# Use the shipped OfficeKit and filters only. No desktop/extension launchers,
# or Firebird server. mergedlo.dll still links the client and solver DLLs.
OMIT = {"soffice.exe", "soffice.com", "soffice.bin", "unopkg.com", "unopkg.bin",
        "engine12.dll"}


def keep_component(relative):
    parent, _, filename = relative.lower().rpartition("/")
    return parent != "runtime/office/program" or filename not in OMIT


def install_anydoc(root: Path):
    if any(p.is_file() for name in ("data", "logs") for p in (root / name).rglob("*")):
        raise ValueError("Use a clean portable build directory")
    dest = root / "runtime/python/Lib/site-packages"
    with urlopen(WHEEL, timeout=60) as response:
        wheel = response.read(8 * 1024 * 1024)
    if hashlib.sha256(wheel).hexdigest() != SHA256:
        raise ValueError("Unexpected firecrawl-anydoc 0.2.5 wheel")
    with ZipFile(io.BytesIO(wheel)) as z:
        for name in z.namelist():
            if not name.startswith(("anydoc/", "firecrawl_anydoc-0.2.5.dist-info/")):
                raise ValueError("Unexpected wheel layout")
            z.extract(name, dest)
    if not (dest / "anydoc/_anydoc.pyd").is_file():
        raise ValueError("Missing AnyDoc native module")


if __name__ == "__main__":
    install_anydoc(Path(__file__).parent / "release/Grandchive")
