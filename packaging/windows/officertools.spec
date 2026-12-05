# -*- mode: python ; coding: utf-8 -*-
import os

from PyInstaller.utils.hooks import collect_submodules, collect_data_files

block_cipher = None
root = os.path.abspath(os.path.join(SPECPATH, "..", ".."))

a = Analysis(
    [os.path.join(root, "officertools", "__main__.py")],
    pathex=[root],
    binaries=[],
    # python-pptx opens oxml/../templates without normalizing the path. Keep
    # package directories on disk, even when Python modules live in PYZ.
    datas=collect_data_files("pptx", include_py_files=True),
    hiddenimports=collect_submodules("officertools") + collect_submodules("pypdf") + collect_submodules("pyzipper")
        + collect_submodules("pptx") + collect_submodules("openpyxl")
        + collect_submodules("fontTools.ttLib") + collect_submodules("pyclipper")
        + ["PIL.ImageGrab", "qrcode", "barcode", "Cryptodome.Cipher.AES", "Cryptodome.Hash.HMAC", "Cryptodome.Protocol.KDF"],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["matplotlib", "pandas", "scipy", "cryptography", "psutil", "setuptools", "pytest"],
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
)
pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)
exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.zipfiles,
    a.datas,
    [],
    name="办公工具箱",
    icon=os.path.join(root, ".toolchain", "executable-icons", "OfficerTools.ico"),
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    manifest=os.path.join(SPECPATH, "app.manifest"),
)
