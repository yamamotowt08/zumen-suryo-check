// ============================================================ issues：指摘一覧（不整合ごとの根拠と原因の候補）
const SEV_LABEL = { 3: '重要', 2: '要確認', 1: '参考' };

// ---------------------------------------------------------------- 根拠
function rowText(q) {
  if (q.rowCells && q.rowCells.length) return q.rowCells.map(([l, t]) => (l ? `${l}：` : '') + t).join('　');
  return `${q.name}　${q.qtyRaw} ${q.unit}`;
}
function evDrawing(d, note = '') {
  return { side: '図面', doc: d.loc.doc, loc: d.loc, box: d.rowBox || d.loc.bbox, label: `${d.loc.file}　${d.loc.where()}　数量表`,
           text: rowText(d), note };
}
// 計算書の行の根拠：行の内容と、総括表 → 計算書 → 計算式 のたどり
function traceChain(c, depth = 0, seen = new Set()) {
  if (!c || seen.has(c) || depth > 3) return [];
  seen.add(c);
  const lines = [];
  const pad = '　'.repeat(depth);
  const at = c.xcell ? `${c.sheet}!${c.xcell.coord}` : c.loc.where();
  if (c.xcell && c.xcell.formula) lines.push(`${pad}${at}（${c.name}）= ${c.xcell.formula.replace(/^=/, '')} → ${fmtNum(c.qty, c.decimals)}`);
  else lines.push(`${pad}${at}（${c.name}）= ${c.qtyRaw}${c.xcell ? '（手入力）' : ''}`);
  if (c.formulaText) lines.push(`${pad}　計算式 ${c.formulaLoc ? c.formulaLoc.where() : ''}：${c.formulaText}`);
  for (const r of c.refs || []) lines.push(...traceChain(r, depth + 1, seen));
  return lines;
}
function evCalc(c, note = '') {
  return { side: '計算書', doc: c.loc.doc, loc: c.loc, box: c.rowBox || c.loc.bbox, label: `${c.loc.file}　${c.loc.where()}`,
           cells: c.rowCells || [], text: rowText(c), chain: traceChain(c), note };
}
const chainRows = (c, acc = new Set()) => { if (!c || acc.has(c)) return acc; acc.add(c); (c.refs || []).forEach(r => chainRows(r, acc)); return acc; };
// セル（PDF は文字の範囲）を表すキー。PDF でページだけで比べると、同じページの別の行まで同じセルとみなしてしまう
const cellKey = l => l ? `${l.doc.id}|${l.sheet || ''}|${l.cell || ''}|${l.page || ''}|${l.bbox ? l.bbox.map(v => v.toFixed(1)).join(',') : ''}` : '';

// ---------------------------------------------------------------- 原因の候補
// 図面の中で計算書の値に近い寸法（mm→m 等の換算込み）
function nearestDrawingValues(R, v, k = 3) {
  const out = [];
  for (const t of R.tokens) {
    if (t.nonDim || t.inTable) continue;
    for (const [iv, how] of interpretations(t, R.opt.useCm)) {
      if (!v || !iv) continue;
      const rel = Math.abs(iv - v) / Math.abs(v);
      if (rel > 0 && rel <= 0.5) out.push({ tok: t, iv, how, rel });
    }
  }
  out.sort((a, b) => a.rel - b.rel);
  const seen = new Set(), res = [];
  for (const x of out) { const key = x.iv.toFixed(6); if (seen.has(key)) continue; seen.add(key); res.push(x); if (res.length >= k) break; }
  return res;
}
const nearLabel = x => `${x.tok.raw}${x.how === 'mm→m' ? `（=${fmtNum(x.iv)}m）` : ''}（${x.tok.loc.where()}「${x.tok.context}」）`;

// 計算式の見当たらない寸法を図面の近い値に置き換えると、図面の数量になるか
function trySubstitution(R, c, d, missingDims) {
  const rows = [...chainRows(c)].filter(r => r.formulaText);
  for (const r of rows) {
    const forms = findFormulas(r.formulaText);
    for (const f of forms) {
      for (const n of f.numbers.filter(n => n.role === 'dim')) {
        if (!missingDims.some(m => Math.abs(m.value - n.value) < 1e-9)) continue;
        for (const cand of nearestDrawingValues(R, n.value, 4)) {
          const rep = fmtNum(cand.iv, n.decimals);
          const txt = r.formulaText.slice(0, n.start) + rep + r.formulaText.slice(n.end);
          const f2 = findFormulas(txt).find(x => x.start === f.start);
          if (!f2 || f2.value === null) continue;
          // 総括表が計算書の値をそのまま参照している場合は、この行の値＝最終の数量
          const val = roundHalfUp(f2.value, d.decimals);
          if (qtyEq(val, d.qty, d.decimals)) {
            return `計算式（${r.formulaLoc ? r.formulaLoc.where() : r.loc.where()}）の ${n.raw} を図面の ${rep}（${cand.tok.raw}、${cand.tok.loc.where()}）にすると ${fmtNum(f2.value)} となり、図面の数量 ${d.qtyRaw} と一致します`;
          }
        }
      }
    }
  }
  return null;
}

// ---------------------------------------------------------------- 指摘をまとめる
function buildIssues(R) {
  const out = [];
  const add = o => out.push(Object.assign({ sev: 2, ev: [], causes: [], hints: [] }, o));
  // 計算書の行（セル）→ その行の計算式の寸法の照合結果
  const dimsByCell = new Map();
  for (const m of R.dimResults) {
    for (const l of [m.dim.formulaCell, m.dim.loc]) {
      const k = cellKey(l);
      if (!k) continue;
      if (!dimsByCell.has(k)) dimsByCell.set(k, []);
      if (!dimsByCell.get(k).includes(m)) dimsByCell.get(k).push(m);
    }
  }
  const dimsOfChain = c => {
    const res = new Set();
    for (const r of chainRows(c)) for (const l of [r.formulaLoc, r.loc]) for (const m of dimsByCell.get(cellKey(l)) || []) res.add(m);
    return [...res];
  };
  const checksOfChain = c => { const ks = new Set([...chainRows(c)].map(r => cellKey(r.loc))); return R.checks.filter(k => k.ok === false && ks.has(cellKey(k.loc))); };
  const explainedDims = new Set(), explainedChecks = new Set();
  // 改訂で変わった寸法は「改訂未反映」で説明する
  if (R.rev) { const revDims = new Set(R.rev.impacts.map(i => i.dim)); R.dimResults.forEach(m => { if (revDims.has(m.dim)) explainedDims.add(m); }); }
  const tchgByNew = new Map((R.rev ? R.rev.tableChanges : []).filter(t => t.new).map(t => [t.new, t]));

  // ---- ① 数量表照合
  for (const m of R.qtyResults) {
    const d = m.d, c = m.c;
    if ([Q_OK, Q_ROUND, Q_SUM].includes(m.status)) continue;
    if (isQtyDiff(m.status)) {
      const more = m.status === Q_OVER;
      const pct = m.ratio !== null ? `${more ? '+' : ''}${(m.ratio * 100).toFixed(1)}%` : '';
      const issue = { sev: 3, cat: more ? '過大計上' : '過小計上', title: `${d.name}：計算書が図面より ${fmtNum(Math.abs(m.diff))} ${d.unit} ${more ? '多い' : '少ない'}（${pct}）`,
        ev: [evDrawing(d, `図面の数量 ${d.qtyRaw} ${d.unit}`), evCalc(c, `計算書の数量 ${fmtNum(c.qty, c.decimals)} ${c.unit}`)], causes: [], hints: [...m.reasons], focus: d.loc };
      for (const k of checksOfChain(c)) {
        explainedChecks.add(k);
        const ok = k.calcValue !== null && qtyEq(roundHalfUp(k.calcValue, d.decimals), d.qty, d.decimals);
        issue.causes.push(`計算式（${k.formulaLoc ? k.formulaLoc.where() : ''}）${k.formula} の値は ${fmtNum(k.calcValue)} だが、数量欄（${k.loc.where()}）は ${fmtNum(k.stated, k.statedDecimals)}（入力・転記ミスの可能性）` + (ok ? '。計算式どおりなら図面の数量と一致します' : ''));
      }
      const miss = dimsOfChain(c).filter(x => x.status === D_NONE);
      const sub = trySubstitution(R, c, d, miss.map(x => x.dim));
      if (sub) issue.causes.unshift(sub);
      for (const x of miss) {
        explainedDims.add(x);
        const near = nearestDrawingValues(R, x.dim.value, 2);
        issue.causes.push(`計算式の ${x.dim.raw}（${x.dim.loc.where()}）が図面に見当たらない` + (near.length ? `。図面の近い値：${near.map(nearLabel).join('、')}` : ''));
      }
      const tc = tchgByNew.get(d);
      if (tc && tc.status === T_OLD) issue.causes.unshift(`図面の改訂で数量表が ${tc.old.qtyRaw} → ${tc.new.qtyRaw} に変わったが、計算書は改訂前の数量のまま`);
      if (!issue.causes.length) issue.causes.push('計算式・寸法の照合では原因を特定できませんでした。図面の数量表の算出根拠と計算書の計算式を見比べてください');
      add(issue);
    } else if (m.status === Q_NONE) {
      const issue = { sev: 3, cat: '未計上', title: `${d.name}（${d.qtyRaw} ${d.unit}）が計算書に無い`, ev: [evDrawing(d)], causes: [], focus: d.loc };
      // 単位違い・規格違いの似た行、総括表に転記されていない計算
      const ctx = R.opt.nameCtx;
      const near = R.calcRows.map(c2 => ({ c2, nm: nameMatch(d, c2, ctx) })).filter(x => x.nm.nameScore >= 0.8).sort((a, b) => b.nm.nameScore - a.nm.nameScore);
      for (const x of near.slice(0, 2)) {
        const why = unitState(d.unit, x.c2.unit) === 'diff' ? `単位が違う（図面 ${d.unit} ⇔ 計算書 ${x.c2.unit}）` : x.nm.specDiff.join('・') || '別の行と対応済み';
        issue.causes.push(`名称が近い行が計算書 ${x.c2.loc.label()}「${x.c2.name} ${fmtNum(x.c2.qty, x.c2.decimals)} ${x.c2.unit}」にある：${why}`);
        issue.ev.push(evCalc(x.c2, '名称が近い行'));
      }
      if (!issue.causes.length) issue.causes.push('計算書に、名称・単位が対応する行がありません。計上漏れか、別の名称で計上していないか確認してください');
      add(issue);
    } else if (m.status === Q_SPEC) {
      add({ sev: 3, cat: '規格違い', title: `${d.name}：図面と計算書で規格が違う`, ev: [evDrawing(d), evCalc(c)], causes: [...m.specDiff], hints: [...m.reasons], focus: d.loc });
    } else if (m.status === Q_QTYONLY) {
      add({ sev: 2, cat: '名称要確認', title: `${d.name}：数量・単位は同じだが名称が違う`, ev: [evDrawing(d), evCalc(c)],
            causes: [`計算書では「${c.name}」。同じ項目なら名称の表記をそろえるか、詳細設定の表記ゆれ辞書に追加してください`], focus: d.loc });
    }
  }
  // ---- 計算書の側
  for (const x of R.calcSide) {
    const c = x.c;
    if (x.status === C_EXTRA || x.status === C_EXTRA_Q) {
      const issue = { sev: x.status === C_EXTRA ? 3 : 2, cat: '余計上', title: `${c.name}（${fmtNum(c.qty, c.decimals)} ${c.unit}）が図面の数量表に無い`,
        ev: [evCalc(c)], causes: [...x.reasons], focus: c.loc };
      const ctx = R.opt.nameCtx;
      const near = R.drawRows.map(d2 => ({ d2, nm: nameMatch(d2, c, ctx) })).filter(y => y.nm.nameScore >= 0.8).sort((a, b) => b.nm.nameScore - a.nm.nameScore);
      for (const y of near.slice(0, 2)) {
        issue.causes.push(`名称が近い行が図面 ${y.d2.loc.label()}「${y.d2.name} ${y.d2.qtyRaw} ${y.d2.unit}」にある` + (unitState(y.d2.unit, c.unit) === 'diff' ? `（単位が違う：${y.d2.unit} ⇔ ${c.unit}）` : ''));
        issue.ev.push(evDrawing(y.d2, '名称が近い行'));
      }
      issue.causes.push('図面に記載の無い項目です。別の図面に記載があるか、計上が不要でないか確認してください');
      add(issue);
    } else if (x.status === C_DUP) {
      add({ sev: 3, cat: '重複計上', title: `${c.name}（${fmtNum(c.qty, c.decimals)} ${c.unit}）が計算書に二重に載っている可能性`,
            ev: [evCalc(c), evCalc(x.twin, '同じ項目・数量の行')], causes: [...x.reasons], focus: c.loc });
    } else if (x.status === C_NOTRANS) {
      add({ sev: 2, cat: '総括表に未転記', title: `${c.name}（${fmtNum(c.qty, c.decimals)} ${c.unit}）を計算しているが総括表に無い`, ev: [evCalc(c)], causes: [...x.reasons], focus: c.loc });
    } else if (x.status === C_TRANS) {
      add({ sev: 3, cat: '転記ミス', title: `${c.name}：総括表と計算書の数量が違う`, ev: [evCalc(x.twin, '総括表'), evCalc(c, '計算書')], causes: [...x.reasons], focus: c.loc });
    }
  }
  // ---- ③ 検算（数量の指摘で説明済みのものを除く）
  for (const k of R.checks) {
    if (k.ok !== false || explainedChecks.has(k)) continue;
    const c = R.calcRows.find(q => cellKey(q.loc) === cellKey(k.loc));
    add({ sev: 3, cat: '検算NG', title: `${k.rowName}：計算式の値 ${fmtNum(k.calcValue)} と数量欄 ${fmtNum(k.stated, k.statedDecimals)} が合わない`,
          ev: c ? [evCalc(c)] : [], causes: [`計算式 ${k.formula}（${k.formulaLoc ? k.formulaLoc.where() : ''}）を計算し直すと ${fmtNum(k.calcValue)}`], focus: k.loc });
  }
  // ---- ② 寸法（行ごとにまとめる。数量の指摘で説明済みのものを除く）
  const byRow = new Map();
  for (const m of R.dimResults) {
    if (m.status !== D_NONE || explainedDims.has(m)) continue;
    const k = cellKey(m.dim.formulaCell || m.dim.loc);
    if (!byRow.has(k)) byRow.set(k, []);
    byRow.get(k).push(m);
  }
  for (const ms of byRow.values()) {
    const d0 = ms[0].dim;
    const c = R.calcRows.find(q => [q.formulaLoc, q.loc].some(l => cellKey(l) === cellKey(d0.formulaCell || d0.loc)));
    const small = ms.every(m => Number.isInteger(m.dim.value) && Math.abs(m.dim.value) < 10);
    add({ sev: small ? 1 : 2, cat: '寸法が図面に無い', title: `${d0.rowName || d0.loc.where()}：計算式の ${ms.map(m => m.dim.raw).join('・')} が図面に見当たらない`,
          ev: c ? [evCalc(c)] : [{ side: '計算書', doc: d0.loc.doc, loc: d0.loc, box: d0.loc.bbox, label: d0.loc.label(), text: d0.formula }],
          causes: ms.map(m => { const n = nearestDrawingValues(R, m.dim.value, 2); return `${m.dim.raw}：` + (n.length ? `図面の近い値 ${n.map(nearLabel).join('、')}` : '近い値も見当たらない（計算で求めた値・定数の可能性）'); }),
          focus: d0.loc });
  }
  // ---- 改訂（変更ごとにまとめる）
  if (R.rev) {
    const byChange = new Map();
    for (const im of R.rev.impacts) { if (!byChange.has(im.change)) byChange.set(im.change, []); byChange.get(im.change).push(im); }
    for (const [ch, ims] of byChange) {
      const fix = ims.filter(i => i.status === I_FIX);
      const list = fix.length ? fix : ims;
      const ev = [];
      if (ch.new) ev.push({ side: '新図面', doc: ch.new.loc.doc, loc: ch.new.loc, box: ch.new.loc.bbox, label: `${ch.new.loc.file}　${ch.new.loc.where()}`, text: `「${ch.new.context}」` });
      if (ch.old) ev.push({ side: '改訂前', doc: ch.old.loc.doc, loc: ch.old.loc, box: ch.old.loc.bbox, label: `${ch.old.loc.file}　${ch.old.loc.where()}`, text: `「${ch.old.context}」` });
      for (const im of list.slice(0, 6)) {
        const c = R.calcRows.find(q => [q.formulaLoc, q.loc].some(l => cellKey(l) === cellKey(im.dim.formulaCell || im.dim.loc)));
        ev.push(c ? evCalc(c, `${im.dim.raw}${im.suggestion ? ` → ${im.suggestion}` : ''}`) : { side: '計算書', doc: im.dim.loc.doc, loc: im.dim.loc, box: im.dim.loc.bbox, label: im.dim.loc.label(), text: im.dim.formula });
      }
      add({ sev: fix.length ? 3 : 2, cat: '改訂未反映', title: `図面の ${changeLabel(ch)} が計算書 ${list.length} か所に反映されていない` + (fix.length ? '' : '（要確認）'),
            ev, causes: list.map(im => `${im.dim.loc.label()} の ${im.dim.raw}` + (im.suggestion ? ` → 修正候補 ${im.suggestion}` : '') + (im.status === I_CHECK ? '（旧値が新図面の別の箇所にもあるため要確認）' : '')),
            focus: (ch.new || ch.old).loc });
    }
  }
  const catOrder = ['過大計上', '過小計上', '未計上', '余計上', '重複計上', '転記ミス', '規格違い', '検算NG', '改訂未反映', '総括表に未転記', '名称要確認', '寸法が図面に無い'];
  out.sort((a, b) => (b.sev - a.sev) || (catOrder.indexOf(a.cat) - catOrder.indexOf(b.cat)));
  out.forEach((x, i) => { x.no = i + 1; });
  return out;
}

// ---------------------------------------------------------------- 根拠の切り抜き画像
const cropCache = new Map();
async function pageCanvas(doc, page, scale = 2) {
  const key = doc.id + '|' + page;
  if (cropCache.has(key)) return cropCache.get(key);
  const pg = await doc.pdf.getPage(page);
  const vp = pg.getViewport({ scale });
  const cv = document.createElement('canvas');
  cv.width = Math.ceil(vp.width); cv.height = Math.ceil(vp.height);
  const ctx = cv.getContext('2d');
  ctx.fillStyle = '#fff'; ctx.fillRect(0, 0, cv.width, cv.height);
  await pg.render({ canvasContext: ctx, viewport: vp, intent: 'print' }).promise;
  const v = { cv, vp };
  if (cropCache.size > 6) cropCache.delete(cropCache.keys().next().value);
  cropCache.set(key, v);
  return v;
}
// 根拠の箇所（box、回転前のページ座標）のまわりを切り抜き、赤枠を付けた PNG（dataURL）
async function evidenceCrop(ev, maxW = 520) {
  if (!ev.doc || ev.doc.kind !== 'pdf' || !ev.box || !ev.loc.page) return null;
  const { cv, vp } = await pageCanvas(ev.doc, ev.loc.page);
  const view = ev.doc.pageInfo[ev.loc.page - 1].view;
  const toVp = b => { const r = vp.convertToViewportRectangle([b[0] + view[0], view[3] - b[3], b[2] + view[0], view[3] - b[1]]); return [Math.min(r[0], r[2]), Math.min(r[1], r[3]), Math.max(r[0], r[2]), Math.max(r[1], r[3])]; };
  const [x0, y0, x1, y1] = toVp(ev.box);
  const padX = Math.max(60, (x1 - x0) * 0.25), padY = Math.max(50, (y1 - y0) * 1.2);
  const cx0 = Math.max(0, x0 - padX), cy0 = Math.max(0, y0 - padY), cx1 = Math.min(cv.width, x1 + padX), cy1 = Math.min(cv.height, y1 + padY);
  const w = cx1 - cx0, h = cy1 - cy0;
  const s = Math.min(1, maxW / w);
  const out = document.createElement('canvas');
  out.width = Math.round(w * s); out.height = Math.round(h * s);
  const ctx = out.getContext('2d');
  ctx.drawImage(cv, cx0, cy0, w, h, 0, 0, out.width, out.height);
  ctx.strokeStyle = 'rgba(230, 0, 0, 0.9)'; ctx.lineWidth = 2.5;
  ctx.strokeRect((x0 - cx0) * s - 3, (y0 - cy0) * s - 3, (x1 - x0) * s + 6, (y1 - y0) * s + 6);
  return { url: out.toDataURL('image/png'), w: out.width, h: out.height };
}
