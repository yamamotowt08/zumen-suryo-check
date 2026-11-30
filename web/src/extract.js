// ============================================================ extract：数量行・計算式の寸法値・図面上の数値の抽出

// ---------------------------------------------------------------- 見出し判定
const ROLE_KEYS = [
  ['qty', new Set(['数量', '数量計', '員数', '数量合計', '合計数量', '設計数量', '数', '計', '合計', '総数量', '全数量', '総計'])],
  ['unit', new Set(['単位'])],
  ['formula', new Set(['計算式', '算式', '数量計算式', '計算', '算出式', '数量算出', '計算過程', '数量計算'])],
  ['remark', new Set(['摘要', '備考', '記事', '適用', '摘要欄', '参照図', '図面番号'])],
  ['dim', new Set(['幅', '高さ', '高', '長さ', '延長', '厚さ', '厚', '深さ', '奥行', '径', '直径', '内径',
    '外径', '断面積', '面積', '体積', '重量', '質量', '間隔', 'ピッチ', '本数', '箇所数', '個数', '段数', '枚数',
    'W', 'H', 'L', 'B', 'T', 't', 'D', 'A', '平均断面積', '距離', '単位重量', '単位質量', '1箇所当り', '1箇所当たり'])],
  ['name', new Set(['名称', '工種', '種別', '細別', '規格', '品名', '材料', '材料名', '項目', '種類', '品目',
    '形状寸法', '寸法', '材質', '工種名', '名称規格', '仕様', '区分', '部位', '位置', '断面',
    '箇所名', '測点', '区間', 'レベル', '工種・種別', '品名・規格', '名称・規格'])],
];
const NAME_PARTS = ['名称', '工種', '種別', '細別', '規格', '品名', '材料', '品目', '形状'];
// 「延長(m)」「面積(m2)」のような単位付きの見出しは、数量欄が無い表では数量として扱う
const QTY_LIKE = new Set(['延長', '面積', '体積', '重量', '質量', '本数', '箇所数', '個数', '枚数']);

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

// 見出しの列を整える：数量欄が無ければ単位付きの「延長(m)」等を数量に、数量欄が複数なら「計」を優先
function settleCols(cols) {
  if (!cols.some(c => c.role === 'qty')) {
    const cand = cols.filter(c => c.role === 'dim' && c.unitHint && QTY_LIKE.has(nospace(c.label).replace(/[(\[][^)\]]*[)\]]/g, '')));
    if (cand.length) cand[cand.length - 1].role = 'qty';
  }
  const qs = cols.filter(c => c.role === 'qty');
  if (qs.length > 1) {
    const keep = qs.find(c => /計/.test(nospace(c.label))) || qs[0];
    for (const c of qs) if (c !== keep) c.role = 'dim';
  }
  return cols;
}
const headerReady = cols => {
  const roles = new Set(cols.map(c => c.role));
  if (isHeader(roles)) return true;
  return cols.some(c => c.role === 'dim' && c.unitHint && QTY_LIKE.has(nospace(c.label).replace(/[(\[][^)\]]*[)\]]/g, '')))
    && (roles.has('name') || roles.has('unit'));
};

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

const unionBox = boxes => {
  const bs = boxes.filter(Boolean);
  if (!bs.length) return null;
  return [Math.min(...bs.map(b => b[0])), Math.min(...bs.map(b => b[1])), Math.max(...bs.map(b => b[2])), Math.max(...bs.map(b => b[3]))];
};

function tcellFromWords(words, doc, kind) {
  const text = words.map(w => w.text).join(' ');
  const bbox = words.length && words[0].bbox ? unionBox(words.map(w => w.bbox)) : null;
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

const newExtracted = () => ({ qtyRows: [], dims: [], numbers: [], checks: [], tables: 0, gridTables: 0, notes: [] });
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
    this.last = null;
  }
  // 名称の各欄（空欄は上の行を引き継ぐ）
  nameParts(row) {
    const parts = [];
    if (this.nameCols.length) {
      this.nameCols.forEach((c, i) => {
        const tc = row.get(c.key);
        let t = tc ? tc.text : '';
        if (t && !(tc.value !== null && !hasLetters(t, 1))) {
          this.carry.set(c.key, t);
          for (const c2 of this.nameCols.slice(i + 1)) this.carry.delete(c2.key);
        } else t = this.carry.get(c.key) || '';
        if (t) parts.push({ role: partRole(c.label), text: t, label: c.label });
      });
    } else {
      // 名称列が無い：数量・単位・計算式より左にある文字列
      const ks = this.cols.filter(c => ['qty', 'unit', 'formula'].includes(c.role)).map(c => c.key);
      const limit = ks.length ? Math.min(...ks) : Infinity;
      for (const k of [...row.keys()].sort((a, b) => a - b)) {
        const tc = row.get(k);
        if (k < limit && tc.value === null && hasLetters(tc.text, 1) && !findFormulas(tc.text).length) parts.push({ role: 'name', text: tc.text, label: '' });
      }
    }
    return parts;
  }
  rowCells(row) {
    const label = k => { const c = this.cols.find(x => x.key === k); return c ? c.label : (typeof k === 'number' && row.get(k).xcell ? colLetter(k) + '列' : ''); };
    return [...row.keys()].sort((a, b) => a - b).filter(k => row.get(k).text).map(k => [label(k), row.get(k).text]);
  }
  parse(row, extra = {}) {
    const parts = this.nameParts(row);
    const name = parts.map(p => p.text).join(' ');
    let qrow = null;
    const qtc = this.qtyCol ? row.get(this.qtyCol.key) : null;
    const fcells = this.formulaCols.length
      ? this.formulaCols.filter(c => row.has(c.key)).map(c => row.get(c.key))
      : [...row.entries()].filter(([k, tc]) => !this.skipKeys.has(k) && tc.value === null).map(([, tc]) => tc);
    const ftc = fcells.find(tc => findFormulas(tc.text).length) || null;
    if (qtc && qtc.value !== null) {
      let unit = '';
      if (this.unitCol && row.get(this.unitCol.key)) unit = normUnit(row.get(this.unitCol.key).text);
      unit = unit || qtc.unit || this.qtyCol.unitHint;
      if (name && hasLetters(name, 1)) {
        qrow = makeQtyRow({ name, parts, unit, qty: qtc.value, qtyRaw: qtc.raw || qtc.text, decimals: qtc.decimals,
          loc: qtc.loc, role: this.role, isTotal: TOTAL_RE.test(nospace(parts.length ? parts[parts.length - 1].text : name)),
          rowCells: this.rowCells(row), rowBox: extra.rowBox || unionBox([...row.values()].map(tc => tc.loc.bbox)),
          formulaText: ftc ? ftc.text : '', formulaLoc: ftc ? ftc.loc : null, xcell: qtc.xcell || null,
          sheet: qtc.loc.sheet, rowNo: qtc.xcell ? qtc.xcell.row : null, page: qtc.loc.page });
        this.out.qtyRows.push(qrow);
      }
    }
    // 計算式（文字列）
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
    this.last = qrow;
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
                          rowName: name, formula: ftext, origin: 'text', formulaCell: tc.loc });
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
                        formula: `${tc.xcell.coord}: ${tc.xcell.formula}`, origin: d.kind === 'const' ? 'excel-const' : 'excel-ref', formulaCell: tc.loc });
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
  out.checks.push({ loc: qtc.loc, rowName: name, formula: ftc.text.slice(form.start, form.end), formulaLoc: ftc.loc,
                    calcValue: v, stated, statedDecimals: qtc.decimals, ok });
}

// ---------------------------------------------------------------- Excel（計算書）
const SUMMARY_SHEET = /総括|集計|内訳|まとめ|一覧|数量表/;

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
      const cols = [...roles.entries()].sort((a, b) => a[0] - b[0]).map(([k, v]) => ({ role: v[0], key: k, label: v[2], unitHint: v[1] }));
      if (headerReady(cols)) {
        parser = new RowParser(settleCols(cols), role, out, keys, doc.book);
        out.tables++; nHdr++;
        continue;
      }
      const row = new Map(cells.map(xc => [xc.col, tcellFromXcell(xc, doc, sh.name)]));
      if (parser) parser.parse(row);
      else parseFreeRow(row, doc, out, keys, role, doc.book);
    }
    if (!nHdr) out.notes.push(`シート「${sh.name}」: 見出し（数量・単位など）が見つからないため、行ごとに推定しました`);
  }
  if (role === 'calc') linkCalcRows(doc, out);
  return out;
}

// 計算書の行の構造：数式の参照から「総括（最終の数量）」と「途中の計算」を見分ける
function linkCalcRows(doc, out) {
  const rows = out.qtyRows;
  const at = new Map(rows.filter(q => q.xcell).map(q => [q.sheet + '!' + q.xcell.coord, q]));
  for (const q of rows) { q.refs = []; q.refBy = []; }
  for (const q of rows) {
    if (!q.xcell || !q.xcell.formula) continue;
    for (const t of xlTokenize(q.xcell.formula)) {
      if (t.kind !== 'ref') continue;
      const r = parseRef(t.text, q.sheet);
      if (!r) continue;
      const cells = [];
      if (r.b) { for (let rr = Math.min(r.a[0], r.b[0]); rr <= Math.max(r.a[0], r.b[0]); rr++) for (let cc = Math.min(r.a[1], r.b[1]); cc <= Math.max(r.a[1], r.b[1]); cc++) cells.push([rr, cc]); }
      else cells.push(r.a);
      for (const [rr, cc] of cells) {
        const tgt = at.get(r.sheet + '!' + colLetter(cc) + rr);
        if (tgt && tgt !== q) { q.refs.push(tgt); tgt.refBy.push(q); }
      }
    }
  }
  const sheetsWithRows = [...new Set(rows.map(q => q.sheet))];
  // 総括のシート：名前で判断、または数量の半分以上が他シートの数量行を参照している
  const summary = new Set(sheetsWithRows.filter(s => {
    if (SUMMARY_SHEET.test(s) && !/計算/.test(s)) return true;
    const rs = rows.filter(q => q.sheet === s);
    return rs.length >= 2 && rs.filter(q => q.refs.some(t => t.sheet !== s)).length >= rs.length / 2;
  }));
  out.calcStructure = { hasSummary: summary.size > 0, summarySheets: [...summary] };
  for (const q of rows) {
    if (summary.size) q.tier = summary.has(q.sheet) ? 'final' : 'detail';
    else if (q.refBy.length) q.tier = 'detail';
    else q.tier = rows.some(x => x.refs.length) ? 'final' : 'unknown';
  }
  if (summary.size) {
    out.notes.push(`総括のシート：${[...summary].join('、')}（このシートの数量を最終の計上として、未計上・余計上を判定）`);
  }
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
        qrow = makeQtyRow({ name, parts: nameParts.map(t => ({ role: 'name', text: t })), unit: normUnit(tc.text), qty: nb.value,
          qtyRaw: nb.raw || nb.text, decimals: nb.decimals, loc: nb.loc, role, isTotal: TOTAL_RE.test(nospace(name)),
          rowCells: items.filter(x => x.text).map(x => [x.xcell ? colLetter(x.xcell.col) + '列' : '', x.text]),
          xcell: nb.xcell || null, sheet: nb.loc.sheet, rowNo: nb.xcell ? nb.xcell.row : null });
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
        qrow.formulaText = qrow.formulaText || tc.text; qrow.formulaLoc = qrow.formulaLoc || tc.loc;
        addFormulaCheck(out, tc, name, forms[forms.length - 1], new TCell(qrow.qtyRaw, qrow.loc, { value: qrow.qty, decimals: qrow.decimals }));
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
      found.push({ role, key: 0, label, unitHint: uh, x0: words[i].bbox[0], x1: words[j].bbox[2], y0: Math.min(...words.slice(i, j + 1).map(w => w.bbox[1])), y1: Math.max(...words.slice(i, j + 1).map(w => w.bbox[3])) });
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
    if (headerReady(g)) { settleCols(g); g.forEach((c, k) => { c.key = k; }); tables.push(g); }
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

function splitAtBounds(words, bounds) {
  const out = [];
  const stack = [...words];
  while (stack.length) {
    const w = stack.shift();
    let parts = null;
    for (const b of bounds) {
      if (w.bbox[0] + 0.5 < b && b < w.bbox[2] - 0.5) { parts = typeSplit(w, b); if (parts) break; }
    }
    if (parts) stack.unshift(...parts);
    else out.push(w);
  }
  return out;
}

function assignColumns(words, cols) {
  const bounds = [];
  for (let k = 0; k < cols.length - 1; k++) bounds.push((cols[k].x1 + cols[k + 1].x0) / 2);
  const out = new Map();
  for (const w of splitAtBounds(words, bounds)) {
    let k = 0;
    while (k < bounds.length && w.xc > bounds[k]) k++;
    const key = cols[k].key;
    if (!out.has(key)) out.set(key, []);
    out.get(key).push(w);
  }
  return out;
}

const mergeClose = (vals, tol = 1.5) => {
  const s = [...vals].sort((a, b) => a - b), out = [];
  for (const v of s) { if (out.length && v - out[out.length - 1] <= tol) out[out.length - 1] = (out[out.length - 1] + v) / 2; else out.push(v); }
  return out;
};
const sortWords = ws => [...ws].sort((a, b) => (Math.abs(a.yc - b.yc) > Math.min(a.h, b.h) * 0.5 ? a.yc - b.yc : a.bbox[0] - b.bbox[0]));

// 罫線から表のマス目を作る。見出し行の位置（cols）を手掛かりに、縦線＝列、横線＝行。
// 戻り値 { cols, rows:[{ cells: Map(列→語[]), box }] } または null（罫線が足りない）
function gridTable(seg, lineWords, cols) {
  if (!seg || (!seg.h.length && !seg.v.length)) return null;
  const hy0 = Math.min(...cols.map(c => c.y0)), hy1 = Math.max(...cols.map(c => c.y1));
  const hx0 = cols[0].x0, hx1 = cols[cols.length - 1].x1;
  const xs = mergeClose(seg.v.filter(([y0, y1, x]) => y0 <= hy0 + 2 && y1 >= hy1 - 2 && x >= hx0 - 200 && x <= hx1 + 200).map(s => s[2]));
  const lefts = xs.filter(x => x <= hx0 + 1), rights = xs.filter(x => x >= hx1 - 1);
  if (!lefts.length || !rights.length) return null;
  const left = Math.max(...lefts), right = Math.min(...rights);
  const colX = xs.filter(x => x >= left - 0.5 && x <= right + 0.5);
  if (colX.length < 3) return null;
  const span = right - left;
  const cover = (y, a, b) => seg.h.some(([x0, x1, yy]) => Math.abs(yy - y) <= 1.2 && Math.min(x1, b) - Math.max(x0, a) >= 0.6 * (b - a));
  // 表の幅の 30% 以上にかかる横線
  const ys = mergeClose(seg.h.filter(([x0, x1]) => Math.min(x1, right) - Math.max(x0, left) >= 0.3 * span).map(s => s[2]));
  const below = ys.filter(y => y >= hy1 - 1);
  if (below.length < 2) return null;
  const rowsY = [below[0]];
  for (let k = 1; k < below.length; k++) {
    const gap = below[k] - rowsY[rowsY.length - 1];
    if (gap > Math.max(60, 6 * (hy1 - hy0))) break;           // 表の終わり
    rowsY.push(below[k]);
  }
  if (rowsY.length < 2) return null;
  // 列の役割：見出し語の中心が入る区間
  const nC = colX.length - 1;
  const roleOf = new Array(nC).fill(null);
  for (const c of cols) {
    const xc = (c.x0 + c.x1) / 2;
    for (let j = 0; j < nC; j++) if (xc >= colX[j] && xc < colX[j + 1]) { if (!roleOf[j]) roleOf[j] = c; }
  }
  const gcols = [];
  for (let j = 0; j < nC; j++) {
    const c = roleOf[j];
    gcols.push(c ? Object.assign({}, c, { key: j, x0: colX[j], x1: colX[j + 1] }) : { role: 'remark', key: j, label: '', unitHint: '', x0: colX[j], x1: colX[j + 1] });
  }
  // 語をマスに配る（列境界をまたぐ語は文字種の変わり目で分ける）
  const inTable = lineWords.filter(w => w.xc >= left && w.xc <= right && w.yc >= rowsY[0] && w.yc <= rowsY[rowsY.length - 1]);
  const words = splitAtBounds(inTable, colX.slice(1, -1));
  const nR = rowsY.length - 1;
  const grid = Array.from({ length: nR }, () => Array.from({ length: nC }, () => []));
  for (const w of words) {
    let i = 0, j = 0;
    while (i < nR - 1 && w.yc > rowsY[i + 1]) i++;
    while (j < nC - 1 && w.xc > colX[j + 1]) j++;
    grid[i][j].push(w);
  }
  // 縦に結合されたマス：境界の横線がその列に無ければ、上のマスとつながっている
  for (let j = 0; j < nC; j++) {
    let start = 0;
    for (let i = 1; i <= nR; i++) {
      const merged = i < nR && !cover(rowsY[i], colX[j], colX[j + 1]);
      if (merged) continue;
      if (i - start > 1) {
        const all = [];
        for (let k = start; k < i; k++) all.push(...grid[k][j]);
        if (all.length && gcols[j].role !== 'qty') for (let k = start; k < i; k++) grid[k][j] = all;
      }
      start = i;
    }
  }
  const rows = [];
  for (let i = 0; i < nR; i++) {
    const cells = new Map();
    for (let j = 0; j < nC; j++) if (grid[i][j].length) cells.set(j, sortWords(grid[i][j]));
    rows.push({ cells, box: [left, rowsY[i], right, rowsY[i + 1]] });
  }
  return { cols: gcols, rows, used: inTable };
}

// 見出し行を手掛かりに PDF 上の表を読む。戻り値: 表に使った語の集合
function pdfTables(doc, role, out, keys) {
  const used = new Set();
  doc.pages.forEach((lines, pi) => {
    const allWords = lines.flatMap(l => l.words);
    const hdrLines = [];
    lines.forEach((line, li) => { for (const cols of detectHeaderCols(line.words)) hdrLines.push([li, cols]); });
    for (const [li, cols] of hdrLines) {
      if (cols.some(c => used.has(c))) continue;
      out.tables++;
      // 1) 罫線でマス目が取れれば、それで読む
      const g = gridTable(doc.segments && doc.segments[pi], allWords, cols);
      if (g) {
        out.gridTables++;
        g.used.forEach(w => used.add(w));
        const parser = new RowParser(g.cols, role, out, keys);
        for (const r of g.rows) {
          // 2段目の見出し（「(m3)」だけの行など）は単位として使う
          const texts = [...r.cells.values()].map(ws => ws.map(w => w.text).join(''));
          if (texts.length && texts.every(t => /^[(（]?[^()（）]{0,6}[)）]?$/.test(nospace(t)) && (normUnit(t) || headerRole(t))) && ![...r.cells.values()].some(ws => parseNumber(ws.map(w => w.text).join('')))) {
            for (const [j, ws] of r.cells) { const u = normUnit(ws.map(w => w.text).join('')); if (u) g.cols[j].unitHint = u; }
            continue;
          }
          const row = new Map();
          for (const [j, ws] of r.cells) row.set(j, tcellFromWords(ws, doc, 'pdf'));
          parser.parse(row, { rowBox: r.box });
        }
        continue;
      }
      // 2) 罫線が無い表：文字の並びで読む
      const hs = lines[li].words.map(w => w.h).sort((a, b) => a - b);
      const ch = hs[Math.floor(hs.length / 2)];
      const span = cols.length > 1 ? (cols[cols.length - 1].x1 - cols[0].x0) / (cols.length - 1) : 10 * ch;
      const margin = Math.max(3 * ch, 0.6 * span);
      const xl = cols[0].x0 - margin, xr = cols[cols.length - 1].x1 + margin;
      const parser = new RowParser(cols, role, out, keys);
      let lastY = lines[li].words[0].yc, prevY = lastY;
      for (const line of lines.slice(li + 1)) {
        const ws = line.words.filter(w => xl <= w.xc && w.xc <= xr);
        if (!ws.length) continue;
        if (ws[0].yc - lastY > 8 * ch) break;
        if (detectHeaderCols(ws).length) break;
        prevY = lastY; lastY = ws[0].yc;
        for (const w of ws) used.add(w);
        const groups = assignColumns(ws, cols);
        const row = new Map();
        for (const [k, g2] of groups) row.set(k, tcellFromWords(g2, doc, 'pdf'));
        // 折り返し：名称の最後の欄だけに文字があり、すぐ上の行に数量がある → 上の行の名称の続き
        const nameKeys = parser.nameCols.map(c => c.key);
        const onlyLastName = row.size === 1 && nameKeys.length && row.has(nameKeys[nameKeys.length - 1]) && row.get(nameKeys[nameKeys.length - 1]).value === null;
        if (onlyLastName && parser.last && lastY - prevY < 1.6 * ch) {
          const add = row.get(nameKeys[nameKeys.length - 1]).text;
          const q = parser.last;
          q.name += add; q.parts[q.parts.length - 1].text += add; q.key = nameKey(q.name);
          q.rowBox = unionBox([q.rowBox, ...ws.map(w => w.bbox)]);
          continue;
        }
        parser.parse(row, { rowBox: unionBox(ws.map(w => w.bbox)) });
      }
    }
  });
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
  return { name, parts, unit, qk, value: p.value, raw: p.raw, decimals: p.decimals };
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
        out.qtyRows.push(makeQtyRow({ name: q.name, parts: q.parts.map(t => ({ role: 'name', text: t })), unit: q.unit, qty: q.value,
          qtyRaw: q.raw, decimals: q.decimals, loc: qloc, role, isTotal: TOTAL_RE.test(nospace(q.name)),
          rowCells: [['', line.text]], rowBox: words[0].bbox ? unionBox(words.map(w => w.bbox)) : null,
          formulaText: forms.length ? tc.text : '', formulaLoc: forms.length ? tc.loc : null, page: line.page, lineNo: line.lineNo }));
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
  if (out.gridTables) out.notes.push(`罫線から表のマス目を読み取りました（${out.gridTables} 表）`);
  return out;
}

function analyzeCalc(doc, includeHidden = false) {
  if (doc.kind === 'excel') return analyzeExcel(doc, 'calc', includeHidden);
  const out = newExtracted();
  const keys = new Set();
  let used = new Set();
  if (doc.kind === 'pdf') used = pdfTables(doc, 'calc', out, keys);
  linesHeuristic(doc, 'calc', out, keys, { skip: used, qty: out.tables === 0 });
  for (const q of out.qtyRows) { q.tier = 'unknown'; q.refs = []; q.refBy = []; }
  return out;
}
