# -*- coding: utf-8 -*-
"""照合に使うデータ構造。"""
from dataclasses import dataclass, field
from typing import List, Optional, Tuple


@dataclass
class Loc:
    """図面・計算書上の位置。"""
    path: str
    kind: str                       # 'pdf' / 'excel' / 'text'
    page: Optional[int] = None      # 1始まり
    sheet: Optional[str] = None
    cell: Optional[str] = None
    bbox: Optional[Tuple[float, float, float, float]] = None
    line: Optional[int] = None

    @property
    def file(self):
        import os
        return os.path.basename(self.path)

    def where(self):
        """ファイル名を除いた位置表記。"""
        if self.kind == 'excel':
            return '%s!%s' % (self.sheet, self.cell) if self.cell else (self.sheet or '')
        parts = []
        if self.page:
            parts.append('p.%d' % self.page)
        if self.line is not None and self.kind == 'text':
            parts.append('%d行' % self.line)
        return ' '.join(parts)

    def label(self):
        w = self.where()
        return '%s %s' % (self.file, w) if w else self.file


@dataclass
class Word:
    text: str                       # NFKC 済み
    bbox: Tuple[float, float, float, float]
    page: int
    chars: Optional[list] = None    # 横書きのとき各文字の (x0, x1)。text と同じ長さ

    def char_span_bbox(self, start, end):
        """text[start:end] の範囲の bbox。"""
        x0, y0, x1, y1 = self.bbox
        if self.chars and len(self.chars) == len(self.text) and 0 <= start < end <= len(self.chars):
            return (self.chars[start][0], y0, self.chars[end - 1][1], y1)
        n = max(1, len(self.text))
        if (x1 - x0) >= (y1 - y0):
            return (x0 + (x1 - x0) * start / n, y0, x0 + (x1 - x0) * end / n, y1)
        return self.bbox

    def split_index(self, k):
        """text[:k] と text[k:] の2語に分割（文字位置が分かる場合のみ）。"""
        if not self.chars or len(self.chars) != len(self.text) or not 0 < k < len(self.text):
            return None
        y0, y1 = self.bbox[1], self.bbox[3]
        a = Word(self.text[:k], (self.chars[0][0], y0, self.chars[k - 1][1], y1), self.page, self.chars[:k])
        b = Word(self.text[k:], (self.chars[k][0], y0, self.chars[-1][1], y1), self.page, self.chars[k:])
        return a, b

    @property
    def xc(self):
        return (self.bbox[0] + self.bbox[2]) / 2

    @property
    def yc(self):
        return (self.bbox[1] + self.bbox[3]) / 2

    @property
    def h(self):
        return max(1.0, self.bbox[3] - self.bbox[1])


@dataclass
class Line:
    words: List[Word]
    page: int
    line_no: Optional[int] = None   # テキスト形式のときの行番号

    @property
    def text(self):
        return ' '.join(w.text for w in self.words)

    @property
    def bbox(self):
        if not self.words or self.words[0].bbox is None:
            return None
        return (min(w.bbox[0] for w in self.words), min(w.bbox[1] for w in self.words),
                max(w.bbox[2] for w in self.words), max(w.bbox[3] for w in self.words))


@dataclass
class XCell:
    row: int
    col: int
    coord: str
    value: object                   # 表示値（キャッシュ値 or 評価値）
    formula: Optional[str] = None   # '=...' の数式文字列

    @property
    def text(self):
        from .textutil import clean
        if self.value is None:
            return ''
        if isinstance(self.value, float) and self.value.is_integer():
            return str(int(self.value))
        return clean(self.value)

    @property
    def is_number(self):
        return isinstance(self.value, (int, float)) and not isinstance(self.value, bool)


@dataclass
class Sheet:
    name: str
    cells: dict                     # (row, col) -> XCell
    hidden: bool = False

    def rows(self):
        rows = {}
        for (r, c), cell in self.cells.items():
            rows.setdefault(r, []).append(cell)
        for r in sorted(rows):
            yield r, sorted(rows[r], key=lambda x: x.col)


@dataclass
class SourceDoc:
    path: str
    kind: str                       # 'pdf' / 'excel' / 'text'
    pages: List[List[Line]] = field(default_factory=list)   # pdf/text: ページごとの行
    sheets: List[Sheet] = field(default_factory=list)       # excel
    warnings: List[str] = field(default_factory=list)
    workbook: object = None         # excel: 参照解決用
    segments: list = field(default_factory=list)   # pdf: ページごとの罫線 {'h': [(x0, x1, y)], 'v': [(y0, y1, x)]}
    calc_structure: Optional[dict] = None

    @property
    def file(self):
        import os
        return os.path.basename(self.path)


@dataclass(eq=False)
class QtyRow:
    """数量表・計算書の「名称・単位・数量」の1行。"""
    name: str
    unit: str
    qty: float
    qty_raw: str
    decimals: int
    loc: Loc
    role: str                       # 'drawing' / 'calc'
    is_total: bool = False
    key: str = ''
    parts: list = None              # 名称の欄 [{'role', 'text', 'label'}]
    row_cells: list = None          # 行のセル [(見出し, 文字列)]（根拠の表示用）
    row_box: Optional[Tuple[float, float, float, float]] = None   # PDF: 行全体の範囲
    formula_text: str = ''
    formula_loc: Optional[Loc] = None
    xcell: object = None
    sheet: Optional[str] = None
    row_no: Optional[int] = None
    page: Optional[int] = None
    line_no: Optional[int] = None
    tier: str = 'unknown'           # 計算書：'final'（総括）/ 'detail'（途中の計算）/ 'unknown'
    refs: list = field(default_factory=list, repr=False)     # この行の数式が参照する数量行
    ref_by: list = field(default_factory=list, repr=False)   # この行を参照する数量行

    def __post_init__(self):
        from .textutil import name_key
        if not self.key:
            self.key = name_key(self.name)


@dataclass
class NumToken:
    """図面上の数値。"""
    value: float
    raw: str
    decimals: int
    unit: str
    prefix: str
    context: str                    # 語・行のテキスト
    loc: Loc
    non_dim: bool = False
    in_table: bool = False          # 数量表の中の数値（寸法照合には使わない）


@dataclass
class CalcDim:
    """計算書の計算式に使われている寸法値。"""
    value: float
    raw: str
    decimals: int
    loc: Loc
    row_name: str
    formula: str
    origin: str                     # 'text' / 'excel-const' / 'excel-ref' / 'header-col'
    unit: str = ''
    excluded: bool = False
    formula_cell: Optional[Loc] = None   # 計算式のセル（根拠の表示用）


@dataclass
class FormulaCheck:
    """計算式の検算（計算式の値と数量欄の比較）。"""
    loc: Loc
    row_name: str
    formula: str
    calc_value: Optional[float]
    stated: Optional[float]
    stated_decimals: int
    ok: Optional[bool]
    formula_loc: Optional[Loc] = None
