// ============================================================ revision：改訂前後の数値差分と、計算書への影響
const CHANGED = '変更', ADDED = '追加', DELETED = '削除';
const R_FIX = '計算書に旧値（要修正）', R_CHECK = '要確認（旧値が新図面の別箇所にも有り）', R_DONE = '計算書は新値（反映済みの可能性）';
const R_UNUSED = '計算書で未使用', R_TABLE = '数量表の値（⑥参照）', R_REF = '参考（寸法以外）';
const I_FIX = '要修正', I_CHECK = '要確認';
const T_DONE = '反映済み', T_OLD = '計算書が旧数量のまま（要修正）', T_DIFF = '計算書と不一致', T_NONE = '計算書に該当なし';
const T_DEL_LEFT = '削除された行が計算書に残っている（要確認）', T_DEL_OK = '計算書にも無し';

// 新旧のページを語の一致度（Jaccard）で対応付ける
function pairPages(oldDocs, newDocs, threshold = 0.2) {
  const pageWords = (d, p) => new Set(d.pages[p - 1].flatMap(l => l.words.map(w => w.text)));
  const olds = oldDocs.flatMap(d => d.pages.map((_, i) => ({ d, p: i + 1, w: pageWords(d, i + 1) })));
  const news = newDocs.flatMap(d => d.pages.map((_, i) => ({ d, p: i + 1, w: pageWords(d, i + 1) })));
  const cands = [];
  olds.forEach((o, i) => news.forEach((n, j) => {
    if (!o.w.size || !n.w.size) return;
    let inter = 0;
    for (const x of o.w) if (n.w.has(x)) inter++;
    const s = inter / (o.w.size + n.w.size - inter);
    if (s >= threshold) cands.push([s, i, j]);
  }));
  cands.sort((a, b) => b[0] - a[0]);
  const uo = new Set(), un = new Set(), pairs = [];
  for (const [s, i, j] of cands) {
    if (uo.has(i) || un.has(j)) continue;
    uo.add(i); un.add(j);
    pairs.push({ old: olds[i], new: news[j], sim: s });
  }
  return { pairs, unOld: olds.filter((_, i) => !uo.has(i)), unNew: news.filter((_, j) => !un.has(j)) };
}

const center = b => [(b[0] + b[2]) / 2, (b[1] + b[3]) / 2];
function fit(xs, ys) {
  const n = xs.length, mx = xs.reduce((s, v) => s + v, 0) / n, my = ys.reduce((s, v) => s + v, 0) / n;
  let vx = 0, cov = 0;
  xs.forEach((x, i) => { vx += (x - mx) ** 2; cov += (x - mx) * (ys[i] - my); });
  if (vx < 1e-9) return [1, my - mx];
  const a = cov / vx;
  return [a, my - a * mx];
}

// 新旧どちらにも1回だけ出てくる数値を手掛かりに、旧→新の座標変換を推定
function estimateTransform(O, N) {
  const key = t => [t.raw, t.unit, t.context].join('\u0001');
  const co = new Map(), cn = new Map();
  O.forEach(t => co.set(key(t), (co.get(key(t)) || 0) + 1));
  N.forEach(t => cn.set(key(t), (cn.get(key(t)) || 0) + 1));
  const uniqNew = new Map(N.filter(t => cn.get(key(t)) === 1).map(t => [key(t), t]));
  let pairs = O.filter(o => co.get(key(o)) === 1 && uniqNew.has(key(o)))
               .map(o => [center(o.loc.bbox), center(uniqNew.get(key(o)).loc.bbox)]);
  const ident = [1, 0, 1, 0];
  if (pairs.length < 3) return [ident, pairs.length];
  let ax = 1, bx = 0, ay = 1, by = 0;
  for (let it = 0; it < 3; it++) {
    [ax, bx] = fit(pairs.map(p => p[0][0]), pairs.map(p => p[1][0]));
    [ay, by] = fit(pairs.map(p => p[0][1]), pairs.map(p => p[1][1]));
    const res = pairs.map(p => Math.abs(ax * p[0][0] + bx - p[1][0]) + Math.abs(ay * p[0][1] + by - p[1][1]));
    const med = [...res].sort((a, b) => a - b)[Math.floor(res.length / 2)];
    const keep = pairs.filter((p, i) => res[i] <= Math.max(3 * med, 3));
    if (keep.length === pairs.length || keep.length < 3) break;
    pairs = keep;
  }
  if (!(ax > 0.5 && ax < 2 && ay > 0.5 && ay < 2)) return [ident, 0];
  return [[ax, bx, ay, by], pairs.length];
}

const sameTok = (o, n) => Math.abs(o.value - n.value) < 1e-9 && o.unit === n.unit;

function diffSpatial(O, N) {
  const [[ax, bx, ay, by], nAnchor] = estimateTransform(O, N);
  const moved = b => {
    const x0 = ax * b[0] + bx, y0 = ay * b[1] + by, x1 = ax * b[2] + bx, y1 = ay * b[3] + by;
    return [Math.min(x0, x1), Math.min(y0, y1), Math.max(x0, x1), Math.max(y0, y1)];
  };
  const near = (o, ob, n) => {
    const b = o.loc.bbox;
    const h = Math.min(b[3] - b[1], b[2] - b[0], 30) || 5;
    const pad = 0.4 * Math.max(h, 3);
    const nb = n.loc.bbox;
    return !(nb[2] < ob[0] - pad || nb[0] > ob[2] + pad || nb[3] < ob[1] - pad || nb[1] > ob[3] + pad);
  };
  const dist = (ob, n) => { const a = center(ob), b = center(n.loc.bbox); return (a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2; };
  const mb = new Map(O.map(o => [o, moved(o.loc.bbox)]));
  const free = new Set(N.map((_, j) => j));
  const pick = (o, pred) => {
    let best = null, bd = Infinity;
    for (const j of free) { if (pred(N[j])) { const dd = dist(mb.get(o), N[j]); if (dd < bd) { bd = dd; best = j; } } }
    return best;
  };
  // 1) 同じ値が同じ位置 → 変更なし
  const rest = [];
  for (const o of O) { const j = pick(o, n => sameTok(o, n) && near(o, mb.get(o), n)); if (j !== null) free.delete(j); else rest.push(o); }
  // 2) 同じ値が別の位置に移っただけ → 変更なし
  const rest2 = [];
  for (const o of rest) { const j = pick(o, n => sameTok(o, n)); if (j !== null) free.delete(j); else rest2.push(o); }
  // 3) 同じ位置に別の値 → 変更
  const out = [];
  for (const o of rest2) {
    const j = pick(o, n => near(o, mb.get(o), n));
    if (j !== null) { free.delete(j); out.push({ kind: CHANGED, old: o, new: N[j] }); }
    else out.push({ kind: DELETED, old: o, new: null });
  }
  for (const j of [...free].sort((a, b) => a - b)) out.push({ kind: ADDED, old: null, new: N[j] });
  const info = `位置で比較（補正 x${ax.toFixed(3)}${bx >= 0 ? '+' : ''}${bx.toFixed(1)}, y${ay.toFixed(3)}${by >= 0 ? '+' : ''}${by.toFixed(1)}／基準点${nAnchor}）`;
  return [out, info];
}

function diffSequence(O, N) {
  const out = [];
  for (const [op, i1, i2, j1, j2] of opcodes(O, N, sameTok)) {
    if (op === 'equal') continue;
    const k = op === 'replace' ? Math.min(i2 - i1, j2 - j1) : 0;
    for (let d = 0; d < k; d++) out.push({ kind: CHANGED, old: O[i1 + d], new: N[j1 + d] });
    for (let i = i1 + k; i < i2; i++) out.push({ kind: DELETED, old: O[i], new: null });
    for (let j = j1 + k; j < j2; j++) out.push({ kind: ADDED, old: null, new: N[j] });
  }
  return [out, '並び順で比較（位置情報なし）'];
}

const orderKey = t => { const b = t.loc.bbox; return [t.loc.page || 0, t.loc.line || 0, b ? b[1] : 0, b ? b[0] : 0]; };
const cmpKey = (a, b) => { const ka = orderKey(a), kb = orderKey(b); for (let i = 0; i < 4; i++) if (ka[i] !== kb[i]) return ka[i] - kb[i]; return 0; };
const isDimTok = t => t && !t.nonDim && !t.inTable;

// 旧値⇒新値の変化を、計算書の単位に換算した修正候補
function suggest(dim, hit, newTok, opt) {
  if (!newTok || hit.tok.value === 0) return '';
  const it = interpretations(hit.tok, opt.useCm).find(([, how]) => how === hit.how);
  if (!it) return '';
  const sv = newTok.value * (it[0] / hit.tok.value);
  return sv.toFixed(Math.max(dim.decimals, Math.min(4, decimalsOfFloat(sv))));
}

function analyzeRevision(olds, news, calcDims, dimResults, qtyResults, calcRows, opt, log) {
  // olds / news: [{doc, ex}]
  const res = { changes: [], impacts: [], tableChanges: [], pagePairs: [], notes: [] };
  const exOf = new Map([...olds, ...news].map(x => [x.doc, x.ex]));
  const { pairs, unOld, unNew } = pairPages(olds.map(x => x.doc), news.map(x => x.doc));
  res.pairs = pairs.map(pr => ({ oldDoc: pr.old.d, oldPage: pr.old.p, newDoc: pr.new.d, newPage: pr.new.p, sim: pr.sim }));
  res.unOld = unOld; res.unNew = unNew;
  const hasText = u => u.d.pages[u.p - 1] && u.d.pages[u.p - 1].length;
  for (const u of unOld.filter(hasText)) res.notes.push(`改訂前 ${u.d.name} p.${u.p}：対応する新図面のページが見つかりません（削除されたページ？）`);
  for (const u of unNew.filter(hasText)) res.notes.push(`新図面 ${u.d.name} p.${u.p}：対応する改訂前のページが見つかりません（追加されたページ？）`);
  for (const pr of pairs) {
    const O = exOf.get(pr.old.d).numbers.filter(t => t.loc.page === pr.old.p).sort(cmpKey);
    const N = exOf.get(pr.new.d).numbers.filter(t => t.loc.page === pr.new.p).sort(cmpKey);
    const [ch, info] = (pr.old.d.kind === 'pdf' && pr.new.d.kind === 'pdf') ? diffSpatial(O, N) : diffSequence(O, N);
    ch.forEach(c => { c.status = ''; c.calcOld = []; c.calcNew = []; });
    res.changes.push(...ch);
    res.pagePairs.push({ old: `${pr.old.d.name} p.${pr.old.p}`, new: `${pr.new.d.name} p.${pr.new.p}`, sim: pr.sim, info, n: ch.length });
    log(`  ${pr.old.d.name} p.${pr.old.p} ⇔ ${pr.new.d.name} p.${pr.new.p}：数値の差分 ${ch.length} 件`);
  }

  // ---- 計算書への影響
  const oldChanged = res.changes.filter(c => (c.kind === CHANGED || c.kind === DELETED) && isDimTok(c.old)).map(c => c.old);
  const newChanged = res.changes.filter(c => (c.kind === CHANGED || c.kind === ADDED) && isDimTok(c.new)).map(c => c.new);
  const chOfOld = new Map(res.changes.filter(c => c.old).map(c => [c.old, c]));
  const chOfNew = new Map(res.changes.filter(c => c.new).map(c => [c.new, c]));
  const byDim = new Map(dimResults.map(r => [r.dim, r]));
  for (const r of matchDims(calcDims, oldChanged, opt)) {
    if (!r.hits.length) continue;
    const cur = byDim.get(r.dim);
    const still = cur && (cur.status === D_OK || cur.status === D_ROUND);
    const h = r.hits[0], ch = chOfOld.get(h.tok);
    for (const hh of r.hits) chOfOld.get(hh.tok).calcOld.push(r.dim);
    res.impacts.push({ dim: r.dim, change: ch, status: still ? I_CHECK : I_FIX,
                       suggestion: ch.kind === CHANGED ? suggest(r.dim, h, ch.new, opt) : '' });
  }
  for (const r of matchDims(calcDims, newChanged, opt)) for (const hh of r.hits) chOfNew.get(hh.tok).calcNew.push(r.dim);
  const fixDims = new Set(res.impacts.filter(i => i.status === I_FIX).map(i => i.dim));
  for (const c of res.changes) {
    const tok = c.old || c.new;
    if (tok.inTable || (c.new && c.new.inTable)) c.status = R_TABLE;
    else if (tok.nonDim && (!c.new || c.new.nonDim)) c.status = R_REF;
    else if (c.calcOld.length) c.status = c.calcOld.some(d => fixDims.has(d)) ? R_FIX : R_CHECK;
    else if (c.calcNew.length) c.status = R_DONE;
    else c.status = R_UNUSED;
  }

  // ---- 数量表の変更
  const oldRows = olds.flatMap(x => x.ex.qtyRows), newRows = news.flatMap(x => x.ex.qtyRows);
  const calcOfNew = new Map(qtyResults.map(m => [m.d, m.c]));
  const [oldVsCalc] = matchQuantities(oldRows, calcRows, opt);
  const calcOfOld = new Map(oldVsCalc.map(m => [m.d, m.status !== Q_NONE ? m.c : null]));
  const usedNew = new Set();
  for (const o of oldRows) {
    let best = null;
    newRows.forEach((n, j) => {
      if (usedNew.has(j) || unitState(o.unit, n.unit) === 'diff') return;
      const s = nameSim(o.key, n.key);
      if (s >= 0.85 && (!best || s > best[0])) best = [s, j];
    });
    if (!best) {
      const c = calcOfOld.get(o) || null;
      res.tableChanges.push({ kind: DELETED, old: o, new: null, calc: c, status: (c && qtyLevel(o, c)) ? T_DEL_LEFT : T_DEL_OK });
      continue;
    }
    usedNew.add(best[1]);
    const n = newRows[best[1]];
    if (qtyLevel(o, n) === 'exact') continue;
    const c = calcOfNew.get(n) || null;
    const st = !c ? T_NONE : qtyLevel(n, c) ? T_DONE : qtyLevel(o, c) ? T_OLD : T_DIFF;
    res.tableChanges.push({ kind: CHANGED, old: o, new: n, calc: c, status: st });
  }
  newRows.forEach((n, j) => {
    if (usedNew.has(j)) return;
    const c = calcOfNew.get(n) || null;
    res.tableChanges.push({ kind: ADDED, old: null, new: n, calc: c, status: !c ? T_NONE : qtyLevel(n, c) ? T_DONE : T_DIFF });
  });
  return res;
}
