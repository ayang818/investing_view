#!/usr/bin/env bash
# 股息簿 macOS 打包脚本：生成 dist/DividendLedger.app 与 DMG 安装镜像
# 用法：./build_mac.sh [版本号]（PYTHON=/path/to/python3 可指定解释器）
set -euo pipefail

cd "$(dirname "$0")"
ROOT="$(pwd)"

VERSION="${1:-1.0.0}"
PYTHON_BIN="${PYTHON:-python3}"
APP_BUNDLE="dist/DividendLedger.app"
ARCH="$(uname -m)"
DMG_DIR="dist/release"
DMG_PATH="$DMG_DIR/DividendLedger-${VERSION}-macOS-${ARCH}.dmg"

if [ "$(uname -s)" != "Darwin" ]; then
  echo "build_mac.sh 只能在 macOS 上运行（PyInstaller 不支持跨平台打包）" >&2
  exit 1
fi

if [ ! -f "assets/app.icns" ]; then
  echo "==> 未找到 assets/app.icns，重新生成图标..."
  "$PYTHON_BIN" packaging/make_icon.py
fi

echo "==> 使用 PyInstaller 打包 macOS 应用（${ARCH}）..."
"$PYTHON_BIN" -m PyInstaller --noconfirm --clean --onedir --windowed \
  --name DividendLedger \
  --icon "$ROOT/assets/app.icns" \
  --osx-bundle-identifier "com.ayang818.dividendledger" \
  --add-data "$ROOT/static:static" \
  --add-data "$ROOT/assets:assets" \
  --paths "$ROOT" \
  --hidden-import ocr_holdings --hidden-import market --hidden-import server --hidden-import bottle \
  --hidden-import webview.platforms.cocoa \
  --collect-all rapidocr_onnxruntime \
  --collect-data certifi \
  --exclude-module tkinter --exclude-module matplotlib --exclude-module PyQt5 --exclude-module PyQt6 --exclude-module PySide6 \
  --exclude-module webview.platforms.edgechromium --exclude-module webview.platforms.winforms \
  --exclude-module webview.platforms.gtk --exclude-module webview.platforms.cef \
  --specpath "$ROOT/build" --workpath "$ROOT/build/work" --distpath "$ROOT/dist" \
  "$ROOT/desktop.py"

if [ ! -d "$APP_BUNDLE" ]; then
  echo "未找到打包产物 $APP_BUNDLE" >&2
  exit 1
fi
echo "==> 应用打包完成: $APP_BUNDLE"

# 让 Finder / 菜单栏显示中文应用名
PLIST="$APP_BUNDLE/Contents/Info.plist"
if [ -f "$PLIST" ] && command -v /usr/libexec/PlistBuddy >/dev/null 2>&1; then
  /usr/libexec/PlistBuddy -c "Set :CFBundleDisplayName 股息簿" "$PLIST" 2>/dev/null \
    || /usr/libexec/PlistBuddy -c "Add :CFBundleDisplayName string 股息簿" "$PLIST"
  /usr/libexec/PlistBuddy -c "Set :CFBundleName 股息簿" "$PLIST" 2>/dev/null || true
fi

# 本机无开发者证书时使用 ad-hoc 签名，Apple Silicon 才能直接启动
if command -v codesign >/dev/null 2>&1; then
  codesign --force --deep --sign - "$APP_BUNDLE"
  echo "==> 已完成 ad-hoc 签名"
fi

echo "==> 生成 DMG..."
mkdir -p "$DMG_DIR"
STAGE="$(mktemp -d)"
cp -R "$APP_BUNDLE" "$STAGE/"
ln -s /Applications "$STAGE/Applications"
hdiutil create -volname "股息簿" -srcfolder "$STAGE" -ov -format UDZO "$DMG_PATH" >/dev/null
rm -rf "$STAGE"

SIZE="$(du -h "$DMG_PATH" | cut -f1)"
echo "==> DMG 已生成: $DMG_PATH ($SIZE)"
