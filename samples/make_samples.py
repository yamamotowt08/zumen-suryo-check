# -*- coding: utf-8 -*-
"""動作確認用のサンプル図面（PDF）・数量計算書（Excel / PDF）を作る。

わざと入れてある不整合:
  - 擁壁本体：計算書の天端幅が 0.35（図面は 300）→ 数量も不一致
  - 基礎コンクリート：計算書の数量 2.6 が計算式（=2.5）と合わない
  - 型枠：図面の数量表 130.0、計算書 126.3
  - 水抜きパイプ：計算書に計上漏れ
"""
import os
import re
import pymupdf
import openpyxl
from openpyxl.styles import Border, Side, Font

HERE = os.path.dirname(os.path.abspath(__file__))
# 文字は「英数字＝Helvetica」「日本語＝埋め込まない日本語ゴシック」で書く。
# フォントを埋め込まないので PDF が小さく、CAD が MS ゴシック等を参照するだけの PDF と同じ形になる。
_LATIN = pymupdf.Font('helv')
_CJK = pymupdf.Font('japan')


def _runs(s):
    """英数字（ASCII）とそれ以外の連続部分に分ける"""
    return [m.group(0) for m in re.finditer(r'[\x20-\x7e]+|[^\x20-\x7e]+', s)]


def tlen(s, size):
    return sum((_LATIN if r.isascii() else _CJK).text_length(r, fontsize=size) for r in _runs(s))


def save_pdf(doc, path):
    doc.save(path, garbage=4, deflate=True)


def txt(page, x, y, s, size=9, rotate=0, align='left', width=0):
    if align == 'right':
        x = x + width - tlen(s, size)
    elif align == 'center':
        x = x + (width - tlen(s, size)) / 2
    if rotate:
        page.insert_text((x, y), s, fontname='helv' if s.isascii() else 'japan', fontsize=size, rotate=rotate)
        return
    for r in _runs(s):
        latin = r.isascii()
        page.insert_text((x, y), r, fontname='helv' if latin else 'japan', fontsize=size)
        x += (_LATIN if latin else _CJK).text_length(r, fontsize=size)


def hdim(page, x0, x1, y, label, size=8):
    """水平寸法線"""
    page.draw_line((x0, y), (x1, y), width=0.4)
    page.draw_line((x0, y - 4), (x0, y + 4), width=0.4)
    page.draw_line((x1, y - 4), (x1, y + 4), width=0.4)
    txt(page, x0, y - 3, label, size, align='center', width=x1 - x0)


def vdim(page, x, y0, y1, label, size=8):
    """鉛直寸法線（文字は90°回転）"""
    page.draw_line((x, y0), (x, y1), width=0.4)
    page.draw_line((x - 4, y0), (x + 4, y0), width=0.4)
    page.draw_line((x - 4, y1), (x + 4, y1), width=0.4)
    w = tlen(label, size)
    txt(page, x - 3, (y0 + y1) / 2 + w / 2, label, size, rotate=90)


# 改訂前（rev0）と改訂後（rev1）の図面の違い
#   高さ 2,500→2,800、延長 L=25.00m→28.00m、水抜きパイプ @2,000→@1,500、数量表も更新
#   さらに改訂後は PDF 出力時の余白違いを想定して全体を少しずらし、図枠の表題欄も左上へ移動している
REV = {
    0: dict(H=2500, L='25.00', pitch='2,000', pitch_m='@2.0m', date='2026.11.27', title='擁壁工 一般図', tb=(0, 0),
            qty=['125.0', '80.5', '34.4', '2.5', '1.4', '130.0', '25.0', '13']),
    1: dict(H=2800, L='28.00', pitch='1,500', pitch_m='@1.5m', date='2026.12.10', title='擁壁工 一般図（改訂1）', tb=(-60, -30),
            qty=['156.8', '101.0', '43.1', '2.8', '1.5', '159.3', '28.0', '19']),
}


def make_drawing(path, rev=0):
    R = REV[rev]
    doc = pymupdf.open()
    page = doc.new_page(width=1190, height=842)       # A3横
    page.draw_rect(pymupdf.Rect(20, 20, 1170, 822), width=1.2)

    # ---- 標準断面図（重力式擁壁）
    k = 0.15              # 1mm -> 0.15pt
    ox, oy = 200, 560     # 基礎砕石 底面左端
    txt(page, 150, 90, '標準断面図  S=1:50', 14)
    # 基礎砕石 1000 x 200
    page.draw_rect(pymupdf.Rect(ox, oy - 200 * k, ox + 1000 * k, oy), width=0.6)
    # 基礎コンクリート 1000 x 100
    page.draw_rect(pymupdf.Rect(ox, oy - 300 * k, ox + 1000 * k, oy - 200 * k), width=0.8)
    # 擁壁本体 底幅800 天端300 高さ2500（前面勾配 1:0.2）
    bx = ox + 100 * k
    base_y = oy - 300 * k
    top_y = base_y - R['H'] * k
    pts = [(bx, base_y), (bx + 800 * k, base_y), (bx + 800 * k, top_y),
           (bx + 500 * k, top_y), (bx, base_y)]
    page.draw_polyline(pts, width=1.0)
    # 寸法
    hdim(page, bx + 500 * k, bx + 800 * k, top_y - 12, '300')
    hdim(page, bx, bx + 800 * k, base_y - 8, '800')
    hdim(page, ox, ox + 1000 * k, oy + 18, '1,000')
    vdim(page, bx + 800 * k + 30, top_y, base_y, '{:,}'.format(R['H']))
    vdim(page, ox - 18, oy - 300 * k, oy - 200 * k, '100')
    vdim(page, ox - 18, oy - 200 * k, oy, '200')
    hdim(page, ox - 40, ox - 40 + 2000 * k, oy + 45, '2,000')
    txt(page, ox + 170, oy - 8, '基礎砕石 RC-40 t=200', 7)
    txt(page, ox + 170, oy - 40, '均しコンクリート t=50', 7)
    txt(page, bx + 45, base_y - 150, '擁壁本体', 9)
    txt(page, bx + 45, base_y - 137, '18-8-40BB', 8)
    txt(page, bx + 150, base_y - 250, '水抜きパイプ VU φ75 @' + R['pitch'], 7)
    txt(page, bx - 40, base_y - 200, '1:0.2', 8)

    # ---- 平面図
    txt(page, 150, 640, '平面図  S=1:200', 14)
    page.draw_rect(pymupdf.Rect(150, 660, 650, 700), width=0.8)
    hdim(page, 150, 650, 720, 'L=%sm' % R['L'])
    txt(page, 150, 745, 'No.12+5.0 ～ No.13+10.0', 8)

    # ---- 数量表（右上）
    tx, ty = 690, 80
    colw = [72, 85, 46, 30, 48, 50]
    heads = ['工種', '種別', '規格', '単位', '数量', '摘要']
    rows = [
        ['掘削工', '掘削', '土砂', 'm3'],
        ['', '埋戻し', '土砂', 'm3'],
        ['コンクリート工', '擁壁本体', '18-8-40BB', 'm3'],
        ['', '基礎コンクリート', '18-8-40BB', 'm3'],
        ['', '均しコンクリート', '18-8-40', 'm3'],
        ['型枠工', '擁壁', '一般型枠', 'm2'],
        ['基礎工', '基礎砕石', 'RC-40', 'm2'],
        ['排水工', '水抜きパイプ', 'VU φ75', '本'],
    ]
    rows = [r + [q, R['pitch_m'] if r[1] == '水抜きパイプ' else ''] for r, q in zip(rows, R['qty'])]
    rh = 18
    txt(page, tx, ty - 8, '数 量 表', 12)
    W = sum(colw)
    for r in range(len(rows) + 2):
        page.draw_line((tx, ty + r * rh), (tx + W, ty + r * rh), width=0.5)
    x = tx
    for w in colw + [0]:
        page.draw_line((x, ty), (x, ty + (len(rows) + 1) * rh), width=0.5)
        x += w
    x = tx
    for w, h in zip(colw, heads):
        txt(page, x, ty + 13, h, 9, align='center', width=w)
        x += w
    for i, row in enumerate(rows, 1):
        x = tx
        for j, (w, v) in enumerate(zip(colw, row)):
            if v:
                if j == 4:   # 数量は右寄せ
                    txt(page, x, ty + i * rh + 13, v, 8.5, align='right', width=w - 3)
                else:
                    txt(page, x + 3, ty + i * rh + 13, v, 8.5)
            x += w

    # ---- 図枠タイトル
    bx0, by0 = R['tb']
    page.draw_rect(pymupdf.Rect(870 + bx0, 720 + by0, 1160 + bx0, 812 + by0), width=0.8)
    txt(page, 880 + bx0, 740 + by0, '工事名  ○○地区擁壁工事', 9)
    txt(page, 880 + bx0, 760 + by0, '図面名  ' + R['title'], 9)
    txt(page, 880 + bx0, 780 + by0, '縮尺  図示   図番 No.3', 9)
    txt(page, 880 + bx0, 800 + by0, '作成  ' + R['date'], 9)
    if rev:
        # 出力時の余白違い：内容全体を (12, 8) ずらして貼り直す
        out = pymupdf.open()
        p2 = out.new_page(width=1190, height=842)
        p2.show_pdf_page(page.rect + (12, 8, 12, 8), doc, 0)
        save_pdf(out, path)
    else:
        save_pdf(doc, path)


def _border(ws, rng):
    thin = Side(style='thin')
    for row in ws[rng]:
        for c in row:
            c.border = Border(left=thin, right=thin, top=thin, bottom=thin)


def make_calc_xlsx(path):
    wb = openpyxl.Workbook()
    # --- 数量総括表
    ws = wb.active
    ws.title = '数量総括表'
    ws['A1'] = '数量総括表'
    ws['A1'].font = Font(size=14, bold=True)
    ws.append([])
    ws.append(['工種', '種別', '規格', '単位', '数　量', '摘要'])
    data = [
        ['掘削工', '掘削', '土砂', 'm3', '=数量計算書!D5'],
        [None, '埋戻し', '土砂', 'm3', '=数量計算書!D6'],
        ['コンクリート工', '擁壁本体', '18-8-40BB', 'm3', '=数量計算書!D8'],
        [None, '基礎コンクリート', '18-8-40BB', 'm3', '=数量計算書!D9'],
        [None, '均しコンクリート', '18-8-40', 'm3', '=寸法表!E4'],
        ['型枠工', '擁壁', '一般型枠', 'm2', '=数量計算書!D11'],
        ['基礎工', '基礎砕石', 'RC-40', 'm2', '=数量計算書!D13'],
    ]
    for r in data:
        ws.append(r)
    _border(ws, 'A3:F10')
    for col, w in zip('ABCDEF', [16, 18, 14, 8, 12, 14]):
        ws.column_dimensions[col].width = w

    # --- 数量計算書（計算式は文字列、数量は数式）
    ws = wb.create_sheet('数量計算書')
    ws['A1'] = '数量計算書（擁壁工）'
    ws['A1'].font = Font(size=14, bold=True)
    ws.append([])
    ws.append(['名称', '規格', '計算式', '数量', '単位', '摘要'])
    rows = [
        ['掘削工'],
        ['掘削', '土砂', '2.00×2.50×25.00', '=2*2.5*25', 'm3'],
        ['埋戻し', '土砂', '1.288×2.50×25.00', '=ROUND(1.288*2.5*25,1)', 'm3', '平均幅'],
        ['コンクリート工'],
        ['擁壁本体', '18-8-40BB', '(0.35+0.80)/2×2.50×25.00', '=ROUND((0.35+0.8)/2*2.5*25,1)', 'm3'],
        ['基礎コンクリート', '18-8-40BB', '1.00×0.10×25.00', 2.6, 'm3'],
        ['型枠工'],
        ['擁壁', '一般型枠', '(2.55+2.50)×25.00', '=ROUND((2.55+2.5)*25,1)', 'm2', '前面法長2.55'],
        ['基礎工'],
        ['基礎砕石', 'RC-40 t=200', '1.00×25.00', '=1*25', 'm2'],
    ]
    for r in rows:
        ws.append(r)
    _border(ws, 'A3:F13')
    for col, w in zip('ABCDEF', [16, 14, 28, 10, 8, 14]):
        ws.column_dimensions[col].width = w

    # --- 寸法表（寸法をセルに入れて数式で参照するタイプ）
    ws = wb.create_sheet('寸法表')
    ws['A1'] = '均しコンクリート'
    ws.append([])
    ws.append(['名称', '幅', '厚さ', '延長', '数量', '単位'])
    ws.append(['均しコンクリート', 1.10, 0.05, 25.00, '=ROUND(B4*C4*D4,1)', 'm3'])
    _border(ws, 'A3:F4')
    wb.save(path)


def make_calc_pdf(path):
    """数量計算書のPDF版（Excelから印刷したイメージ）"""
    doc = pymupdf.open()
    page = doc.new_page(width=842, height=595)
    txt(page, 40, 50, '数量計算書（擁壁工）', 14)
    cols = [(40, '名称'), (150, '規格'), (240, '計算式'), (430, '数量'), (500, '単位'), (550, '摘要')]
    y = 90
    for x, h in cols:
        txt(page, x, y, h, 10)
    page.draw_line((35, y + 5), (760, y + 5), width=0.5)
    rows = [
        ['掘削工', '', '', '', '', ''],
        ['掘削', '土砂', '2.00×2.50×25.00', '125.0', 'm3', ''],
        ['埋戻し', '土砂', '1.288×2.50×25.00', '80.5', 'm3', '平均幅'],
        ['コンクリート工', '', '', '', '', ''],
        ['擁壁本体', '18-8-40BB', '(0.35+0.80)/2×2.50×25.00', '35.9', 'm3', ''],
        ['基礎コンクリート', '18-8-40BB', '1.00×0.10×25.00', '2.6', 'm3', ''],
        ['型枠工', '', '', '', '', ''],
        ['擁壁', '一般型枠', '(2.55+2.50)×25.00', '126.3', 'm2', ''],
        ['基礎工', '', '', '', '', ''],
        ['基礎砕石', 'RC-40 t=200', '1.00×25.00', '25.0', 'm2', ''],
    ]
    for r in rows:
        y += 22
        for k, ((x, _), v) in enumerate(zip(cols, r)):
            if v:
                if k == 3:
                    txt(page, x - 20, y, v, 9.5, align='right', width=50)
                else:
                    txt(page, x, y, v, 9.5)
    save_pdf(doc, path)


def make_calc_variant_xlsx(path):
    """表記ゆれ・余計上・重複計上・総括表への未転記を含む数量計算書（ブラウザ版のサンプル用）

    図面と比べたときの見どころ:
      - 名称の表記ゆれ：土工/掘削工、埋め戻し、㎥、18-8-40(BB)、基礎コン、均しコン、型わく、基礎材
      - 余計上：伸縮目地（図面の数量表に無い）
      - 重複計上：基礎材 25 m2 が総括表に2回
      - 総括表に未転記：吸出し防止材（計算書のシートで計算しているが総括表に無い）
    """
    make_calc_xlsx(path)
    wb = openpyxl.load_workbook(path)
    ws = wb['数量総括表']
    data = [
        ['土工', '掘削', '土砂', 'm3', '=数量計算書!D5'],
        [None, '埋め戻し', '土砂', '㎥', '=数量計算書!D6'],
        ['コンクリート工', '擁壁本体', '18-8-40(BB)', 'm3', '=数量計算書!D8'],
        [None, '基礎コン', '18-8-40BB', 'm3', '=数量計算書!D9'],
        [None, '均しコン', '18-8-40', 'm3', '=寸法表!E4'],
        ['型わく工', '擁壁', '一般型わく', 'm2', '=数量計算書!D11'],
        ['基礎工', '基礎材', 'RC-40', 'm2', '=数量計算書!D13'],
        ['目地工', '伸縮目地', 't=10', 'm2', 3.5],
        ['基礎工', '基礎材', 'RC-40', 'm2', 25],
    ]
    for i, r in enumerate(data):
        for j, v in enumerate(r + [None] * (5 - len(r))):
            ws.cell(row=4 + i, column=1 + j, value=v)
    _border(ws, 'A3:F12')
    ws = wb['数量計算書']
    ws.append(['吸出し防止材', '', '0.30×25.00', '=0.3*25', 'm2'])
    _border(ws, 'A3:F14')
    wb.save(path)


def make_merged_table_pdf(path):
    """罫線の表で、工種の欄が縦に結合され、名称が2行に折り返している数量表（読み取りの検証用）"""
    doc = pymupdf.open()
    page = doc.new_page(width=595, height=420)
    tx, ty, rh = 60, 80, 26
    colw = [80, 120, 70, 35, 55]
    heads = ['工種', '種別', '規格', '単位', '数量']
    rows = [
        ['', '擁壁本体', '18-8-40BB', 'm3', '34.4'],
        ['', ['基礎コンクリート', '（擁壁部）'], '18-8-40BB', 'm3', '2.5'],
        ['', '均しコンクリート', '18-8-40', 'm3', '1.4'],
        ['型枠工', '擁壁', '一般型枠', 'm2', '130.0'],
    ]
    W = sum(colw)
    txt(page, tx, ty - 10, '数量表（結合セル）', 11)
    # 横線：工種の欄は 1〜3 行目の間で線を切る（縦に結合）
    for r in range(len(rows) + 2):
        y = ty + r * rh
        x0 = tx + colw[0] if r in (2, 3) else tx
        page.draw_line((x0, y), (tx + W, y), width=0.5)
    x = tx
    for w in colw + [0]:
        page.draw_line((x, ty), (x, ty + (len(rows) + 1) * rh), width=0.5)
        x += w
    x = tx
    for w, hd in zip(colw, heads):
        txt(page, x, ty + 17, hd, 9, align='center', width=w)
        x += w
    # 結合したマスの中央（2行目の高さ）に工種
    txt(page, tx + 4, ty + 2 * rh + 17, 'コンクリート工', 8.5)
    for i, row in enumerate(rows, 1):
        x = tx
        for j, (w, v) in enumerate(zip(colw, row)):
            if isinstance(v, list):
                txt(page, x + 3, ty + i * rh + 11, v[0], 7.5)
                txt(page, x + 3, ty + i * rh + 21, v[1], 7.5)
            elif v:
                if j == 4:
                    txt(page, x, ty + i * rh + 17, v, 8.5, align='right', width=w - 3)
                else:
                    txt(page, x + 3, ty + i * rh + 17, v, 8.5)
            x += w
    save_pdf(doc, path)


if __name__ == '__main__':
    make_drawing(os.path.join(HERE, 'サンプル図面_擁壁工一般図.pdf'))
    make_drawing(os.path.join(HERE, 'サンプル図面_擁壁工一般図_改訂1.pdf'), rev=1)
    make_calc_xlsx(os.path.join(HERE, 'サンプル数量計算書.xlsx'))
    make_calc_pdf(os.path.join(HERE, 'サンプル数量計算書.pdf'))
    make_calc_variant_xlsx(os.path.join(HERE, 'サンプル数量計算書_表記ゆれ.xlsx'))
    make_merged_table_pdf(os.path.join(HERE, '検証用_結合セルの数量表.pdf'))
    print('samples created in', HERE)
