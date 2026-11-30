#!/bin/sh
# 図面・数量計算書 整合チェック（Ubuntu などの Linux 用の起動スクリプト）
#   exe 版と同じく、ブラウザ版の画面をこのパソコンの中だけで開く（追加のインストールは不要）。
#   DocuWorks 文書は Windows でしか読めません。
cd "$(dirname "$0")" || exit 1
exec python3 app.py "$@"
