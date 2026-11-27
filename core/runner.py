# -*- coding: utf-8 -*-
"""照合処理の全体の流れ。GUI・コマンドラインの両方から呼ぶ。"""
import datetime
import os
import traceback

from . import matcher, report, revision
from .extract import analyze_calc, analyze_drawing
from .readers import read_any

VERSION = '1.1.0'


class Result:
    def __init__(self):
        self.out_dir = ''
        self.report_path = ''
        self.outputs = []
        self.qty_counts = {}
        self.dim_counts = {}
        self.check_ng = 0
        self.rev = None
        self.errors = []


def _count(results):
    out = {}
    for r in results:
        out[r.status] = out.get(r.status, 0) + 1
    return out


def _load(paths, role, analyze, res, files, log):
    """読込＋抽出。戻り値 [(doc, ex)]"""
    out = []
    for p in paths:
        name = os.path.basename(p)
        log('%sを読込中: %s' % (role, name))
        try:
            doc = read_any(p)
            ex = analyze(doc)
        except Exception as e:
            msg = '%s: 読込エラー %s' % (name, e)
            log('  ✖ ' + msg)
            log(traceback.format_exc().rstrip())
            res.errors.append(msg)
            files.append(dict(role=role, file=name, qty_rows=0, numbers=0, tables=0, messages=[str(e)]))
            continue
        out.append((doc, ex))
        if role == '計算書':
            n = len(ex.dims)
            log('  数量行 %d / 寸法値 %d / 計算式 %d' % (len(ex.qty_rows), n, len(ex.checks)))
        else:
            n = sum(1 for t in ex.numbers if not t.non_dim)
            log('  数量表 %d 行 / 数値 %d 個' % (len(ex.qty_rows), n))
        for w in doc.warnings + ex.notes:
            log('  ※ ' + w)
        files.append(dict(role=role, file=name, qty_rows=len(ex.qty_rows), numbers=n,
                          tables=ex.tables, messages=doc.warnings + ex.notes))
    return out


def run_check(drawings, calcs, out_root, opt=None, log=print, mark=True, old_drawings=()):
    """drawings: 図面（改訂がある場合は新図面）、old_drawings: 改訂前の図面（任意）"""
    opt = opt or matcher.Options()
    res = Result()
    now = datetime.datetime.now()
    res.out_dir = os.path.join(out_root, '照合結果_%s' % now.strftime('%Y%m%d_%H%M%S'))
    os.makedirs(res.out_dir, exist_ok=True)

    files = []
    draws = _load(drawings, '図面', analyze_drawing, res, files, log)
    olds = _load(old_drawings, '改訂前の図面', analyze_drawing, res, files, log)
    calcs_ = _load(calcs, '計算書', lambda d: analyze_calc(d, opt.include_hidden_sheets), res, files, log)

    draw_rows = [q for _, ex in draws for q in ex.qty_rows]
    tokens = [t for _, ex in draws for t in ex.numbers]
    calc_rows = [q for _, ex in calcs_ for q in ex.qty_rows]
    dims = [d for _, ex in calcs_ for d in ex.dims]
    checks = [c for _, ex in calcs_ for c in ex.checks]

    log('照合中...')
    qty_results, unmatched = matcher.match_quantities(draw_rows, calc_rows, opt)
    dim_results = matcher.match_dims(dims, tokens, opt)
    res.qty_counts = _count(qty_results)
    res.dim_counts = _count(dim_results)
    res.check_ng = sum(1 for c in checks if c.ok is False)

    rev = None
    if olds and draws:
        log('改訂前後の図面を比較中...')
        rev = revision.analyze_revision(
            [d for d, _ in olds], {d.path: ex for d, ex in olds},
            [d for d, _ in draws], {d.path: ex for d, ex in draws},
            dims, dim_results, qty_results, calc_rows, opt, log=log)
        for n in rev.notes:
            log('  ※ ' + n)
        res.rev = rev

    # マーキング出力
    if mark:
        jobs = [(d, 'drawing') for d, _ in draws] + [(d, 'old') for d, _ in olds] + [(d, 'calc') for d, _ in calcs_]
        for doc, role in jobs:
            stem, ext = os.path.splitext(os.path.basename(doc.path))
            try:
                if doc.kind == 'pdf':
                    if role == 'drawing':
                        dst = os.path.join(res.out_dir, '%s_照合マーク.pdf' % stem)
                        n = report.annotate_drawing_pdf(doc.path, dst, qty_results, dim_results, rev)
                    elif role == 'old':
                        dst = os.path.join(res.out_dir, '%s_改訂前_差分マーク.pdf' % stem)
                        n = report.annotate_old_drawing_pdf(doc.path, dst, rev)
                    else:
                        dst = os.path.join(res.out_dir, '%s_照合マーク.pdf' % stem)
                        n = report.annotate_calc_pdf(doc.path, dst, qty_results, dim_results, checks, rev)
                    res.outputs.append(dst)
                    log('マーク付きPDFを出力: %s（%d 箇所）' % (os.path.basename(dst), n))
                elif doc.kind == 'excel' and ext.lower() in ('.xlsx', '.xlsm') and role == 'calc':
                    dst = os.path.join(res.out_dir, '%s_照合マーク%s' % (stem, ext))
                    n = report.mark_calc_excel(doc.path, dst, qty_results, dim_results, checks, rev)
                    res.outputs.append(dst)
                    log('色分けした計算書を出力: %s（%d セル）' % (os.path.basename(dst), n))
            except Exception as e:
                msg = '%s: マーキング出力エラー %s' % (doc.file, e)
                log('  ✖ ' + msg)
                log(traceback.format_exc().rstrip())
                res.errors.append(msg)

    res.report_path = os.path.join(res.out_dir, '照合結果.xlsx')
    ctx = dict(time=now.strftime('%Y/%m/%d %H:%M'), qty_results=qty_results, dim_results=dim_results,
               checks=checks, unmatched_calc=unmatched, tokens=tokens, files=files,
               outputs=res.outputs, rev=rev)
    report.write_excel_report(res.report_path, ctx)
    res.outputs.insert(0, res.report_path)

    q, d = res.qty_counts, res.dim_counts
    log('')
    log('【数量表照合】 一致 %d / 端数処理 %d / 不一致 %d / 名称要確認 %d / 計算書に無し %d' % (
        q.get(matcher.Q_OK, 0), q.get(matcher.Q_ROUND, 0), q.get(matcher.Q_DIFF, 0),
        q.get(matcher.Q_QTYONLY, 0), q.get(matcher.Q_NONE, 0)))
    log('【寸法照合】 一致 %d / 丸め一致 %d / 図面に見当たらない %d / 対象外 %d' % (
        d.get(matcher.D_OK, 0), d.get(matcher.D_ROUND, 0), d.get(matcher.D_NONE, 0), d.get(matcher.D_SKIP, 0)))
    log('【計算式検算】 NG %d / 全 %d' % (res.check_ng, len(checks)))
    if rev is not None:
        n_fix = sum(1 for i in rev.impacts if i.status == revision.I_FIX)
        n_chk = sum(1 for i in rev.impacts if i.status == revision.I_CHECK)
        n_tbl = sum(1 for t in rev.table_changes if t.status in (revision.T_OLD, revision.T_DEL_LEFT))
        n_dim_changes = sum(1 for c in rev.changes if c.status not in (revision.R_REF, revision.R_TABLE))
        log('【改訂比較】 寸法の変更 %d 件 → 計算書 要修正 %d 箇所 / 要確認 %d 箇所 ／ 数量表 未反映 %d 行' % (
            n_dim_changes, n_fix, n_chk, n_tbl))
    log('結果フォルダ: %s' % res.out_dir)
    return res
