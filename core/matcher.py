# -*- coding: utf-8 -*-
"""照合：①図面の数量表 ⇔ 計算書の数量　②計算書の寸法値 ⇔ 図面の数値。"""
import bisect
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from typing import List, Optional

from .model import CalcDim, NumToken, QtyRow
from .textutil import LENGTH_SCALE, round_half_up

# 判定ラベル
Q_OK = '一致'
Q_ROUND = '一致(端数処理)'
Q_DIFF = '数量不一致'
Q_QTYONLY = '数量のみ一致(名称要確認)'
Q_NONE = '計算書に該当なし'

D_OK = '一致'
D_ROUND = '丸め一致'
D_NONE = '図面に見当たらない'
D_SKIP = '対象外'


@dataclass
class Options:
    name_threshold: float = 0.6
    use_cm: bool = False                 # 図面の単位なし数値を cm としても解釈
    allow_round: bool = True             # 丸め一致（例 0.33 ⇔ 333）を許容
    exclude_values: List[float] = field(default_factory=lambda: [3.14, 3.1416, 3.14159])
    include_hidden_sheets: bool = False
    max_hits: int = 30


# ---------------------------------------------------------------- 数量表照合

@dataclass
class QtyMatch:
    d: QtyRow
    c: Optional[QtyRow]
    status: str
    sim: float = 0.0
    diff: Optional[float] = None
    n_cand: int = 0
    note: str = ''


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


def match_quantities(draw_rows, calc_rows, opt):
    results = []
    used = set()
    for d in draw_rows:
        cands = []
        for i, c in enumerate(calc_rows):
            us = unit_state(d.unit, c.unit)
            if us == 'diff':
                continue
            s = name_sim(d.key, c.key) - (0.05 if us == 'unknown' else 0.0)
            if d.is_total != c.is_total:
                s -= 0.05
            cands.append((s, i, c, qty_level(d, c), us))
        named = [x for x in cands if x[0] >= opt.name_threshold]
        eq = [x for x in named if x[3]]
        if eq:
            best = max(eq, key=lambda x: (x[3] == 'exact', x[0]))
            status = Q_OK if best[3] == 'exact' else Q_ROUND
        elif named:
            best = max(named, key=lambda x: x[0])
            status = Q_DIFF
        else:
            same = [x for x in cands if x[3] == 'exact' and x[4] == 'same']
            if same:
                best = max(same, key=lambda x: x[0])
                status = Q_QTYONLY
            else:
                results.append(QtyMatch(d=d, c=None, status=Q_NONE, n_cand=0))
                continue
        s, i, c, lvl, us = best
        used.add(i)
        note = ''
        if us == 'unknown':
            note = '単位が片方にしか無いため単位未確認'
        if status == Q_QTYONLY and len([x for x in cands if x[3] == 'exact']) > 1:
            note = '同じ数量の行が複数あります'
        results.append(QtyMatch(d=d, c=c, status=status, sim=max(0.0, s),
                                diff=(d.qty - c.qty), n_cand=len(named), note=note))
    unmatched_calc = [c for i, c in enumerate(calc_rows) if i not in used]
    return results, unmatched_calc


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
