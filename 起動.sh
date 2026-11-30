#!/bin/sh
# 図面・数量計算書 整合チェック（Ubuntu などの Linux 用の起動スクリプト）
#   初回は必要なライブラリを .venv に入れてから起動する。画面には python3-tk が必要：
#     sudo apt install python3-tk
cd "$(dirname "$0")" || exit 1

say() {
  zenity --error --width=420 --title="図面・数量計算書 整合チェック" --text="$1" 2>/dev/null || echo "$1" >&2
}

if [ ! -x .venv/bin/python ]; then
  python3 -m venv .venv && .venv/bin/python -m pip install -q -r requirements.txt || {
    say "必要なライブラリを入れられませんでした。インターネットにつながっているか確認してください。"
    exit 1
  }
fi
if ! .venv/bin/python -c "import tkinter" 2>/dev/null; then
  say "画面の部品（python3-tk）が入っていません。端末で次を実行してから、もう一度開いてください。

sudo apt install python3-tk"
  exit 1
fi
exec .venv/bin/python app.py
