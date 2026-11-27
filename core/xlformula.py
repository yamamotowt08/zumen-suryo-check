# -*- coding: utf-8 -*-
"""Excel 数式の簡易解析。

- 数式中の定数・参照セルから「寸法値」を拾う
- キャッシュ値が無いブック（ツールで生成されたもの等）のために簡易評価する
"""
import math
import re

from .textutil import decimals_of, decimals_of_float, round_half_up

_TOK = re.compile(r"""
    (?P<str>"[^"]*")
  | (?P<ref>(?:(?:'(?:[^']|'')+'|[^\s'!()=+\-*/^,:;&<>"]+)!)?\$?[A-Za-z]{1,3}\$?\d+(?::\$?[A-Za-z]{1,3}\$?\d+)?)(?![A-Za-z0-9(])
  | (?P<func>[A-Za-z_][A-Za-z0-9_.]*)\s*\(
  | (?P<num>\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)
  | (?P<op><=|>=|<>|[+\-*/^&=<>%])
  | (?P<lp>\()
  | (?P<rp>\))
  | (?P<comma>,)
  | (?P<ws>\s+)
  | (?P<other>.)
""", re.X)

_REF_PARTS = re.compile(r"^(?:(?P<sheet>'(?:[^']|'')+'|[^!]+)!)?(?P<a>\$?[A-Za-z]{1,3}\$?\d+)(?::(?P<b>\$?[A-Za-z]{1,3}\$?\d+))?$")
_CELL = re.compile(r'^\$?([A-Za-z]{1,3})\$?(\d+)$')


def tokenize(formula):
    s = formula[1:] if formula.startswith('=') else formula
    return [(m.lastgroup, m.group(0), m.group('func') if m.lastgroup == 'func' else None)
            for m in _TOK.finditer(s)]


def col_index(letters):
    n = 0
    for ch in letters.upper():
        n = n * 26 + (ord(ch) - 64)
    return n


def col_letter(idx):
    s = ''
    while idx:
        idx, r = divmod(idx - 1, 26)
        s = chr(65 + r) + s
    return s


def parse_ref(text, cur_sheet):
    m = _REF_PARTS.match(text)
    if not m:
        return None
    sheet = m.group('sheet')
    if sheet:
        if sheet.startswith("'"):
            sheet = sheet[1:-1].replace("''", "'")
    else:
        sheet = cur_sheet

    def rc(a):
        mm = _CELL.match(a)
        return int(mm.group(2)), col_index(mm.group(1))
    a = rc(m.group('a'))
    b = rc(m.group('b')) if m.group('b') else None
    return sheet, a, b


def _round(x, n=0):
    return round_half_up(x, int(n))


def _roundup(x, n=0):
    q = 10 ** int(n)
    return math.ceil(abs(x) * q - 1e-9) / q * (1 if x >= 0 else -1)


def _rounddown(x, n=0):
    q = 10 ** int(n)
    return math.floor(abs(x) * q + 1e-9) / q * (1 if x >= 0 else -1)


def _flat(args):
    for a in args:
        if isinstance(a, list):
            for b in a:
                yield b
        else:
            yield a


_FUNCS = {
    'SUM': lambda *a: sum(_flat(a)),
    'PRODUCT': lambda *a: math.prod(_flat(a)),
    'MAX': lambda *a: max(_flat(a)),
    'MIN': lambda *a: min(_flat(a)),
    'AVERAGE': lambda *a: (lambda v: sum(v) / len(v))(list(_flat(a))),
    'ROUND': _round, 'ROUNDUP': _roundup, 'ROUNDDOWN': _rounddown, 'TRUNC': _rounddown,
    'INT': lambda x: float(math.floor(x)), 'ABS': abs, 'SQRT': math.sqrt,
    'PI': lambda: math.pi, 'POWER': lambda x, y: x ** y,
    'RADIANS': math.radians, 'SIN': math.sin, 'COS': math.cos, 'TAN': math.tan,
    'ATAN': math.atan, 'DEGREES': math.degrees,
}


class Book:
    """シート名 -> Sheet の参照解決。"""

    def __init__(self, sheets):
        self.sheets = {s.name: s for s in sheets}

    def cell(self, sheet, r, c):
        sh = self.sheets.get(sheet)
        if sh is None:
            return None
        return sh.cells.get((r, c))

    def number(self, sheet, r, c, depth):
        cell = self.cell(sheet, r, c)
        if cell is None:
            return 0.0
        if cell.value is None and cell.formula and depth < 30:
            cell.value = evaluate(cell.formula, sheet, self, depth + 1)
        v = cell.value
        if isinstance(v, bool):
            return float(v)
        if isinstance(v, (int, float)):
            return float(v)
        if v is None or v == '':
            return 0.0
        raise ValueError('non-number')


def evaluate(formula, sheet, book, depth=0):
    """四則演算と主な関数のみ対応。評価できなければ None。"""
    if depth > 30:
        return None
    out = []
    try:
        for kind, text, fname in tokenize(formula):
            if kind == 'ws':
                continue
            if kind == 'num':
                out.append(text)
            elif kind == 'ref':
                ref = parse_ref(text, sheet)
                if ref is None:
                    return None
                sh, a, b = ref
                if b is None:
                    out.append(repr(book.number(sh, a[0], a[1], depth)))
                else:
                    vals = []
                    for r in range(min(a[0], b[0]), max(a[0], b[0]) + 1):
                        for c in range(min(a[1], b[1]), max(a[1], b[1]) + 1):
                            cell = book.cell(sh, r, c)
                            if cell is None:
                                continue
                            if cell.value is None and cell.formula:
                                cell.value = evaluate(cell.formula, sh, book, depth + 1)
                            if isinstance(cell.value, (int, float)) and not isinstance(cell.value, bool):
                                vals.append(float(cell.value))
                    out.append(repr(vals))
            elif kind == 'func':
                name = fname.upper()
                if name not in _FUNCS:
                    return None
                out.append('_F_%s(' % name)
            elif kind == 'op':
                if text == '^':
                    out.append('**')
                elif text in '+-*/':
                    out.append(text)
                else:
                    return None
            elif kind in ('lp', 'rp', 'comma'):
                out.append(text)
            else:
                return None
        env = {'_F_' + k: v for k, v in _FUNCS.items()}
        v = eval(''.join(out), {'__builtins__': {}}, env)   # 生成元はトークン化済みの数値・演算子のみ
        if isinstance(v, (int, float)) and math.isfinite(v):
            return float(v)
    except Exception:
        return None
    return None


_ROUND_FUNCS = {'ROUND', 'ROUNDUP', 'ROUNDDOWN', 'TRUNC', 'POWER', 'FLOOR', 'CEILING'}


def formula_dims(formula, sheet, book):
    """数式中の寸法値候補を返す。

    戻り値: list of dict(kind='const'|'ref', value, raw, decimals, sheet, row, col)
      const: 数式に直接書かれた数値
      ref  : 参照先が「数式でない数値セル」のもの（参照先セルの位置を返す）
    """
    toks = [t for t in tokenize(formula) if t[0] != 'ws']
    # =数量計算書!D9 のような単純な転記は計算ではないので対象外
    if len([t for t in toks if t[0] not in ('op', 'lp', 'rp')]) <= 1 and not any(t[0] == 'num' for t in toks):
        return []
    out = []
    stack = []          # [ [funcname, argindex] ]
    for i, (kind, text, fname) in enumerate(toks):
        prev = toks[i - 1] if i > 0 else None
        if kind == 'func':
            stack.append([fname.upper(), 0])
            continue
        if kind == 'lp':
            stack.append(['', 0])
            continue
        if kind == 'rp':
            if stack:
                stack.pop()
            continue
        if kind == 'comma':
            if stack:
                stack[-1][1] += 1
            continue
        in_round_arg = bool(stack) and stack[-1][0] in _ROUND_FUNCS and stack[-1][1] >= 1
        if kind == 'num':
            v = float(text)
            if in_round_arg:
                continue
            prev_op = prev[1] if prev and prev[0] == 'op' else ''
            if (prev_op == '/' and v == 2.0) or prev_op == '^':     # (a+b)/2 の 2、べき指数
                continue
            nxt = toks[i + 1] if i + 1 < len(toks) else None
            if v == 1.0 and nxt and nxt[0] == 'op' and nxt[1] == '/':
                continue
            out.append(dict(kind='const', value=v, raw=text, decimals=decimals_of(text),
                            sheet=sheet, row=None, col=None))
        elif kind == 'ref':
            if in_round_arg:
                continue
            ref = parse_ref(text, sheet)
            if ref is None or ref[2] is not None:     # 範囲参照（SUM等）は対象外
                continue
            sh, (r, c), _ = ref
            cell = book.cell(sh, r, c)
            if cell is None or cell.formula or not cell.is_number:
                continue
            v = float(cell.value)
            out.append(dict(kind='ref', value=v, raw=cell.text, decimals=decimals_of_float(v),
                            sheet=sh, row=r, col=c))
    return out
