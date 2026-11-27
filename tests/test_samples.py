# -*- coding: utf-8 -*-
"""サンプルで期待どおりの判定になるかの確認。  python tests/test_samples.py"""
import os
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from core import matcher as M                       # noqa: E402
from core import revision as R                      # noqa: E402
from core.extract import analyze_calc, analyze_drawing   # noqa: E402
from core.readers import read_any                   # noqa: E402
from core.runner import run_check                   # noqa: E402
from core.textutil import find_formulas, find_numbers  # noqa: E402

S = os.path.join(ROOT, 'samples')
DRAWING = os.path.join(S, 'サンプル図面_擁壁工一般図.pdf')
CALC_X = os.path.join(S, 'サンプル数量計算書.xlsx')
CALC_P = os.path.join(S, 'サンプル数量計算書.pdf')
DRAWING_REV = os.path.join(S, 'サンプル図面_擁壁工一般図_改訂1.pdf')


def test_textutil():
    f = find_formulas('(0.30+0.50)/2×2.50×25.00=25.0')[0]
    assert abs(f['value'] - 25.0) < 1e-9 and f['result'] == 25.0
    roles = [(n['raw'], n['role']) for n in f['numbers']]
    assert ('2', 'const') in roles and ('25.0', 'result') in roles
    assert find_formulas('18-8-40BB') == []                       # 規格は計算式ではない
    assert len(find_formulas('1.5×2.0 30.0')) == 1                 # 数量欄と混ざらない
    nd = {n['raw']: n['non_dim'] for n in find_numbers('m3 D13 18-8-40 L=25.00m No.12+5.0 1:0.5 2026.11.27')}
    assert nd['13'] and nd['18'] and nd['5.0'] and nd['1'] and not nd['25.00'] and not nd['0.5']



def test_matching():
    d = analyze_drawing(read_any(DRAWING))
    c = analyze_calc(read_any(CALC_X))
    q, _ = M.match_quantities(d.qty_rows, c.qty_rows, M.Options())
    st = {r.d.name.split()[1]: r.status for r in q}
    assert st == {'掘削': M.Q_OK, '埋戻し': M.Q_OK, '擁壁本体': M.Q_DIFF, '基礎コンクリート': M.Q_DIFF,
                  '均しコンクリート': M.Q_OK, '擁壁': M.Q_DIFF, '基礎砕石': M.Q_OK, '水抜きパイプ': M.Q_NONE}, st
    dims = M.match_dims(c.dims, d.numbers, M.Options())
    missing = sorted(r.dim.raw for r in dims if r.status == M.D_NONE)
    assert missing == ['0.35', '1.1', '1.288', '2.55'], missing
    assert [ck.formula for ck in c.checks if ck.ok is False] == ['1.00×0.10×25.00']


def test_pdf_calc():
    c = analyze_calc(read_any(CALC_P))
    assert len(c.qty_rows) == 6 and len(c.dims) == 18
    assert [ck.ok for ck in c.checks].count(False) == 1


def test_end_to_end():
    with tempfile.TemporaryDirectory() as tmp:
        res = run_check([DRAWING], [CALC_X, CALC_P], tmp, log=lambda m: None)
        assert not res.errors, res.errors
        assert len(res.outputs) == 4      # 結果Excel + 図面PDF + 計算書Excel + 計算書PDF
        for p in res.outputs:
            assert os.path.getsize(p) > 0


def test_revision():
    with tempfile.TemporaryDirectory() as tmp:
        res = run_check([DRAWING_REV], [CALC_X], tmp, log=lambda m: None, old_drawings=[DRAWING])
        assert not res.errors, res.errors
        rev = res.rev
        dim_changes = {(c.old.raw, c.new.raw): c.status for c in rev.changes
                       if c.status not in (R.R_TABLE, R.R_REF)}
        # 寸法文字が移動しただけの 300 は差分に出ない
        assert dim_changes == {('2,500', '2,800'): R.R_FIX, ('25.00', '28.00'): R.R_FIX,
                               ('2,000', '1,500'): R.R_CHECK}, dim_changes
        fixes = {(i.dim.loc.where(), i.dim.raw, i.suggestion) for i in rev.impacts if i.status == R.I_FIX}
        assert len(fixes) == 11 and ('数量計算書!C5', '2.50', '2.80') in fixes \
            and ('寸法表!D4', '25', '28') in fixes, fixes
        assert [t.status for t in rev.table_changes].count(R.T_OLD) == 4
        assert len(res.outputs) == 4     # 結果Excel + 新図面PDF + 改訂前PDF + 計算書Excel


if __name__ == '__main__':
    for name, fn in list(globals().items()):
        if name.startswith('test_'):
            fn()
            print('OK', name)
