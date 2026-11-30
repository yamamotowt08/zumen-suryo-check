# -*- coding: utf-8 -*-
"""照合結果の出力：Excel レポート、PDF への色枠マーキング、計算書 Excel の色分け。"""
import os
from collections import defaultdict

from . import matcher as M
from . import revision as RV

REV_COLOR = (0.58, 0.2, 0.78)      # 改訂比較のマーク（紫・破線）

# 判定ごとの色（Excel 塗り, 文字色, PDF 枠色, 重要度）
STYLE = {
    M.Q_OK:      ('C6EFCE', '006100', (0.0, 0.62, 0.2), 0),
    M.Q_ROUND:   ('E2EFDA', '375623', (0.35, 0.7, 0.2), 1),
    M.Q_SUM:     ('E2EFDA', '375623', (0.35, 0.7, 0.2), 1),
    M.Q_OVER:    ('FFC7CE', '9C0006', (0.9, 0.0, 0.0), 3),
    M.Q_UNDER:   ('FFC7CE', '9C0006', (0.9, 0.0, 0.0), 3),
    M.Q_SPEC:    ('FFC7CE', '9C0006', (0.9, 0.0, 0.0), 3),
    M.Q_QTYONLY: ('FFEB9C', '9C5700', (0.95, 0.6, 0.0), 2),
    M.Q_NONE:    ('F8CBAD', '833C0B', (0.95, 0.35, 0.0), 3),
    M.C_EXTRA:   ('F8CBAD', '833C0B', (0.95, 0.35, 0.0), 3),
    M.C_EXTRA_Q: ('FFEB9C', '9C5700', (0.95, 0.6, 0.0), 2),
    M.C_DUP:     ('FFC7CE', '9C0006', (0.9, 0.0, 0.0), 3),
    M.C_NOTRANS: ('FFEB9C', '9C5700', (0.95, 0.6, 0.0), 2),
    M.C_TRANS:   ('FFC7CE', '9C0006', (0.9, 0.0, 0.0), 3),
    '重要':      ('FFC7CE', '9C0006', (0.9, 0.0, 0.0), 3),
    '要確認':    ('FFEB9C', '9C5700', (0.95, 0.6, 0.0), 2),
    '参考':      ('EDEDED', '595959', (0.6, 0.6, 0.6), 0),
    M.D_ROUND:   ('E2EFDA', '375623', (0.35, 0.7, 0.2), 1),
    M.D_NONE:    ('FFC7CE', '9C0006', (0.9, 0.0, 0.0), 3),
    M.D_SKIP:    ('EDEDED', '595959', (0.6, 0.6, 0.6), 0),
    '検算OK':    ('C6EFCE', '006100', (0.0, 0.62, 0.2), 0),
    '検算NG':    ('FFC7CE', '9C0006', (0.9, 0.0, 0.0), 3),
    '評価不可':  ('EDEDED', '595959', (0.6, 0.6, 0.6), 0),
}
# 寸法照合の「一致」は数量表照合と同じ色
STYLE.setdefault(M.D_OK, STYLE[M.Q_OK])
# 改訂比較
_PURPLE = ('E4D0F5', '5B2C83', REV_COLOR, 3.5)
_YELLOW = ('FFEB9C', '9C5700', (0.95, 0.6, 0.0), 2)
_GREEN = STYLE[M.Q_OK]
_GREY = STYLE[M.D_SKIP]
for _k, _v in {RV.R_FIX: _PURPLE, RV.I_FIX: _PURPLE, RV.T_OLD: _PURPLE,
               RV.R_CHECK: _YELLOW, RV.I_CHECK: _YELLOW, RV.T_DEL_LEFT: _YELLOW,
               RV.R_DONE: _GREEN, RV.T_DONE: _GREEN,
               RV.R_UNUSED: _GREY, RV.R_TABLE: _GREY, RV.R_REF: _GREY, RV.T_DEL_OK: _GREY,
               RV.T_DIFF: STYLE[M.Q_DIFF], RV.T_NONE: STYLE[M.Q_NONE]}.items():
    STYLE.setdefault(_k, _v)

NOTES = [
    '本ツールの判定は文字・数値の自動照合による「チェック補助」です。最終確認は必ず目視で行ってください。',
    '寸法照合の「一致」は、同じ数値が図面上のどこかに存在することを示します（その寸法の位置まで一致しているとは限りません）。',
    '「図面に見当たらない」は、平均幅・法長など計算で求めた値や、図面に記載のない値でも表示されます。',
    '図面の単位なし数値は mm（または m）として、計算書の値は m として比較しています。',
    'CAD の SHX フォント等で文字が線に変換された PDF・スキャン画像は文字を読めません。',
]


_fmt = M.fmt_num


def check_status(ck):
    if ck.ok is None:
        return '評価不可'
    return '検算OK' if ck.ok else '検算NG'


# ---------------------------------------------------------------- Excel レポート

class _PngImage:
    """Pillow を使わずに PNG を貼るための openpyxl の画像（exe を小さく保つ）。"""

    def __new__(cls, data, w, h):
        from openpyxl.drawing.image import Image

        class _Img(Image):
            def __init__(self):
                self.ref = None
                self.width, self.height, self.format = w, h, 'png'

            def _data(self):
                return data
        return _Img()


def _ev_text(ev):
    lines = ['【%s】%s%s' % (ev.side, ev.label, '　' + ev.note if ev.note else '')]
    if ev.cells:
        lines.append('　'.join(('%s：' % l if l else '') + t for l, t in ev.cells))
    elif ev.text:
        lines.append(ev.text)
    if len(ev.chain) > 1:
        lines += ['数式のたどり：'] + ev.chain
    elif len(ev.chain) == 1 and '=' in ev.chain[0]:
        lines.append(ev.chain[0])
    return '\n'.join(lines)


def write_excel_report(path, R, crops=None, log=print):
    """R: runner.Result。crops: issues.CropMaker（指摘一覧に図面の切り抜きを貼る）。"""
    import openpyxl
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.utils import get_column_letter

    wb = openpyxl.Workbook()
    thin = Side(style='thin', color='BFBFBF')
    border = Border(left=thin, right=thin, top=thin, bottom=thin)
    head_fill = PatternFill('solid', fgColor='D9E1F2')
    bold = Font(bold=True)

    def table(ws, headers, rows, widths, status_col=None, start_row=1):
        for j, h in enumerate(headers, 1):
            c = ws.cell(row=start_row, column=j, value=h)
            c.font = bold
            c.fill = head_fill
            c.border = border
            c.alignment = Alignment(horizontal='center', vertical='center', wrap_text=True)
        for i, r in enumerate(rows, start_row + 1):
            for j, v in enumerate(r, 1):
                c = ws.cell(row=i, column=j, value=v)
                c.border = border
                c.alignment = Alignment(vertical='top', wrap_text=isinstance(v, str) and len(v) > 20)
            if status_col is not None:
                st = r[status_col - 1]
                if st in STYLE:
                    fill, font, _, _ = STYLE[st]
                    c = ws.cell(row=i, column=status_col)
                    c.fill = PatternFill('solid', fgColor=fill)
                    c.font = Font(color=font, bold=True)
        for j, w in enumerate(widths, 1):
            ws.column_dimensions[get_column_letter(j)].width = w
        ws.freeze_panes = ws.cell(row=start_row + 1, column=1)
        if rows:
            ws.auto_filter.ref = '%s:%s' % (ws.cell(row=start_row, column=1).coordinate,
                                            ws.cell(row=start_row + len(rows), column=len(headers)).coordinate)

    # ---- サマリー
    ws = wb.active
    ws.title = 'サマリー'
    ws['A1'] = '図面・数量計算書 整合チェック結果'
    ws['A1'].font = Font(size=16, bold=True)
    ws['A2'] = '実行日時: %s（exe 版 v%s）' % (R.time, R.version)
    r = 4
    ws.cell(row=r, column=1, value='■ 照合結果').font = bold
    r += 1
    groups = [
        ('指摘（不整合の一覧。詳しくは「指摘一覧」シート）', [x.sev_label for x in R.issues], ['重要', '要確認', '参考']),
        ('①数量表照合（図面の数量表 ⇔ 計算書）', [x.status for x in R.qty_results],
         [M.Q_OK, M.Q_ROUND, M.Q_SUM, M.Q_OVER, M.Q_UNDER, M.Q_SPEC, M.Q_QTYONLY, M.Q_NONE]),
        ('①計算書の側（図面に無い計上・重複・転記）', [x.status for x in R.calc_side],
         [M.C_EXTRA, M.C_EXTRA_Q, M.C_DUP, M.C_TRANS, M.C_NOTRANS]),
        ('②寸法照合（計算書の寸法 ⇔ 図面）', [x.status for x in R.dim_results], [M.D_OK, M.D_ROUND, M.D_NONE, M.D_SKIP]),
    ]
    for title, statuses, order in groups:
        ws.cell(row=r, column=1, value=title).font = bold
        r += 1
        counts = defaultdict(int)
        for st in statuses:
            counts[st] += 1
        for st in order:
            c = ws.cell(row=r, column=2, value=st)
            fill, font, _, _ = STYLE[st]
            c.fill = PatternFill('solid', fgColor=fill)
            c.font = Font(color=font, bold=True)
            ws.cell(row=r, column=3, value=counts.get(st, 0))
            r += 1
        r += 1
    ws.cell(row=r, column=1, value='③計算式の検算（計算式の値 ⇔ 数量欄）').font = bold
    r += 1
    counts = defaultdict(int)
    for ck in R.checks:
        counts[check_status(ck)] += 1
    for st in ('検算OK', '検算NG', '評価不可'):
        c = ws.cell(row=r, column=2, value=st)
        fill, font, _, _ = STYLE[st]
        c.fill = PatternFill('solid', fgColor=fill)
        c.font = Font(color=font, bold=True)
        ws.cell(row=r, column=3, value=counts.get(st, 0))
        r += 1
    r += 1
    rev = R.rev
    if rev is not None:
        sections = [
            ('④改訂差分（改訂前 ⇔ 新図面の数値）', [c.status for c in rev.changes],
             [RV.R_FIX, RV.R_CHECK, RV.R_DONE, RV.R_UNUSED, RV.R_TABLE, RV.R_REF]),
            ('⑤計算書への影響（旧値を使っている箇所）', [i.status for i in rev.impacts], [RV.I_FIX, RV.I_CHECK]),
            ('⑥数量表の変更', [t.status for t in rev.table_changes],
             [RV.T_OLD, RV.T_DIFF, RV.T_NONE, RV.T_DEL_LEFT, RV.T_DONE, RV.T_DEL_OK]),
        ]
        for title, sts, order in sections:
            ws.cell(row=r, column=1, value=title).font = bold
            r += 1
            for st in order:
                c = ws.cell(row=r, column=2, value=st)
                fill, font, _, _ = STYLE[st]
                c.fill = PatternFill('solid', fgColor=fill)
                c.font = Font(color=font, bold=True)
                ws.cell(row=r, column=3, value=sts.count(st))
                r += 1
            r += 1
    ws.cell(row=r, column=1, value='■ 読込ファイル').font = bold
    r += 1
    for j, h in enumerate(['区分', 'ファイル', '数量行', '寸法値/数値', '表の数', '警告・注記'], 1):
        c = ws.cell(row=r, column=j, value=h)
        c.font = bold
        c.fill = head_fill
    r += 1
    for f in R.files:
        vals = [f['role'], f['file'], f['qty_rows'], f['numbers'], f['tables'], '\n'.join(f['messages'])]
        for j, v in enumerate(vals, 1):
            c = ws.cell(row=r, column=j, value=v)
            c.alignment = Alignment(vertical='top', wrap_text=(j == 6))
        r += 1
    r += 1
    ws.cell(row=r, column=1, value='■ 出力ファイル').font = bold
    r += 1
    for p in R.outputs:
        ws.cell(row=r, column=2, value=os.path.basename(p))
        r += 1
    r += 1
    ws.cell(row=r, column=1, value='■ 注意事項').font = bold
    r += 1
    for n in NOTES:
        ws.cell(row=r, column=2, value='・' + n)
        r += 1
    for col, w in zip('ABCDEF', [14, 40, 10, 12, 8, 70]):
        ws.column_dimensions[col].width = w

    # ---- 指摘一覧（根拠つき）
    _issues_sheet(wb, R, crops, log)

    # ---- ①数量表照合
    ws = wb.create_sheet('①数量表照合')
    rows = []
    for i, m in enumerate(R.qty_results, 1):
        d = m.d
        rows.append([
            i, m.status, d.loc.file, d.loc.where(), d.name, d.unit, d.qty_raw,
            '\n'.join(dict.fromkeys(c.loc.file for c in m.cs)), '\n'.join(c.loc.where() for c in m.cs),
            '\n'.join(c.name for c in m.cs), m.c.unit if m.c else '', ' + '.join(_fmt(c.qty, c.decimals) for c in m.cs),
            _fmt(-m.diff) if (m.c and m.diff is not None and abs(m.diff) > 1e-9) else '',
            '%.1f' % (m.ratio * 100) if (m.ratio is not None and abs(m.ratio) > 1e-9) else '',
            '\n'.join(m.reasons)])
    table(ws, ['No', '判定', '図面ファイル', '図面位置', '図面の名称', '単位', '図面数量',
               '計算書ファイル', '計算書位置', '計算書の名称', '単位', '計算書数量', '差(計算書-図面)',
               '差(%)', '照合の根拠'],
          rows, [5, 22, 22, 8, 34, 6, 10, 22, 16, 34, 6, 12, 12, 8, 40], status_col=2)

    # ---- ②寸法照合
    ws = wb.create_sheet('②寸法照合')
    rows = []
    for i, m in enumerate(R.dim_results, 1):
        d = m.dim
        hits = []
        for h in m.hits[:5]:
            hits.append('%s %s「%s」%s' % (h.tok.loc.file, h.tok.loc.where(), h.tok.context,
                                          '' if h.how in ('同値', 'm') else '(%s)' % h.how))
        more = ' 他%d件' % (m.n_hits - 5) if m.n_hits > 5 else ''
        rows.append([i, m.status, d.loc.file, d.loc.where(), d.row_name, d.formula, d.raw,
                     m.n_hits, '\n'.join(hits) + more, m.note])
    table(ws, ['No', '判定', '計算書ファイル', '位置', '名称（行）', '計算式', '寸法値', '図面の該当数',
               '図面の該当箇所（先頭5件）', '備考'],
          rows, [5, 18, 22, 16, 30, 36, 9, 9, 60, 30], status_col=2)

    # ---- ③計算式検算
    ws = wb.create_sheet('③計算式検算')
    rows = []
    for i, ck in enumerate(R.checks, 1):
        diff = (ck.stated - ck.calc_value) if (ck.calc_value is not None and ck.stated is not None) else None
        rows.append([i, check_status(ck), ck.loc.file, ck.loc.where(), ck.row_name, ck.formula,
                     _fmt(ck.calc_value), _fmt(ck.stated, ck.stated_decimals), _fmt(diff)])
    table(ws, ['No', '判定', '計算書ファイル', '数量の位置', '名称（行）', '計算式', '計算式の値', '記載数量', '差'],
          rows, [5, 10, 22, 16, 30, 40, 12, 12, 10], status_col=2)

    if rev is not None:
        _revision_sheets(wb, rev, table)

    # ---- ⑦見た目の比較
    vp = getattr(R, 'visual_pairs', None) or []
    if vp:
        from .visual import describe, px_to_mm
        rows = []
        for p in vp:
            if not p.done:
                rows.append([p.label, p.error or '未比較', '', '', '', '', '', ''])
                continue

            def mm(v, p=p):
                x = px_to_mm(p, v)
                return '%dpx' % round(v) if x is None else '%d' % round(x)
            head = describe(p)
            if not p.clusters:
                rows.append([p.label, head, '', '違いなし', '', '', '', ''])
            for c in p.clusters:
                b0 = c['box']
                rows.append([p.label, head, c['no'], c['kind'], mm(b0[0]), mm(b0[1]), mm(b0[2] - b0[0]), mm(b0[3] - b0[1])])
        ws = wb.create_sheet('⑦見た目の比較')
        table(ws, ['比較したページ', '位置合わせ', '番号', '種類', '左から(mm)', '上から(mm)', '幅(mm)', '高さ(mm)'],
              rows, [60, 44, 6, 8, 10, 10, 9, 9])
        ws.cell(row=len(rows) + 3, column=1,
                value='※位置は新図面の左上からの距離です。種類：削除＝改訂前だけにある線、追加＝新図面だけにある線、変更＝両方。'
                      '色分けした図は「新旧比較_見た目.pdf」を見てください')

    # ---- 計算書の側（余計上など）
    ws = wb.create_sheet('計算書の側（余計上など）')
    rows = [[i, x.status, x.c.loc.file, x.c.loc.where(), x.c.name, x.c.unit, _fmt(x.c.qty, x.c.decimals), '\n'.join(x.reasons)]
            for i, x in enumerate(R.calc_side, 1)]
    table(ws, ['No', '判定', '計算書ファイル', '位置', '名称', '単位', '数量', '根拠'], rows,
          [5, 20, 22, 16, 40, 6, 12, 50], status_col=2)
    ws.cell(row=len(rows) + 3, column=2,
            value='※余計上：総括の数量（最終の計上）のうち、図面の数量表に対応する行が無いもの。計算書の構造が分からない場合は「余計上の可能性」。')

    # ---- 図面の抽出数値（確認用）
    ws = wb.create_sheet('図面の数値一覧')
    rows = []
    for t in R.tokens[:20000]:
        rows.append([t.loc.file, t.loc.where(), t.raw, t.unit, t.context,
                     '対象外' if t.non_dim else ('数量表内' if t.in_table else '')])
    table(ws, ['図面ファイル', '位置', '数値', '単位', '文字列', '区分'], rows, [24, 8, 10, 6, 30, 8])

    wb.save(path)


def _issues_sheet(wb, R, crops, log):
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.utils import get_column_letter
    ws = wb.create_sheet('指摘一覧')
    headers = ['No', '重要度', '種類', '内容', '図面の根拠', '計算書の根拠', '原因の候補・確認すること', '図面の該当箇所']
    thin = Side(style='thin', color='BFBFBF')
    border = Border(left=thin, right=thin, top=thin, bottom=thin)
    for j, h in enumerate(headers, 1):
        c = ws.cell(row=1, column=j, value=h)
        c.font = Font(bold=True)
        c.fill = PatternFill('solid', fgColor='D9E1F2')
        c.border = border
        c.alignment = Alignment(horizontal='center', vertical='center')
    for j, w in enumerate([5, 8, 12, 40, 44, 56, 56, 46], 1):
        ws.column_dimensions[get_column_letter(j)].width = w
    ws.freeze_panes = 'A2'
    for i, x in enumerate(R.issues, 2):
        draw = [e for e in x.ev if e.side != '計算書']
        calc = [e for e in x.ev if e.side == '計算書']
        vals = [x.no, x.sev_label, x.cat, x.title, '\n\n'.join(_ev_text(e) for e in draw),
                '\n\n'.join(_ev_text(e) for e in calc),
                '\n'.join(['・' + c for c in x.causes] + ['（%s）' % c for c in x.hints]), '']
        for j, v in enumerate(vals, 1):
            c = ws.cell(row=i, column=j, value=v)
            c.border = border
            c.alignment = Alignment(vertical='top', wrap_text=True)
        fill, font, _, _ = STYLE[x.sev_label]
        ws.cell(row=i, column=2).fill = PatternFill('solid', fgColor=fill)
        ws.cell(row=i, column=2).font = Font(color=font, bold=True)
        h = 20 + 15 * max(str(v or '').count('\n') + 1 for v in vals[4:7])
        # 図面の切り抜き（最初の PDF の根拠）
        pe = next((e for e in x.ev if e.loc is not None and e.loc.kind == 'pdf' and e.box), None)
        if pe is not None and crops is not None:
            try:
                img = crops.png(pe, 320)
            except Exception as e:      # 切り抜けなくてもレポートは出す
                img = None
                log('  ※ 指摘 No.%d の切り抜きに失敗: %s' % (x.no, e))
            if img:
                data, w, hh = img
                pic = _PngImage(data, w, hh)
                pic.anchor = 'H%d' % i
                ws.add_image(pic)
                h = max(h, hh * 0.75 + 8)
        ws.row_dimensions[i].height = min(409, h)
    if not R.issues:
        ws.cell(row=2, column=4, value='指摘はありません')
    else:
        ws.auto_filter.ref = 'A1:H%d' % (len(R.issues) + 1)


def _tok_where(t):
    return '%s %s' % (t.loc.file, t.loc.where()) if t is not None else ''


def _change_label(c):
    return '%s → %s' % (c.old.raw if c.old else '（なし）', c.new.raw if c.new else '（なし）')


def _dims_label(dims, n=3):
    s = ' / '.join('%s %s「%s」' % (d.loc.file, d.loc.where(), d.raw) for d in dims[:n])
    return s + (' 他%d件' % (len(dims) - n) if len(dims) > n else '')


def _revision_sheets(wb, rev, table):
    order = {RV.R_FIX: 0, RV.R_CHECK: 1, RV.R_DONE: 2, RV.R_UNUSED: 3, RV.R_TABLE: 4, RV.R_REF: 5}
    changes = sorted(rev.changes, key=lambda c: order.get(c.status, 9))

    ws = wb.create_sheet('④改訂差分')
    rows = []
    for i, c in enumerate(changes, 1):
        rows.append([i, c.status, c.kind,
                     _tok_where(c.old), c.old.raw if c.old else '', c.old.context if c.old else '',
                     _tok_where(c.new), c.new.raw if c.new else '', c.new.context if c.new else '',
                     _dims_label(c.calc_old), _dims_label(c.calc_new)])
    table(ws, ['No', '判定', '種類', '改訂前の位置', '改訂前', '改訂前の文字列', '新図面の位置', '新図面',
               '新図面の文字列', '計算書で旧値を使用', '計算書で新値を使用'],
          rows, [5, 30, 6, 28, 10, 22, 28, 10, 22, 50, 40], status_col=2)

    ws = wb.create_sheet('⑤計算書への影響')
    rows = []
    for i, im in enumerate(sorted(rev.impacts, key=lambda x: x.status != RV.I_FIX), 1):
        d, c = im.dim, im.change
        rows.append([i, im.status, d.loc.file, d.loc.where(), d.row_name, d.formula, d.raw,
                     '%s（%s）' % (_change_label(c), c.kind), _tok_where(c.new or c.old), im.suggestion])
    table(ws, ['No', '判定', '計算書ファイル', '位置', '名称（行）', '計算式', '現在の値',
               '図面の変更（改訂前 → 新）', '新図面の位置', '修正候補'],
          rows, [5, 10, 22, 16, 30, 36, 9, 24, 30, 10], status_col=2)
    ws.cell(row=len(rows) + 3, column=2,
            value='※要修正：旧値が新図面のどこにも無い／要確認：旧値が新図面の別の箇所にも残っている（別の寸法として使っている可能性）')

    ws = wb.create_sheet('⑥数量表の変更')
    rows = []
    for i, t in enumerate(rev.table_changes, 1):
        base = t.new or t.old
        rows.append([i, t.status, t.kind, base.name, base.unit,
                     t.old.qty_raw if t.old else '', t.new.qty_raw if t.new else '',
                     _fmt(t.calc.qty, t.calc.decimals) if t.calc else '',
                     '%s %s' % (t.calc.loc.file, t.calc.loc.where()) if t.calc else '',
                     '%s %s' % (base.loc.file, base.loc.where())])
    table(ws, ['No', '判定', '種類', '名称', '単位', '改訂前の数量', '新図面の数量', '計算書の数量',
               '計算書の位置', '図面の位置'],
          rows, [5, 30, 6, 36, 6, 12, 12, 12, 26, 28], status_col=2)

    ws = wb.create_sheet('新旧ページ対応')
    rows = [[a, b, round(s, 2), info, n] for a, b, s, info, n in rev.page_pairs]
    table(ws, ['改訂前', '新図面', '類似度', '比較方法', '差分件数'], rows, [36, 36, 8, 50, 10])
    for k, n in enumerate(rev.notes):
        ws.cell(row=len(rows) + 3 + k, column=1, value='※' + n)


# ---------------------------------------------------------------- PDF マーキング

def _add_rect(page, bbox, color, title, content, width=1.2, pad=1.0, dashed=False):
    import pymupdf
    # 文字抽出の座標と注記の座標はどちらも回転前（/Rotate 適用前）のページ座標
    r = pymupdf.Rect(bbox[0] - pad, bbox[1] - pad, bbox[2] + pad, bbox[3] + pad)
    a = page.add_rect_annot(r)
    a.set_colors(stroke=color)
    a.set_border(width=width, dashes=[3, 2] if dashed else None)
    a.set_info(title=title, content=content)
    a.update()
    return a


def _rev_content(c, side):
    lines = ['改訂（%s）: %s' % (c.kind, _change_label(c)), '判定: %s' % c.status]
    if side == 'old' and c.new is not None:
        lines.append('新図面: %s' % _tok_where(c.new))
    if side == 'new' and c.old is not None:
        lines.append('改訂前: %s' % _tok_where(c.old))
    if c.calc_old:
        lines.append('計算書の旧値: ' + _dims_label(c.calc_old, 5))
    if c.calc_new:
        lines.append('計算書の新値: ' + _dims_label(c.calc_new, 5))
    return '\n'.join(lines)


def _rev_marks(pdf, src, rev, side):
    n = 0
    for c in rev.changes:
        t = c.new if side == 'new' else c.old
        if t is None or t.loc.path != src or not t.loc.bbox or c.status == RV.R_REF:
            continue
        _add_rect(pdf[t.loc.page - 1], t.loc.bbox, REV_COLOR, '改訂比較', _rev_content(c, side),
                  width=1.4, pad=3.0, dashed=True)
        n += 1
    return n


def annotate_old_drawing_pdf(src, dst, rev):
    import pymupdf
    with pymupdf.open(src) as pdf:
        n = _rev_marks(pdf, src, rev, 'old') if rev is not None else 0
        _legend_page(pdf, rev=True)
        pdf.save(dst, garbage=1, deflate=True)
    return n


def annotate_drawing_pdf(src, dst, R):
    import pymupdf
    qty_results, dim_results, rev = R.qty_results, R.dim_results, R.rev
    by_tok = defaultdict(list)
    for m in dim_results:
        for h in m.hits:
            if h.tok.loc.path == src and h.tok.loc.bbox:
                by_tok[id(h.tok)].append((h, m))
    n = 0
    with pymupdf.open(src) as pdf:
        toks = {}
        for m in dim_results:
            for h in m.hits:
                toks[id(h.tok)] = h.tok
        for tid, lst in by_tok.items():
            tok = toks[tid]
            exact = any(h.kind == 'exact' for h, _ in lst)
            color = STYLE[M.D_OK][2] if exact else STYLE[M.D_ROUND][2]
            lines = ['計算書で使用: %s' % tok.raw]
            for h, m in lst[:8]:
                d = m.dim
                lines.append('・%s %s  %s ＝ %s %s' % (d.loc.file, d.loc.where(), d.row_name, d.raw,
                                                    '(丸め)' if h.kind == 'round' else ''))
            if len(lst) > 8:
                lines.append('…他 %d 件' % (len(lst) - 8))
            _add_rect(pdf[tok.loc.page - 1], tok.loc.bbox, color, '寸法照合', '\n'.join(lines), width=1.0)
            n += 1
        for m in qty_results:
            d = m.d
            if d.loc.path != src or not d.loc.bbox:
                continue
            color = STYLE[m.status][2]
            if m.c:
                content = '%s\n図面: %s %s %s\n計算書: %s %s %s %s（%s）' % (
                    m.status, d.name, d.qty_raw, d.unit, m.c.loc.file, m.c.loc.where(), m.c.name,
                    _fmt(m.c.qty, m.c.decimals), m.c.unit)
            else:
                content = '%s\n図面: %s %s %s' % (m.status, d.name, d.qty_raw, d.unit)
            _add_rect(pdf[d.loc.page - 1], d.loc.bbox, color, '数量表照合', content, width=1.8, pad=2.0)
            n += 1
        if rev is not None:
            n += _rev_marks(pdf, src, rev, 'new')
        _legend_page(pdf, rev=rev is not None)
        pdf.save(dst, garbage=1, deflate=True)
    return n


def annotate_calc_pdf(src, dst, R):
    import pymupdf
    qty_results, dim_results, checks, rev = R.qty_results, R.dim_results, R.checks, R.rev
    n = 0
    with pymupdf.open(src) as pdf:
        for m in dim_results:
            d = m.dim
            if d.loc.path != src or not d.loc.bbox:
                continue
            color = STYLE[m.status][2]
            if m.hits:
                h = m.hits[0]
                content = '%s: %s\n図面: %s %s「%s」 ほか計%d件' % (m.status, d.raw, h.tok.loc.file,
                                                         h.tok.loc.where(), h.tok.context, m.n_hits)
            else:
                content = '%s: %s' % (m.status, d.raw)
            _add_rect(pdf[d.loc.page - 1], d.loc.bbox, color, '寸法照合', content, width=1.0)
            n += 1
        for m in qty_results:
            for c in m.cs:
                if c.loc.path != src or not c.loc.bbox:
                    continue
                _add_rect(pdf[c.loc.page - 1], c.loc.bbox, STYLE[m.status][2], '数量表照合',
                          '%s\n図面: %s %s %s（%s %s）' % (m.status, m.d.name, m.d.qty_raw, m.d.unit,
                                                        m.d.loc.file, m.d.loc.where()), width=1.8, pad=2.0)
                n += 1
        # 余計上・重複など
        for x in R.calc_side:
            c = x.c
            if c.loc.path != src or not c.loc.bbox:
                continue
            _add_rect(pdf[c.loc.page - 1], c.loc.bbox, STYLE[x.status][2], '数量表照合',
                      '%s\n%s %s %s\n%s' % (x.status, c.name, _fmt(c.qty, c.decimals), c.unit, '\n'.join(x.reasons)),
                      width=1.8, pad=2.0)
            n += 1
        for ck in checks:
            if ck.loc.path != src or not ck.loc.bbox or ck.ok is not False:
                continue
            _add_rect(pdf[ck.loc.page - 1], ck.loc.bbox, STYLE['検算NG'][2], '計算式検算',
                      '検算NG: %s = %s（記載 %s）' % (ck.formula, _fmt(ck.calc_value),
                                                   _fmt(ck.stated, ck.stated_decimals)), width=1.8, pad=3.5)
            n += 1
        for im in (rev.impacts if rev is not None else []):
            d = im.dim
            if d.loc.path != src or not d.loc.bbox:
                continue
            _add_rect(pdf[d.loc.page - 1], d.loc.bbox, REV_COLOR, '改訂の影響', _impact_text(im),
                      width=1.4, pad=3.0, dashed=True)
            n += 1
        _legend_page(pdf, rev=rev is not None)
        pdf.save(dst, garbage=1, deflate=True)
    return n


def _legend_page(pdf, rev=False):
    """末尾に凡例ページを追加。"""
    page = pdf.new_page(-1, width=595, height=842)
    y = 60
    page.insert_text((50, y), '照合マークの凡例（図面・数量計算書 整合チェック）', fontname='japan', fontsize=13)
    y += 35
    items = [
        (STYLE[M.D_OK][2], '緑：計算書で使われている寸法・数量が一致'),
        (STYLE[M.D_ROUND][2], '黄緑：端数処理・丸めの範囲で一致'),
        (STYLE[M.Q_QTYONLY][2], '黄：名称要確認（数量のみ一致）／余計上の可能性／総括表に未転記'),
        (STYLE[M.Q_NONE][2], '橙：未計上（計算書に無い）／余計上（図面に無い）'),
        (STYLE[M.Q_DIFF][2], '赤：数量の過大・過小／規格違い／重複計上／図面に見当たらない寸法／検算NG'),
    ]
    if rev:
        items.append((REV_COLOR, '紫（破線）：改訂前後で変わった数値／計算書の要修正箇所'))
    for color, text in items:
        page.draw_rect((50, y - 10, 80, y + 2), color=color, width=1.5,
                       dashes='[3 2] 0' if color == REV_COLOR else None)
        page.insert_text((92, y), text, fontname='japan', fontsize=10)
        y += 24
    y += 10
    page.insert_text((50, y), '※各枠にカーソルを合わせる（またはダブルクリック）と照合の詳細が表示されます。',
                     fontname='japan', fontsize=9)
    y += 30
    for n in NOTES:
        page.insert_text((50, y), '・' + n[:48], fontname='japan', fontsize=8.5)
        if len(n) > 48:
            y += 14
            page.insert_text((62, y), n[48:], fontname='japan', fontsize=8.5)
        y += 18


# ---------------------------------------------------------------- 計算書 Excel の色分け

def _impact_text(im):
    c = im.change
    s = '改訂の影響【%s】: 図面 %s（%s）' % (im.status, _change_label(c), _tok_where(c.new or c.old))
    if im.suggestion:
        s += '／修正候補 %s' % im.suggestion
    return s


def mark_calc_excel(src, dst, R):
    import openpyxl
    from openpyxl.comments import Comment
    from openpyxl.styles import PatternFill

    qty_results, dim_results, checks, rev = R.qty_results, R.dim_results, R.checks, R.rev
    ext = os.path.splitext(src)[1].lower()
    wb = openpyxl.load_workbook(src, keep_vba=(ext == '.xlsm'))
    marks = defaultdict(list)       # (sheet, cell) -> [(重要度, 判定, 説明)]

    for m in dim_results:
        d = m.dim
        if d.loc.path != src or not d.loc.cell:
            continue
        if m.hits:
            h = m.hits[0]
            info = '%s: %s → 図面 %s %s「%s」(計%d件)' % (m.status, d.raw, h.tok.loc.file, h.tok.loc.where(),
                                                     h.tok.context, m.n_hits)
        else:
            info = '%s: %s' % (m.status, d.raw)
        marks[(d.loc.sheet, d.loc.cell)].append((STYLE[m.status][3], m.status, info))
    for m in qty_results:
        for c in m.cs:
            if c.loc.path != src or not c.loc.cell:
                continue
            info = '数量表照合 %s: 図面 %s %s %s（%s %s）' % (m.status, m.d.name, m.d.qty_raw, m.d.unit,
                                                        m.d.loc.file, m.d.loc.where())
            marks[(c.loc.sheet, c.loc.cell)].append((STYLE[m.status][3], m.status, info))
    for x in R.calc_side:
        c = x.c
        if c.loc.path == src and c.loc.cell:
            marks[(c.loc.sheet, c.loc.cell)].append((STYLE[x.status][3], x.status, '%s: %s' % (x.status, ' '.join(x.reasons))))
    # 指摘の番号
    for x in R.issues:
        for e in x.ev:
            if e.side == '計算書' and e.loc is not None and e.loc.path == src and e.loc.cell:
                marks[(e.loc.sheet, e.loc.cell)].append((0, x.sev_label, '指摘 No.%d【%s】%s' % (x.no, x.cat, x.title)))
    for ck in checks:
        if ck.loc.path != src or not ck.loc.cell or ck.ok is not False:
            continue
        info = '検算NG: %s = %s（記載 %s）' % (ck.formula, _fmt(ck.calc_value), _fmt(ck.stated, ck.stated_decimals))
        marks[(ck.loc.sheet, ck.loc.cell)].append((STYLE['検算NG'][3], '検算NG', info))
    if rev is not None:
        for im in rev.impacts:
            d = im.dim
            if d.loc.path == src and d.loc.cell:
                marks[(d.loc.sheet, d.loc.cell)].append((STYLE[im.status][3], im.status, _impact_text(im)))
        for t in rev.table_changes:
            c = t.calc
            if c is None or c.loc.path != src or not c.loc.cell or t.status not in (RV.T_OLD, RV.T_DEL_LEFT):
                continue
            info = '改訂の影響【%s】: 数量表 %s %s → %s' % (t.status, (t.new or t.old).name,
                                                    t.old.qty_raw if t.old else '', t.new.qty_raw if t.new else '（削除）')
            marks[(c.loc.sheet, c.loc.cell)].append((STYLE[t.status][3], t.status, info))

    n = 0
    for (sheet, cell), lst in marks.items():
        if sheet not in wb.sheetnames:
            continue
        ws = wb[sheet]
        worst = max(lst, key=lambda x: x[0])
        c = ws[cell]
        c.fill = PatternFill('solid', fgColor=STYLE[worst[1]][0])
        text = '\n'.join(x[2] for x in lst[:10])
        if c.comment:
            text = c.comment.text + '\n---\n' + text
        cm = Comment(text, '整合チェック')
        cm.width = 420
        cm.height = min(300, 40 + 18 * len(lst))
        c.comment = cm
        n += 1
    wb.save(dst)
    return n
