# -*- coding: utf-8 -*-
"""サンプルで期待どおりの判定になるかの確認。  python tests/test_samples.py"""
import os
import re
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from core import matcher as M                       # noqa: E402
from core import revision as R                      # noqa: E402
from core.extract import analyze_calc, analyze_drawing   # noqa: E402
from core.readers import read_any                   # noqa: E402
from core.runner import run_check                   # noqa: E402
from core.textutil import find_formulas, find_numbers, parse_number  # noqa: E402

S = os.path.join(ROOT, 'samples')
DRAWING = os.path.join(S, 'サンプル図面_擁壁工一般図.pdf')
CALC_X = os.path.join(S, 'サンプル数量計算書.xlsx')
CALC_P = os.path.join(S, 'サンプル数量計算書.pdf')
DRAWING_REV = os.path.join(S, 'サンプル図面_擁壁工一般図_改訂1.pdf')
CALC_V = os.path.join(S, 'サンプル数量計算書_表記ゆれ.xlsx')
MERGED = os.path.join(S, '検証用_結合セルの数量表.pdf')
EXPECT = {'掘削': M.Q_OK, '埋戻し': M.Q_OK, '擁壁本体': M.Q_OVER, '基礎コンクリート': M.Q_OVER,
          '均しコンクリート': M.Q_OK, '擁壁': M.Q_UNDER, '基礎砕石': M.Q_OK, '水抜きパイプ': M.Q_NONE}


def test_textutil():
    f = find_formulas('(0.30+0.50)/2×2.50×25.00=25.0')[0]
    assert abs(f['value'] - 25.0) < 1e-9 and f['result'] == 25.0
    roles = [(n['raw'], n['role']) for n in f['numbers']]
    assert ('2', 'const') in roles and ('25.0', 'result') in roles
    assert find_formulas('18-8-40BB') == []                       # 規格は計算式ではない
    assert parse_number('△12.5')[0] == -12.5 and parse_number('(3.0)')[0] == 3.0 and parse_number('2.0※')[0] == 2.0
    assert parse_number('10立米')[3] == 'm3'
    assert len(find_formulas('1.5×2.0 30.0')) == 1                 # 数量欄と混ざらない
    nd = {n['raw']: n['non_dim'] for n in find_numbers('m3 D13 18-8-40 L=25.00m No.12+5.0 1:0.5 2026.11.27')}
    assert nd['13'] and nd['18'] and nd['5.0'] and nd['1'] and not nd['25.00'] and not nd['0.5']



def test_matching():
    d = analyze_drawing(read_any(DRAWING))
    c = analyze_calc(read_any(CALC_X))
    q, side = M.match_quantities(d.qty_rows, c.qty_rows, M.Options())
    st = {r.d.name.split()[1]: r.status for r in q}
    assert st == EXPECT, st
    assert side == [], side                # 元のサンプルは総括表と計算書が対応
    dims = M.match_dims(c.dims, d.numbers, M.Options())
    missing = sorted(r.dim.raw for r in dims if r.status == M.D_NONE)
    assert missing == ['0.35', '1.1', '1.288', '2.55'], missing
    assert [ck.formula for ck in c.checks if ck.ok is False] == ['1.00×0.10×25.00']


def test_name_variants():
    """表記ゆれ・余計上・重複・未転記と、指摘の根拠・原因。"""
    with tempfile.TemporaryDirectory() as tmp:
        res = run_check([DRAWING], [CALC_V], tmp, log=lambda m: None)
    assert not res.errors, res.errors
    st = {r.d.name.split()[1]: r.status for r in res.qty_results}
    assert st == EXPECT, st
    pair = {r.d.name.split()[1]: r.c.name for r in res.qty_results if r.c}
    assert [pair['基礎コンクリート'], pair['均しコンクリート'], pair['埋戻し'], pair['基礎砕石']] == \
        ['コンクリート工 基礎コン 18-8-40BB', 'コンクリート工 均しコン 18-8-40', '土工 埋め戻し 土砂', '基礎工 基礎材 RC-40']
    assert [(x.c.name, x.status) for x in res.calc_side] == [
        ('目地工 伸縮目地 t=10', M.C_EXTRA), ('基礎工 基礎材 RC-40', M.C_DUP), ('吸出し防止材', M.C_NOTRANS)]
    iss = next(x for x in res.issues if x.title.startswith('コンクリート工 擁壁本体'))
    assert re.search(r'0\.35 を図面の 0\.30.*34\.4', iss.causes[0]), iss.causes
    chain = [l for e in iss.ev if e.side == '計算書' for l in e.chain]
    assert any('数量総括表!E6' in l for l in chain) and any('数量計算書!D8' in l for l in chain), chain
    kiso = next(x for x in res.issues if x.title.startswith('コンクリート工 基礎コンクリート'))
    assert any('計算式どおりなら図面の数量と一致' in c for c in kiso.causes), kiso.causes
    assert [x.cat for x in res.issues].count('寸法が図面に無い') == 2


def test_grid_table():
    """罫線の表：縦に結合した工種、2行に折り返した名称。"""
    ex = analyze_drawing(read_any(MERGED))
    assert [(q.name, q.unit, q.qty_raw) for q in ex.qty_rows] == [
        ('コンクリート工 擁壁本体 18-8-40BB', 'm3', '34.4'),
        ('コンクリート工 基礎コンクリート (擁壁部) 18-8-40BB', 'm3', '2.5'),   # 全角の括弧は半角にそろえる
        ('コンクリート工 均しコンクリート 18-8-40', 'm3', '1.4'),
        ('型枠工 擁壁 一般型枠', 'm2', '130.0')], ex.qty_rows


def test_aggregate():
    """合算（図面の2行の合計 = 計算書の1行）。"""
    from core.model import Loc, QtyRow

    def row(name, qty, tier='unknown'):
        parts = [{'role': r, 'text': t} for r, t in zip(['kousyu', 'syubetu', 'kikaku'], name.split())]
        return QtyRow(name=name, unit='m3', qty=qty, qty_raw=str(qty), decimals=1, loc=Loc('f', 'pdf'),
                      role='x', parts=parts, tier=tier)
    q, _ = M.match_quantities([row('土工 掘削 A区間', 60.0), row('土工 掘削 B区間', 65.0)],
                              [row('土工 掘削', 125.0, 'final')], M.Options())
    assert [m.status for m in q] == [M.Q_SUM, M.Q_SUM], [m.status for m in q]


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
        causes = [c for x in res.issues if x.cat == '過小計上' for c in x.causes]
        assert any(re.search(r'改訂で数量表が .* に変わったが、計算書は改訂前の数量のまま', c) for c in causes), causes
        # 結果Excel + 新図面PDF + 改訂前PDF + 計算書Excel（+ 見た目の比較）
        assert len(res.outputs) == 5, res.outputs
        assert res.visual_pairs and res.visual_pairs[0].done and res.visual_pairs[0].clusters


if __name__ == '__main__':
    for name, fn in list(globals().items()):
        if name.startswith('test_'):
            fn()
            print('OK', name)
