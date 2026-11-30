# -*- coding: utf-8 -*-
"""読み込んだ文書から「数量行」「計算式の寸法値」「図面上の数値」を抽出する。"""
import dataclasses
import functools
import re
from dataclasses import dataclass, field
from typing import List, Optional

from .model import CalcDim, FormulaCheck, Loc, NumToken, QtyRow
from .names import part_role
from .textutil import (UNIT_ALIASES, decimals_of_float, find_formulas, find_numbers,
                       has_letters, is_unit, name_key, norm_unit, nospace,
                       parse_number, round_half_up, NUM_UNIT_FULL_RE)
from . import xlformula

# ---------------------------------------------------------------- 見出し判定

ROLE_KEYS = [
    ('qty', {'数量', '数量計', '員数', '数量合計', '合計数量', '設計数量', '数', '計', '合計', '総数量', '全数量', '総計'}),
    ('unit', {'単位'}),
    ('formula', {'計算式', '算式', '数量計算式', '計算', '算出式', '数量算出', '計算過程', '数量計算'}),
    ('remark', {'摘要', '備考', '記事', '適用', '摘要欄', '参照図', '図面番号'}),
    ('dim', {'幅', '高さ', '高', '長さ', '延長', '厚さ', '厚', '深さ', '奥行', '径', '直径', '内径',
             '外径', '断面積', '面積', '体積', '重量', '質量', '間隔', 'ピッチ', '本数', '箇所数', '個数', '段数', '枚数',
             'W', 'H', 'L', 'B', 'T', 't', 'D', 'A', '平均断面積', '距離', '単位重量', '単位質量', '1箇所当り', '1箇所当たり'}),
    ('name', {'名称', '工種', '種別', '細別', '規格', '品名', '材料', '材料名', '項目', '種類', '品目',
              '形状寸法', '寸法', '材質', '工種名', '名称規格', '仕様', '区分', '部位', '位置', '断面',
              '箇所名', '測点', '区間', 'レベル', '工種・種別', '品名・規格', '名称・規格'}),
]
_NAME_PARTS = ('名称', '工種', '種別', '細別', '規格', '品名', '材料', '品目', '形状')
# 「延長(m)」「面積(m2)」のような単位付きの見出しは、数量欄が無い表では数量として扱う
_QTY_LIKE = {'延長', '面積', '体積', '重量', '質量', '本数', '箇所数', '個数', '枚数'}
_PAREN = re.compile(r'[(\[][^)\]]*[)\]]')


def header_role(text):
    """見出しセルの文字列から役割を判定。戻り値 (role, unit_hint) or None。"""
    s = nospace(text)
    if not s or len(s) > 14:
        return None
    unit_hint = norm_unit(s) if re.search(r'[(\[]', s) else ''
    s0 = _PAREN.sub('', s)
    if not s0:
        return None
    for role, keys in ROLE_KEYS:
        if s0 in keys:
            if role == 'qty' and s0 == '数' and not unit_hint:
                continue
            return role, unit_hint
    k = name_key(s0)
    if 2 <= len(k) <= 10 and any(p in k for p in _NAME_PARTS) and '数量' not in k and '単位' not in k:
        return 'name', ''
    return None


def is_header(roles):
    return 'qty' in roles and bool(roles & {'unit', 'name', 'formula'})


@dataclass
class Col:
    role: str
    key: int                    # Excel: 列番号 / PDF: 表内の列順
    label: str
    unit_hint: str = ''
    x0: float = 0.0
    x1: float = 0.0
    y0: float = 0.0
    y1: float = 0.0


def _qty_like(c):
    return c.role == 'dim' and c.unit_hint and _PAREN.sub('', nospace(c.label)) in _QTY_LIKE


def settle_cols(cols):
    """見出しの列を整える：数量欄が無ければ単位付きの「延長(m)」等を数量に、数量欄が複数なら「計」を優先。"""
    if not any(c.role == 'qty' for c in cols):
        cand = [c for c in cols if _qty_like(c)]
        if cand:
            cand[-1].role = 'qty'
    qs = [c for c in cols if c.role == 'qty']
    if len(qs) > 1:
        keep = next((c for c in qs if '計' in nospace(c.label)), qs[0])
        for c in qs:
            if c is not keep:
                c.role = 'dim'
    return cols


def header_ready(cols):
    roles = {c.role for c in cols}
    if is_header(roles):
        return True
    return any(_qty_like(c) for c in cols) and bool(roles & {'name', 'unit'})


@dataclass
class TCell:
    """表のセル（Excel セル または PDF の語の集まり）。"""
    text: str
    loc: Loc
    value: Optional[float] = None
    raw: str = ''
    decimals: int = 0
    unit: str = ''
    words: list = None
    xcell: object = None

    def loc_for_span(self, start, end):
        """セル文字列中の位置 [start, end) に対応する位置（PDFは語のbbox）。"""
        if not self.words or self.words[0].bbox is None:
            return self.loc
        off = 0
        for w in self.words:
            n = len(w.text)
            if off <= start < off + n:
                bb = w.char_span_bbox(start - off, min(n, end - off))
                return Loc(self.loc.path, self.loc.kind, page=w.page, bbox=bb)
            off += n + 1
        return self.loc


def union_box(boxes):
    bs = [b for b in boxes if b]
    if not bs:
        return None
    return (min(b[0] for b in bs), min(b[1] for b in bs), max(b[2] for b in bs), max(b[3] for b in bs))


def tcell_from_words(words, path, kind):
    text = ' '.join(w.text for w in words)
    bbox = union_box([w.bbox for w in words]) if words and words[0].bbox is not None else None
    loc = Loc(path, kind, page=words[0].page if words else None, bbox=bbox)
    tc = TCell(text=text, loc=loc, words=list(words))
    p = parse_number(text)
    if p:
        tc.value, tc.raw, tc.decimals, tc.unit = p
    return tc


def tcell_from_xcell(xc, path, sheet):
    loc = Loc(path, 'excel', sheet=sheet, cell=xc.coord)
    tc = TCell(text=xc.text, loc=loc, xcell=xc)
    if xc.is_number:
        tc.value = float(xc.value)
        tc.decimals = decimals_of_float(tc.value)
        tc.raw = xc.text
    else:
        p = parse_number(xc.text)
        if p:
            tc.value, tc.raw, tc.decimals, tc.unit = p
    return tc


# ---------------------------------------------------------------- 抽出結果

@dataclass
class Extracted:
    qty_rows: List[QtyRow] = field(default_factory=list)
    dims: List[CalcDim] = field(default_factory=list)
    numbers: List[NumToken] = field(default_factory=list)
    checks: List[FormulaCheck] = field(default_factory=list)
    tables: int = 0
    grid_tables: int = 0
    notes: List[str] = field(default_factory=list)
    calc_structure: Optional[dict] = None


_TOTAL_RE = re.compile(r'(小計|合計|総計|累計|計$|^計)')


class RowParser:
    """見出し（列の役割）に従って1行を解釈し、数量行・寸法値を取り出す。"""

    def __init__(self, cols, role, out, dim_keys, book=None):
        self.cols = cols
        self.role = role
        self.out = out
        self.dim_keys = dim_keys
        self.book = book
        self.carry = {}
        self.name_cols = [c for c in cols if c.role == 'name']
        self.qty_col = next((c for c in cols if c.role == 'qty'), None)
        self.unit_col = next((c for c in cols if c.role == 'unit'), None)
        self.formula_cols = [c for c in cols if c.role == 'formula']
        self.dim_cols = [c for c in cols if c.role == 'dim']
        self.skip_keys = {c.key for c in cols if c.role in ('unit', 'qty', 'remark')}
        self.last = None

    def name_parts(self, row):
        """名称の各欄（空欄は上の行を引き継ぐ）。"""
        parts = []
        if self.name_cols:
            for i, c in enumerate(self.name_cols):
                tc = row.get(c.key)
                t = tc.text if tc else ''
                if t and not (tc.value is not None and not has_letters(t, 1)):
                    self.carry[c.key] = t
                    for c2 in self.name_cols[i + 1:]:
                        self.carry.pop(c2.key, None)
                else:
                    t = self.carry.get(c.key, '')
                if t:
                    parts.append({'role': part_role(c.label), 'text': t, 'label': c.label})
        else:
            # 名称列が無い：数量・単位・計算式より左にある文字列
            limit = min([c.key for c in self.cols if c.role in ('qty', 'unit', 'formula')] or [10 ** 9])
            for k in sorted(row):
                if k < limit and row[k].value is None and has_letters(row[k].text, 1) \
                        and not find_formulas(row[k].text):
                    parts.append({'role': 'name', 'text': row[k].text, 'label': ''})
        return parts

    def row_cells(self, row):
        def label(k):
            c = next((x for x in self.cols if x.key == k), None)
            if c:
                return c.label
            return xlformula.col_letter(k) + '列' if row[k].xcell is not None else ''
        return [(label(k), row[k].text) for k in sorted(row) if row[k].text]

    def parse(self, row, row_box=None):
        parts = self.name_parts(row)
        name = ' '.join(p['text'] for p in parts)
        qrow = None
        qtc = row.get(self.qty_col.key) if self.qty_col else None
        if self.formula_cols:
            fcells = [row[c.key] for c in self.formula_cols if c.key in row]
        else:
            fcells = [tc for k, tc in row.items() if k not in self.skip_keys and tc.value is None]
        ftc = next((tc for tc in fcells if find_formulas(tc.text)), None)
        if qtc is not None and qtc.value is not None:
            unit = ''
            if self.unit_col and row.get(self.unit_col.key):
                unit = norm_unit(row[self.unit_col.key].text)
            unit = unit or qtc.unit or self.qty_col.unit_hint
            if name and has_letters(name, 1):
                last = parts[-1]['text'] if parts else name
                qrow = QtyRow(name=name, unit=unit, qty=qtc.value, qty_raw=qtc.raw or qtc.text,
                              decimals=qtc.decimals, loc=qtc.loc, role=self.role,
                              is_total=bool(_TOTAL_RE.search(nospace(last))),
                              parts=parts, row_cells=self.row_cells(row),
                              row_box=row_box or union_box([tc.loc.bbox for tc in row.values()]),
                              formula_text=ftc.text if ftc else '', formula_loc=ftc.loc if ftc else None,
                              xcell=qtc.xcell, sheet=qtc.loc.sheet,
                              row_no=qtc.xcell.row if qtc.xcell is not None else None, page=qtc.loc.page)
                self.out.qty_rows.append(qrow)

        # 計算式（文字列）
        text_vals = []
        for tc in fcells:
            forms = add_text_formula_dims(tc, name, self.out, self.dim_keys)
            text_vals += [n['value'] for f in forms for n in f['numbers']]
            if forms and qtc is not None and qtc.value is not None:
                add_formula_check(self.out, tc, name, forms[-1], qtc)

        # 寸法列（幅・高さ・延長 など）の数値
        for c in self.dim_cols:
            tc = row.get(c.key)
            if tc is not None and tc.value is not None and (tc.xcell is None or not tc.xcell.formula):
                add_dim(self.out, self.dim_keys, CalcDim(
                    value=tc.value, raw=tc.raw or tc.text, decimals=tc.decimals, loc=tc.loc,
                    row_name=name, formula='[%s列] %s' % (c.label, tc.text), origin='header-col',
                    unit=c.unit_hint))

        # Excel 数式（同じ行の文字の計算式と同じ定数は二重計上しない）
        if self.book is not None:
            for tc in row.values():
                if tc.xcell is not None and tc.xcell.formula:
                    add_excel_formula_dims(tc, name, self.out, self.dim_keys, self.book, skip_vals=text_vals)
        self.last = qrow
        return qrow


def add_dim(out, keys, d):
    k = (d.loc.path, d.loc.sheet, d.loc.cell, d.loc.page,
         tuple(round(x, 1) for x in d.loc.bbox) if d.loc.bbox else None, d.loc.line, d.raw)
    if k in keys:
        return
    keys.add(k)
    out.dims.append(d)


def add_text_formula_dims(tc, name, out, keys):
    forms = find_formulas(tc.text)
    for f in forms:
        ftext = tc.text[f['start']:f['end']]
        for n in f['numbers']:
            if n['role'] != 'dim':
                continue
            add_dim(out, keys, CalcDim(value=n['value'], raw=n['raw'], decimals=n['decimals'],
                                       loc=tc.loc_for_span(n['start'], n['end']), row_name=name,
                                       formula=ftext, origin='text', formula_cell=tc.loc))
    return forms


def add_excel_formula_dims(tc, name, out, keys, book, skip_vals=()):
    sheet = tc.loc.sheet
    for d in xlformula.formula_dims(tc.xcell.formula, sheet, book):
        if d['kind'] == 'const' and any(abs(d['value'] - v) < 1e-9 for v in skip_vals):
            continue
        if d['kind'] == 'const':
            loc = tc.loc
            origin = 'excel-const'
        else:
            loc = Loc(tc.loc.path, 'excel', sheet=d['sheet'],
                      cell='%s%d' % (xlformula.col_letter(d['col']), d['row']))
            origin = 'excel-ref'
        add_dim(out, keys, CalcDim(value=d['value'], raw=d['raw'], decimals=d['decimals'], loc=loc,
                                   row_name=name, formula='%s: %s' % (tc.xcell.coord, tc.xcell.formula),
                                   origin=origin, formula_cell=tc.loc))


def add_formula_check(out, ftc, name, form, qtc):
    v = form['value']
    stated = qtc.value
    ok = None
    if v is not None and stated is not None:
        nd = qtc.decimals
        tol = 0.5 * 10 ** (-nd) + 1e-9
        ok = abs(round_half_up(v, nd) - stated) < 1e-9 or abs(v - stated) <= tol
    out.checks.append(FormulaCheck(loc=qtc.loc, row_name=name,
                                   formula=ftc.text[form['start']:form['end']],
                                   calc_value=v, stated=stated, stated_decimals=qtc.decimals, ok=ok,
                                   formula_loc=ftc.loc))


# ---------------------------------------------------------------- Excel（計算書）

_SUMMARY_SHEET = re.compile(r'総括|集計|内訳|まとめ|一覧|数量表')


def analyze_excel(doc, role='calc', include_hidden=False):
    out = Extracted()
    keys = set()
    book = doc.workbook
    for sh in doc.sheets:
        if sh.hidden and not include_hidden:
            out.notes.append('非表示シート「%s」は対象外' % sh.name)
            continue
        parser = None
        n_rows_hdr = 0
        for r, cells in sh.rows():
            roles = {}
            for xc in cells:
                hr = header_role(xc.text) if not xc.is_number else None
                if hr:
                    roles[xc.col] = (hr[0], hr[1], xc.text)
            cols = [Col(role=v[0], key=k, label=v[2], unit_hint=v[1]) for k, v in sorted(roles.items())]
            if header_ready(cols):
                parser = RowParser(settle_cols(cols), role, out, keys, book)
                out.tables += 1
                n_rows_hdr += 1
                continue
            row = {xc.col: tcell_from_xcell(xc, doc.path, sh.name) for xc in cells}
            if parser is not None:
                parser.parse(row)
            else:
                _parse_free_row(row, doc, out, keys, role, book)
        if n_rows_hdr == 0:
            out.notes.append('シート「%s」: 見出し（数量・単位など）が見つからないため、行ごとに推定しました' % sh.name)
    if role == 'calc':
        link_calc_rows(out)
    return out


def link_calc_rows(out):
    """計算書の行の構造：数式の参照から「総括（最終の数量）」と「途中の計算」を見分ける。"""
    rows = out.qty_rows
    at = {'%s!%s' % (q.sheet, q.xcell.coord): q for q in rows if q.xcell is not None}
    for q in rows:
        q.refs, q.ref_by = [], []
    for q in rows:
        if q.xcell is None or not q.xcell.formula:
            continue
        for kind, text, _ in xlformula.tokenize(q.xcell.formula):
            if kind != 'ref':
                continue
            r = xlformula.parse_ref(text, q.sheet)
            if not r:
                continue
            sheet, a, b = r
            if b:
                cells = [(rr, cc) for rr in range(min(a[0], b[0]), max(a[0], b[0]) + 1)
                         for cc in range(min(a[1], b[1]), max(a[1], b[1]) + 1)]
            else:
                cells = [a]
            for rr, cc in cells:
                tgt = at.get('%s!%s%d' % (sheet, xlformula.col_letter(cc), rr))
                if tgt is not None and tgt is not q:
                    q.refs.append(tgt)
                    tgt.ref_by.append(q)
    sheets = list(dict.fromkeys(q.sheet for q in rows))

    # 総括のシート：名前で判断、または数量の半分以上が他シートの数量行を参照している
    def is_summary(s):
        if _SUMMARY_SHEET.search(s or '') and '計算' not in (s or ''):
            return True
        rs = [q for q in rows if q.sheet == s]
        return len(rs) >= 2 and sum(1 for q in rs if any(t.sheet != s for t in q.refs)) >= len(rs) / 2
    summary = [s for s in sheets if is_summary(s)]
    out.calc_structure = {'has_summary': bool(summary), 'summary_sheets': summary}
    any_refs = any(x.refs for x in rows)
    for q in rows:
        if summary:
            q.tier = 'final' if q.sheet in summary else 'detail'
        elif q.ref_by:
            q.tier = 'detail'
        else:
            q.tier = 'final' if any_refs else 'unknown'
    if summary:
        out.notes.append('総括のシート：%s（このシートの数量を最終の計上として、未計上・余計上を判定）' % '、'.join(summary))


def _parse_free_row(row, doc, out, keys, role, book):
    """見出しの無いシートの行：単位セルの隣の数値を数量とみなす。"""
    items = [row[k] for k in sorted(row)]
    name_parts = []
    qrow = None
    for i, tc in enumerate(items):
        if tc.value is None and is_unit(tc.text):
            nb = None
            if i + 1 < len(items) and items[i + 1].value is not None:
                nb = items[i + 1]
            elif i > 0 and items[i - 1].value is not None:
                nb = items[i - 1]
            if nb is not None and name_parts:
                name = ' '.join(name_parts)
                qrow = QtyRow(name=name, unit=norm_unit(tc.text), qty=nb.value, qty_raw=nb.raw or nb.text,
                              decimals=nb.decimals, loc=nb.loc, role=role,
                              is_total=bool(_TOTAL_RE.search(nospace(name))),
                              parts=[{'role': 'name', 'text': t} for t in name_parts],
                              row_cells=[(xlformula.col_letter(x.xcell.col) + '列' if x.xcell is not None else '', x.text)
                                         for x in items if x.text],
                              xcell=nb.xcell, sheet=nb.loc.sheet,
                              row_no=nb.xcell.row if nb.xcell is not None else None)
                out.qty_rows.append(qrow)
            break
        if tc.value is None and has_letters(tc.text, 1) and not find_formulas(tc.text):
            name_parts.append(tc.text)
    name = ' '.join(name_parts)
    for tc in items:
        if tc.value is None:
            forms = add_text_formula_dims(tc, name, out, keys)
            if forms and qrow is not None:
                qrow.formula_text = qrow.formula_text or tc.text
                qrow.formula_loc = qrow.formula_loc or tc.loc
                qtc = TCell(text=qrow.qty_raw, loc=qrow.loc, value=qrow.qty, decimals=qrow.decimals)
                add_formula_check(out, tc, name, forms[-1], qtc)
        if tc.xcell is not None and tc.xcell.formula and book is not None:
            add_excel_formula_dims(tc, name, out, keys, book)


# ---------------------------------------------------------------- PDF の表

def _detect_header_cols(words):
    n = len(words)
    i = 0
    found = []
    while i < n:
        best = None
        acc = ''
        for j in range(i, min(n, i + 4)):
            if j > i:
                gap = words[j].bbox[0] - words[j - 1].bbox[2]
                if gap > 4 * max(words[j].h, words[j - 1].h):
                    break
            acc += words[j].text
            hr = header_role(acc)
            if hr:
                best = (j, hr, acc)
        if best:
            j, (role, uh), label = best
            ws = words[i:j + 1]
            found.append(Col(role=role, key=0, label=label, unit_hint=uh,
                             x0=words[i].bbox[0], x1=words[j].bbox[2],
                             y0=min(w.bbox[1] for w in ws), y1=max(w.bbox[3] for w in ws)))
            i = j + 1
        else:
            i += 1
    # 横に並んだ複数の表を分割
    groups, cur = [], []
    for c in found:
        rs = {x.role for x in cur}
        if cur and c.role in rs and 'qty' in rs and c.role != 'dim':
            groups.append(cur)
            cur = []
        cur.append(c)
    if cur:
        groups.append(cur)
    tables = []
    for g in groups:
        if header_ready(g):
            settle_cols(g)
            for k, c in enumerate(g):
                c.key = k
            tables.append(g)
    return tables


def _type_split(w, b):
    """列境界 b をまたぐ語を、文字種が切り替わる位置（名称→単位、数量→摘要 等）で分割する。

    長い名称が隣の列にはみ出しただけのものは分割しない。
    """
    if not w.chars or len(w.chars) != len(w.text):
        return None
    best = None
    t = w.text
    for k in range(1, len(t)):
        left, right = t[:k], t[k:]
        # 数量の直後に摘要（@2.0m・日本語）が続く場合も分割する。18-8-40 や 40BB は分割しない
        right_is_remark = right[0] in '@(' or (not right[0].isascii() and right[0] not in '×÷')
        ok = is_unit(right) \
            or (parse_number(right) and not (left[-1].isdigit() or left[-1] in '.,-')) \
            or (parse_number(left) and right_is_remark)
        if ok:
            d = abs(w.chars[k][0] - b)
            if best is None or d < best[0]:
                best = (d, k)
    if best is None or best[0] > 4 * w.h:
        return None
    return w.split_index(best[1])


def _split_at_bounds(words, bounds):
    out = []
    stack = list(words)
    while stack:
        w = stack.pop(0)
        parts = None
        for b in bounds:
            if w.bbox[0] + 0.5 < b < w.bbox[2] - 0.5:
                parts = _type_split(w, b)
                if parts:
                    break
        if parts:
            stack[0:0] = list(parts)
        else:
            out.append(w)
    return out


def _assign_columns(words, cols):
    bounds = [(cols[k].x1 + cols[k + 1].x0) / 2 for k in range(len(cols) - 1)]
    out = {}
    for w in _split_at_bounds(words, bounds):
        k = 0
        while k < len(bounds) and w.xc > bounds[k]:
            k += 1
        out.setdefault(cols[k].key, []).append(w)
    return out


def _merge_close(vals, tol=1.5):
    out = []
    for v in sorted(vals):
        if out and v - out[-1] <= tol:
            out[-1] = (out[-1] + v) / 2
        else:
            out.append(v)
    return out


def _word_cmp(a, b):
    if abs(a.yc - b.yc) > min(a.h, b.h) * 0.5:
        return -1 if a.yc < b.yc else (1 if a.yc > b.yc else 0)
    d = a.bbox[0] - b.bbox[0]
    return -1 if d < 0 else (1 if d > 0 else 0)


def _sort_words(ws):
    return sorted(ws, key=functools.cmp_to_key(_word_cmp))


def _grid_table(seg, line_words, cols):
    """罫線から表のマス目を作る。見出し行の位置（cols）を手掛かりに、縦線＝列、横線＝行。

    戻り値 (列, [{'cells': {列: 語[]}, 'box'}], 表の中の語) または None（罫線が足りない）。
    """
    if not seg or (not seg['h'] and not seg['v']):
        return None
    hy0, hy1 = min(c.y0 for c in cols), max(c.y1 for c in cols)
    hx0, hx1 = cols[0].x0, cols[-1].x1
    xs = _merge_close([x for y0, y1, x in seg['v']
                       if y0 <= hy0 + 2 and y1 >= hy1 - 2 and hx0 - 200 <= x <= hx1 + 200])
    lefts = [x for x in xs if x <= hx0 + 1]
    rights = [x for x in xs if x >= hx1 - 1]
    if not lefts or not rights:
        return None
    left, right = max(lefts), min(rights)
    col_x = [x for x in xs if left - 0.5 <= x <= right + 0.5]
    if len(col_x) < 3:
        return None
    span = right - left

    def cover(y, a, b):
        return any(abs(yy - y) <= 1.2 and min(x1, b) - max(x0, a) >= 0.6 * (b - a) for x0, x1, yy in seg['h'])

    # 表の幅の 30% 以上にかかる横線
    ys = _merge_close([y for x0, x1, y in seg['h'] if min(x1, right) - max(x0, left) >= 0.3 * span])
    below = [y for y in ys if y >= hy1 - 1]
    if len(below) < 2:
        return None
    rows_y = [below[0]]
    for y in below[1:]:
        if y - rows_y[-1] > max(60, 6 * (hy1 - hy0)):      # 表の終わり
            break
        rows_y.append(y)
    if len(rows_y) < 2:
        return None
    # 列の役割：見出し語の中心が入る区間
    n_c = len(col_x) - 1
    role_of = [None] * n_c
    for c in cols:
        xc = (c.x0 + c.x1) / 2
        for j in range(n_c):
            if col_x[j] <= xc < col_x[j + 1] and role_of[j] is None:
                role_of[j] = c
    gcols = []
    for j in range(n_c):
        c = role_of[j]
        if c is not None:
            gcols.append(dataclasses.replace(c, key=j, x0=col_x[j], x1=col_x[j + 1]))
        else:
            gcols.append(Col(role='remark', key=j, label='', unit_hint='', x0=col_x[j], x1=col_x[j + 1]))
    # 語をマスに配る（列境界をまたぐ語は文字種の変わり目で分ける）
    in_table = [w for w in line_words if left <= w.xc <= right and rows_y[0] <= w.yc <= rows_y[-1]]
    words = _split_at_bounds(in_table, col_x[1:-1])
    n_r = len(rows_y) - 1
    grid = [[[] for _ in range(n_c)] for _ in range(n_r)]
    for w in words:
        i = j = 0
        while i < n_r - 1 and w.yc > rows_y[i + 1]:
            i += 1
        while j < n_c - 1 and w.xc > col_x[j + 1]:
            j += 1
        grid[i][j].append(w)
    # 縦に結合されたマス：境界の横線がその列に無ければ、上のマスとつながっている
    for j in range(n_c):
        start = 0
        for i in range(1, n_r + 1):
            if i < n_r and not cover(rows_y[i], col_x[j], col_x[j + 1]):
                continue
            if i - start > 1:
                all_ = [w for k in range(start, i) for w in grid[k][j]]
                if all_ and gcols[j].role != 'qty':
                    for k in range(start, i):
                        grid[k][j] = all_
            start = i
    rows = []
    for i in range(n_r):
        cells = {j: _sort_words(grid[i][j]) for j in range(n_c) if grid[i][j]}
        rows.append({'cells': cells, 'box': (left, rows_y[i], right, rows_y[i + 1])})
    return gcols, rows, in_table


_SUBHEAD = re.compile(r'^[(（]?[^()（）]{0,6}[)）]?$')


def pdf_tables(doc, role, out, keys):
    """見出し行を手掛かりに PDF 上の表を読む。戻り値: 表に使った語の id 集合。"""
    used = set()
    for pi, lines in enumerate(doc.pages):
        all_words = [w for l in lines for w in l.words]
        hdr_lines = []
        for li, line in enumerate(lines):
            for cols in _detect_header_cols(line.words):
                hdr_lines.append((li, cols))
        for li, cols in hdr_lines:
            out.tables += 1
            # 1) 罫線でマス目が取れれば、それで読む
            g = _grid_table(doc.segments[pi] if pi < len(doc.segments) else None, all_words, cols)
            if g:
                gcols, grows, gused = g
                out.grid_tables += 1
                used.update(id(w) for w in gused)
                parser = RowParser(gcols, role, out, keys)
                for r in grows:
                    # 2段目の見出し（「(m3)」だけの行など）は単位として使う
                    texts = [''.join(w.text for w in ws) for ws in r['cells'].values()]
                    if texts and all(_SUBHEAD.match(nospace(t)) and (norm_unit(t) or header_role(t)) for t in texts) \
                            and not any(parse_number(t) for t in texts):
                        for j, ws in r['cells'].items():
                            u = norm_unit(''.join(w.text for w in ws))
                            if u:
                                gcols[j].unit_hint = u
                        continue
                    row = {j: tcell_from_words(ws, doc.path, 'pdf') for j, ws in r['cells'].items()}
                    parser.parse(row, row_box=r['box'])
                continue
            # 2) 罫線が無い表：文字の並びで読む
            hs = sorted(w.h for w in lines[li].words)
            ch = hs[len(hs) // 2]
            span = (cols[-1].x1 - cols[0].x0) / (len(cols) - 1) if len(cols) > 1 else 10 * ch
            margin = max(3 * ch, 0.6 * span)
            xl, xr = cols[0].x0 - margin, cols[-1].x1 + margin
            parser = RowParser(cols, role, out, keys)
            last_y = prev_y = lines[li].words[0].yc
            for line in lines[li + 1:]:
                ws = [w for w in line.words if xl <= w.xc <= xr]
                if not ws:
                    continue
                if ws[0].yc - last_y > 8 * ch:
                    break
                if _detect_header_cols(ws):
                    break
                prev_y, last_y = last_y, ws[0].yc
                used.update(id(w) for w in ws)
                groups = _assign_columns(ws, cols)
                row = {k: tcell_from_words(g2, doc.path, 'pdf') for k, g2 in groups.items()}
                # 折り返し：名称の最後の欄だけに文字があり、すぐ上の行に数量がある → 上の行の名称の続き
                name_keys = [c.key for c in parser.name_cols]
                only_last = len(row) == 1 and name_keys and name_keys[-1] in row \
                    and row[name_keys[-1]].value is None
                if only_last and parser.last is not None and last_y - prev_y < 1.6 * ch:
                    add = row[name_keys[-1]].text
                    q = parser.last
                    q.name += add
                    q.parts[-1]['text'] += add
                    q.key = name_key(q.name)
                    q.row_box = union_box([q.row_box] + [w.bbox for w in ws])
                    continue
                parser.parse(row, row_box=union_box([w.bbox for w in ws]))
    return used


# ---------------------------------------------------------------- 行単位の推定（表が読めない場合・DocuWorks）

def _line_qty(words):
    """語の並びから (名称, 名称の語, 単位, 数量語index, value, raw, decimals) を推定。"""
    texts = [w.text for w in words]
    cand = None
    for k, t in enumerate(texts):
        t0 = nospace(t)
        m = NUM_UNIT_FULL_RE.match(t0)
        if m and UNIT_ALIASES[m.group(2)] not in ('mm', 'cm'):
            cand = (k, k, UNIT_ALIASES[m.group(2)], parse_number(t0))
        elif is_unit(t0):
            pb = parse_number(texts[k - 1]) if k > 0 else None
            pa = parse_number(texts[k + 1]) if k + 1 < len(texts) else None
            if pb and not pb[3]:
                cand = (k - 1, k, norm_unit(t0), pb)
            elif pa and not pa[3]:
                cand = (k + 1, k, norm_unit(t0), pa)
    if not cand:
        return None
    qk, uk, unit, (value, raw, dec, _) = cand
    parts = []
    for t in texts[:min(qk, uk)]:
        if find_formulas(t) or parse_number(t):
            break
        if has_letters(t, 1):
            parts.append(t)
    name = ' '.join(parts)
    if not has_letters(name, 2):
        return None
    return name, parts, unit, qk, value, raw, dec


def lines_heuristic(doc, role, out, keys, skip_word_ids=(), qty=True, need_header=False):
    for lines in doc.pages:
        in_table = not need_header
        misses = 0
        for line in lines:
            words = [w for w in line.words if id(w) not in skip_word_ids]
            if not words:
                continue
            text_nospace = nospace(line.text)
            if need_header and '数量' in text_nospace and ('単位' in text_nospace or '名称' in text_nospace
                                                           or '工種' in text_nospace):
                in_table, misses = True, 0
                continue
            tc = tcell_from_words(words, doc.path, doc.kind)
            if doc.kind == 'text':
                tc.loc = Loc(doc.path, 'text', page=line.page, line=line.line_no)
            q = _line_qty(words) if (qty and in_table) else None
            name = q[0] if q else _leading_name(words)
            forms = add_text_formula_dims(tc, name, out, keys)
            if q:
                misses = 0
                name, parts, unit, qk, value, raw, dec = q
                qloc = Loc(doc.path, doc.kind, page=line.page, bbox=words[qk].bbox,
                           line=line.line_no)
                qrow = QtyRow(name=name, unit=unit, qty=value, qty_raw=raw, decimals=dec, loc=qloc,
                              role=role, is_total=bool(_TOTAL_RE.search(nospace(name))),
                              parts=[{'role': 'name', 'text': t} for t in parts],
                              row_cells=[('', line.text)],
                              row_box=union_box([w.bbox for w in words]) if words[0].bbox is not None else None,
                              formula_text=tc.text if forms else '', formula_loc=tc.loc if forms else None,
                              page=line.page, line_no=line.line_no)
                out.qty_rows.append(qrow)
                if forms:
                    add_formula_check(out, tc, name, forms[-1],
                                      TCell(text=raw, loc=qloc, value=value, decimals=dec))
            elif need_header and in_table:
                misses += 1
                if misses >= 4:
                    in_table = False


def _leading_name(words):
    parts = []
    for w in words:
        if find_formulas(w.text) or parse_number(w.text):
            break
        if has_letters(w.text, 1):
            parts.append(w.text)
    return ' '.join(parts)


# ---------------------------------------------------------------- 図面上の数値

def drawing_numbers(doc, out, table_word_ids=()):
    for lines in doc.pages:
        for line in lines:
            prev = ''
            for w in line.words:
                in_table = id(w) in table_word_ids
                for n in find_numbers(w.text):
                    if w.bbox is not None:
                        loc = Loc(doc.path, 'pdf', page=w.page,
                                  bbox=w.char_span_bbox(n['start'], n['end']))
                    else:
                        loc = Loc(doc.path, 'text', page=line.page, line=line.line_no)
                    out.numbers.append(NumToken(
                        value=n['value'], raw=n['raw'], decimals=n['decimals'], unit=n['unit'],
                        prefix=n['prefix'], context=(prev + ' ' + w.text).strip(), loc=loc,
                        non_dim=n['non_dim'], in_table=in_table))
                prev = w.text


# ---------------------------------------------------------------- 入口

def analyze_drawing(doc):
    out = Extracted()
    keys = set()
    table_words = set()
    if doc.kind == 'pdf':
        table_words = pdf_tables(doc, 'drawing', out, keys)
    elif doc.kind == 'text':
        lines_heuristic(doc, 'drawing', out, keys, need_header=True)
    elif doc.kind == 'excel':
        # Excel の数量表を図面側として渡された場合
        ex = analyze_excel(doc, role='drawing')
        out.qty_rows = ex.qty_rows
        out.tables = ex.tables
    out.dims = []          # 図面側の計算式は照合対象外
    out.checks = []
    drawing_numbers(doc, out, table_words)
    if doc.kind in ('pdf', 'text') and out.tables == 0 and not out.qty_rows:
        out.notes.append('数量表（「数量」「単位」等の見出しを持つ表）が見つかりませんでした')
    if out.grid_tables:
        out.notes.append('罫線から表のマス目を読み取りました（%d 表）' % out.grid_tables)
    return out


def analyze_calc(doc, include_hidden=False):
    if doc.kind == 'excel':
        return analyze_excel(doc, 'calc', include_hidden)
    out = Extracted()
    keys = set()
    used = set()
    if doc.kind == 'pdf':
        used = pdf_tables(doc, 'calc', out, keys)
    lines_heuristic(doc, 'calc', out, keys, skip_word_ids=used, qty=(out.tables == 0))
    for q in out.qty_rows:
        q.tier, q.refs, q.ref_by = 'unknown', [], []
    return out
