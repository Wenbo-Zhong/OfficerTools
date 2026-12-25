#!/bin/sh
# Run this on a Mac. It produces one OfficerTools.app that contains every tool.
set -eu
cd "$(dirname "$0")"
python3 -m pip install -r requirements.txt 'cmake>=3.24,<4'
python3 -m officertools_build.macos.prepare_llama
python3 -m officertools_build.macos.prepare_media
python3 -m officertools_build.macos.prepare_capture
python3 -m officertools_build.macos.prepare_office
python3 -m officertools_build.prepare_python_payload .toolchain/release-macos
python3 -m officertools_build.prepare_slideshow --output .toolchain/release-macos/vendor/slideshow/player.exe
python3 -m officertools_build.prepare_source_archive .toolchain/release-macos
python3 -m officertools_build.freeze --platform darwin -- --noconfirm --clean --windowed --name OfficerTools \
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
  --add-binary ".toolchain/release-macos/media-bin/officertools-capture:vendor/Library/bin" \
  officertools/__main__.py
# Copy the native bundle intact after freezing, retaining its own Frameworks,
# PlugIns and code signatures instead of normalizing it as PyInstaller data.
ditto --noqtn .toolchain/release-macos/office/LibreOffice.app \
  dist/OfficerTools.app/Contents/Resources/office/LibreOffice.app
/usr/libexec/PlistBuddy -c "Add :NSMicrophoneUsageDescription string 录制您选择的麦克风，并与屏幕或系统声音一起保存。" \
  dist/OfficerTools.app/Contents/Info.plist
codesign --force --sign - dist/OfficerTools.app
echo "Output: dist/OfficerTools.app"
