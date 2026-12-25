#!/usr/bin/env bash
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$REPO_ROOT"

PYTHON="${PYTHON:-python3}"
VERSION="$(PYTHONPATH=src "$PYTHON" -c "import sortir_foto; print(sortir_foto.__version__)")"
if [[ -z "$VERSION" ]]; then
    echo "Failed to read __version__ from src/sortir_foto/__init__.py" >&2
    exit 1
fi

ARCH="$(uname -m)"
echo "Building Kuratir v${VERSION} for macOS (${ARCH})..."

ICON_PATH="assets/kuratir_icon.icns"
if [[ ! -f "$ICON_PATH" ]]; then
    echo "Generating $ICON_PATH from assets/kuratir_icon.png..."
    ICONSET_DIR="build/kuratir.iconset"
    rm -rf "$ICONSET_DIR"
    mkdir -p "$ICONSET_DIR"
    for size in 16 32 128 256 512; do
        sips -z "$size" "$size" "assets/kuratir_icon.png" --out "$ICONSET_DIR/icon_${size}x${size}.png" >/dev/null
        double=$((size * 2))
        sips -z "$double" "$double" "assets/kuratir_icon.png" --out "$ICONSET_DIR/icon_${size}x${size}@2x.png" >/dev/null
    done
    iconutil -c icns "$ICONSET_DIR" -o "$ICON_PATH"
fi

if ! "$PYTHON" -m pip show pyinstaller >/dev/null 2>&1; then
    echo "Installing PyInstaller..."
    "$PYTHON" -m pip install pyinstaller
fi

"$PYTHON" -m PyInstaller \
    --noconfirm \
    --onedir \
    --windowed \
    --name "Kuratir" \
    --icon "$ICON_PATH" \
    --osx-bundle-identifier "id.kuratir.app" \
    --paths "src" \
    --add-data "assets:assets" \
    --collect-all "customtkinter" \
    --collect-all "mediapipe" \
    --collect-all "rawpy" \
    --hidden-import "PIL._tkinter_finder" \
    "src/sortir_foto/app.py"

APP_BUNDLE="dist/Kuratir.app"
if [[ ! -d "$APP_BUNDLE" ]]; then
    echo "PyInstaller app bundle not found: $APP_BUNDLE" >&2
    exit 1
fi

PLIST="$APP_BUNDLE/Contents/Info.plist"
/usr/libexec/PlistBuddy -c "Set :CFBundleShortVersionString ${VERSION}" "$PLIST" || \
    /usr/libexec/PlistBuddy -c "Add :CFBundleShortVersionString string ${VERSION}" "$PLIST"
/usr/libexec/PlistBuddy -c "Set :CFBundleVersion ${VERSION}" "$PLIST" || \
    /usr/libexec/PlistBuddy -c "Add :CFBundleVersion string ${VERSION}" "$PLIST"

codesign --force --deep --sign - "$APP_BUNDLE"

DMG_STAGE="build/dmg_stage"
rm -rf "$DMG_STAGE"
mkdir -p "$DMG_STAGE" dist/installer
cp -R "$APP_BUNDLE" "$DMG_STAGE/"
ln -s /Applications "$DMG_STAGE/Applications"

DMG_OUT="dist/installer/Kuratir-${VERSION}-macOS-${ARCH}.dmg"
rm -f "$DMG_OUT"
hdiutil create \
    -volname "Kuratir ${VERSION}" \
    -srcfolder "$DMG_STAGE" \
    -ov \
    -format UDZO \
    "$DMG_OUT"

echo "DMG created: $DMG_OUT"
