# -*- coding: utf-8 -*-
"""指摘一覧：不整合ごとの根拠（図面のページ・計算書のシートとセル）と原因の候補。"""
from dataclasses import dataclass, field
from typing import Optional

from . import matcher as M
from . import revision as RV
from .model import Loc
from .names import name_match
from .textutil import find_formulas, round_half_up

SEV_LABEL = {3: '重要', 2: '要確認', 1: '参考'}
CAT_ORDER = ['過大計上', '過小計上', '未計上', '余計上', '重複計上', '転記ミス', '規格違い', '検算NG', '改訂未反映',
             '総括表に未転記', '名称要確認', '寸法が図面に無い']
fmt = M.fmt_num


@dataclass(eq=False)
class Evidence:
    side: str                        # '図面' / '計算書' / '新図面' / '改訂前'
    loc: Loc
    box: Optional[tuple]             # PDF：枠を付ける範囲（回転前のページ座標）
    label: str
    text: str = ''
    cells: list = field(default_factory=list)    # 計算書の行のセル [(見出し, 文字列)]
    chain: list = field(default_factory=list)    # 総括表 → 計算書 → 計算式 のたどり
    note: str = ''


@dataclass(eq=False)
class Issue:
    sev: int
    cat: str
    title: str
    ev: list = field(default_factory=list)
    causes: list = field(default_factory=list)
    hints: list = field(default_factory=list)
    focus: Optional[Loc] = None
    no: int = 0

    @property
    def sev_label(self):
        return SEV_LABEL.get(self.sev, '')


# ---------------------------------------------------------------- 根拠

def row_text(q):
    if q.row_cells:
        return '　'.join(('%s：' % l if l else '') + t for l, t in q.row_cells)
    return '%s　%s %s' % (q.name, q.qty_raw, q.unit)


def ev_drawing(d, note=''):
    return Evidence('図面', d.loc, d.row_box or d.loc.bbox, '%s　%s　数量表' % (d.loc.file, d.loc.where()),
                    text=row_text(d), note=note)


def trace_chain(c, depth=0, seen=None):
    """計算書の行の根拠：行の内容と、総括表 → 計算書 → 計算式 のたどり。"""
    seen = set() if seen is None else seen
    if c is None or c in seen or depth > 3:
        return []
    seen.add(c)
    lines = []
    pad = '　' * depth
    at = '%s!%s' % (c.sheet, c.xcell.coord) if c.xcell is not None else c.loc.where()
    if c.xcell is not None and c.xcell.formula:
        lines.append('%s%s（%s）= %s → %s' % (pad, at, c.name, c.xcell.formula.lstrip('='), fmt(c.qty, c.decimals)))
    else:
        lines.append('%s%s（%s）= %s%s' % (pad, at, c.name, c.qty_raw, '（手入力）' if c.xcell is not None else ''))
    if c.formula_text:
        lines.append('%s　計算式 %s：%s' % (pad, c.formula_loc.where() if c.formula_loc else '', c.formula_text))
    for r in c.refs:
        lines.extend(trace_chain(r, depth + 1, seen))
    return lines


def ev_calc(c, note=''):
    return Evidence('計算書', c.loc, c.row_box or c.loc.bbox, '%s　%s' % (c.loc.file, c.loc.where()),
                    text=row_text(c), cells=list(c.row_cells or []), chain=trace_chain(c), note=note)


def chain_rows(c, acc=None):
    acc = {} if acc is None else acc
    if c is None or c in acc:
        return acc
    acc[c] = True
    for r in c.refs:
        chain_rows(r, acc)
    return acc


def cell_key(l):
    if l is None:
        return None
    return (l.path, l.sheet or '', l.cell or '', l.page or 0,
            tuple(round(v, 1) for v in l.bbox) if l.bbox else ())


# ---------------------------------------------------------------- 原因の候補

def nearest_drawing_values(R, v, k=3):
    """図面の中で計算書の値に近い寸法（mm→m 等の換算込み）。"""
    out = []
    for t in R.tokens:
        if t.non_dim or t.in_table:
            continue
        for iv, how in M.interpretations(t, R.opt.use_cm):
            if not v or not iv:
                continue
            rel = abs(iv - v) / abs(v)
            if 0 < rel <= 0.5:
                out.append((rel, t, iv, how))
    out.sort(key=lambda x: x[0])
    seen, res = set(), []
    for rel, t, iv, how in out:
        key = '%.6f' % iv
        if key in seen:
            continue
        seen.add(key)
        res.append((t, iv, how))
        if len(res) >= k:
            break
    return res


def near_label(x):
    t, iv, how = x
    return '%s%s（%s「%s」）' % (t.raw, '（=%sm）' % fmt(iv) if how == 'mm→m' else '', t.loc.where(), t.context)


def try_substitution(R, c, d, missing_dims):
    """計算式の見当たらない寸法を図面の近い値に置き換えると、図面の数量になるか。"""
    for r in [r for r in chain_rows(c) if r.formula_text]:
        for f in find_formulas(r.formula_text):
            for n in [n for n in f['numbers'] if n['role'] == 'dim']:
                if not any(abs(m.value - n['value']) < 1e-9 for m in missing_dims):
                    continue
                for t, iv, how in nearest_drawing_values(R, n['value'], 4):
                    rep = fmt(iv, n['decimals'])
                    txt = r.formula_text[:n['start']] + rep + r.formula_text[n['end']:]
                    f2 = next((x for x in find_formulas(txt) if x['start'] == f['start']), None)
                    if f2 is None or f2['value'] is None:
                        continue
                    val = round_half_up(f2['value'], d.decimals)
                    if M.qty_eq(val, d.qty, d.decimals):
                        return '計算式（%s）の %s を図面の %s（%s、%s）にすると %s となり、図面の数量 %s と一致します' % (
                            r.formula_loc.where() if r.formula_loc else r.loc.where(), n['raw'], rep, t.raw,
                            t.loc.where(), fmt(f2['value']), d.qty_raw)
    return None


def _change_label(ch):
    return '%s → %s' % (ch.old.raw if ch.old else '（なし）', ch.new.raw if ch.new else '（なし）')


# ---------------------------------------------------------------- 指摘をまとめる

def build_issues(R):
    """R: runner の結果（qty_results, calc_side, dim_results, checks, tokens, calc_rows, draw_rows, rev, opt）。"""
    out = []
    ctx = M.name_context(R.opt)
    # 計算書の行（セル）→ その行の計算式の寸法の照合結果
    dims_by_cell = {}
    for m in R.dim_results:
        for l in (m.dim.formula_cell, m.dim.loc):
            k = cell_key(l)
            if k is None:
                continue
            lst = dims_by_cell.setdefault(k, [])
            if not any(x is m for x in lst):
                lst.append(m)

    def dims_of_chain(c):
        res = {}
        for r in chain_rows(c):
            for l in (r.formula_loc, r.loc):
                for m in dims_by_cell.get(cell_key(l), []):
                    res[id(m)] = m
        return list(res.values())

    def checks_of_chain(c):
        ks = {cell_key(r.loc) for r in chain_rows(c)}
        return [k for k in R.checks if k.ok is False and cell_key(k.loc) in ks]

    def calc_row_at(loc):
        key = cell_key(loc)
        return next((q for q in R.calc_rows if key in (cell_key(q.formula_loc), cell_key(q.loc))), None)

    explained_dims, explained_checks = set(), set()
    # 改訂で変わった寸法は「改訂未反映」で説明する
    if R.rev is not None:
        rev_dims = {id(i.dim) for i in R.rev.impacts}
        explained_dims.update(id(m) for m in R.dim_results if id(m.dim) in rev_dims)
    tchg_by_new = {t.new: t for t in (R.rev.table_changes if R.rev is not None else []) if t.new is not None}

    # ---- ① 数量表照合
    for m in R.qty_results:
        d, c = m.d, m.c
        if m.status in (M.Q_OK, M.Q_ROUND, M.Q_SUM):
            continue
        if M.is_qty_diff(m.status):
            more = m.status == M.Q_OVER
            pct = '%s%.1f%%' % ('+' if more else '', m.ratio * 100) if m.ratio is not None else ''
            issue = Issue(3, '過大計上' if more else '過小計上',
                          '%s：計算書が図面より %s %s %s（%s）' % (d.name, fmt(abs(m.diff)), d.unit, '多い' if more else '少ない', pct),
                          ev=[ev_drawing(d, '図面の数量 %s %s' % (d.qty_raw, d.unit)),
                              ev_calc(c, '計算書の数量 %s %s' % (fmt(c.qty, c.decimals), c.unit))],
                          hints=list(m.reasons), focus=d.loc)
            for k in checks_of_chain(c):
                explained_checks.add(id(k))
                ok = k.calc_value is not None and M.qty_eq(round_half_up(k.calc_value, d.decimals), d.qty, d.decimals)
                issue.causes.append('計算式（%s）%s の値は %s だが、数量欄（%s）は %s（入力・転記ミスの可能性）%s' % (
                    k.formula_loc.where() if k.formula_loc else '', k.formula, fmt(k.calc_value), k.loc.where(),
                    fmt(k.stated, k.stated_decimals), '。計算式どおりなら図面の数量と一致します' if ok else ''))
            miss = [x for x in dims_of_chain(c) if x.status == M.D_NONE]
            sub = try_substitution(R, c, d, [x.dim for x in miss])
            if sub:
                issue.causes.insert(0, sub)
            for x in miss:
                explained_dims.add(id(x))
                near = nearest_drawing_values(R, x.dim.value, 2)
                issue.causes.append('計算式の %s（%s）が図面に見当たらない%s' % (
                    x.dim.raw, x.dim.loc.where(), '。図面の近い値：' + '、'.join(near_label(n) for n in near) if near else ''))
            tc = tchg_by_new.get(d)
            if tc is not None and tc.status == RV.T_OLD:
                issue.causes.insert(0, '図面の改訂で数量表が %s → %s に変わったが、計算書は改訂前の数量のまま' % (
                    tc.old.qty_raw, tc.new.qty_raw))
            if not issue.causes:
                issue.causes.append('計算式・寸法の照合では原因を特定できませんでした。図面の数量表の算出根拠と計算書の計算式を見比べてください')
            out.append(issue)
        elif m.status == M.Q_NONE:
            issue = Issue(3, '未計上', '%s（%s %s）が計算書に無い' % (d.name, d.qty_raw, d.unit), ev=[ev_drawing(d)], focus=d.loc)
            # 単位違い・規格違いの似た行、総括表に転記されていない計算
            near = sorted([(name_match(d, c2, ctx), c2) for c2 in R.calc_rows], key=lambda x: -x[0].name_score)
            for nm, c2 in [x for x in near if x[0].name_score >= 0.8][:2]:
                if M.unit_state(d.unit, c2.unit) == 'diff':
                    why = '単位が違う（図面 %s ⇔ 計算書 %s）' % (d.unit, c2.unit)
                else:
                    why = '・'.join(nm.spec_diff) or '別の行と対応済み'
                issue.causes.append('名称が近い行が計算書 %s「%s %s %s」にある：%s' % (
                    c2.loc.label(), c2.name, fmt(c2.qty, c2.decimals), c2.unit, why))
                issue.ev.append(ev_calc(c2, '名称が近い行'))
            if not issue.causes:
                issue.causes.append('計算書に、名称・単位が対応する行がありません。計上漏れか、別の名称で計上していないか確認してください')
            out.append(issue)
        elif m.status == M.Q_SPEC:
            out.append(Issue(3, '規格違い', '%s：図面と計算書で規格が違う' % d.name, ev=[ev_drawing(d), ev_calc(c)],
                             causes=list(m.spec_diff), hints=list(m.reasons), focus=d.loc))
        elif m.status == M.Q_QTYONLY:
            out.append(Issue(2, '名称要確認', '%s：数量・単位は同じだが名称が違う' % d.name, ev=[ev_drawing(d), ev_calc(c)],
                             causes=['計算書では「%s」。同じ項目なら名称の表記をそろえるか、表記ゆれの辞書に追加してください' % c.name],
                             focus=d.loc))
    # ---- 計算書の側
    for x in R.calc_side:
        c = x.c
        q = '%s（%s %s）' % (c.name, fmt(c.qty, c.decimals), c.unit)
        if x.status in (M.C_EXTRA, M.C_EXTRA_Q):
            issue = Issue(3 if x.status == M.C_EXTRA else 2, '余計上', '%sが図面の数量表に無い' % q, ev=[ev_calc(c)],
                          causes=list(x.reasons), focus=c.loc)
            near = sorted([(name_match(d2, c, ctx), d2) for d2 in R.draw_rows], key=lambda y: -y[0].name_score)
            for nm, d2 in [y for y in near if y[0].name_score >= 0.8][:2]:
                issue.causes.append('名称が近い行が図面 %s「%s %s %s」にある%s' % (
                    d2.loc.label(), d2.name, d2.qty_raw, d2.unit,
                    '（単位が違う：%s ⇔ %s）' % (d2.unit, c.unit) if M.unit_state(d2.unit, c.unit) == 'diff' else ''))
                issue.ev.append(ev_drawing(d2, '名称が近い行'))
            issue.causes.append('図面に記載の無い項目です。別の図面に記載があるか、計上が不要でないか確認してください')
            out.append(issue)
        elif x.status == M.C_DUP:
            out.append(Issue(3, '重複計上', '%sが計算書に二重に載っている可能性' % q,
                             ev=[ev_calc(c), ev_calc(x.twin, '同じ項目・数量の行')], causes=list(x.reasons), focus=c.loc))
        elif x.status == M.C_NOTRANS:
            out.append(Issue(2, '総括表に未転記', '%sを計算しているが総括表に無い' % q, ev=[ev_calc(c)],
                             causes=list(x.reasons), focus=c.loc))
        elif x.status == M.C_TRANS:
            out.append(Issue(3, '転記ミス', '%s：総括表と計算書の数量が違う' % c.name,
                             ev=[ev_calc(x.twin, '総括表'), ev_calc(c, '計算書')], causes=list(x.reasons), focus=c.loc))
    # ---- ③ 検算（数量の指摘で説明済みのものを除く）
    for k in R.checks:
        if k.ok is not False or id(k) in explained_checks:
            continue
        key = cell_key(k.loc)
        c = next((q for q in R.calc_rows if cell_key(q.loc) == key), None)
        out.append(Issue(3, '検算NG', '%s：計算式の値 %s と数量欄 %s が合わない' % (
            k.row_name, fmt(k.calc_value), fmt(k.stated, k.stated_decimals)),
            ev=[ev_calc(c)] if c is not None else [],
            causes=['計算式 %s（%s）を計算し直すと %s' % (k.formula, k.formula_loc.where() if k.formula_loc else '', fmt(k.calc_value))],
            focus=k.loc))
    # ---- ② 寸法（行ごとにまとめる。数量の指摘で説明済みのものを除く）
    by_row = {}
    for m in R.dim_results:
        if m.status != M.D_NONE or id(m) in explained_dims:
            continue
        by_row.setdefault(cell_key(m.dim.formula_cell or m.dim.loc), []).append(m)
    for ms in by_row.values():
        d0 = ms[0].dim
        c = calc_row_at(d0.formula_cell or d0.loc)
        small = all(float(m.dim.value).is_integer() and abs(m.dim.value) < 10 for m in ms)
        causes = []
        for m in ms:
            n = nearest_drawing_values(R, m.dim.value, 2)
            causes.append('%s：' % m.dim.raw + ('図面の近い値 ' + '、'.join(near_label(x) for x in n) if n
                                                 else '近い値も見当たらない（計算で求めた値・定数の可能性）'))
        out.append(Issue(1 if small else 2, '寸法が図面に無い', '%s：計算式の %s が図面に見当たらない' % (
            d0.row_name or d0.loc.where(), '・'.join(m.dim.raw for m in ms)),
            ev=[ev_calc(c)] if c is not None else [Evidence('計算書', d0.loc, d0.loc.bbox, d0.loc.label(), text=d0.formula)],
            causes=causes, focus=d0.loc))
    # ---- 改訂（変更ごとにまとめる）
    if R.rev is not None:
        by_change = {}
        for im in R.rev.impacts:
            by_change.setdefault(id(im.change), (im.change, []))[1].append(im)
        for ch, ims in by_change.values():
            fix = [i for i in ims if i.status == RV.I_FIX]
            lst = fix or ims
            ev = []
            if ch.new is not None:
                ev.append(Evidence('新図面', ch.new.loc, ch.new.loc.bbox, '%s　%s' % (ch.new.loc.file, ch.new.loc.where()),
                                   text='「%s」' % ch.new.context))
            if ch.old is not None:
                ev.append(Evidence('改訂前', ch.old.loc, ch.old.loc.bbox, '%s　%s' % (ch.old.loc.file, ch.old.loc.where()),
                                   text='「%s」' % ch.old.context))
            for im in lst[:6]:
                c = calc_row_at(im.dim.formula_cell or im.dim.loc)
                if c is not None:
                    ev.append(ev_calc(c, '%s%s' % (im.dim.raw, ' → %s' % im.suggestion if im.suggestion else '')))
                else:
                    ev.append(Evidence('計算書', im.dim.loc, im.dim.loc.bbox, im.dim.loc.label(), text=im.dim.formula))
            out.append(Issue(3 if fix else 2, '改訂未反映', '図面の %s が計算書 %d か所に反映されていない%s' % (
                _change_label(ch), len(lst), '' if fix else '（要確認）'), ev=ev,
                causes=['%s の %s%s%s' % (im.dim.loc.label(), im.dim.raw,
                                          ' → 修正候補 %s' % im.suggestion if im.suggestion else '',
                                          '（旧値が新図面の別の箇所にもあるため要確認）' if im.status == RV.I_CHECK else '')
                        for im in lst],
                focus=(ch.new or ch.old).loc))
    out.sort(key=lambda x: (-x.sev, CAT_ORDER.index(x.cat) if x.cat in CAT_ORDER else 99))
    for i, x in enumerate(out, 1):
        x.no = i
    return out


# ---------------------------------------------------------------- 根拠の切り抜き画像

class CropMaker:
    """根拠の箇所（回転前のページ座標）のまわりを切り抜き、赤枠を付けた PNG を作る。"""

    def __init__(self):
        self.docs = {}

    def _doc(self, path):
        import pymupdf
        if path not in self.docs:
            if len(self.docs) > 6:
                k = next(iter(self.docs))
                self.docs.pop(k).close()
            self.docs[path] = pymupdf.open(path)
        return self.docs[path]

    def png(self, ev, max_w=520):
        """戻り値 (PNG のバイト列, 幅, 高さ) または None（PDF 以外・位置不明）。"""
        import pymupdf
        loc = ev.loc
        if loc is None or loc.kind != 'pdf' or not ev.box or not loc.page:
            return None
        try:
            page = self._doc(loc.path)[loc.page - 1]
        except Exception:
            return None
        rm = page.rotation_matrix
        r = pymupdf.Rect(ev.box) * rm
        r.normalize()
        # 切り抜く範囲（2倍で描いたときの画素で JS 版と同じ余白）
        pad_x, pad_y = max(30, r.width * 0.25), max(25, r.height * 1.2)
        clip = pymupdf.Rect(r.x0 - pad_x, r.y0 - pad_y, r.x1 + pad_x, r.y1 + pad_y) & page.rect
        if clip.is_empty:
            return None
        zoom = 2 * min(1.0, max_w / (clip.width * 2))
        pix = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), clip=clip, alpha=False)
        # 赤枠（線幅 3px）
        x0 = int(round((r.x0 - clip.x0) * zoom)) - 3
        y0 = int(round((r.y0 - clip.y0) * zoom)) - 3
        x1 = int(round((r.x1 - clip.x0) * zoom)) + 3
        y1 = int(round((r.y1 - clip.y0) * zoom)) + 3
        red = (230, 0, 0)
        ox, oy = pix.x, pix.y           # 切り抜いた画像の原点はページ全体の画素座標のまま
        for rect in ((x0, y0, x1, y0 + 3), (x0, y1 - 3, x1, y1), (x0, y0, x0 + 3, y1), (x1 - 3, y0, x1, y1)):
            ir = pymupdf.IRect(rect[0] + ox, rect[1] + oy, rect[2] + ox, rect[3] + oy) & pix.irect
            if not ir.is_empty:
                pix.set_rect(ir, red)
        return pix.tobytes('png'), pix.width, pix.height

    def close(self):
        for d in self.docs.values():
            d.close()
        self.docs.clear()
