// ============================================================ runner：照合の全体の流れ・判定の色・マーク
const VERSION = '1.5.0';

// 判定の色分け（Excel 塗り, 文字色, PDF 枠色, 重要度）
const TONES = {
  ok:    { fill: 'FFC6EFCE', font: 'FF006100', pdf: [0.0, 0.62, 0.2], sev: 0, label: '一致' },
  okish: { fill: 'FFE2EFDA', font: 'FF375623', pdf: [0.35, 0.7, 0.2], sev: 1, label: '端数・丸めの範囲で一致' },
  warn:  { fill: 'FFFFEB9C', font: 'FF9C5700', pdf: [0.95, 0.6, 0.0], sev: 2, label: '要確認' },
  miss:  { fill: 'FFF8CBAD', font: 'FF833C0B', pdf: [0.95, 0.35, 0.0], sev: 3, label: '計算書に無い' },
  bad:   { fill: 'FFFFC7CE', font: 'FF9C0006', pdf: [0.9, 0.0, 0.0], sev: 3, label: '不一致・図面に無い・検算NG' },
  rev:   { fill: 'FFE4D0F5', font: 'FF5B2C83', pdf: [0.58, 0.2, 0.78], sev: 3.5, label: '改訂で要修正' },
  muted: { fill: 'FFEDEDED', font: 'FF595959', pdf: [0.6, 0.6, 0.6], sev: 0, label: '対象外・参考' },
};
const STATUS_TONE = {
  [Q_OK]: 'ok', [Q_ROUND]: 'okish', [Q_SUM]: 'okish', [Q_OVER]: 'bad', [Q_UNDER]: 'bad', [Q_SPEC]: 'bad', [Q_QTYONLY]: 'warn', [Q_NONE]: 'miss',
  [C_EXTRA]: 'miss', [C_EXTRA_Q]: 'warn', [C_DUP]: 'bad', [C_NOTRANS]: 'warn', [C_TRANS]: 'bad',
  '重要': 'bad', '要確認': 'warn', '参考': 'muted',
  [D_ROUND]: 'okish', [D_NONE]: 'bad', [D_SKIP]: 'muted',
  '検算OK': 'ok', '検算NG': 'bad', '評価不可': 'muted',
  [R_FIX]: 'rev', [I_FIX]: 'rev', [T_OLD]: 'rev', [R_CHECK]: 'warn', [I_CHECK]: 'warn', [T_DEL_LEFT]: 'warn',
  [R_DONE]: 'ok', [T_DONE]: 'ok', [R_UNUSED]: 'muted', [R_TABLE]: 'muted', [R_REF]: 'muted', [T_DEL_OK]: 'muted',
  [T_DIFF]: 'bad',
};
const toneOf = st => STATUS_TONE[st] || 'muted';
const checkStatus = ck => ck.ok === null ? '評価不可' : ck.ok ? '検算OK' : '検算NG';
const tokWhere = t => t ? `${t.loc.file} ${t.loc.where()}` : '';
const changeLabel = c => `${c.old ? c.old.raw : '（なし）'} → ${c.new ? c.new.raw : '（なし）'}`;
const dimsLabel = (dims, n = 3) => dims.slice(0, n).map(d => `${d.loc.file} ${d.loc.where()}「${d.raw}」`).join(' / ')
  + (dims.length > n ? ` 他${dims.length - n}件` : '');

async function loadFiles(files, role, analyze, R, log, prefix) {
  const out = [];
  for (let i = 0; i < files.length; i++) {
    const f = files[i];
    log(`${role}を読込中: ${f.name}`);
    await sleep(0);
    try {
      const doc = await readAny(f, `${prefix}${i}:${f.name}`);
      doc.role = prefix;
      const ex = analyze(doc);
      if (ex.calcStructure) doc.calcStructure = ex.calcStructure;
      out.push({ doc, ex });
      const n = role === '計算書' ? ex.dims.length : ex.numbers.filter(t => !t.nonDim).length;
      log(role === '計算書' ? `  数量行 ${ex.qtyRows.length} / 寸法値 ${n} / 計算式 ${ex.checks.length}` : `  数量表 ${ex.qtyRows.length} 行 / 数値 ${n} 個`);
      for (const w of [...doc.warnings, ...ex.notes]) log('  ※ ' + w);
      R.files.push({ role, file: f.name, qtyRows: ex.qtyRows.length, numbers: n, tables: ex.tables, messages: [...doc.warnings, ...ex.notes] });
    } catch (e) {
      console.error(e);
      const msg = `${f.name}: 読込エラー ${e.message || e}`;
      log('  ✖ ' + msg, 'err');
      R.errors.push(msg);
      R.files.push({ role, file: f.name, qtyRows: 0, numbers: 0, tables: 0, messages: [String(e.message || e)] });
    }
  }
  return out;
}

async function runCheck(input, opt, log) {
  const R = { files: [], errors: [], time: new Date(), opt };
  R.draws = await loadFiles(input.drawings, '図面', analyzeDrawing, R, log, 'd');
  R.olds = await loadFiles(input.olds || [], '改訂前の図面', analyzeDrawing, R, log, 'o');
  R.calcs = await loadFiles(input.calcs, '計算書', d => analyzeCalc(d, opt.includeHidden), R, log, 'c');

  const drawRows = R.drawRows = R.draws.flatMap(x => x.ex.qtyRows);
  R.tokens = R.draws.flatMap(x => x.ex.numbers);
  const calcRows = R.calcRows = R.calcs.flatMap(x => x.ex.qtyRows);
  const dims = R.calcs.flatMap(x => x.ex.dims);
  R.checks = R.calcs.flatMap(x => x.ex.checks);

  log('照合中...');
  await sleep(0);
  [R.qtyResults, R.calcSide] = matchQuantities(drawRows, calcRows, opt);
  R.dimResults = matchDims(dims, R.tokens, opt);
  R.rev = null;
  if (R.olds.length && R.draws.length) {
    log('改訂前後の図面を比較中...');
    await sleep(0);
    R.rev = analyzeRevision(R.olds, R.draws, dims, R.dimResults, R.qtyResults, calcRows, opt, log);
    for (const n of R.rev.notes) log('  ※ ' + n);
  }
  R.issues = buildIssues(R);
  R.marks = buildMarks(R);

  const cnt = (arr, st) => arr.filter(x => x.status === st).length;
  log('');
  log(`【数量表照合】 一致 ${cnt(R.qtyResults, Q_OK) + cnt(R.qtyResults, Q_ROUND) + cnt(R.qtyResults, Q_SUM)} / 過大 ${cnt(R.qtyResults, Q_OVER)} / 過小 ${cnt(R.qtyResults, Q_UNDER)} / 規格違い ${cnt(R.qtyResults, Q_SPEC)} / 名称要確認 ${cnt(R.qtyResults, Q_QTYONLY)} / 未計上 ${cnt(R.qtyResults, Q_NONE)}`, 'head');
  log(`【計算書の側】 余計上 ${cnt(R.calcSide, C_EXTRA) + cnt(R.calcSide, C_EXTRA_Q)} / 重複計上 ${cnt(R.calcSide, C_DUP)} / 総括表に未転記 ${cnt(R.calcSide, C_NOTRANS)} / 転記ミス ${cnt(R.calcSide, C_TRANS)}`, 'head');
  log(`【寸法照合】 一致 ${cnt(R.dimResults, D_OK)} / 丸め一致 ${cnt(R.dimResults, D_ROUND)} / 図面に見当たらない ${cnt(R.dimResults, D_NONE)} / 対象外 ${cnt(R.dimResults, D_SKIP)}`, 'head');
  log(`【計算式検算】 NG ${R.checks.filter(c => c.ok === false).length} / 全 ${R.checks.length}`, 'head');
  if (R.rev) {
    const im = R.rev.impacts;
    log(`【改訂比較】 計算書 要修正 ${cnt(im, I_FIX)} 箇所 / 要確認 ${cnt(im, I_CHECK)} 箇所 ／ 数量表 未反映 ${R.rev.tableChanges.filter(t => t.status === T_OLD || t.status === T_DEL_LEFT).length} 行`, 'head');
  }
  log(`【指摘】 重要 ${R.issues.filter(x => x.sev === 3).length} / 要確認 ${R.issues.filter(x => x.sev === 2).length} / 参考 ${R.issues.filter(x => x.sev === 1).length}`, 'head');
  return R;
}

// ---------------------------------------------------------------- マーク（画面表示と PDF 出力で共通）
function buildMarks(R) {
  const marks = new Map();   // doc -> [{page, bbox, tone, title, text, dashed, width, pad, ref}]
  const add = (loc, m) => {
    if (!loc || !loc.bbox || loc.kind !== 'pdf') return;
    const doc = loc.doc;
    if (!marks.has(doc)) marks.set(doc, []);
    marks.get(doc).push(Object.assign({ page: loc.page, bbox: loc.bbox, dashed: false, width: 1.2, pad: 1 }, m));
  };
  // 図面：計算書で使われている寸法
  const byTok = new Map();
  R.dimResults.forEach((m, i) => m.hits.forEach(h => {
    if (!byTok.has(h.tok)) byTok.set(h.tok, []);
    byTok.get(h.tok).push([h, m, i]);
  }));
  for (const [tok, lst] of byTok) {
    const exact = lst.some(([h]) => h.kind === 'exact');
    const lines = [`計算書で使用: ${tok.raw}`];
    for (const [h, m] of lst.slice(0, 8)) lines.push(`・${m.dim.loc.label()}  ${m.dim.rowName} ＝ ${m.dim.raw}${h.kind === 'round' ? '（丸め）' : ''}`);
    if (lst.length > 8) lines.push(`…他 ${lst.length - 8} 件`);
    add(tok.loc, { tone: exact ? 'ok' : 'okish', title: '寸法照合', text: lines.join('\n'), width: 1.0, ref: ['dim', lst[0][2]] });
  }
  // 図面：数量表
  R.qtyResults.forEach((m, i) => {
    const d = m.d;
    const text = m.c ? `${m.status}\n図面: ${d.name} ${d.qtyRaw} ${d.unit}\n計算書: ${m.c.loc.label()} ${m.c.name} ${fmtNum(m.c.qty, m.c.decimals)}（${m.c.unit}）`
                     : `${m.status}\n図面: ${d.name} ${d.qtyRaw} ${d.unit}`;
    add(d.loc, { tone: toneOf(m.status), title: '数量表照合', text, width: 1.8, pad: 2, ref: ['qty', i] });
    // 計算書PDF側
    if (m.c) add(m.c.loc, { tone: toneOf(m.status), title: '数量表照合', text: `${m.status}\n図面: ${d.name} ${d.qtyRaw} ${d.unit}（${d.loc.label()}）`, width: 1.8, pad: 2, ref: ['qty', i] });
  });
  // 計算書PDF：余計上・重複など
  (R.calcSide || []).forEach((x, i) => {
    add(x.c.loc, { tone: toneOf(x.status), title: '数量表照合', text: `${x.status}\n${x.c.name} ${fmtNum(x.c.qty, x.c.decimals)} ${x.c.unit}\n${x.reasons.join('\n')}`, width: 1.8, pad: 2, ref: ['calc', i] });
  });
  // 計算書PDF：寸法値・検算
  R.dimResults.forEach((m, i) => {
    const d = m.dim;
    if (d.loc.kind !== 'pdf') return;
    const h = m.hits[0];
    const text = h ? `${m.status}: ${d.raw}\n図面: ${h.tok.loc.label()}「${h.tok.context}」 ほか計${m.nHits}件` : `${m.status}: ${d.raw}`;
    add(d.loc, { tone: toneOf(m.status), title: '寸法照合', text, width: 1.0, ref: ['dim', i] });
  });
  R.checks.forEach((ck, i) => {
    if (ck.ok !== false) return;
    add(ck.loc, { tone: 'bad', title: '計算式検算', text: `検算NG: ${ck.formula} = ${fmtNum(ck.calcValue)}（記載 ${fmtNum(ck.stated, ck.statedDecimals)}）`, width: 1.8, pad: 3.5, ref: ['check', i] });
  });
  // 改訂比較
  if (R.rev) {
    R.rev.changes.forEach((c, i) => {
      if (c.status === R_REF) return;
      for (const side of ['new', 'old']) {
        const t = c[side];
        if (!t) continue;
        const lines = [`改訂（${c.kind}）: ${changeLabel(c)}`, `判定: ${c.status}`];
        if (side === 'old' && c.new) lines.push(`新図面: ${tokWhere(c.new)}`);
        if (side === 'new' && c.old) lines.push(`改訂前: ${tokWhere(c.old)}`);
        if (c.calcOld.length) lines.push('計算書の旧値: ' + dimsLabel(c.calcOld, 5));
        if (c.calcNew.length) lines.push('計算書の新値: ' + dimsLabel(c.calcNew, 5));
        add(t.loc, { tone: 'rev', title: '改訂比較', text: lines.join('\n'), dashed: true, width: 1.4, pad: 3, ref: ['rev', i] });
      }
    });
    R.rev.impacts.forEach((im, i) => {
      add(im.dim.loc, { tone: im.status === I_FIX ? 'rev' : 'warn', title: '改訂の影響', text: impactText(im), dashed: true, width: 1.4, pad: 3, ref: ['impact', i] });
    });
  }
  return marks;
}

function impactText(im) {
  const c = im.change;
  let s = `改訂の影響【${im.status}】: 図面 ${changeLabel(c)}（${tokWhere(c.new || c.old)}）`;
  if (im.suggestion) s += `／修正候補 ${im.suggestion}`;
  return s;
}
