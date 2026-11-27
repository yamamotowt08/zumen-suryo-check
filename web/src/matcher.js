// ============================================================ matcher：①数量表照合 ②寸法照合

const Q_OK = '一致', Q_ROUND = '一致(端数処理)', Q_DIFF = '数量不一致', Q_QTYONLY = '数量のみ一致(名称要確認)', Q_NONE = '計算書に該当なし';
const D_OK = '一致', D_ROUND = '丸め一致', D_NONE = '図面に見当たらない', D_SKIP = '対象外';

const defaultOptions = () => ({
  nameThreshold: 0.6, useCm: false, allowRound: true,
  excludeValues: [3.14, 3.1416, 3.14159], includeHidden: false, maxHits: 30,
});

// ---------------------------------------------------------------- 文字列・配列の一致ブロック（difflib 相当）
function matchingBlocks(a, b, eq = (x, y) => x === y) {
  const blocks = [];
  const rec = (alo, ahi, blo, bhi) => {
    let besti = alo, bestj = blo, bestk = 0;
    let prev = new Array(bhi - blo + 1).fill(0);
    for (let i = alo; i < ahi; i++) {
      const cur = new Array(bhi - blo + 1).fill(0);
      for (let j = blo; j < bhi; j++) {
        if (eq(a[i], b[j])) {
          const k = prev[j - blo] + 1;
          cur[j - blo + 1] = k;
          if (k > bestk) { besti = i - k + 1; bestj = j - k + 1; bestk = k; }
        }
      }
      prev = cur;
    }
    if (bestk) {
      if (alo < besti && blo < bestj) rec(alo, besti, blo, bestj);
      blocks.push([besti, bestj, bestk]);
      if (besti + bestk < ahi && bestj + bestk < bhi) rec(besti + bestk, ahi, bestj + bestk, bhi);
    }
  };
  rec(0, a.length, 0, b.length);
  return blocks;
}
function seqRatio(a, b) {
  const t = a.length + b.length;
  if (!t) return 1;
  return 2 * matchingBlocks(a, b).reduce((s, x) => s + x[2], 0) / t;
}
function opcodes(a, b, eq) {
  const out = [];
  let i = 0, j = 0;
  for (const [ai, bj, size] of [...matchingBlocks(a, b, eq), [a.length, b.length, 0]]) {
    const tag = i < ai && j < bj ? 'replace' : i < ai ? 'delete' : j < bj ? 'insert' : '';
    if (tag) out.push([tag, i, ai, j, bj]);
    i = ai + size; j = bj + size;
    if (size) out.push(['equal', ai, i, bj, j]);
  }
  return out;
}

// ---------------------------------------------------------------- 数量表照合
function coverage(short, long) {
  if (!short.length) return 0;
  return matchingBlocks(short, long).reduce((s, x) => s + x[2], 0) / short.length;
}
function nameSim(a, b) {
  if (!a || !b) return 0;
  if (a === b) return 1;
  return 0.6 * coverage(a, b) + 0.4 * seqRatio(a, b);
}
const UNIT_GROUP = { '延m': 'm', '空m3': 'm3', '掛m2': 'm2' };
function unitState(a, b) {
  if (!a || !b) return 'unknown';
  a = UNIT_GROUP[a] || a; b = UNIT_GROUP[b] || b;
  return a === b ? 'same' : 'diff';
}
function qtyLevel(d, c) {
  if (Math.abs(d.qty - c.qty) <= 1e-9 * Math.max(1, Math.abs(d.qty))) return 'exact';
  const nd = Math.min(d.decimals, c.decimals);
  if (Math.abs(roundHalfUp(d.qty, nd) - roundHalfUp(c.qty, nd)) < 1e-9 || Math.abs(d.qty - c.qty) <= 0.5 * Math.pow(10, -nd) + 1e-9) return 'round';
  return null;
}

function matchQuantities(drawRows, calcRows, opt) {
  const results = [];
  const used = new Set();
  for (const d of drawRows) {
    const cands = [];
    calcRows.forEach((c, i) => {
      const us = unitState(d.unit, c.unit);
      if (us === 'diff') return;
      let s = nameSim(d.key, c.key) - (us === 'unknown' ? 0.05 : 0);
      if (d.isTotal !== c.isTotal) s -= 0.05;
      cands.push({ s, i, c, lvl: qtyLevel(d, c), us });
    });
    const named = cands.filter(x => x.s >= opt.nameThreshold);
    const eq = named.filter(x => x.lvl);
    let best = null, status;
    const maxBy = (arr, key) => arr.reduce((m, x) => (m === null || key(x) > key(m)) ? x : m, null);
    if (eq.length) {
      best = maxBy(eq, x => (x.lvl === 'exact' ? 10 : 0) + x.s);
      status = best.lvl === 'exact' ? Q_OK : Q_ROUND;
    } else if (named.length) {
      best = maxBy(named, x => x.s); status = Q_DIFF;
    } else {
      const same = cands.filter(x => x.lvl === 'exact' && x.us === 'same');
      if (same.length) { best = maxBy(same, x => x.s); status = Q_QTYONLY; }
      else { results.push({ d, c: null, status: Q_NONE, sim: 0, diff: null, nCand: 0, note: '' }); continue; }
    }
    used.add(best.i);
    let note = '';
    if (best.us === 'unknown') note = '単位が片方にしか無いため単位未確認';
    if (status === Q_QTYONLY && cands.filter(x => x.lvl === 'exact').length > 1) note = '同じ数量の行が複数あります';
    results.push({ d, c: best.c, status, sim: Math.max(0, best.s), diff: d.qty - best.c.qty, nCand: named.length, note });
  }
  return [results, calcRows.filter((c, i) => !used.has(i))];
}

// ---------------------------------------------------------------- 寸法照合
// 図面の数値を「計算書の単位」に直した候補
function interpretations(tok, useCm) {
  const u = tok.unit;
  if (hasOwn(LENGTH_SCALE, u)) return [[tok.value / LENGTH_SCALE[u], u !== 'm' ? `${u}→m` : 'm']];
  if (u) return [[tok.value, u]];
  const out = [[tok.value, '同値'], [tok.value / 1000, 'mm→m']];
  if (useCm) out.push([tok.value / 100, 'cm→m']);
  return out;
}

class DrawingIndex {
  constructor(tokens, opt) {
    const entries = [];
    tokens.forEach((t, i) => {
      if (t.nonDim || t.inTable) return;
      for (const [v, how] of interpretations(t, opt.useCm)) entries.push([v, i, how]);
    });
    entries.sort((p, q) => p[0] - q[0]);
    this.entries = entries;
  }
  lower(v) {
    let lo = 0, hi = this.entries.length;
    while (lo < hi) { const mid = (lo + hi) >> 1; if (this.entries[mid][0] < v) lo = mid + 1; else hi = mid; }
    return lo;
  }
  search(value, tol) {
    const out = [];
    for (let k = this.lower(value - tol); k < this.entries.length && this.entries[k][0] <= value + tol; k++) out.push(this.entries[k]);
    return out;
  }
}

function matchDims(dims, tokens, opt) {
  const idx = new DrawingIndex(tokens, opt);
  return dims.map(d => {
    const c = d.value;
    if (c === 0 || opt.excludeValues.some(x => Math.abs(c - x) < 1e-9)) return { dim: d, status: D_SKIP, hits: [], nHits: 0, note: '除外値' };
    const scale = hasOwn(LENGTH_SCALE, d.unit) ? LENGTH_SCALE[d.unit] : 1;
    const cm = c / scale;
    const eps = 1e-9 * Math.max(1, Math.abs(cm));
    let tol = eps;
    if (opt.allowRound && d.decimals >= 2) tol = Math.max(eps, 0.5 * Math.pow(10, -d.decimals) / scale);
    const found = idx.search(cm, tol).sort((p, q) => Math.abs(p[0] - cm) - Math.abs(q[0] - cm));
    const hits = [], seen = new Set();
    for (const [v, i, how] of found) {
      if (seen.has(i)) continue;
      seen.add(i);
      hits.push({ tok: tokens[i], kind: Math.abs(v - cm) <= eps ? 'exact' : 'round', how });
    }
    hits.sort((p, q) => (p.kind !== 'exact') - (q.kind !== 'exact'));
    const status = hits.some(h => h.kind === 'exact') ? D_OK : hits.length ? D_ROUND : D_NONE;
    const note = (Number.isInteger(c) && Math.abs(c) < 10) ? '1桁の整数（箇所数等）のため偶然一致の可能性あり' : '';
    return { dim: d, status, hits: hits.slice(0, opt.maxHits), nHits: hits.length, note };
  });
}
