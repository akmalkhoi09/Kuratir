#!/usr/bin/env bash
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$REPO_ROOT"

DEB_ONLY=0
if [[ "${1:-}" == "--deb-only" ]]; then
    DEB_ONLY=1
fi

PYTHON="${PYTHON:-python3}"
VERSION="$(PYTHONPATH=src "$PYTHON" -c "import sortir_foto; print(sortir_foto.__version__)")"
if [[ -z "$VERSION" ]]; then
    echo "Failed to read __version__ from src/sortir_foto/__init__.py" >&2
    exit 1
fi

echo "Building Kuratir v${VERSION} for Linux..."

if ! "$PYTHON" -m pip show pyinstaller >/dev/null 2>&1; then
    echo "Installing PyInstaller..."
    "$PYTHON" -m pip install pyinstaller
fi

"$PYTHON" -m PyInstaller \
    --noconfirm \
    --onedir \
    --windowed \
    --name "Kuratir" \
    --paths "src" \
    --add-data "assets:assets" \
    --collect-all "customtkinter" \
    --collect-all "mediapipe" \
    --collect-all "rawpy" \
    --hidden-import "PIL._tkinter_finder" \
    "src/sortir_foto/app.py"

APP_BIN="dist/Kuratir/Kuratir"
if [[ ! -x "$APP_BIN" ]]; then
    echo "PyInstaller output not found: $APP_BIN" >&2
    exit 1
fi

mkdir -p dist/installer

# Build .deb package
DEB_ROOT="build/deb/kuratir_${VERSION}_amd64"
rm -rf "$DEB_ROOT"
mkdir -p \
    "$DEB_ROOT/DEBIAN" \
    "$DEB_ROOT/opt/kuratir" \
    "$DEB_ROOT/usr/bin" \
    "$DEB_ROOT/usr/share/applications" \
    "$DEB_ROOT/usr/share/icons/hicolor/256x256/apps"

cp -a dist/Kuratir/. "$DEB_ROOT/opt/kuratir/"

cat > "$DEB_ROOT/usr/bin/kuratir" <<'EOF'
#!/usr/bin/env bash
exec /opt/kuratir/Kuratir "$@"
EOF
chmod 755 "$DEB_ROOT/usr/bin/kuratir"

cat > "$DEB_ROOT/usr/share/applications/kuratir.desktop" <<'EOF'
[Desktop Entry]
Type=Application
Name=Kuratir
Comment=Sortir foto RAW dan JPG
Exec=/usr/bin/kuratir
Icon=kuratir
Terminal=false
Categories=Graphics;Photography;
EOF

cp "assets/kuratir_icon.png" "$DEB_ROOT/usr/share/icons/hicolor/256x256/apps/kuratir.png"

cat > "$DEB_ROOT/DEBIAN/control" <<EOF
Package: kuratir
Version: ${VERSION}
Section: graphics
Priority: optional
Architecture: amd64
Depends: libgl1, libglib2.0-0, libx11-6
Maintainer: Kuratir Maintainers
Description: Kuratir - Sortir foto RAW dan JPG
 Aplikasi desktop untuk menyortir foto RAW dan JPG ke folder bagus, ragu, dan kurang tanpa menghapus file asli.
EOF

DEB_OUT="dist/installer/kuratir_${VERSION}_amd64.deb"
dpkg-deb --root-owner-group --build "$DEB_ROOT" "$DEB_OUT"
echo "DEB package created: $DEB_OUT"

if [[ "$DEB_ONLY" -eq 1 ]]; then
    exit 0
fi

# Build .AppImage package
APPDIR="build/appimage/Kuratir.AppDir"
rm -rf "$APPDIR"
mkdir -p "$APPDIR/usr/bin/kuratir"

cp -a dist/Kuratir/. "$APPDIR/usr/bin/kuratir/"

cat > "$APPDIR/AppRun" <<'EOF'
#!/usr/bin/env bash
HERE="$(dirname "$(readlink -f "$0")")"
exec "$HERE/usr/bin/kuratir/Kuratir" "$@"
EOF
chmod 755 "$APPDIR/AppRun"

cat > "$APPDIR/kuratir.desktop" <<'EOF'
[Desktop Entry]
Type=Application
Name=Kuratir
Comment=Sortir foto RAW dan JPG
Exec=Kuratir
Icon=kuratir
Terminal=false
Categories=Graphics;Photography;
EOF

cp "assets/kuratir_icon.png" "$APPDIR/kuratir.png"
ln -sf "kuratir.png" "$APPDIR/.DirIcon"

APPIMAGETOOL="build/appimagetool"
if [[ ! -x "$APPIMAGETOOL" ]]; then
    echo "Downloading appimagetool..."
    curl -fsSL "https://github.com/AppImage/appimagetool/releases/download/continuous/appimagetool-x86_64.AppImage" -o "$APPIMAGETOOL"
    chmod +x "$APPIMAGETOOL"
fi

APPIMAGE_OUT="dist/installer/Kuratir-${VERSION}-x86_64.AppImage"
ARCH=x86_64 APPIMAGE_EXTRACT_AND_RUN=1 "./$APPIMAGETOOL" "$APPDIR" "$APPIMAGE_OUT"
echo "AppImage created: $APPIMAGE_OUT"
