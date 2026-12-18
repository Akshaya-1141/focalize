# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec: onedir Focalize.exe, FastAPI bound only via desktop.py."""

from pathlib import Path
from PyInstaller.utils.hooks import collect_all, collect_submodules

ROOT = Path(SPECPATH).resolve().parent
datas = [
    (str(ROOT / "ui" / "dist"), "ui/dist"),
    (str(ROOT / "modules" / "windows_ocr.ps1"), "modules"),
]
binaries = []
hiddenimports = collect_submodules("uvicorn") + collect_submodules("modules")
hiddenimports += [
    "uvicorn.logging",
    "uvicorn.loops",
    "uvicorn.loops.auto",
    "uvicorn.protocols",
    "uvicorn.protocols.http",
    "uvicorn.protocols.http.auto",
    "uvicorn.protocols.websockets.auto",
    "uvicorn.lifespan",
    "uvicorn.lifespan.on",
    "keyring.backends.Windows",
    "keyring.backends.fail",
    "keyring.backends.null",
    "win32timezone",
    "win32cred",
    "pywintypes",
    "multipart",
    "email.mime.multipart",
    "zoneinfo",
    "tzdata",
]

excludes = [
    "streamlit",
    "torch",
    "torchvision",
    "torchaudio",
    "sentence_transformers",
    "chromadb",
    "tensorflow",
    "onnxruntime",
    "IPython",
    "notebook",
]

for pkg in (
    "uvicorn",
    "fastapi",
    "starlette",
    "pydantic",
    "anyio",
    "keyring",
    "cryptography",
    "bs4",
    "lxml",
    "json_repair",
    "dateutil",
    "huggingface_hub",
    "llama_cpp",
    "certifi",
    "requests",
    "urllib3",
    "tqdm",
    "pypdf",
    "pdfplumber",
    "docx",
    "openpyxl",
    "xlrd",
    "odf",
    "striprtf",
    "PIL",
    "pypdfium2",
    "plyer",
    "tzdata",
):
    try:
        d, b, h = collect_all(pkg)
    except Exception:
        continue
    datas += d
    binaries += b
    hiddenimports += h

a = Analysis(
    [str(ROOT / "desktop.py")],
    pathex=[str(ROOT)],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=excludes,
    noarchive=False,
    optimize=0,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="Focalize",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=True,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="Focalize",
)
