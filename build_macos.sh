#!/bin/sh
# Run this on a Mac. It produces one OfficerTools.app that contains every tool.
set -eu
cd "$(dirname "$0")"
python3 -m pip install -r requirements.txt 'cmake>=3.24,<4'
python3 packaging/macos/prepare_llama.py
python3 packaging/macos/prepare_media.py
python3 packaging/macos/prepare_office.py
python3 packaging/prepare_python_payload.py .toolchain/release-macos
python3 packaging/prepare_slideshow.py --output .toolchain/release-macos/vendor/slideshow/player.exe
python3 packaging/prepare_source_archive.py .toolchain/release-macos
python3 -m PyInstaller --noconfirm --clean --windowed --name OfficerTools \
  --osx-bundle-identifier local.officertools.app \
  --add-data ".toolchain/release-macos/models:models" \
  --add-data ".toolchain/release-macos/vendor:vendor" \
  --add-data ".toolchain/release-macos/licenses:licenses" \
  --add-data ".toolchain/release-macos/sources:sources" \
  --add-data ".toolchain/release-macos/components-macos-media.json:." \
  --add-data ".toolchain/release-macos/components-macos-office.json:." \
  --add-binary ".toolchain/release-macos/tesseract-bin/tesseract:vendor/tesseract/bin" \
  --add-binary ".toolchain/release-macos/media-bin/ffmpeg:vendor/Library/bin" \
  --add-binary ".toolchain/release-macos/media-bin/ffprobe:vendor/Library/bin" \
  --add-binary ".toolchain/release-macos/media-bin/cjpeg:vendor/Library/bin" \
  --collect-submodules officertools \
  --collect-submodules pypdf \
  --collect-submodules pyzipper \
  --collect-all pptx \
  --collect-submodules openpyxl \
  --collect-submodules fontTools.ttLib \
  --collect-submodules pyclipper \
  --hidden-import Cryptodome.Cipher.AES \
  --hidden-import Cryptodome.Hash.HMAC \
  --hidden-import Cryptodome.Protocol.KDF \
  officertools/__main__.py
# Copy the native bundle intact after freezing, retaining its own Frameworks,
# PlugIns and code signatures instead of normalizing it as PyInstaller data.
ditto --noqtn .toolchain/release-macos/office/LibreOffice.app \
  dist/OfficerTools.app/Contents/Resources/office/LibreOffice.app
codesign --force --sign - dist/OfficerTools.app
echo "Output: dist/OfficerTools.app"
