// ============================================================ report：結果 Excel・マーク付き PDF・色分けした計算書の出力
const NOTES = [
  '本ツールの判定は文字・数値の自動照合による「チェック補助」です。最終確認は必ず目視で行ってください。',
  '寸法照合の「一致」は、同じ数値が図面上のどこかに存在することを示します（その寸法の位置まで一致しているとは限りません）。',
  '「図面に見当たらない」は、平均幅・法長など計算で求めた値や、図面に記載のない値でも表示されます。',
  '図面の単位なし数値は mm（または m）として、計算書の値は m として比較しています。',
  'CAD の SHX フォント等で文字が線に変換された PDF・スキャン画像は文字を読めません。',
];
const solid = argb => ({ type: 'pattern', pattern: 'solid', fgColor: { argb } });

function sheetTable(ws, headers, rows, widths, statusCol = null) {
  const thin = { style: 'thin', color: { argb: 'FFBFBFBF' } };
  const border = { top: thin, left: thin, bottom: thin, right: thin };
  const hr = ws.addRow(headers);
  hr.eachCell(c => { c.font = { bold: true }; c.fill = solid('FFD9E1F2'); c.border = border; c.alignment = { horizontal: 'center', vertical: 'middle', wrapText: true }; });
  const first = hr.number;
  for (const r of rows) {
    const row = ws.addRow(r);
    row.eachCell({ includeEmpty: true }, (c, j) => {
      c.border = border;
      c.alignment = { vertical: 'top', wrapText: typeof c.value === 'string' && c.value.length > 20 };
      if (statusCol === j) {
        const t = TONES[toneOf(c.value)];
        c.fill = solid(t.fill); c.font = { color: { argb: t.font }, bold: true };
      }
    });
  }
  widths.forEach((w, j) => { ws.getColumn(j + 1).width = w; });
  ws.views = [{ state: 'frozen', ySplit: first }];
  if (rows.length) ws.autoFilter = { from: { row: first, column: 1 }, to: { row: first + rows.length, column: headers.length } };
}

async function makeReportXlsx(R) {
  const wb = new window.ExcelJS.Workbook();
  const z = n => String(n).padStart(2, '0');
  const t = R.time;
  // ---- サマリー
  const ws = wb.addWorksheet('サマリー');
  ws.getCell('A1').value = '図面・数量計算書 整合チェック結果';
  ws.getCell('A1').font = { size: 16, bold: true };
  ws.getCell('A2').value = `実行日時: ${t.getFullYear()}/${z(t.getMonth() + 1)}/${z(t.getDate())} ${z(t.getHours())}:${z(t.getMinutes())}（ブラウザ版 v${VERSION}）`;
  let r = 4;
  const section = (title, statuses, order) => {
    ws.getCell(r, 1).value = title; ws.getCell(r, 1).font = { bold: true }; r++;
    for (const st of order) {
      const c = ws.getCell(r, 2);
      c.value = st;
      const tn = TONES[toneOf(st)];
      c.fill = solid(tn.fill); c.font = { color: { argb: tn.font }, bold: true };
      ws.getCell(r, 3).value = statuses.filter(s => s === st).length;
      r++;
    }
    r++;
  };
  section('指摘（不整合の一覧。詳しくは「指摘一覧」シート）', R.issues.map(x => SEV_LABEL[x.sev]), ['重要', '要確認', '参考']);
  section('①数量表照合（図面の数量表 ⇔ 計算書）', R.qtyResults.map(x => x.status), [Q_OK, Q_ROUND, Q_SUM, Q_OVER, Q_UNDER, Q_SPEC, Q_QTYONLY, Q_NONE]);
  section('①計算書の側（図面に無い計上・重複・転記）', R.calcSide.map(x => x.status), [C_EXTRA, C_EXTRA_Q, C_DUP, C_TRANS, C_NOTRANS]);
  section('②寸法照合（計算書の寸法 ⇔ 図面）', R.dimResults.map(x => x.status), [D_OK, D_ROUND, D_NONE, D_SKIP]);
  section('③計算式の検算（計算式の値 ⇔ 数量欄）', R.checks.map(checkStatus), ['検算OK', '検算NG', '評価不可']);
  if (R.rev) {
    section('④改訂差分（改訂前 ⇔ 新図面の数値）', R.rev.changes.map(c => c.status), [R_FIX, R_CHECK, R_DONE, R_UNUSED, R_TABLE, R_REF]);
    section('⑤計算書への影響（旧値を使っている箇所）', R.rev.impacts.map(i => i.status), [I_FIX, I_CHECK]);
    section('⑥数量表の変更', R.rev.tableChanges.map(x => x.status), [T_OLD, T_DIFF, T_NONE, T_DEL_LEFT, T_DONE, T_DEL_OK]);
  }
  ws.getCell(r, 1).value = '■ 読込ファイル'; ws.getCell(r, 1).font = { bold: true }; r++;
  ['区分', 'ファイル', '数量行', '寸法値/数値', '表の数', '警告・注記'].forEach((h, j) => { const c = ws.getCell(r, j + 1); c.value = h; c.font = { bold: true }; c.fill = solid('FFD9E1F2'); });
  r++;
  for (const f of R.files) {
    [f.role, f.file, f.qtyRows, f.numbers, f.tables, f.messages.join('\n')].forEach((v, j) => {
      const c = ws.getCell(r, j + 1); c.value = v; c.alignment = { vertical: 'top', wrapText: j === 5 };
    });
    r++;
  }
  r++;
  ws.getCell(r, 1).value = '■ 色の意味'; ws.getCell(r, 1).font = { bold: true }; r++;
  for (const k of ['ok', 'okish', 'warn', 'miss', 'bad', 'rev', 'muted']) {
    const c = ws.getCell(r, 2); c.value = TONES[k].label; c.fill = solid(TONES[k].fill); c.font = { color: { argb: TONES[k].font }, bold: true }; r++;
  }
  ws.getCell(r, 2).value = '（PDFの紫の破線枠は改訂比較のマークです）'; r += 2;
  ws.getCell(r, 1).value = '■ 注意事項'; ws.getCell(r, 1).font = { bold: true }; r++;
  for (const n of NOTES) { ws.getCell(r, 2).value = '・' + n; r++; }
  [14, 40, 10, 12, 8, 70].forEach((w, j) => { ws.getColumn(j + 1).width = w; });

  // ---- 指摘一覧（根拠つき）
  await issuesSheet(wb, R);

  // ---- ①数量表照合
  sheetTable(wb.addWorksheet('①数量表照合'),
    ['No', '判定', '図面ファイル', '図面位置', '図面の名称', '単位', '図面数量', '計算書ファイル', '計算書位置', '計算書の名称', '単位', '計算書数量', '差(計算書-図面)', '差(%)', '照合の根拠'],
    R.qtyResults.map((m, i) => [i + 1, m.status, m.d.loc.file, m.d.loc.where(), m.d.name, m.d.unit, m.d.qtyRaw,
      m.cs.map(c => c.loc.file).filter((v, k, a) => a.indexOf(v) === k).join('\n'), m.cs.map(c => c.loc.where()).join('\n'),
      m.cs.map(c => c.name).join('\n'), m.c ? m.c.unit : '', m.cs.map(c => fmtNum(c.qty, c.decimals)).join(' + '),
      (m.c && m.diff !== null && Math.abs(m.diff) > 1e-9) ? fmtNum(-m.diff) : '', (m.ratio !== null && Math.abs(m.ratio) > 1e-9) ? (m.ratio * 100).toFixed(1) : '',
      m.reasons.join('\n')]),
    [5, 22, 22, 8, 34, 6, 10, 22, 16, 34, 6, 12, 12, 8, 40], 2);

  // ---- ②寸法照合
  sheetTable(wb.addWorksheet('②寸法照合'),
    ['No', '判定', '計算書ファイル', '位置', '名称（行）', '計算式', '寸法値', '図面の該当数', '図面の該当箇所（先頭5件）', '備考'],
    R.dimResults.map((m, i) => {
      const hits = m.hits.slice(0, 5).map(h => `${h.tok.loc.label()}「${h.tok.context}」${['同値', 'm'].includes(h.how) ? '' : `(${h.how})`}`);
      return [i + 1, m.status, m.dim.loc.file, m.dim.loc.where(), m.dim.rowName, m.dim.formula, m.dim.raw, m.nHits,
        hits.join('\n') + (m.nHits > 5 ? ` 他${m.nHits - 5}件` : ''), m.note];
    }),
    [5, 18, 22, 16, 30, 36, 9, 9, 60, 30], 2);

  // ---- ③計算式検算
  sheetTable(wb.addWorksheet('③計算式検算'),
    ['No', '判定', '計算書ファイル', '数量の位置', '名称（行）', '計算式', '計算式の値', '記載数量', '差'],
    R.checks.map((ck, i) => [i + 1, checkStatus(ck), ck.loc.file, ck.loc.where(), ck.rowName, ck.formula, fmtNum(ck.calcValue),
      fmtNum(ck.stated, ck.statedDecimals), (ck.calcValue !== null && ck.stated !== null) ? fmtNum(ck.stated - ck.calcValue) : '']),
    [5, 10, 22, 16, 30, 40, 12, 12, 10], 2);

  if (R.rev) {
    const order = { [R_FIX]: 0, [R_CHECK]: 1, [R_DONE]: 2, [R_UNUSED]: 3, [R_TABLE]: 4, [R_REF]: 5 };
    const ch = [...R.rev.changes].sort((a, b) => (order[a.status] ?? 9) - (order[b.status] ?? 9));
    sheetTable(wb.addWorksheet('④改訂差分'),
      ['No', '判定', '種類', '改訂前の位置', '改訂前', '改訂前の文字列', '新図面の位置', '新図面', '新図面の文字列', '計算書で旧値を使用', '計算書で新値を使用'],
      ch.map((c, i) => [i + 1, c.status, c.kind, tokWhere(c.old), c.old ? c.old.raw : '', c.old ? c.old.context : '',
        tokWhere(c.new), c.new ? c.new.raw : '', c.new ? c.new.context : '', dimsLabel(c.calcOld), dimsLabel(c.calcNew)]),
      [5, 30, 6, 28, 10, 22, 28, 10, 22, 50, 40], 2);
    const wsI = wb.addWorksheet('⑤計算書への影響');
    sheetTable(wsI,
      ['No', '判定', '計算書ファイル', '位置', '名称（行）', '計算式', '現在の値', '図面の変更（改訂前 → 新）', '新図面の位置', '修正候補'],
      [...R.rev.impacts].sort((a, b) => (a.status !== I_FIX) - (b.status !== I_FIX)).map((im, i) => [i + 1, im.status, im.dim.loc.file, im.dim.loc.where(), im.dim.rowName,
        im.dim.formula, im.dim.raw, `${changeLabel(im.change)}（${im.change.kind}）`, tokWhere(im.change.new || im.change.old), im.suggestion]),
      [5, 10, 22, 16, 30, 36, 9, 24, 30, 10], 2);
    wsI.addRow([]);
    wsI.addRow(['', '※要修正：旧値が新図面のどこにも無い／要確認：旧値が新図面の別の箇所にも残っている（別の寸法として使っている可能性）']);
    sheetTable(wb.addWorksheet('⑥数量表の変更'),
      ['No', '判定', '種類', '名称', '単位', '改訂前の数量', '新図面の数量', '計算書の数量', '計算書の位置', '図面の位置'],
      R.rev.tableChanges.map((tc, i) => { const b = tc.new || tc.old; return [i + 1, tc.status, tc.kind, b.name, b.unit,
        tc.old ? tc.old.qtyRaw : '', tc.new ? tc.new.qtyRaw : '', tc.calc ? fmtNum(tc.calc.qty, tc.calc.decimals) : '',
        tc.calc ? tc.calc.loc.label() : '', b.loc.label()]; }),
      [5, 30, 6, 36, 6, 12, 12, 12, 26, 28], 2);
    const wsP = wb.addWorksheet('新旧ページ対応');
    sheetTable(wsP, ['改訂前', '新図面', '類似度', '比較方法', '差分件数'],
      R.rev.pagePairs.map(p => [p.old, p.new, Math.round(p.sim * 100) / 100, p.info, p.n]), [36, 36, 8, 50, 10]);
    for (const n of R.rev.notes) wsP.addRow(['※' + n]);
  }

  const vp = (R.visualPairs || []);
  if (vp.length) {
    const rows = [];
    for (const p of vp) {
      if (!p.done) { rows.push([p.label, '未比較（ツールの「⑦見た目の比較」で比較してください）', '', '', '', '', '', '']); continue; }
      const mm = v => { const r = pxToMm(p, v); return r === null ? `${Math.round(v)}px` : `${Math.round(r)}`; };
      const head = `倍率 ${p.T.s.toFixed(4)}・回転 ${(p.T.th * 180 / Math.PI).toFixed(2)}°・線の一致 ${Math.round(p.ratio * 100)}%` + (p.regions.length ? `・部分合わせ ${p.regions.length}` : '');
      if (!p.clusters.length) rows.push([p.label, head, '', '違いなし', '', '', '', '']);
      for (const c of p.clusters) {
        rows.push([p.label, head, c.no, c.kind, mm(c.box[0]), mm(c.box[1]), mm(c.box[2] - c.box[0]), mm(c.box[3] - c.box[1])]);
      }
    }
    const wsV = wb.addWorksheet('⑦見た目の比較');
    sheetTable(wsV, ['比較したページ', '位置合わせ', '番号', '種類', '左から(mm)', '上から(mm)', '幅(mm)', '高さ(mm)'], rows, [60, 44, 6, 8, 10, 10, 9, 9]);
    wsV.addRow([]);
    wsV.addRow(['※位置は新図面の左上からの距離です。種類：削除＝改訂前だけにある線、追加＝新図面だけにある線、変更＝両方']);
  }

  const wsU = wb.addWorksheet('計算書の側（余計上など）');
  sheetTable(wsU, ['No', '判定', '計算書ファイル', '位置', '名称', '単位', '数量', '根拠'],
    R.calcSide.map((x, i) => [i + 1, x.status, x.c.loc.file, x.c.loc.where(), x.c.name, x.c.unit, fmtNum(x.c.qty, x.c.decimals), x.reasons.join('\n')]),
    [5, 20, 22, 16, 40, 6, 12, 50], 2);
  wsU.addRow([]);
  wsU.addRow(['', '※余計上：総括の数量（最終の計上）のうち、図面の数量表に対応する行が無いもの。計算書の構造が分からない場合は「余計上の可能性」。']);

  sheetTable(wb.addWorksheet('図面の数値一覧'), ['図面ファイル', '位置', '数値', '単位', '文字列', '区分'],
    R.tokens.slice(0, 20000).map(t => [t.loc.file, t.loc.where(), t.raw, t.unit, t.context, t.nonDim ? '対象外' : t.inTable ? '数量表内' : '']),
    [24, 8, 10, 6, 30, 8]);
  return new Uint8Array(await wb.xlsx.writeBuffer());
}

// ---------------------------------------------------------------- PDF マーキング
async function markPdf(doc, marks) {
  const { PDFDocument, rgb, PDFHexString } = window.PDFLib;
  const pdf = await PDFDocument.load(doc.bytes, { ignoreEncryption: true, updateMetadata: false });
  const pages = pdf.getPages();
  const ctx = pdf.context;
  for (const m of marks) {
    const page = pages[m.page - 1];
    const view = doc.pageInfo[m.page - 1].view;
    const x0 = m.bbox[0] - m.pad + view[0], x1 = m.bbox[2] + m.pad + view[0];
    const yTop = view[3] - (m.bbox[1] - m.pad), yBot = view[3] - (m.bbox[3] + m.pad);
    const col = TONES[m.tone].pdf;
    page.drawRectangle({ x: x0, y: yBot, width: x1 - x0, height: yTop - yBot, borderColor: rgb(col[0], col[1], col[2]),
                         borderWidth: m.width, borderDashArray: m.dashed ? [3, 2] : undefined });
    // カーソルを合わせると詳細が出る注釈（枠線は上で描いているので注釈自体は線なし）
    const annot = ctx.obj({ Type: 'Annot', Subtype: 'Square', Rect: [x0, yBot, x1, yTop], Border: [0, 0, 0], C: col, F: 4,
                            T: PDFHexString.fromText(m.title), Contents: PDFHexString.fromText(m.text) });
    page.node.addAnnot(ctx.register(annot));
  }
  return await pdf.save();
}

// ---------------------------------------------------------------- 計算書 Excel の色分け
async function markCalcExcel(doc, R) {
  const marks = new Map();   // "sheet!cell" -> [{sev, status, info, sheet, cell}]
  const add = (loc, status, info, sev) => {
    if (!loc || loc.doc !== doc || !loc.cell) return;
    const k = loc.sheet + '!' + loc.cell;
    if (!marks.has(k)) marks.set(k, []);
    marks.get(k).push({ sev: sev ?? TONES[toneOf(status)].sev, status, info, sheet: loc.sheet, cell: loc.cell });
  };
  for (const m of R.dimResults) {
    const d = m.dim, h = m.hits[0];
    add(d.loc, m.status, h ? `${m.status}: ${d.raw} → 図面 ${h.tok.loc.label()}「${h.tok.context}」(計${m.nHits}件)` : `${m.status}: ${d.raw}`);
  }
  for (const m of R.qtyResults) {
    for (const c of m.cs) add(c.loc, m.status, `数量表照合 ${m.status}: 図面 ${m.d.name} ${m.d.qtyRaw} ${m.d.unit}（${m.d.loc.label()}）`);
  }
  for (const x of R.calcSide) add(x.c.loc, x.status, `${x.status}: ${x.reasons.join(' ')}`);
  // 指摘の番号
  for (const x of R.issues) for (const e of x.ev) if (e.side === '計算書' && e.loc && e.loc.cell) add(e.loc, SEV_LABEL[x.sev], `指摘 No.${x.no}【${x.cat}】${x.title}`, 0);
  for (const ck of R.checks) {
    if (ck.ok === false) add(ck.loc, '検算NG', `検算NG: ${ck.formula} = ${fmtNum(ck.calcValue)}（記載 ${fmtNum(ck.stated, ck.statedDecimals)}）`);
  }
  if (R.rev) {
    for (const im of R.rev.impacts) add(im.dim.loc, im.status, impactText(im));
    for (const t of R.rev.tableChanges) {
      if (t.calc && (t.status === T_OLD || t.status === T_DEL_LEFT)) {
        add(t.calc.loc, t.status, `改訂の影響【${t.status}】: 数量表 ${(t.new || t.old).name} ${t.old ? t.old.qtyRaw : ''} → ${t.new ? t.new.qtyRaw : '（削除）'}`);
      }
    }
  }
  const wb = new window.ExcelJS.Workbook();
  await wb.xlsx.load(doc.bytes);
  let n = 0;
  for (const lst of marks.values()) {
    const ws = wb.getWorksheet(lst[0].sheet);
    if (!ws) continue;
    const worst = lst.reduce((a, b) => (b.sev > a.sev ? b : a));
    const c = ws.getCell(lst[0].cell);
    // 読み込んだブックでは同じ書式のセルが書式オブジェクトを共有しているので、このセル用に複製してから塗る
    c.style = Object.assign({}, c.style, { fill: solid(TONES[toneOf(worst.status)].fill) });
    let text = lst.slice(0, 10).map(x => x.info).join('\n');
    if (c.note) text = (typeof c.note === 'string' ? c.note : (c.note.texts || []).map(t => t.text).join('')) + '\n---\n' + text;
    c.note = text;
    n++;
  }
  return { bytes: new Uint8Array(await wb.xlsx.writeBuffer()), n };
}

// ---------------------------------------------------------------- 指摘一覧（根拠の画像つき）
function evText(ev) {
  const lines = [`【${ev.side}】${ev.label}${ev.note ? '　' + ev.note : ''}`];
  if (ev.cells && ev.cells.length) lines.push(ev.cells.map(([l, t]) => (l ? `${l}：` : '') + t).join('　'));
  else if (ev.text) lines.push(ev.text);
  if (ev.chain && ev.chain.length > 1) lines.push('数式のたどり：', ...ev.chain);
  else if (ev.chain && ev.chain.length === 1 && /=/.test(ev.chain[0])) lines.push(ev.chain[0]);
  return lines.join('\n');
}

async function issuesSheet(wb, R) {
  const ws = wb.addWorksheet('指摘一覧');
  const headers = ['No', '重要度', '種類', '内容', '図面の根拠', '計算書の根拠', '原因の候補・確認すること', '図面の該当箇所'];
  const thin = { style: 'thin', color: { argb: 'FFBFBFBF' } };
  const border = { top: thin, left: thin, bottom: thin, right: thin };
  const hr = ws.addRow(headers);
  hr.eachCell(c => { c.font = { bold: true }; c.fill = solid('FFD9E1F2'); c.border = border; c.alignment = { horizontal: 'center', vertical: 'middle' }; });
  [5, 8, 12, 40, 44, 56, 56, 46].forEach((w, j) => { ws.getColumn(j + 1).width = w; });
  ws.views = [{ state: 'frozen', ySplit: 1 }];
  for (const x of R.issues) {
    const draw = x.ev.filter(e => e.side !== '計算書'), calc = x.ev.filter(e => e.side === '計算書');
    const row = ws.addRow([x.no, SEV_LABEL[x.sev], x.cat, x.title, draw.map(evText).join('\n\n'), calc.map(evText).join('\n\n'),
      [...x.causes.map(c => '・' + c), ...(x.hints || []).map(c => '（' + c + '）')].join('\n'), '']);
    row.eachCell({ includeEmpty: true }, (c, j) => {
      c.border = border; c.alignment = { vertical: 'top', wrapText: true };
      if (j === 2) { const t = TONES[toneOf(SEV_LABEL[x.sev])]; c.fill = solid(t.fill); c.font = { color: { argb: t.font }, bold: true }; }
    });
    let h = 20 + 15 * Math.max(...[row.getCell(5).value, row.getCell(6).value, row.getCell(7).value].map(v => String(v || '').split('\n').length));
    // 図面の切り抜き（最初の PDF の根拠）
    const pe = x.ev.find(e => e.doc && e.doc.kind === 'pdf' && e.box);
    if (pe) {
      try {
        const img = await evidenceCrop(pe, 320);
        if (img) {
          const id = wb.addImage({ base64: img.url, extension: 'png' });
          const w = Math.min(320, img.w), hh = img.h * (w / img.w);
          ws.addImage(id, { tl: { col: 7.05, row: row.number - 1 + 0.05 }, ext: { width: w, height: hh }, editAs: 'oneCell' });
          h = Math.max(h, hh * 0.78 + 8);
        }
      } catch (e) { console.warn('切り抜きに失敗', e); }
    }
    row.height = Math.min(409, h);
  }
  if (!R.issues.length) ws.addRow(['', '', '', '指摘はありません']);
  if (R.issues.length) ws.autoFilter = { from: { row: 1, column: 1 }, to: { row: 1 + R.issues.length, column: headers.length } };
}
