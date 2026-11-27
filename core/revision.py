# -*- coding: utf-8 -*-
"""改訂前後の図面の数値差分と、計算書への影響の洗い出し。

1. 新旧のページを文字の類似度で対応付ける（差し込み・順番入れ替えに対応）
2. ページごとに数値を比較する
   - PDF 同士：位置で突き合わせ（出力時の位置ずれ・縮尺は自動補正）
   - DocuWorks 等の位置の無い文書：数値の並び順で比較
3. 変わった「旧の数値」を使っている計算書の寸法値を探し、要修正として示す
4. 数量表の行も新旧で比較し、計算書に反映済みかを判定する
"""
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from typing import List, Optional

from . import matcher as M
from .model import CalcDim, NumToken, QtyRow
from .textutil import decimals_of_float

# 数値差分の種類
CHANGED, ADDED, DELETED = '変更', '追加', '削除'

# 数値差分の判定
R_FIX = '計算書に旧値（要修正）'
R_CHECK = '要確認（旧値が新図面の別箇所にも有り）'
R_DONE = '計算書は新値（反映済みの可能性）'
R_UNUSED = '計算書で未使用'
R_TABLE = '数量表の値（⑥参照）'
R_REF = '参考（寸法以外）'

# 計算書への影響
I_FIX = '要修正'
I_CHECK = '要確認'

# 数量表の変更
T_DONE = '反映済み'
T_OLD = '計算書が旧数量のまま（要修正）'
T_DIFF = '計算書と不一致'
T_NONE = '計算書に該当なし'
T_DEL_LEFT = '削除された行が計算書に残っている（要確認）'
T_DEL_OK = '計算書にも無し'


@dataclass
class RevChange:
    kind: str
    old: Optional[NumToken]
    new: Optional[NumToken]
    status: str = ''
    calc_old: List[CalcDim] = field(default_factory=list)
    calc_new: List[CalcDim] = field(default_factory=list)


@dataclass
class Impact:
    dim: CalcDim
    change: RevChange
    status: str
    suggestion: str = ''


@dataclass
class TableChange:
    kind: str
    old: Optional[QtyRow]
    new: Optional[QtyRow]
    calc: Optional[QtyRow]
    status: str


@dataclass
class RevResult:
    changes: List[RevChange] = field(default_factory=list)
    impacts: List[Impact] = field(default_factory=list)
    table_changes: List[TableChange] = field(default_factory=list)
    page_pairs: list = field(default_factory=list)      # (旧ラベル, 新ラベル, 類似度, 比較方法, 補正)
    notes: List[str] = field(default_factory=list)


# ---------------------------------------------------------------- ページの対応付け

def _page_words(doc, pno):
    return {w.text for line in doc.pages[pno - 1] for w in line.words}


def pair_pages(old_docs, new_docs, threshold=0.2):
    """新旧のページを語の一致度（Jaccard）で対応付ける。"""
    olds = [(d, p, _page_words(d, p)) for d in old_docs for p in range(1, len(d.pages) + 1)]
    news = [(d, p, _page_words(d, p)) for d in new_docs for p in range(1, len(d.pages) + 1)]
    cands = []
    for i, (_, _, a) in enumerate(olds):
        for j, (_, _, b) in enumerate(news):
            if a and b:
                s = len(a & b) / len(a | b)
                if s >= threshold:
                    cands.append((s, i, j))
    cands.sort(reverse=True)
    used_o, used_n, pairs = set(), set(), []
    for s, i, j in cands:
        if i in used_o or j in used_n:
            continue
        used_o.add(i)
        used_n.add(j)
        pairs.append(((olds[i][0], olds[i][1]), (news[j][0], news[j][1]), s))
    unpaired_old = [(olds[i][0], olds[i][1]) for i in range(len(olds)) if i not in used_o]
    unpaired_new = [(news[j][0], news[j][1]) for j in range(len(news)) if j not in used_n]
    pairs.sort(key=lambda x: (x[1][0].path, x[1][1]))
    return pairs, unpaired_old, unpaired_new


# ---------------------------------------------------------------- ページ内の数値差分

def _center(b):
    return (b[0] + b[2]) / 2, (b[1] + b[3]) / 2


def _fit(xs, ys):
    n = len(xs)
    mx, my = sum(xs) / n, sum(ys) / n
    vx = sum((x - mx) ** 2 for x in xs)
    if vx < 1e-9:
        return 1.0, my - mx
    a = sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / vx
    return a, my - a * mx


def estimate_transform(O, N):
    """新旧どちらにも1回だけ出てくる数値を手掛かりに、旧→新の座標変換（x,y 別の拡大＋平行移動）を推定。"""
    def key(t):
        return (t.raw, t.unit, t.context)
    co, cn = Counter(key(t) for t in O), Counter(key(t) for t in N)
    uniq_new = {key(t): t for t in N if cn[key(t)] == 1}
    pairs = [(_center(o.loc.bbox), _center(uniq_new[key(o)].loc.bbox))
             for o in O if co[key(o)] == 1 and key(o) in uniq_new]
    ident = (1.0, 0.0, 1.0, 0.0)
    if len(pairs) < 3:
        return ident, len(pairs)
    for _ in range(3):
        ax, bx = _fit([p[0][0] for p in pairs], [p[1][0] for p in pairs])
        ay, by = _fit([p[0][1] for p in pairs], [p[1][1] for p in pairs])
        res = [abs(ax * p[0][0] + bx - p[1][0]) + abs(ay * p[0][1] + by - p[1][1]) for p in pairs]
        med = sorted(res)[len(res) // 2]
        keep = [p for p, r in zip(pairs, res) if r <= max(3 * med, 3.0)]
        if len(keep) == len(pairs) or len(keep) < 3:
            break
        pairs = keep
    if not (0.5 < ax < 2.0 and 0.5 < ay < 2.0):
        return ident, 0
    return (ax, bx, ay, by), len(pairs)


def _same(o, n):
    return abs(o.value - n.value) < 1e-9 and o.unit == n.unit


def diff_spatial(O, N):
    (ax, bx, ay, by), n_anchor = estimate_transform(O, N)

    def moved(b):
        x0, y0, x1, y1 = ax * b[0] + bx, ay * b[1] + by, ax * b[2] + bx, ay * b[3] + by
        return min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1)

    def near(o, ob, n):
        h = min(o.loc.bbox[3] - o.loc.bbox[1], o.loc.bbox[2] - o.loc.bbox[0], 30) or 5
        pad = 0.4 * max(h, 3)
        nb = n.loc.bbox
        return not (nb[2] < ob[0] - pad or nb[0] > ob[2] + pad or nb[3] < ob[1] - pad or nb[1] > ob[3] + pad)

    def dist(ob, n):
        a, b = _center(ob), _center(n.loc.bbox)
        return (a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2

    moved_bb = {id(o): moved(o.loc.bbox) for o in O}
    free_n = set(range(len(N)))
    rest_o = []
    # 1) 同じ値が同じ位置にある → 変更なし
    for o in O:
        ob = moved_bb[id(o)]
        cand = [j for j in free_n if _same(o, N[j]) and near(o, ob, N[j])]
        if cand:
            free_n.discard(min(cand, key=lambda j: dist(ob, N[j])))
        else:
            rest_o.append(o)
    # 2) 同じ値が別の位置に移っただけ（形状変更で寸法文字が動いた等）→ 変更なし
    rest2 = []
    for o in rest_o:
        cand = [j for j in free_n if _same(o, N[j])]
        if cand:
            free_n.discard(min(cand, key=lambda j: dist(moved_bb[id(o)], N[j])))
        else:
            rest2.append(o)
    # 3) 同じ位置に別の値 → 変更
    out = []
    for o in rest2:
        ob = moved_bb[id(o)]
        cand = [j for j in free_n if near(o, ob, N[j])]
        if cand:
            j = min(cand, key=lambda j: dist(ob, N[j]))
            free_n.discard(j)
            out.append(RevChange(CHANGED, o, N[j]))
        else:
            out.append(RevChange(DELETED, o, None))
    for j in sorted(free_n):
        out.append(RevChange(ADDED, None, N[j]))
    info = '位置で比較（補正 x%.3f%+.1f, y%.3f%+.1f／基準点%d）' % (ax, bx, ay, by, n_anchor)
    return out, info


def diff_sequence(O, N):
    ka = [(t.value, t.unit) for t in O]
    kb = [(t.value, t.unit) for t in N]
    out = []
    for op, i1, i2, j1, j2 in SequenceMatcher(None, ka, kb, autojunk=False).get_opcodes():
        if op == 'equal':
            continue
        k = min(i2 - i1, j2 - j1) if op == 'replace' else 0
        for d in range(k):
            out.append(RevChange(CHANGED, O[i1 + d], N[j1 + d]))
        for i in range(i1 + k, i2):
            out.append(RevChange(DELETED, O[i], None))
        for j in range(j1 + k, j2):
            out.append(RevChange(ADDED, None, N[j]))
    return out, '並び順で比較（位置情報なし）'


def _order_key(t):
    b = t.loc.bbox
    return (t.loc.page or 0, t.loc.line or 0, b[1] if b else 0, b[0] if b else 0)


# ---------------------------------------------------------------- 全体

def _is_dim(t):
    return t is not None and not t.non_dim and not t.in_table


def _suggest(dim, hit, new_tok, opt):
    """旧値⇒新値の変化を、計算書の単位に換算した修正候補。"""
    if new_tok is None or hit.tok.value == 0:
        return ''
    for v, how in M.interpretations(hit.tok, opt.use_cm):
        if how == hit.how:
            k = v / hit.tok.value
            break
    else:
        return ''
    sv = new_tok.value * k
    nd = max(dim.decimals, min(4, decimals_of_float(sv)))
    return ('%.' + str(nd) + 'f') % sv


def analyze_revision(old_docs, old_ex, new_docs, new_ex, calc_dims, dim_results,
                     qty_results, calc_rows, opt, log=print):
    """old_ex / new_ex: path -> Extracted"""
    res = RevResult()
    pairs, un_old, un_new = pair_pages(old_docs, new_docs)
    for d, p in un_old:
        res.notes.append('改訂前 %s p.%d：対応する新図面のページが見つかりません（削除されたページ？）' % (d.file, p))
    for d, p in un_new:
        res.notes.append('新図面 %s p.%d：対応する改訂前のページが見つかりません（追加されたページ？）' % (d.file, p))

    def tokens_of(ex_map, doc, pno):
        return [t for t in ex_map[doc.path].numbers if t.loc.page == pno]

    for (od, op), (nd, np_), sim in pairs:
        O = sorted(tokens_of(old_ex, od, op), key=_order_key)
        N = sorted(tokens_of(new_ex, nd, np_), key=_order_key)
        if od.kind == 'pdf' and nd.kind == 'pdf':
            ch, info = diff_spatial(O, N)
        else:
            ch, info = diff_sequence(O, N)
        res.changes += ch
        res.page_pairs.append(('%s p.%d' % (od.file, op), '%s p.%d' % (nd.file, np_), sim, info, len(ch)))
        log('  %s p.%d ⇔ %s p.%d：数値の差分 %d 件' % (od.file, op, nd.file, np_, len(ch)))

    # ---- 計算書への影響
    old_changed = [c.old for c in res.changes if c.kind in (CHANGED, DELETED) and _is_dim(c.old)]
    new_changed = [c.new for c in res.changes if c.kind in (CHANGED, ADDED) and _is_dim(c.new)]
    change_of_old = {id(c.old): c for c in res.changes if c.old is not None}
    change_of_new = {id(c.new): c for c in res.changes if c.new is not None}
    by_dim = {id(r.dim): r for r in dim_results}

    for r in M.match_dims(calc_dims, old_changed, opt):
        if not r.hits:
            continue
        cur = by_dim.get(id(r.dim))
        still = cur is not None and cur.status in (M.D_OK, M.D_ROUND)
        h = r.hits[0]
        ch = change_of_old[id(h.tok)]
        for hh in r.hits:
            change_of_old[id(hh.tok)].calc_old.append(r.dim)
        res.impacts.append(Impact(dim=r.dim, change=ch, status=I_CHECK if still else I_FIX,
                                  suggestion=_suggest(r.dim, h, ch.new, opt) if ch.kind == CHANGED else ''))
    for r in M.match_dims(calc_dims, new_changed, opt):
        for hh in r.hits:
            change_of_new[id(hh.tok)].calc_new.append(r.dim)

    fix_dims = {id(i.dim) for i in res.impacts if i.status == I_FIX}
    for c in res.changes:
        tok = c.old or c.new
        if tok.in_table or (c.new is not None and c.new.in_table):
            c.status = R_TABLE
        elif tok.non_dim and (c.new is None or c.new.non_dim):
            c.status = R_REF
        elif c.calc_old:
            c.status = R_FIX if any(id(d) in fix_dims for d in c.calc_old) else R_CHECK
        elif c.calc_new:
            c.status = R_DONE
        else:
            c.status = R_UNUSED

    # ---- 数量表の変更
    old_rows = [q for ex in old_ex.values() for q in ex.qty_rows]
    new_rows = [q for ex in new_ex.values() for q in ex.qty_rows]
    calc_of_new = {id(m.d): m.c for m in qty_results}
    old_vs_calc, _ = M.match_quantities(old_rows, calc_rows, opt)
    calc_of_old = {id(m.d): (m.c if m.status != M.Q_NONE else None) for m in old_vs_calc}

    used_new = set()
    for o in old_rows:
        best = None
        for j, n in enumerate(new_rows):
            if j in used_new or M.unit_state(o.unit, n.unit) == 'diff':
                continue
            s = M.name_sim(o.key, n.key)
            if s >= 0.85 and (best is None or s > best[0]):
                best = (s, j)
        if best is None:
            c = calc_of_old.get(id(o))
            left = c is not None and M.qty_level(o, c)
            res.table_changes.append(TableChange(DELETED, o, None, c, T_DEL_LEFT if left else T_DEL_OK))
            continue
        used_new.add(best[1])
        n = new_rows[best[1]]
        if M.qty_level(o, n) == 'exact':
            continue
        c = calc_of_new.get(id(n))
        if c is None:
            st = T_NONE
        elif M.qty_level(n, c):
            st = T_DONE
        elif M.qty_level(o, c):
            st = T_OLD
        else:
            st = T_DIFF
        res.table_changes.append(TableChange(CHANGED, o, n, c, st))
    for j, n in enumerate(new_rows):
        if j in used_new:
            continue
        c = calc_of_new.get(id(n))
        st = T_NONE if c is None else (T_DONE if M.qty_level(n, c) else T_DIFF)
        res.table_changes.append(TableChange(ADDED, None, n, c, st))
    return res


def summarize(res):
    cnt = defaultdict(int)
    for c in res.changes:
        cnt[c.status] += 1
    return cnt
