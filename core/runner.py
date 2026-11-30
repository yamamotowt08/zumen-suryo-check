# -*- coding: utf-8 -*-
"""照合処理の全体の流れ。GUI・コマンドラインの両方から呼ぶ。"""
import datetime
import os
import traceback

from . import matcher, report, revision
from .extract import analyze_calc, analyze_drawing
from .issues import CropMaker, build_issues
from .readers import read_any
from .version import VERSION  # noqa: F401（外から runner.VERSION で参照する）



class Result:
    def __init__(self):
        self.version = VERSION
        self.time = ''
        self.out_dir = ''
        self.report_path = ''
        self.outputs = []
        self.files = []
        self.qty_counts = {}
        self.dim_counts = {}
        self.check_ng = 0
        self.errors = []
        self.opt = None
        self.draws, self.olds, self.calcs = [], [], []      # [(doc, ex)]
        self.draw_rows, self.calc_rows, self.tokens = [], [], []
        self.qty_results, self.calc_side, self.dim_results, self.checks = [], [], [], []
        self.rev = None
        self.issues = []
        self.visual_pairs = []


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


def run_check(drawings, calcs, out_root, opt=None, log=print, mark=True, old_drawings=(), visual=True):
    """drawings: 図面（改訂がある場合は新図面）、old_drawings: 改訂前の図面（任意）。

    visual: 改訂前の図面があるとき、⑦見た目の比較（新旧図面の重ね合わせ）も行う。
    """
    opt = opt or matcher.Options()
    res = Result()
    res.opt = opt
    now = datetime.datetime.now()
    res.time = now.strftime('%Y/%m/%d %H:%M')
    res.out_dir = os.path.join(out_root, '照合結果_%s' % now.strftime('%Y%m%d_%H%M%S'))
    os.makedirs(res.out_dir, exist_ok=True)

    files = res.files
    draws = res.draws = _load(drawings, '図面', analyze_drawing, res, files, log)
    olds = res.olds = _load(old_drawings, '改訂前の図面', analyze_drawing, res, files, log)
    calcs_ = res.calcs = _load(calcs, '計算書', lambda d: analyze_calc(d, opt.include_hidden_sheets), res, files, log)
    opt.calc_structure = {d.path: ex.calc_structure for d, ex in calcs_ if ex.calc_structure}

    draw_rows = res.draw_rows = [q for _, ex in draws for q in ex.qty_rows]
    tokens = res.tokens = [t for _, ex in draws for t in ex.numbers]
    calc_rows = res.calc_rows = [q for _, ex in calcs_ for q in ex.qty_rows]
    dims = [d for _, ex in calcs_ for d in ex.dims]
    checks = res.checks = [c for _, ex in calcs_ for c in ex.checks]

    log('照合中...')
    qty_results, res.calc_side = matcher.match_quantities(draw_rows, calc_rows, opt)
    res.qty_results = qty_results
    dim_results = res.dim_results = matcher.match_dims(dims, tokens, opt)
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
    res.issues = build_issues(res)

    # ⑦見た目の比較
    if visual and olds and draws:
        _visual(res, log)

    # マーキング出力
    if mark:
        jobs = [(d, 'drawing') for d, _ in draws] + [(d, 'old') for d, _ in olds] + [(d, 'calc') for d, _ in calcs_]
        for doc, role in jobs:
            stem, ext = os.path.splitext(os.path.basename(doc.path))
            try:
                if doc.kind == 'pdf':
                    if role == 'drawing':
                        dst = os.path.join(res.out_dir, '%s_照合マーク.pdf' % stem)
                        n = report.annotate_drawing_pdf(doc.path, dst, res)
                    elif role == 'old':
                        dst = os.path.join(res.out_dir, '%s_改訂前_差分マーク.pdf' % stem)
                        n = report.annotate_old_drawing_pdf(doc.path, dst, rev)
                    else:
                        dst = os.path.join(res.out_dir, '%s_照合マーク.pdf' % stem)
                        n = report.annotate_calc_pdf(doc.path, dst, res)
                    res.outputs.append(dst)
                    log('マーク付きPDFを出力: %s（%d 箇所）' % (os.path.basename(dst), n))
                elif doc.kind == 'excel' and ext.lower() in ('.xlsx', '.xlsm') and role == 'calc':
                    dst = os.path.join(res.out_dir, '%s_照合マーク%s' % (stem, ext))
                    n = report.mark_calc_excel(doc.path, dst, res)
                    res.outputs.append(dst)
                    log('色分けした計算書を出力: %s（%d セル）' % (os.path.basename(dst), n))
            except Exception as e:
                msg = '%s: マーキング出力エラー %s' % (doc.file, e)
                log('  ✖ ' + msg)
                log(traceback.format_exc().rstrip())
                res.errors.append(msg)

    res.report_path = os.path.join(res.out_dir, '照合結果.xlsx')
    res.outputs.insert(0, res.report_path)
    crops = CropMaker()
    try:
        report.write_excel_report(res.report_path, res, crops, log=log)
    finally:
        crops.close()

    cnt = _count(qty_results)
    cs = _count(res.calc_side)
    d = res.dim_counts
    log('')
    log('【数量表照合】 一致 %d / 過大 %d / 過小 %d / 規格違い %d / 名称要確認 %d / 未計上 %d' % (
        cnt.get(matcher.Q_OK, 0) + cnt.get(matcher.Q_ROUND, 0) + cnt.get(matcher.Q_SUM, 0),
        cnt.get(matcher.Q_OVER, 0), cnt.get(matcher.Q_UNDER, 0), cnt.get(matcher.Q_SPEC, 0),
        cnt.get(matcher.Q_QTYONLY, 0), cnt.get(matcher.Q_NONE, 0)))
    log('【計算書の側】 余計上 %d / 重複計上 %d / 総括表に未転記 %d / 転記ミス %d' % (
        cs.get(matcher.C_EXTRA, 0) + cs.get(matcher.C_EXTRA_Q, 0), cs.get(matcher.C_DUP, 0),
        cs.get(matcher.C_NOTRANS, 0), cs.get(matcher.C_TRANS, 0)))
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
    if res.visual_pairs:
        log('【見た目の比較】 %d ページ / 変更箇所 %d か所' % (
            len(res.visual_pairs), sum(len(p.clusters) for p in res.visual_pairs if p.done)))
    sev = [x.sev for x in res.issues]
    log('【指摘】 重要 %d / 要確認 %d / 参考 %d' % (sev.count(3), sev.count(2), sev.count(1)))
    log('結果フォルダ: %s' % res.out_dir)
    return res


def _visual(res, log):
    """⑦見た目の比較：新旧のページを重ね合わせ、色分けした PDF を出力する。"""
    try:
        from . import visual
    except Exception as e:          # numpy が無い等
        log('  ※ 見た目の比較を行えません: %s' % e)
        return
    try:
        pairs = visual.visual_pairs([d for d, _ in res.olds], [d for d, _ in res.draws])
        res.visual_pairs = pairs
        if not pairs:
            return
        for i, p in enumerate(pairs, 1):
            log('見た目の比較中（%d / %d）: %s' % (i, len(pairs), p.label))
            visual.compute_visual(p)
            if p.done:
                log('  変更箇所 %d か所／線の一致 %d%%' % (len(p.clusters), round(p.ratio * 100)))
            elif p.error:
                log('  ※ ' + p.error)
        dst = visual.visual_pdf([p for p in pairs if p.done], os.path.join(res.out_dir, '新旧比較_見た目.pdf'), log=log)
        if dst:
            res.outputs.append(dst)
            log('見た目の比較を出力: %s' % os.path.basename(dst))
    except Exception as e:
        msg = '見た目の比較でエラー: %s' % e
        log('  ✖ ' + msg)
        log(traceback.format_exc().rstrip())
        res.errors.append(msg)
