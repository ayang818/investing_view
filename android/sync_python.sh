#!/usr/bin/env bash
# 把仓库根目录的 Python 服务与静态资源同步到 Android 工程的 Python 源目录
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
DEST="$ROOT/android/app/src/main/python"

mkdir -p "$DEST"
cp "$ROOT/server.py" "$ROOT/market.py" "$DEST/"
rm -rf "$DEST/static"
cp -R "$ROOT/static" "$DEST/static"
echo "已同步 Python 服务与 static/ 到 $DEST"
