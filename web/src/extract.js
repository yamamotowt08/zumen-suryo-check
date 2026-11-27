// ============================================================ extract：数量行・計算式の寸法値・図面上の数値の抽出

// ---------------------------------------------------------------- 見出し判定
const ROLE_KEYS = [
  ['qty', new Set(['数量', '数量計', '員数', '数量合計', '合計数量', '設計数量', '数'])],
  ['unit', new Set(['単位'])],
  ['formula', new Set(['計算式', '算式', '数量計算式', '計算', '算出式', '数量算出', '計算過程', '数量計算'])],
  ['remark', new Set(['摘要', '備考', '記事', '適用', '摘要欄', '参照図', '図面番号'])],
  ['dim', new Set(['幅', '高さ', '高', '長さ', '延長', '厚さ', '厚', '深さ', '奥行', '径', '直径', '内径',
    '外径', '断面積', '面積', '間隔', 'ピッチ', '本数', '箇所数', '個数', '段数', '枚数',
    'W', 'H', 'L', 'B', 'T', 't', 'D', 'A', '平均断面積', '距離', '単位重量', '単位質量'])],
  ['name', new Set(['名称', '工種', '種別', '細別', '規格', '品名', '材料', '材料名', '項目', '種類', '品目',
    '形状寸法', '寸法', '材質', '工種名', '名称規格', '仕様', '区分', '部位', '位置', '断面',
    '箇所名', '測点', '区間', 'レベル', '工種・種別', '品名・規格', '名称・規格'])],
];
const NAME_PARTS = ['名称', '工種', '種別', '細別', '規格', '品名', '材料', '品目', '形状'];

function headerRole(text) {
  const s = nospace(text);
  if (!s || s.length > 14) return null;
  const unitHint = /[(\[]/.test(s) ? normUnit(s) : '';
  const s0 = s.replace(/[(\[][^)\]]*[)\]]/g, '');
  if (!s0) return null;
  for (const [role, keys] of ROLE_KEYS) {
    if (keys.has(s0)) {
      if (role === 'qty' && s0 === '数' && !unitHint) continue;
      return [role, unitHint];
    }
  }
  const k = nameKey(s0);
  if (k.length >= 2 && k.length <= 10 && NAME_PARTS.some(p => k.includes(p)) && !k.includes('数量') && !k.includes('単位')) return ['name', ''];
  return null;
}
const isHeader = roles => roles.has('qty') && (roles.has('unit') || roles.has('name') || roles.has('formula'));

// 表のセル（Excel セル または PDF の語の集まり）
class TCell {
  constructor(text, loc, o = {}) {
    this.text = text; this.loc = loc;
    this.value = o.value ?? null; this.raw = o.raw || ''; this.decimals = o.decimals || 0; this.unit = o.unit || '';
    this.words = o.words || null; this.xcell = o.xcell || null;
  }
  locForSpan(start, end) {
    if (!this.words || !this.words.length || !this.words[0].bbox) return this.loc;
    let off = 0;
    for (const w of this.words) {
      const n = w.text.length;
      if (off <= start && start < off + n) {
        return new Loc(this.loc.doc, this.loc.kind, { page: w.page, bbox: w.charSpanBbox(start - off, Math.min(n, end - off)) });
      }
      off += n + 1;
    }
    return this.loc;
  }
}

function tcellFromWords(words, doc, kind) {
  const text = words.map(w => w.text).join(' ');
  let bbox = null;
  if (words.length && words[0].bbox) {
    bbox = [Math.min(...words.map(w => w.bbox[0])), Math.min(...words.map(w => w.bbox[1])),
            Math.max(...words.map(w => w.bbox[2])), Math.max(...words.map(w => w.bbox[3]))];
  }
  const tc = new TCell(text, new Loc(doc, kind, { page: words.length ? words[0].page : null, bbox }), { words: [...words] });
  const p = parseNumber(text);
  if (p) Object.assign(tc, { value: p.value, raw: p.raw, decimals: p.decimals, unit: p.unit });
  return tc;
}

function tcellFromXcell(xc, doc, sheet) {
  const tc = new TCell(xc.text, new Loc(doc, 'excel', { sheet, cell: xc.coord }), { xcell: xc });
  if (xc.isNumber) {
    tc.value = xc.value; tc.decimals = decimalsOfFloat(xc.value); tc.raw = xc.text;
  } else {
    const p = parseNumber(xc.text);
    if (p) Object.assign(tc, { value: p.value, raw: p.raw, decimals: p.decimals, unit: p.unit });
  }
  return tc;
}

const newExtracted = () => ({ qtyRows: [], dims: [], numbers: [], checks: [], tables: 0, notes: [] });
const TOTAL_RE = /(小計|合計|総計|累計|計$|^計)/;

// 見出し（列の役割）に従って1行を解釈し、数量行・寸法値を取り出す
class RowParser {
  constructor(cols, role, out, dimKeys, book = null) {
    this.cols = cols; this.role = role; this.out = out; this.dimKeys = dimKeys; this.book = book;
    this.carry = new Map();
    this.nameCols = cols.filter(c => c.role === 'name');
    this.qtyCol = cols.find(c => c.role === 'qty') || null;
    this.unitCol = cols.find(c => c.role === 'unit') || null;
    this.formulaCols = cols.filter(c => c.role === 'formula');
    this.dimCols = cols.filter(c => c.role === 'dim');
    this.skipKeys = new Set(cols.filter(c => ['unit', 'qty', 'remark'].includes(c.role)).map(c => c.key));
  }
  rowName(row) {
    const parts = [];
    if (this.nameCols.length) {
      this.nameCols.forEach((c, i) => {
        const tc = row.get(c.key);
        let t = tc ? tc.text : '';
        if (t && !(tc.value !== null && !hasLetters(t, 1))) {
          this.carry.set(c.key, t);
          for (const c2 of this.nameCols.slice(i + 1)) this.carry.delete(c2.key);
        } else t = this.carry.get(c.key) || '';
        if (t) parts.push(t);
      });
    } else {
      // 名称列が無い：数量・単位・計算式より左にある文字列
      const ks = this.cols.filter(c => ['qty', 'unit', 'formula'].includes(c.role)).map(c => c.key);
      const limit = ks.length ? Math.min(...ks) : Infinity;
      for (const k of [...row.keys()].sort((a, b) => a - b)) {
        const tc = row.get(k);
        if (k < limit && tc.value === null && hasLetters(tc.text, 1) && !findFormulas(tc.text).length) parts.push(tc.text);
      }
    }
    return parts.join(' ');
  }
  parse(row) {
    const name = this.rowName(row);
    let qrow = null;
    const qtc = this.qtyCol ? row.get(this.qtyCol.key) : null;
    if (qtc && qtc.value !== null) {
      let unit = '';
      if (this.unitCol && row.get(this.unitCol.key)) unit = normUnit(row.get(this.unitCol.key).text);
      unit = unit || qtc.unit || this.qtyCol.unitHint;
      if (name && hasLetters(name, 1)) {
        qrow = makeQtyRow({ name, unit, qty: qtc.value, qtyRaw: qtc.raw || qtc.text, decimals: qtc.decimals,
                            loc: qtc.loc, role: this.role, isTotal: TOTAL_RE.test(nospace(name)) });
        this.out.qtyRows.push(qrow);
      }
    }
    // 計算式（文字列）
    let fcells = this.formulaCols.filter(c => row.has(c.key)).map(c => row.get(c.key));
    if (!this.formulaCols.length) fcells = [...row.entries()].filter(([k, tc]) => !this.skipKeys.has(k) && tc.value === null).map(([, tc]) => tc);
    const textVals = [];
    for (const tc of fcells) {
      const forms = addTextFormulaDims(tc, name, this.out, this.dimKeys);
      for (const f of forms) for (const n of f.numbers) textVals.push(n.value);
      if (forms.length && qtc && qtc.value !== null) addFormulaCheck(this.out, tc, name, forms[forms.length - 1], qtc);
    }
    // 寸法列（幅・高さ・延長 など）の数値
    for (const c of this.dimCols) {
      const tc = row.get(c.key);
      if (tc && tc.value !== null && !(tc.xcell && tc.xcell.formula)) {
        addDim(this.out, this.dimKeys, { value: tc.value, raw: tc.raw || tc.text, decimals: tc.decimals, loc: tc.loc,
          rowName: name, formula: `[${c.label}列] ${tc.text}`, origin: 'header-col', unit: c.unitHint });
      }
    }
    // Excel 数式（同じ行の文字の計算式と同じ定数は二重計上しない）
    if (this.book) {
      for (const tc of row.values()) {
        if (tc.xcell && tc.xcell.formula) addExcelFormulaDims(tc, name, this.out, this.dimKeys, this.book, textVals);
      }
    }
    return qrow;
  }
}

function addDim(out, keys, d) {
  const l = d.loc;
  const k = [l.path, l.sheet, l.cell, l.page, l.bbox ? l.bbox.map(v => v.toFixed(1)).join(',') : '', l.line, d.raw].join('|');
  if (keys.has(k)) return;
  keys.add(k);
  out.dims.push(Object.assign({ unit: '', excluded: false }, d));
}

function addTextFormulaDims(tc, name, out, keys) {
  const forms = findFormulas(tc.text);
  for (const f of forms) {
    const ftext = tc.text.slice(f.start, f.end);
    for (const n of f.numbers) {
      if (n.role !== 'dim') continue;
      addDim(out, keys, { value: n.value, raw: n.raw, decimals: n.decimals, loc: tc.locForSpan(n.start, n.end),
                          rowName: name, formula: ftext, origin: 'text' });
    }
  }
  return forms;
}

function addExcelFormulaDims(tc, name, out, keys, book, skipVals = []) {
  const sheet = tc.loc.sheet;
  for (const d of formulaDims(tc.xcell.formula, sheet, book)) {
    if (d.kind === 'const' && skipVals.some(v => Math.abs(d.value - v) < 1e-9)) continue;
    const loc = d.kind === 'const' ? tc.loc
      : new Loc(tc.loc.doc, 'excel', { sheet: d.sheet, cell: colLetter(d.col) + d.row });
    addDim(out, keys, { value: d.value, raw: d.raw, decimals: d.decimals, loc, rowName: name,
                        formula: `${tc.xcell.coord}: ${tc.xcell.formula}`, origin: d.kind === 'const' ? 'excel-const' : 'excel-ref' });
  }
}

function addFormulaCheck(out, ftc, name, form, qtc) {
  const v = form.value, stated = qtc.value;
  let ok = null;
  if (v !== null && stated !== null) {
    const nd = qtc.decimals;
    const tol = 0.5 * Math.pow(10, -nd) + 1e-9;
    ok = Math.abs(roundHalfUp(v, nd) - stated) < 1e-9 || Math.abs(v - stated) <= tol;
  }
  out.checks.push({ loc: qtc.loc, rowName: name, formula: ftc.text.slice(form.start, form.end),
                    calcValue: v, stated, statedDecimals: qtc.decimals, ok });
}

// ---------------------------------------------------------------- Excel（計算書）
function analyzeExcel(doc, role = 'calc', includeHidden = false) {
  const out = newExtracted();
  const keys = new Set();
  for (const sh of doc.sheets) {
    if (sh.hidden && !includeHidden) { out.notes.push(`非表示シート「${sh.name}」は対象外`); continue; }
    let parser = null, nHdr = 0;
    for (const [, cells] of sh.rows()) {
      const roles = new Map();
      for (const xc of cells) {
        const hr = xc.isNumber ? null : headerRole(xc.text);
        if (hr) roles.set(xc.col, [hr[0], hr[1], xc.text]);
      }
      if (isHeader(new Set([...roles.values()].map(v => v[0])))) {
        const cols = [...roles.entries()].sort((a, b) => a[0] - b[0])
          .map(([k, v]) => ({ role: v[0], key: k, label: v[2], unitHint: v[1] }));
        parser = new RowParser(cols, role, out, keys, doc.book);
        out.tables++; nHdr++;
        continue;
      }
      const row = new Map(cells.map(xc => [xc.col, tcellFromXcell(xc, doc, sh.name)]));
      if (parser) parser.parse(row);
      else parseFreeRow(row, doc, out, keys, role, doc.book);
    }
    if (!nHdr) out.notes.push(`シート「${sh.name}」: 見出し（数量・単位など）が見つからないため、行ごとに推定しました`);
  }
  return out;
}

// 見出しの無いシートの行：単位セルの隣の数値を数量とみなす
function parseFreeRow(row, doc, out, keys, role, book) {
  const items = [...row.keys()].sort((a, b) => a - b).map(k => row.get(k));
  const nameParts = [];
  let qrow = null;
  for (let i = 0; i < items.length; i++) {
    const tc = items[i];
    if (tc.value === null && isUnit(tc.text)) {
      let nb = null;
      if (items[i + 1] && items[i + 1].value !== null) nb = items[i + 1];
      else if (i > 0 && items[i - 1].value !== null) nb = items[i - 1];
      if (nb && nameParts.length) {
        const name = nameParts.join(' ');
        qrow = makeQtyRow({ name, unit: normUnit(tc.text), qty: nb.value, qtyRaw: nb.raw || nb.text, decimals: nb.decimals,
                            loc: nb.loc, role, isTotal: TOTAL_RE.test(nospace(name)) });
        out.qtyRows.push(qrow);
      }
      break;
    }
    if (tc.value === null && hasLetters(tc.text, 1) && !findFormulas(tc.text).length) nameParts.push(tc.text);
  }
  const name = nameParts.join(' ');
  for (const tc of items) {
    if (tc.value === null) {
      const forms = addTextFormulaDims(tc, name, out, keys);
      if (forms.length && qrow) {
        addFormulaCheck(out, tc, name, forms[forms.length - 1],
          new TCell(qrow.qtyRaw, qrow.loc, { value: qrow.qty, decimals: qrow.decimals }));
      }
    }
    if (tc.xcell && tc.xcell.formula && book) addExcelFormulaDims(tc, name, out, keys, book);
  }
}

// ---------------------------------------------------------------- PDF の表
function detectHeaderCols(words) {
  const n = words.length;
  const found = [];
  let i = 0;
  while (i < n) {
    let best = null, acc = '';
    for (let j = i; j < Math.min(n, i + 4); j++) {
      if (j > i) {
        const gap = words[j].bbox[0] - words[j - 1].bbox[2];
        if (gap > 4 * Math.max(words[j].h, words[j - 1].h)) break;
      }
      acc += words[j].text;
      const hr = headerRole(acc);
      if (hr) best = [j, hr, acc];
    }
    if (best) {
      const [j, [role, uh], label] = best;
      found.push({ role, key: 0, label, unitHint: uh, x0: words[i].bbox[0], x1: words[j].bbox[2] });
      i = j + 1;
    } else i++;
  }
  // 横に並んだ複数の表を分割
  const groups = [];
  let cur = [];
  for (const c of found) {
    const rs = new Set(cur.map(x => x.role));
    if (cur.length && rs.has(c.role) && rs.has('qty') && c.role !== 'dim') { groups.push(cur); cur = []; }
    cur.push(c);
  }
  if (cur.length) groups.push(cur);
  const tables = [];
  for (const g of groups) {
    if (isHeader(new Set(g.map(c => c.role)))) { g.forEach((c, k) => { c.key = k; }); tables.push(g); }
  }
  return tables;
}

// 列境界 b をまたぐ語を、文字種が切り替わる位置（名称→単位、数量→摘要 等）で分割する
function typeSplit(w, b) {
  if (!w.chars || w.chars.length !== w.text.length) return null;
  const t = w.text;
  let best = null;
  for (let k = 1; k < t.length; k++) {
    const left = t.slice(0, k), right = t.slice(k);
    const lastL = left[left.length - 1];
    const rightIsRemark = '@('.includes(right[0]) || (right.charCodeAt(0) > 127 && !'×÷'.includes(right[0]));
    const ok = isUnit(right)
      || (parseNumber(right) && !(/\d/.test(lastL) || '.,-'.includes(lastL)))
      || (parseNumber(left) && rightIsRemark);
    if (ok) {
      const d = Math.abs(w.chars[k][0] - b);
      if (!best || d < best[0]) best = [d, k];
    }
  }
  if (!best || best[0] > 4 * w.h) return null;
  return w.splitIndex(best[1]);
}

function assignColumns(words, cols) {
  const bounds = [];
  for (let k = 0; k < cols.length - 1; k++) bounds.push((cols[k].x1 + cols[k + 1].x0) / 2);
  const split = [];
  const stack = [...words];
  while (stack.length) {
    const w = stack.shift();
    let parts = null;
    for (const b of bounds) {
      if (w.bbox[0] + 0.5 < b && b < w.bbox[2] - 0.5) { parts = typeSplit(w, b); if (parts) break; }
    }
    if (parts) stack.unshift(...parts);
    else split.push(w);
  }
  const out = new Map();
  for (const w of split) {
    let k = 0;
    while (k < bounds.length && w.xc > bounds[k]) k++;
    const key = cols[k].key;
    if (!out.has(key)) out.set(key, []);
    out.get(key).push(w);
  }
  return out;
}

// 見出し行を手掛かりに PDF 上の表を読む。戻り値: 表に使った語の集合
function pdfTables(doc, role, out, keys) {
  const used = new Set();
  for (const lines of doc.pages) {
    const hdrLines = [];
    lines.forEach((line, li) => { for (const cols of detectHeaderCols(line.words)) hdrLines.push([li, cols]); });
    for (const [li, cols] of hdrLines) {
      const hs = lines[li].words.map(w => w.h).sort((a, b) => a - b);
      const ch = hs[Math.floor(hs.length / 2)];
      const span = cols.length > 1 ? (cols[cols.length - 1].x1 - cols[0].x0) / (cols.length - 1) : 10 * ch;
      const margin = Math.max(3 * ch, 0.6 * span);
      const xl = cols[0].x0 - margin, xr = cols[cols.length - 1].x1 + margin;
      const parser = new RowParser(cols, role, out, keys);
      out.tables++;
      let lastY = lines[li].words[0].yc;
      for (const line of lines.slice(li + 1)) {
        const ws = line.words.filter(w => xl <= w.xc && w.xc <= xr);
        if (!ws.length) continue;
        if (ws[0].yc - lastY > 8 * ch) break;
        if (detectHeaderCols(ws).length) break;
        lastY = ws[0].yc;
        for (const w of ws) used.add(w);
        const groups = assignColumns(ws, cols);
        const row = new Map();
        for (const [k, g] of groups) row.set(k, tcellFromWords(g, doc, 'pdf'));
        parser.parse(row);
      }
    }
  }
  return used;
}

// ---------------------------------------------------------------- 行単位の推定（表が読めない場合）
function lineQty(words) {
  const texts = words.map(w => w.text);
  let cand = null;
  texts.forEach((t, k) => {
    const t0 = nospace(t);
    const m = NUM_UNIT_FULL_RE.exec(t0);
    if (m && !['mm', 'cm'].includes(UNIT_ALIASES[m[2]])) {
      cand = [k, k, UNIT_ALIASES[m[2]], parseNumber(t0)];
    } else if (isUnit(t0)) {
      const pb = k > 0 ? parseNumber(texts[k - 1]) : null;
      const pa = k + 1 < texts.length ? parseNumber(texts[k + 1]) : null;
      if (pb && !pb.unit) cand = [k - 1, k, normUnit(t0), pb];
      else if (pa && !pa.unit) cand = [k + 1, k, normUnit(t0), pa];
    }
  });
  if (!cand) return null;
  const [qk, uk, unit, p] = cand;
  const parts = [];
  for (const t of texts.slice(0, Math.min(qk, uk))) {
    if (findFormulas(t).length || parseNumber(t)) break;
    if (hasLetters(t, 1)) parts.push(t);
  }
  const name = parts.join(' ');
  if (!hasLetters(name, 2)) return null;
  return { name, unit, qk, value: p.value, raw: p.raw, decimals: p.decimals };
}

function leadingName(words) {
  const parts = [];
  for (const w of words) {
    if (findFormulas(w.text).length || parseNumber(w.text)) break;
    if (hasLetters(w.text, 1)) parts.push(w.text);
  }
  return parts.join(' ');
}

function linesHeuristic(doc, role, out, keys, { skip = new Set(), qty = true, needHeader = false } = {}) {
  for (const lines of doc.pages) {
    let inTable = !needHeader, misses = 0;
    for (const line of lines) {
      const words = line.words.filter(w => !skip.has(w));
      if (!words.length) continue;
      const tns = nospace(line.text);
      if (needHeader && tns.includes('数量') && (tns.includes('単位') || tns.includes('名称') || tns.includes('工種'))) {
        inTable = true; misses = 0; continue;
      }
      const tc = tcellFromWords(words, doc, doc.kind);
      if (doc.kind === 'text') tc.loc = new Loc(doc, 'text', { page: line.page, line: line.lineNo });
      const q = (qty && inTable) ? lineQty(words) : null;
      const name = q ? q.name : leadingName(words);
      const forms = addTextFormulaDims(tc, name, out, keys);
      if (q) {
        misses = 0;
        const qloc = new Loc(doc, doc.kind, { page: line.page, bbox: words[q.qk].bbox, line: line.lineNo });
        out.qtyRows.push(makeQtyRow({ name: q.name, unit: q.unit, qty: q.value, qtyRaw: q.raw, decimals: q.decimals,
                                      loc: qloc, role, isTotal: TOTAL_RE.test(nospace(q.name)) }));
        if (forms.length) addFormulaCheck(out, tc, q.name, forms[forms.length - 1], new TCell(q.raw, qloc, { value: q.value, decimals: q.decimals }));
      } else if (needHeader && inTable) {
        if (++misses >= 4) inTable = false;
      }
    }
  }
}

// ---------------------------------------------------------------- 図面上の数値
function drawingNumbers(doc, out, tableWords = new Set()) {
  for (const lines of doc.pages) {
    for (const line of lines) {
      let prev = '';
      for (const w of line.words) {
        const inTable = tableWords.has(w);
        for (const n of findNumbers(w.text)) {
          const loc = w.bbox ? new Loc(doc, 'pdf', { page: w.page, bbox: w.charSpanBbox(n.start, n.end) })
                             : new Loc(doc, 'text', { page: line.page, line: line.lineNo });
          out.numbers.push({ value: n.value, raw: n.raw, decimals: n.decimals, unit: n.unit, prefix: n.prefix,
                             context: (prev + ' ' + w.text).trim(), loc, nonDim: n.nonDim, inTable });
        }
        prev = w.text;
      }
    }
  }
}

// ---------------------------------------------------------------- 入口
function analyzeDrawing(doc) {
  let out = newExtracted();
  const keys = new Set();
  let tableWords = new Set();
  if (doc.kind === 'pdf') tableWords = pdfTables(doc, 'drawing', out, keys);
  else if (doc.kind === 'text') linesHeuristic(doc, 'drawing', out, keys, { needHeader: true });
  else if (doc.kind === 'excel') { const ex = analyzeExcel(doc, 'drawing'); out.qtyRows = ex.qtyRows; out.tables = ex.tables; }
  out.dims = []; out.checks = [];
  drawingNumbers(doc, out, tableWords);
  if ((doc.kind === 'pdf' || doc.kind === 'text') && !out.tables && !out.qtyRows.length) {
    out.notes.push('数量表（「数量」「単位」等の見出しを持つ表）が見つかりませんでした');
  }
  return out;
}

function analyzeCalc(doc, includeHidden = false) {
  if (doc.kind === 'excel') return analyzeExcel(doc, 'calc', includeHidden);
  const out = newExtracted();
  const keys = new Set();
  let used = new Set();
  if (doc.kind === 'pdf') used = pdfTables(doc, 'calc', out, keys);
  linesHeuristic(doc, 'calc', out, keys, { skip: used, qty: out.tables === 0 });
  return out;
}
