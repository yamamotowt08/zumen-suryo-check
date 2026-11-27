# -*- coding: utf-8 -*-
"""読み込んだ文書から「数量行」「計算式の寸法値」「図面上の数値」を抽出する。"""
import re
from dataclasses import dataclass, field
from typing import List, Optional

from .model import CalcDim, FormulaCheck, Loc, NumToken, QtyRow
from .textutil import (UNIT_ALIASES, decimals_of_float, find_formulas, find_numbers,
                       has_letters, is_unit, name_key, norm_unit, nospace,
                       parse_number, round_half_up, NUM_UNIT_FULL_RE)
from . import xlformula

# ---------------------------------------------------------------- 見出し判定

ROLE_KEYS = [
    ('qty', {'数量', '数量計', '員数', '数量合計', '合計数量', '設計数量', '数'}),
    ('unit', {'単位'}),
    ('formula', {'計算式', '算式', '数量計算式', '計算', '算出式', '数量算出', '計算過程', '数量計算'}),
    ('remark', {'摘要', '備考', '記事', '適用', '摘要欄', '参照図', '図面番号'}),
    ('dim', {'幅', '高さ', '高', '長さ', '延長', '厚さ', '厚', '深さ', '奥行', '径', '直径', '内径',
             '外径', '断面積', '面積', '間隔', 'ピッチ', '本数', '箇所数', '個数', '段数', '枚数',
             'W', 'H', 'L', 'B', 'T', 't', 'D', 'A', '平均断面積', '距離', '単位重量', '単位質量'}),
    ('name', {'名称', '工種', '種別', '細別', '規格', '品名', '材料', '材料名', '項目', '種類', '品目',
              '形状寸法', '寸法', '材質', '工種名', '名称規格', '仕様', '区分', '部位', '位置', '断面',
              '箇所名', '測点', '区間', 'レベル', '工種・種別', '品名・規格', '名称・規格'}),
]
_NAME_PARTS = ('名称', '工種', '種別', '細別', '規格', '品名', '材料', '品目', '形状')


def header_role(text):
    """見出しセルの文字列から役割を判定。戻り値 (role, unit_hint) or None。"""
    s = nospace(text)
    if not s or len(s) > 14:
        return None
    unit_hint = norm_unit(s) if re.search(r'[(\[]', s) else ''
    s0 = re.sub(r'[(\[][^)\]]*[)\]]', '', s)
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


def tcell_from_words(words, path, kind):
    text = ' '.join(w.text for w in words)
    bbox = None
    if words and words[0].bbox is not None:
        bbox = (min(w.bbox[0] for w in words), min(w.bbox[1] for w in words),
                max(w.bbox[2] for w in words), max(w.bbox[3] for w in words))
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
    notes: List[str] = field(default_factory=list)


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

    def row_name(self, row):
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
                    parts.append(t)
        else:
            # 名称列が無い：数量・単位・計算式より左にある文字列
            limit = min([c.key for c in self.cols if c.role in ('qty', 'unit', 'formula')] or [10 ** 9])
            for k in sorted(row):
                if k < limit and row[k].value is None and has_letters(row[k].text, 1) \
                        and not find_formulas(row[k].text):
                    parts.append(row[k].text)
        return ' '.join(parts)

    def parse(self, row):
        name = self.row_name(row)
        qrow = None
        qtc = row.get(self.qty_col.key) if self.qty_col else None
        if qtc is not None and qtc.value is not None:
            unit = ''
            if self.unit_col and row.get(self.unit_col.key):
                unit = norm_unit(row[self.unit_col.key].text)
            unit = unit or qtc.unit or self.qty_col.unit_hint
            if name and has_letters(name, 1):
                qrow = QtyRow(name=name, unit=unit, qty=qtc.value, qty_raw=qtc.raw or qtc.text,
                              decimals=qtc.decimals, loc=qtc.loc, role=self.role,
                              is_total=bool(_TOTAL_RE.search(nospace(name))))
                self.out.qty_rows.append(qrow)

        # 計算式（文字列）
        fcells = [row[c.key] for c in self.formula_cols if c.key in row]
        if not self.formula_cols:
            fcells = [tc for k, tc in row.items() if k not in self.skip_keys and tc.value is None]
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
                                       formula=ftext, origin='text'))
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
                                   origin=origin))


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
                                   calc_value=v, stated=stated, stated_decimals=qtc.decimals, ok=ok))


# ---------------------------------------------------------------- Excel（計算書）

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
            if is_header({v[0] for v in roles.values()}):
                cols = [Col(role=v[0], key=k, label=v[2], unit_hint=v[1]) for k, v in sorted(roles.items())]
                parser = RowParser(cols, role, out, keys, book)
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
    return out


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
                              is_total=bool(_TOTAL_RE.search(nospace(name))))
                out.qty_rows.append(qrow)
            break
        if tc.value is None and has_letters(tc.text, 1) and not find_formulas(tc.text):
            name_parts.append(tc.text)
    name = ' '.join(name_parts)
    for tc in items:
        if tc.value is None:
            forms = add_text_formula_dims(tc, name, out, keys)
            if forms and qrow is not None:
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
            found.append(Col(role=role, key=0, label=label, unit_hint=uh,
                             x0=words[i].bbox[0], x1=words[j].bbox[2]))
            i = j + 1
        else:
            i += 1
    # 横に並んだ複数の表を分割
    groups, cur = [], []
    for c in found:
        if cur and c.role in {x.role for x in cur} and 'qty' in {x.role for x in cur} \
                and c.role != 'dim':
            groups.append(cur)
            cur = []
        cur.append(c)
    if cur:
        groups.append(cur)
    tables = []
    for g in groups:
        if is_header({c.role for c in g}):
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


def _assign_columns(words, cols):
    bounds = [(cols[k].x1 + cols[k + 1].x0) / 2 for k in range(len(cols) - 1)]
    # 列境界をまたぐ語（狭い表で隣のセルとくっついた文字）を分割
    split = []
    stack = list(words)
    while stack:
        w = stack.pop(0)
        for b in bounds:
            if w.bbox[0] + 0.5 < b < w.bbox[2] - 0.5:
                parts = _type_split(w, b)
                if parts:
                    stack[0:0] = list(parts)
                    break
        else:
            split.append(w)
    words = split
    out = {}
    for w in words:
        k = 0
        while k < len(bounds) and w.xc > bounds[k]:
            k += 1
        out.setdefault(cols[k].key, []).append(w)
    return out


def pdf_tables(doc, role, out, keys):
    """見出し行を手掛かりに PDF 上の表を読む。戻り値: 表に使った語の id 集合。"""
    used = set()
    for lines in doc.pages:
        hdr_lines = []
        for li, line in enumerate(lines):
            for cols in _detect_header_cols(line.words):
                hdr_lines.append((li, cols))
        for li, cols in hdr_lines:
            hdr_words_h = [w.h for w in lines[li].words]
            ch = sorted(hdr_words_h)[len(hdr_words_h) // 2]
            span = (cols[-1].x1 - cols[0].x0) / max(1, len(cols) - 1) if len(cols) > 1 else 10 * ch
            margin = max(3 * ch, 0.6 * span)
            xl, xr = cols[0].x0 - margin, cols[-1].x1 + margin
            parser = RowParser(cols, role, out, keys)
            out.tables += 1
            last_y = lines[li].words[0].yc
            for line in lines[li + 1:]:
                ws = [w for w in line.words if xl <= w.xc <= xr]
                if not ws:
                    continue
                if ws[0].yc - last_y > 8 * ch:
                    break
                if _detect_header_cols(ws):
                    break
                last_y = ws[0].yc
                for w in ws:
                    used.add(id(w))
                groups = _assign_columns(ws, cols)
                row = {k: tcell_from_words(g, doc.path, 'pdf') for k, g in groups.items()}
                parser.parse(row)
    return used


# ---------------------------------------------------------------- 行単位の推定（表が読めない場合・DocuWorks）

def _line_qty(words):
    """語の並びから (名称, 単位, 数量語index, value, raw, decimals) を推定。"""
    texts = [w.text for w in words]
    cand = None
    for k, t in enumerate(texts):
        t0 = nospace(t)
        m = NUM_UNIT_FULL_RE.match(t0)
        if m and UNIT_ALIASES[m.group(2)] not in ('mm', 'cm'):
            p = parse_number(t0)
            cand = (k, k, UNIT_ALIASES[m.group(2)], p)
        elif is_unit(t0):
            if k > 0 and parse_number(texts[k - 1]) and not parse_number(texts[k - 1])[3]:
                cand = (k - 1, k, norm_unit(t0), parse_number(texts[k - 1]))
            elif k + 1 < len(texts) and parse_number(texts[k + 1]) and not parse_number(texts[k + 1])[3]:
                cand = (k + 1, k, norm_unit(t0), parse_number(texts[k + 1]))
    if not cand:
        return None
    qk, uk, unit, (value, raw, dec, _) = cand
    first = min(qk, uk)
    parts = []
    for t in texts[:first]:
        if find_formulas(t) or parse_number(t):
            break
        if has_letters(t, 1):
            parts.append(t)
    name = ' '.join(parts)
    if not has_letters(name, 2):
        return None
    return name, unit, qk, value, raw, dec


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
                name, unit, qk, value, raw, dec = q
                qloc = Loc(doc.path, doc.kind, page=line.page, bbox=words[qk].bbox,
                           line=line.line_no)
                qrow = QtyRow(name=name, unit=unit, qty=value, qty_raw=raw, decimals=dec, loc=qloc,
                              role=role, is_total=bool(_TOTAL_RE.search(nospace(name))))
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
    return out
