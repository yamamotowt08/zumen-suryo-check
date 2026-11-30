# -*- coding: utf-8 -*-
"""照合：①図面の数量表 ⇔ 計算書の数量　②計算書の寸法値 ⇔ 図面の数値。"""
import bisect
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from typing import List, Optional

from .model import CalcDim, NumToken, QtyRow
from .names import DEFAULT_SYNONYMS, NameContext, canon_key, name_match
from .textutil import LENGTH_SCALE, round_half_up

# 判定ラベル
Q_OK = '一致'
Q_ROUND = '一致(端数処理)'
Q_SUM = '一致(合算)'
Q_OVER = '数量不一致(計算書が多い)'
Q_UNDER = '数量不一致(計算書が少ない)'
Q_DIFF = Q_OVER
Q_SPEC = '規格違い'
Q_QTYONLY = '名称要確認(数量のみ一致)'
Q_NONE = '未計上(計算書に無い)'
# 計算書の側から見た判定
C_EXTRA = '余計上(図面に無い)'
C_EXTRA_Q = '余計上の可能性'
C_DUP = '重複計上の可能性'
C_NOTRANS = '総括表に未転記'
C_TRANS = '総括表と計算の不一致'

D_OK = '一致'
D_ROUND = '丸め一致'
D_NONE = '図面に見当たらない'
D_SKIP = '対象外'


def is_qty_diff(st):
    return st in (Q_OVER, Q_UNDER)


@dataclass
class Options:
    name_threshold: float = 0.6
    use_cm: bool = False                 # 図面の単位なし数値を cm としても解釈
    allow_round: bool = True             # 丸め一致（例 0.33 ⇔ 333）を許容
    exclude_values: List[float] = field(default_factory=lambda: [3.14, 3.1416, 3.14159])
    include_hidden_sheets: bool = False
    max_hits: int = 30
    synonyms: Optional[str] = None       # 表記ゆれの辞書（None なら既定の辞書）
    name_ctx: object = None
    calc_structure: Optional[dict] = None   # 計算書ファイル → 総括表の有無（runner が設定）


# ---------------------------------------------------------------- 数量表照合

@dataclass(eq=False)
class QtyMatch:
    d: QtyRow
    c: Optional[QtyRow]
    status: str
    cs: list = field(default_factory=list)      # 対応した計算書の行（合算のときは複数）
    sim: float = 0.0
    reasons: list = field(default_factory=list)
    spec_diff: list = field(default_factory=list)
    diff: Optional[float] = None                # 図面 − 計算書
    ratio: Optional[float] = None               # (計算書 − 図面) / 図面
    group: Optional[list] = None                # 図面の複数行の合算のとき、その行
    note: str = ''


@dataclass(eq=False)
class CalcSide:
    """計算書の側から見た判定（余計上・重複・総括表への転記）。"""
    c: QtyRow
    status: str
    reasons: list
    twin: Optional[QtyRow] = None


def _coverage(short, long_):
    if not short:
        return 0.0
    sm = SequenceMatcher(None, short, long_, autojunk=False)
    return sum(b.size for b in sm.get_matching_blocks()) / len(short)


def name_sim(a, b):
    if not a or not b:
        return 0.0
    if a == b:
        return 1.0
    ratio = SequenceMatcher(None, a, b, autojunk=False).ratio()
    return 0.6 * _coverage(a, b) + 0.4 * ratio


_UNIT_GROUP = {'延m': 'm', '空m3': 'm3', '掛m2': 'm2'}


def unit_state(a, b):
    """'same' / 'unknown'（片方空）/ 'diff'"""
    if not a or not b:
        return 'unknown'
    a, b = _UNIT_GROUP.get(a, a), _UNIT_GROUP.get(b, b)
    return 'same' if a == b else 'diff'


def qty_level(d, c):
    """'exact' / 'round' / None"""
    if abs(d.qty - c.qty) <= 1e-9 * max(1.0, abs(d.qty)):
        return 'exact'
    nd = min(d.decimals, c.decimals)
    if abs(round_half_up(d.qty, nd) - round_half_up(c.qty, nd)) < 1e-9 \
            or abs(d.qty - c.qty) <= 0.5 * 10 ** (-nd) + 1e-9:
        return 'round'
    return None


def fmt_num(v, nd=None):
    if v is None:
        return ''
    if nd is not None:
        return '%.*f' % (max(0, nd), v)
    return ('%.6f' % v).rstrip('0').rstrip('.')


def qty_eq(a, b, nd):
    return abs(a - b) <= 0.5 * 10 ** (-nd) + 1e-9


def sum_combo(target, items, nd):
    """合計が target になる組み合わせ（2行以上）。行数の多い方を優先。"""
    n = min(len(items), 12)
    best = None
    for mask in range(3, 1 << n):
        if mask & (mask - 1) == 0:
            continue
        pick = [items[i] for i in range(n) if mask & (1 << i)]
        if qty_eq(target, sum(x.qty for x in pick), nd) and (best is None or len(pick) > len(best)):
            best = pick
    return best


@dataclass(eq=False)
class _Cand:
    d: QtyRow
    c: QtyRow
    us: str
    nm: object
    s: float
    lvl: Optional[str]


def _tier_rank(c):
    return 0 if c.tier == 'final' else 1 if c.tier == 'unknown' else 2


def _down(x, acc):
    if x in acc:
        return
    acc[x] = True
    for y in x.refs:
        _down(y, acc)


def tops(x, acc, seen=None):
    """x を参照している最上位の行（総括の行など）。acc は挿入順を保つ dict。"""
    seen = {} if seen is None else seen
    if x in seen:
        return
    seen[x] = True
    if not x.ref_by:
        acc[x] = True
    else:
        for y in x.ref_by:
            tops(y, acc, seen)


def name_context(opt):
    if opt.name_ctx is None:
        opt.name_ctx = NameContext(opt.synonyms if opt.synonyms is not None else DEFAULT_SYNONYMS)
    return opt.name_ctx


def match_quantities(draw_rows, calc_rows, opt):
    """①数量表照合。図面の各行を計算書の行と対応付け、計算書側の余計上・重複・転記漏れも判定する。

    戻り値 (図面側の結果[], 計算書側の結果[])
    """
    ctx = name_context(opt)
    th = opt.name_threshold
    D = [d for d in draw_rows if not d.is_total]
    C = [c for c in calc_rows if not c.is_total]
    cand = []
    for d in D:
        for c in C:
            us = unit_state(d.unit, c.unit)
            if us == 'diff':
                continue
            nm = name_match(d, c, ctx)
            if nm.name_score < 0.35:
                continue
            cand.append(_Cand(d, c, us, nm, nm.score - (0.05 if us == 'unknown' else 0.0), qty_level(d, c)))
    res = {}
    used_c = set()

    # 同じ数量を表す行（総括表 ⇔ 計算書の行）はまとめて「使用済み」にする
    def cover(c):
        t = {}
        tops(c, t)
        all_ = {}
        for x in t:
            _down(x, all_)
        _down(c, all_)
        used_c.update(all_)

    def free(c):
        return c not in used_c

    # 計算書の途中の行と対応したときは、それを参照している総括の行を表に出す（根拠は総括→計算書の順にたどれる）
    def shown(c):
        if c.tier != 'detail':
            return c
        t = {}
        tops(c, t)
        f = [y for y in t if y.tier == 'final' and abs(y.qty - c.qty) < 1e-9]
        return f[0] if len(f) == 1 else c

    def put(d, cs0, status, x, **extra):
        cs = [shown(c) for c in cs0]
        total = sum(c.qty for c in cs)
        m = QtyMatch(d=d, c=cs[0] if cs else None, cs=cs, status=status,
                     sim=x.nm.name_score if x else 0.0, reasons=list(x.nm.reasons) if x else [],
                     spec_diff=x.nm.spec_diff if x else [],
                     diff=d.qty - total if cs else None,
                     ratio=(total - d.qty) / abs(d.qty) if cs and d.qty else None)
        for k, v in extra.items():
            setattr(m, k, v)
        res[d] = m
        for c in cs0:
            cover(c)

    # 1) 名称と数量が合う 1対1
    for x in sorted([x for x in cand if x.lvl and not x.nm.spec_diff and x.s >= th],
                    key=lambda x: (x.lvl != 'exact', _tier_rank(x.c), -x.s)):
        if x.d in res or not free(x.c):
            continue
        put(x.d, [x.c], Q_OK if x.lvl == 'exact' else Q_ROUND, x)
    # 2) 合算：計算書の複数行の合計 = 図面の1行
    for d in D:
        if d in res:
            continue
        xs = [x for x in cand if x.d is d and free(x.c) and x.s >= th and not x.nm.spec_diff
              and x.us == 'same' and x.c.tier != 'detail']
        pick = sum_combo(d.qty, [x.c for x in xs], min([d.decimals] + [x.c.decimals for x in xs])) if len(xs) >= 2 else None
        if pick:
            x = next(y for y in xs if y.c is pick[0])
            put(d, pick, Q_SUM, x, reasons=list(x.nm.reasons) + [
                '計算書の %d 行の合計（%s）が図面の数量と一致' % (len(pick), ' + '.join(fmt_num(c.qty, c.decimals) for c in pick))])
    #    図面の複数行の合計 = 計算書の1行（数量表が区間・図面ごとに分かれている場合）
    for c in C:
        if not free(c) or c.tier == 'detail':
            continue
        xs = [x for x in cand if x.c is c and x.d not in res and x.s >= th and not x.nm.spec_diff and x.us == 'same']
        pick = sum_combo(c.qty, [x.d for x in xs], min([c.decimals] + [x.d.decimals for x in xs])) if len(xs) >= 2 else None
        if pick:
            note = '図面の %d 行（%s）の合計が計算書の数量と一致' % (
                len(pick), ' + '.join('%s %s %s' % (d.loc.file, d.loc.where(), d.qty_raw) for d in pick))
            for d in pick:
                x = next(y for y in xs if y.d is d)
                put(d, [c], Q_SUM, x, reasons=list(x.nm.reasons) + [note], group=pick, diff=0.0, ratio=0.0)
    # 3) 名称・規格は合うが数量が違う
    for x in sorted([x for x in cand if x.s >= th and not x.nm.spec_diff], key=lambda x: (-x.s, _tier_rank(x.c))):
        if x.d in res or not free(x.c):
            continue
        put(x.d, [x.c], Q_OVER if x.c.qty > x.d.qty else Q_UNDER, x)
    # 4) 規格だけ違う（名称は一致）
    for x in sorted([x for x in cand if x.nm.spec_diff and x.nm.name_score >= 0.8 and x.us == 'same'],
                    key=lambda x: -x.nm.name_score):
        if x.d in res or not free(x.c):
            continue
        put(x.d, [x.c], Q_SPEC, x, reasons=list(x.nm.reasons) + list(x.nm.spec_diff))
    # 5) 名称は違うが、単位と数量が同じ行がある
    for d in D:
        if d in res:
            continue
        cs = [c for c in C if free(c) and unit_state(d.unit, c.unit) == 'same' and qty_level(d, c) == 'exact']
        if cs:
            c = sorted(cs, key=_tier_rank)[0]
            put(d, [c], Q_QTYONLY, None, reasons=['名称は違うが単位と数量が同じ（候補 %d 行）' % len(cs)],
                sim=name_match(d, c, ctx).name_score)
    # 6) 残り：未計上
    for d in D:
        if d not in res:
            res[d] = QtyMatch(d=d, c=None, cs=[], status=Q_NONE,
                              reasons=['計算書に、名称と単位が対応する行が見つからない'])

    # ---- 計算書の側
    calc_side = []
    keys = {}

    def key_of(c):
        if c not in keys:
            keys[c] = canon_key(c, ctx)
        return keys[c]
    finals = [c for c in C if c.tier != 'detail']
    for c in finals:
        if c in used_c:
            continue
        twin = next((o for o in finals if o is not c and key_of(o) == key_of(c) and o.unit == c.unit
                     and abs(o.qty - c.qty) < 1e-9), None)
        if twin is not None:
            calc_side.append(CalcSide(c, C_DUP, ['同じ項目・同じ数量の行が %s にもある' % twin.loc.label()], twin))
        else:
            calc_side.append(CalcSide(c, C_EXTRA if c.tier == 'final' else C_EXTRA_Q, [
                '総括の数量だが、図面の数量表に対応する行が無い' if c.tier == 'final'
                else '図面の数量表に対応する行が無い（計算書の構造が分からないため、途中の計算の行の可能性あり）']))
    # 総括表がある計算書：計算したのに総括表に載っていない行、総括表の手入力値と計算の食い違い
    for path in dict.fromkeys(c.loc.path for c in C):
        st = (opt.calc_structure or {}).get(path)
        if not st or not st.get('has_summary'):
            continue
        rows = [c for c in C if c.loc.path == path]
        for c in [c for c in rows if c.tier == 'detail']:
            t = {}
            tops(c, t)
            if any(x.tier == 'final' for x in t):
                continue
            same = next((f for f in rows if f.tier == 'final' and key_of(f) == key_of(c) and f.unit == c.unit), None)
            if same is not None:
                if not qty_level(c, same):
                    calc_side.append(CalcSide(c, C_TRANS, ['総括表 %s は %s（手入力）、計算は %s' % (
                        same.loc.where(), fmt_num(same.qty, same.decimals), fmt_num(c.qty, c.decimals))], same))
            else:
                calc_side.append(CalcSide(c, C_NOTRANS, ['計算書のシートで計算しているが、総括表に載っていない']))
    return [res[d] for d in D], calc_side


# ---------------------------------------------------------------- 寸法照合

@dataclass
class Hit:
    tok: NumToken
    kind: str           # 'exact' / 'round'
    how: str            # 解釈（mm→m など）


@dataclass
class DimMatch:
    dim: CalcDim
    status: str
    hits: List[Hit] = field(default_factory=list)
    n_hits: int = 0
    note: str = ''


def interpretations(tok, use_cm):
    """図面の数値を「計算書の単位」に直した候補。"""
    u = tok.unit
    if u in LENGTH_SCALE:
        return [(tok.value / LENGTH_SCALE[u], '%s→m' % u if u != 'm' else 'm')]
    if u:
        return [(tok.value, u)]
    out = [(tok.value, '同値'), (tok.value / 1000.0, 'mm→m')]
    if use_cm:
        out.append((tok.value / 100.0, 'cm→m'))
    return out


class DrawingIndex:
    def __init__(self, tokens, opt):
        self.tokens = tokens
        entries = []
        for i, t in enumerate(tokens):
            if t.non_dim or t.in_table:
                continue
            for v, how in interpretations(t, opt.use_cm):
                entries.append((v, i, how))
        entries.sort()
        self.entries = entries
        self.vals = [e[0] for e in entries]

    def search(self, value, tol):
        lo = bisect.bisect_left(self.vals, value - tol)
        hi = bisect.bisect_right(self.vals, value + tol)
        return self.entries[lo:hi]


def match_dims(dims, tokens, opt):
    idx = DrawingIndex(tokens, opt)
    results = []
    for d in dims:
        c = d.value
        if c == 0 or any(abs(c - x) < 1e-9 for x in opt.exclude_values):
            results.append(DimMatch(dim=d, status=D_SKIP, note='除外値'))
            continue
        c_m = c / LENGTH_SCALE[d.unit] if d.unit in LENGTH_SCALE else c
        eps = 1e-9 * max(1.0, abs(c_m))
        tol = eps
        if opt.allow_round and d.decimals >= 2:
            tol = max(eps, 0.5 * 10 ** (-d.decimals) / (LENGTH_SCALE.get(d.unit, 1.0)))
        found = idx.search(c_m, tol)
        hits, seen = [], set()
        for v, i, how in sorted(found, key=lambda e: abs(e[0] - c_m)):
            if i in seen:
                continue
            seen.add(i)
            kind = 'exact' if abs(v - c_m) <= eps else 'round'
            hits.append(Hit(tok=tokens[i], kind=kind, how=how))
        hits.sort(key=lambda h: (h.kind != 'exact',))
        if any(h.kind == 'exact' for h in hits):
            status = D_OK
        elif hits:
            status = D_ROUND
        else:
            status = D_NONE
        note = ''
        if float(c).is_integer() and abs(c) < 10:
            note = '1桁の整数（箇所数等）のため偶然一致の可能性あり'
        results.append(DimMatch(dim=d, status=status, hits=hits[:opt.max_hits], n_hits=len(hits), note=note))
    return results
