// ============================================================ matcher：①数量表照合 ②寸法照合

const Q_OK = '一致', Q_ROUND = '一致(端数処理)', Q_SUM = '一致(合算)';
const Q_OVER = '数量不一致(計算書が多い)', Q_UNDER = '数量不一致(計算書が少ない)', Q_DIFF = Q_OVER;
const Q_SPEC = '規格違い', Q_QTYONLY = '名称要確認(数量のみ一致)', Q_NONE = '未計上(計算書に無い)';
// 計算書の側から見た判定
const C_EXTRA = '余計上(図面に無い)', C_EXTRA_Q = '余計上の可能性', C_DUP = '重複計上の可能性';
const C_NOTRANS = '総括表に未転記', C_TRANS = '総括表と計算の不一致';
const isQtyDiff = st => st === Q_OVER || st === Q_UNDER;
const D_OK = '一致', D_ROUND = '丸め一致', D_NONE = '図面に見当たらない', D_SKIP = '対象外';

const defaultOptions = () => ({
  nameThreshold: 0.6, useCm: false, allowRound: true,
  excludeValues: [3.14, 3.1416, 3.14159], includeHidden: false, maxHits: 30, synonyms: DEFAULT_SYNONYMS,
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

const qtyEq = (a, b, nd) => Math.abs(a - b) <= 0.5 * Math.pow(10, -nd) + 1e-9;

// 合計が target になる組み合わせ（2行以上）。行数の多い方を優先
function sumCombo(target, items, nd) {
  const n = Math.min(items.length, 12);
  let best = null;
  for (let mask = 3; mask < (1 << n); mask++) {
    if ((mask & (mask - 1)) === 0) continue;
    let s = 0;
    const pick = [];
    for (let i = 0; i < n; i++) if (mask & (1 << i)) { s += items[i].qty; pick.push(items[i]); }
    if (qtyEq(target, s, nd) && (!best || pick.length > best.length)) best = pick;
  }
  return best;
}

// ①数量表照合。図面の各行を計算書の行と対応付け、計算書側の余計上・重複・転記漏れも判定する。
// 戻り値 [図面側の結果[], 計算書側の結果[]]
function matchQuantities(drawRows, calcRows, opt) {
  const ctx = opt.nameCtx || (opt.nameCtx = new NameContext(opt.synonyms ?? DEFAULT_SYNONYMS));
  const th = opt.nameThreshold;
  const D = drawRows.filter(d => !d.isTotal), C = calcRows.filter(c => !c.isTotal);
  const tierRank = c => c.tier === 'final' ? 0 : c.tier === 'unknown' ? 1 : 2;
  const cand = [];
  for (const d of D) for (const c of C) {
    const us = unitState(d.unit, c.unit);
    if (us === 'diff') continue;
    const nm = nameMatch(d, c, ctx);
    if (nm.nameScore < 0.35) continue;
    cand.push({ d, c, us, nm, s: nm.score - (us === 'unknown' ? 0.05 : 0), lvl: qtyLevel(d, c) });
  }
  const res = new Map(), usedC = new Set();
  // 同じ数量を表す行（総括表 ⇔ 計算書の行）はまとめて「使用済み」にする
  const down = (x, acc) => { if (acc.has(x)) return; acc.add(x); (x.refs || []).forEach(y => down(y, acc)); };
  const tops = (x, acc, seen = new Set()) => { if (seen.has(x)) return; seen.add(x); if (!(x.refBy || []).length) acc.add(x); else x.refBy.forEach(y => tops(y, acc, seen)); };
  const cover = c => { const t = new Set(); tops(c, t); const all = new Set(); t.forEach(x => down(x, all)); down(c, all); all.forEach(x => usedC.add(x)); };
  const free = c => !usedC.has(c);
  // 計算書の途中の行と対応したときは、それを参照している総括の行を表に出す（根拠は総括→計算書の順にたどれる）
  const shown = c => {
    if (c.tier !== 'detail') return c;
    const t = new Set(); tops(c, t);
    const f = [...t].filter(y => y.tier === 'final' && Math.abs(y.qty - c.qty) < 1e-9);
    return f.length === 1 ? f[0] : c;
  };
  const put = (d, cs0, status, x, extra = {}) => {
    const cs = cs0.map(shown);
    const total = cs.reduce((a, c) => a + c.qty, 0);
    res.set(d, Object.assign({ d, c: cs[0] || null, cs, status, sim: x ? x.nm.nameScore : 0, reasons: x ? [...x.nm.reasons] : [],
      specDiff: x ? x.nm.specDiff : [], diff: cs.length ? d.qty - total : null, ratio: cs.length && d.qty ? (total - d.qty) / Math.abs(d.qty) : null }, extra));
    cs0.forEach(cover);
  };
  const byPref = (a, b) => ((b.lvl === 'exact') - (a.lvl === 'exact')) || (tierRank(a.c) - tierRank(b.c)) || (b.s - a.s);
  // 1) 名称と数量が合う 1対1
  for (const x of cand.filter(x => x.lvl && !x.nm.specDiff.length && x.s >= th).sort(byPref)) {
    if (res.has(x.d) || !free(x.c)) continue;
    put(x.d, [x.c], x.lvl === 'exact' ? Q_OK : Q_ROUND, x);
  }
  // 2) 合算：計算書の複数行の合計 = 図面の1行
  for (const d of D) {
    if (res.has(d)) continue;
    const xs = cand.filter(x => x.d === d && free(x.c) && x.s >= th && !x.nm.specDiff.length && x.us === 'same' && x.c.tier !== 'detail');
    const pick = xs.length >= 2 ? sumCombo(d.qty, xs.map(x => x.c), Math.min(d.decimals, ...xs.map(x => x.c.decimals))) : null;
    if (pick) {
      const x = xs.find(y => y.c === pick[0]);
      put(d, pick, Q_SUM, x, { reasons: [...x.nm.reasons, `計算書の ${pick.length} 行の合計（${pick.map(c => fmtNum(c.qty, c.decimals)).join(' + ')}）が図面の数量と一致`] });
    }
  }
  //    図面の複数行の合計 = 計算書の1行（数量表が区間・図面ごとに分かれている場合）
  for (const c of C) {
    if (!free(c) || c.tier === 'detail') continue;
    const xs = cand.filter(x => x.c === c && !res.has(x.d) && x.s >= th && !x.nm.specDiff.length && x.us === 'same');
    const pick = xs.length >= 2 ? sumCombo(c.qty, xs.map(x => x.d), Math.min(c.decimals, ...xs.map(x => x.d.decimals))) : null;
    if (pick) {
      const note = `図面の ${pick.length} 行（${pick.map(d => `${d.loc.file} ${d.loc.where()} ${d.qtyRaw}`).join(' + ')}）の合計が計算書の数量と一致`;
      for (const d of pick) { const x = xs.find(y => y.d === d); put(d, [c], Q_SUM, x, { reasons: [...x.nm.reasons, note], group: pick, diff: 0, ratio: 0 }); }
    }
  }
  // 3) 名称・規格は合うが数量が違う
  for (const x of cand.filter(x => x.s >= th && !x.nm.specDiff.length).sort((a, b) => (b.s - a.s) || (tierRank(a.c) - tierRank(b.c)))) {
    if (res.has(x.d) || !free(x.c)) continue;
    put(x.d, [x.c], x.c.qty > x.d.qty ? Q_OVER : Q_UNDER, x);
  }
  // 4) 規格だけ違う（名称は一致）
  for (const x of cand.filter(x => x.nm.specDiff.length && x.nm.nameScore >= 0.8 && x.us === 'same').sort((a, b) => b.nm.nameScore - a.nm.nameScore)) {
    if (res.has(x.d) || !free(x.c)) continue;
    put(x.d, [x.c], Q_SPEC, x, { reasons: [...x.nm.reasons, ...x.nm.specDiff] });
  }
  // 5) 名称は違うが、単位と数量が同じ行がある
  for (const d of D) {
    if (res.has(d)) continue;
    const cs = C.filter(c => free(c) && unitState(d.unit, c.unit) === 'same' && qtyLevel(d, c) === 'exact');
    if (cs.length) {
      const c = cs.sort((a, b) => tierRank(a) - tierRank(b))[0];
      put(d, [c], Q_QTYONLY, null, { reasons: [`名称は違うが単位と数量が同じ（候補 ${cs.length} 行）`], sim: nameMatch(d, c, ctx).nameScore });
    }
  }
  // 6) 残り：未計上
  for (const d of D) {
    if (!res.has(d)) res.set(d, { d, c: null, cs: [], status: Q_NONE, sim: 0, reasons: ['計算書に、名称と単位が対応する行が見つからない'], specDiff: [], diff: null, ratio: null });
  }

  // ---- 計算書の側
  const calcSide = [];
  const keyOf = c => canonKey(c, ctx);
  const finals = C.filter(c => c.tier !== 'detail');
  for (const c of finals) {
    if (usedC.has(c)) continue;
    const twin = finals.find(o => o !== c && keyOf(o) === keyOf(c) && o.unit === c.unit && Math.abs(o.qty - c.qty) < 1e-9);
    if (twin) calcSide.push({ c, status: C_DUP, twin, reasons: [`同じ項目・同じ数量の行が ${twin.loc.label()} にもある`] });
    else calcSide.push({ c, status: c.tier === 'final' ? C_EXTRA : C_EXTRA_Q,
      reasons: [c.tier === 'final' ? '総括の数量だが、図面の数量表に対応する行が無い' : '図面の数量表に対応する行が無い（計算書の構造が分からないため、途中の計算の行の可能性あり）'] });
  }
  // 総括表がある計算書：計算したのに総括表に載っていない行、総括表の手入力値と計算の食い違い
  const docs = [...new Set(C.map(c => c.loc.doc))];
  for (const doc of docs) {
    if (!doc.calcStructure || !doc.calcStructure.hasSummary) continue;
    const rows = C.filter(c => c.loc.doc === doc);
    for (const c of rows.filter(c => c.tier === 'detail')) {
      const t = new Set();
      tops(c, t);
      if ([...t].some(x => x.tier === 'final')) continue;
      const sameName = rows.find(f => f.tier === 'final' && keyOf(f) === keyOf(c) && f.unit === c.unit);
      if (sameName) {
        if (!qtyLevel(c, sameName)) calcSide.push({ c, status: C_TRANS, twin: sameName, reasons: [`総括表 ${sameName.loc.where()} は ${fmtNum(sameName.qty, sameName.decimals)}（手入力）、計算は ${fmtNum(c.qty, c.decimals)}`] });
      } else calcSide.push({ c, status: C_NOTRANS, reasons: ['計算書のシートで計算しているが、総括表に載っていない'] });
    }
  }
  return [D.map(d => res.get(d)), calcSide];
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
