# -*- coding: utf-8 -*-
"""GUI の起動確認（GitHub Actions の Windows で実行）。  python tests/gui_smoke.py"""
import os
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

import app                                  # noqa: E402
from core.runner import run_check           # noqa: E402

root = app.TkinterDnD.Tk() if app.HAS_DND else app.tk.Tk()
a = app.App(root)
a.drawings.add(['samples/サンプル図面_擁壁工一般図.pdf'])
a.calcs.add(['samples/サンプル数量計算書_表記ゆれ.xlsx'])
root.update()
print('GUI OK / DnD:', app.HAS_DND, '/ files:', a.drawings.paths, a.calcs.paths)
# 指摘一覧タブ（根拠の切り抜き画像の表示を含む）
with tempfile.TemporaryDirectory() as tmp:
    res = run_check(a.drawings.paths, a.calcs.paths, tmp, a.options(), log=lambda m: None, mark=False)
    a.show_issues(res)
    root.update()
    a.show_issue()
    root.update()
    assert a.shown_issues and a.photo is not None, (len(a.shown_issues), a.photo)
    print('issues tab OK:', len(a.shown_issues), 'issues / image', a.photo.width(), 'x', a.photo.height())
    a.var_sev.set('要確認')
    a.fill_issues()
    root.update()
    print('filter OK:', len(a.shown_issues))
    a.crops.close()
root.destroy()
