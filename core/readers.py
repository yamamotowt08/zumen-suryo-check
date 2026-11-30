# -*- coding: utf-8 -*-
"""図面・計算書ファイルの読込（PDF / Excel / CSV / DocuWorks）。"""
import csv
import datetime
import os

from .model import Line, SourceDoc, Sheet, Word, XCell
from .textutil import nfkc
from . import xlformula

PDF_EXT = ('.pdf',)
EXCEL_EXT = ('.xlsx', '.xlsm', '.xls')
CSV_EXT = ('.csv',)
XDW_EXT = ('.xdw', '.xbd')
TEXT_EXT = ('.txt',)
SUPPORTED_EXT = PDF_EXT + EXCEL_EXT + CSV_EXT + XDW_EXT + TEXT_EXT


def read_any(path):
    ext = os.path.splitext(path)[1].lower()
    if ext in PDF_EXT:
        return read_pdf(path)
    if ext in EXCEL_EXT:
        return read_excel(path)
    if ext in CSV_EXT:
        return read_csv(path)
    if ext in XDW_EXT:
        return read_xdw(path)
    if ext in TEXT_EXT:
        return read_text_file(path)
    raise ValueError('未対応の形式です: %s' % ext)


# ---------------------------------------------------------------- PDF

def cluster_lines(words, page):
    """語を y 座標で行にまとめる。"""
    ws = sorted(words, key=lambda w: (w.yc, w.bbox[0]))
    groups = []
    for w in ws:
        if groups:
            g = groups[-1]
            ref_y = sum(x.yc for x in g) / len(g)
            ref_h = min(x.h for x in g)
            if abs(w.yc - ref_y) <= 0.5 * min(ref_h, w.h):
                g.append(w)
                continue
        groups.append([w])
    return [Line(sorted(g, key=lambda w: w.bbox[0]), page) for g in groups]


def _page_words(page, pno):
    """文字単位の情報から語を作る。空白と大きな字間で区切り、各文字の x 位置を保持する。"""
    import pymupdf
    flags = pymupdf.TEXTFLAGS_RAWDICT & ~pymupdf.TEXT_PRESERVE_IMAGES
    words = []
    for b in page.get_text('rawdict', flags=flags)['blocks']:
        if b.get('type') != 0:
            continue
        for ln in b['lines']:
            dx, dy = ln['dir']
            horiz = abs(dy) < 0.05 and dx > 0
            cur = []        # [(正規化文字列, bbox)]

            def flush():
                if not cur:
                    return
                text, chars = '', []
                for s, bb in cur:
                    text += s
                    # NFKC で文字数が増えたら（㎡→m2 等）同じ枠を割り当てる
                    chars.extend([(bb[0], bb[2])] * len(s))
                bbox = (min(bb[0] for _, bb in cur), min(bb[1] for _, bb in cur),
                        max(bb[2] for _, bb in cur), max(bb[3] for _, bb in cur))
                words.append(Word(text, bbox, pno, chars if horiz else None))
                cur.clear()

            for sp in ln['spans']:
                size = sp.get('size', 10) or 10
                for ch in sp['chars']:
                    c = ch['c']
                    bb = tuple(ch['bbox'])
                    if not c or c.isspace() or c == '　':
                        flush()
                        continue
                    if cur and horiz:
                        gap = bb[0] - cur[-1][1][2]
                        if gap > 1.0 * size or gap < -0.6 * size:
                            flush()
                    s = nfkc(c)
                    if s.strip():
                        cur.append((s, bb))
            flush()
    return words


def _page_segments(page):
    """ページの罫線（水平線・垂直線）。表のマス目の読み取りに使う。"""
    h, v = [], []

    def push(x0, y0, x1, y1):
        if abs(y1 - y0) < 0.8 and abs(x1 - x0) >= 3:
            h.append((min(x0, x1), max(x0, x1), (y0 + y1) / 2))
        elif abs(x1 - x0) < 0.8 and abs(y1 - y0) >= 3:
            v.append((min(y0, y1), max(y0, y1), (x0 + x1) / 2))

    try:
        paths = page.get_drawings()
    except Exception:
        return {'h': h, 'v': v}
    for p in paths:
        start = cur = None
        for it in p.get('items', ()):
            op = it[0]
            if op == 'l':
                a, b = it[1], it[2]
                if cur is None or abs(cur.x - a.x) > 0.01 or abs(cur.y - a.y) > 0.01:
                    start = a
                push(a.x, a.y, b.x, b.y)
                cur = b
            elif op == 're':
                r = it[1]
                if r.width < 1.5:                 # 細い塗りの矩形も線として扱う
                    push((r.x0 + r.x1) / 2, r.y0, (r.x0 + r.x1) / 2, r.y1)
                elif r.height < 1.5:
                    push(r.x0, (r.y0 + r.y1) / 2, r.x1, (r.y0 + r.y1) / 2)
                else:
                    push(r.x0, r.y0, r.x1, r.y0)
                    push(r.x1, r.y0, r.x1, r.y1)
                    push(r.x1, r.y1, r.x0, r.y1)
                    push(r.x0, r.y1, r.x0, r.y0)
                start = cur = None
            elif op == 'qu':
                q = it[1]
                for a, b in ((q.ul, q.ur), (q.ur, q.lr), (q.lr, q.ll), (q.ll, q.ul)):
                    push(a.x, a.y, b.x, b.y)
                start = cur = None
            elif op == 'c':
                if cur is None:
                    start = it[1]
                cur = it[4]
        if p.get('closePath') and start is not None and cur is not None:
            push(cur.x, cur.y, start.x, start.y)
        if len(h) + len(v) > 300000:
            break
    return {'h': h, 'v': v}


def read_pdf(path):
    import pymupdf
    doc = SourceDoc(path=path, kind='pdf')
    with pymupdf.open(path) as pdf:
        if pdf.needs_pass:
            doc.warnings.append('パスワード付きPDFのため読めません')
            return doc
        for pno, page in enumerate(pdf, 1):
            words = _page_words(page, pno)
            if not words:
                if page.get_images():
                    doc.warnings.append('p.%d: 文字情報がありません（スキャン画像の可能性。OCR済みPDFを使用してください）' % pno)
                else:
                    doc.warnings.append('p.%d: 文字情報がありません（CADのSHXフォント等で文字が線に変換されている可能性）' % pno)
            doc.pages.append(cluster_lines(words, pno))
            doc.segments.append(_page_segments(page) if words else {'h': [], 'v': []})
    return doc


# ---------------------------------------------------------------- Excel

def _excel_value(v):
    if isinstance(v, (datetime.datetime, datetime.date, datetime.time)):
        return str(v)
    return v


def read_excel(path):
    ext = os.path.splitext(path)[1].lower()
    doc = SourceDoc(path=path, kind='excel')
    if ext == '.xls':
        _read_xls(path, doc)
    else:
        _read_xlsx(path, doc)
    book = xlformula.Book(doc.sheets)
    doc.workbook = book
    # キャッシュ値の無い数式を簡易評価
    missing = 0
    for sh in doc.sheets:
        for cell in sh.cells.values():
            if cell.formula and cell.value is None:
                cell.value = xlformula.evaluate(cell.formula, sh.name, book)
                if cell.value is None:
                    missing += 1
    if missing:
        doc.warnings.append('計算結果を取得できない数式が %d 個あります（Excelで開いて上書き保存すると改善します）' % missing)
    return doc


def _read_xlsx(path, doc):
    import openpyxl
    wb_f = openpyxl.load_workbook(path, data_only=False)
    wb_v = openpyxl.load_workbook(path, data_only=True)
    try:
        for ws in wb_f.worksheets:
            wv = wb_v[ws.title]
            cells = {}
            for row in ws.iter_rows():
                for c in row:
                    v = c.value
                    if v is None:
                        continue
                    formula = None
                    if hasattr(v, 'text'):            # ArrayFormula
                        formula = '=' + str(v.text).lstrip('=')
                    elif isinstance(v, str) and v.startswith('=') and c.data_type == 'f':
                        formula = v
                    if formula:
                        val = wv[c.coordinate].value
                    else:
                        val = v
                    cells[(c.row, c.column)] = XCell(c.row, c.column, c.coordinate,
                                                     _excel_value(val), formula)
            doc.sheets.append(Sheet(ws.title, cells, hidden=(ws.sheet_state != 'visible')))
    finally:
        wb_f.close()
        wb_v.close()


def _read_xls(path, doc):
    import xlrd
    book = xlrd.open_workbook(path)
    for sh in book.sheets():
        cells = {}
        for r in range(sh.nrows):
            for c in range(sh.ncols):
                ct = sh.cell_type(r, c)
                if ct in (xlrd.XL_CELL_EMPTY, xlrd.XL_CELL_BLANK):
                    continue
                v = sh.cell_value(r, c)
                if ct == xlrd.XL_CELL_DATE:
                    v = str(v)
                elif ct == xlrd.XL_CELL_ERROR:
                    continue
                coord = '%s%d' % (xlformula.col_letter(c + 1), r + 1)
                cells[(r + 1, c + 1)] = XCell(r + 1, c + 1, coord, v, None)
        doc.sheets.append(Sheet(sh.name, cells, hidden=bool(getattr(sh, 'visibility', 0))))
    doc.warnings.append('.xls 形式は数式を読めないため、Excel数式からの寸法抽出は行いません（.xlsx 保存を推奨）')


def read_csv(path):
    doc = SourceDoc(path=path, kind='excel')
    raw = open(path, 'rb').read()
    for enc in ('utf-8-sig', 'cp932'):
        try:
            text = raw.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    else:
        text = raw.decode('cp932', 'replace')
    cells = {}
    for r, row in enumerate(csv.reader(text.splitlines()), 1):
        for c, v in enumerate(row, 1):
            v = v.strip()
            if not v:
                continue
            try:
                val = float(v.replace(',', '')) if v.replace(',', '').replace('.', '', 1).isdigit() else v
            except ValueError:
                val = v
            cells[(r, c)] = XCell(r, c, '%s%d' % (xlformula.col_letter(c), r), val, None)
    doc.sheets.append(Sheet(os.path.splitext(os.path.basename(path))[0], cells))
    doc.workbook = xlformula.Book(doc.sheets)
    return doc


# ---------------------------------------------------------------- テキスト系（DocuWorks 等）

def _text_pages_to_doc(path, pages_text):
    doc = SourceDoc(path=path, kind='text')
    for pno, text in enumerate(pages_text, 1):
        lines = []
        for ln, raw in enumerate(text.splitlines(), 1):
            parts = nfkc(raw).split()
            if parts:
                lines.append(Line([Word(p, None, pno) for p in parts], pno, line_no=ln))
        if not lines:
            doc.warnings.append('p.%d: 文字情報がありません（スキャン画像の場合はDocuWorksでOCR処理してください）' % pno)
        doc.pages.append(lines)
    return doc


def read_xdw(path):
    from .xdw import read_xdw_pages
    pages = read_xdw_pages(path)
    doc = _text_pages_to_doc(path, pages)
    doc.warnings.append('DocuWorks文書は座標が取れないため、照合結果のマーキング出力は行いません（位置はページ・行で表示）')
    return doc


def read_text_file(path):
    raw = open(path, 'rb').read()
    for enc in ('utf-8-sig', 'cp932'):
        try:
            text = raw.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    else:
        text = raw.decode('cp932', 'replace')
    return _text_pages_to_doc(path, text.split('\f'))
