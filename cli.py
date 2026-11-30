# -*- coding: utf-8 -*-
"""コマンドライン版。

例:
  python cli.py -d 図面.pdf -c 数量計算書.xlsx -o 出力先フォルダ
  python cli.py -d 新図面.pdf --old 改訂前図面.pdf -c 数量計算書.xlsx   # 改訂の影響も確認
"""
import argparse
import os
import sys

from core.matcher import Options
from core.runner import run_check


def main(argv=None):
    # Windows のコンソール（cp932）で表示できない記号があっても止まらないように
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(errors='replace')
        except (AttributeError, ValueError):
            pass
    ap = argparse.ArgumentParser(description='図面・数量計算書 整合チェック')
    ap.add_argument('-d', '--drawing', nargs='+', required=True, help='図面ファイル（改訂がある場合は新図面）')
    ap.add_argument('--old', nargs='+', default=[], help='改訂前の図面（指定すると新旧の数値差分と計算書への影響を出力）')
    ap.add_argument('-c', '--calc', nargs='+', required=True, help='数量計算書（Excel / PDF / DocuWorks / CSV）')
    ap.add_argument('-o', '--out', default=None, help='出力先フォルダ（既定: 最初の計算書と同じ場所）')
    ap.add_argument('--cm', action='store_true', help='図面の単位なし数値を cm としても解釈する')
    ap.add_argument('--no-round', action='store_true', help='丸め一致（0.33⇔333 等）を許容しない')
    ap.add_argument('--exclude', default='3.14,3.1416,3.14159', help='寸法照合から除外する値（カンマ区切り）')
    ap.add_argument('--hidden', action='store_true', help='非表示シートも対象にする')
    ap.add_argument('--no-mark', action='store_true', help='マーク付きPDF・色分けExcelを出力しない')
    ap.add_argument('--no-visual', action='store_true', help='見た目の比較（新旧図面の重ね合わせ）を行わない')
    ap.add_argument('--synonyms', default=None, help='表記ゆれの辞書ファイル（UTF-8。1行に「代表 = 別表記, 別表記」）')
    a = ap.parse_args(argv)

    syn = None
    if a.synonyms:
        with open(a.synonyms, encoding='utf-8-sig') as f:
            syn = f.read()
    opt = Options(use_cm=a.cm, allow_round=not a.no_round, include_hidden_sheets=a.hidden,
                  exclude_values=[float(x) for x in a.exclude.split(',') if x.strip()], synonyms=syn)
    out = a.out or os.path.dirname(os.path.abspath(a.calc[0]))
    res = run_check(a.drawing, a.calc, out, opt, mark=not a.no_mark, old_drawings=a.old, visual=not a.no_visual)
    return 1 if res.errors else 0


if __name__ == '__main__':
    sys.exit(main())
