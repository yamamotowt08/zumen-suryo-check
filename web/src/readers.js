// ============================================================ readers：PDF / Excel / CSV / テキストの読込
const PDF_EXT = ['.pdf'], EXCEL_EXT = ['.xlsx', '.xlsm', '.xls'], CSV_EXT = ['.csv'], TEXT_EXT = ['.txt'], XDW_EXT = ['.xdw', '.xbd'];
const IMG_EXT = ['.png', '.jpg', '.jpeg'];
const SUPPORTED_EXT = [...PDF_EXT, ...EXCEL_EXT, ...CSV_EXT, ...TEXT_EXT, ...XDW_EXT, ...IMG_EXT];
const extOf = name => { const i = name.lastIndexOf('.'); return i >= 0 ? name.slice(i).toLowerCase() : ''; };
const sleep = ms => new Promise(r => setTimeout(r, ms));

// exe 版から開いたとき：exe（このパソコンの中のサーバー）が DocuWorks の読み込みを受け持つ
const HOST = window.ZC_HOST || null;     // { token, version }（exe が index.html に埋め込む）
const hostFetch = (path, opt = {}) => fetch(path, Object.assign({}, opt, { headers: Object.assign({ 'X-ZC-Token': HOST.token }, opt.headers || {}) }));

async function readXdwViaHost(file, id) {
  const r = await hostFetch('/api/xdw', { method: 'POST', body: file, headers: { 'X-File-Name': encodeURIComponent(file.name) } });
  const text = await r.text();
  if (!r.ok) throw new Error(text || 'DocuWorks 文書を読めませんでした');
  const doc = readTextFile(new TextEncoder().encode(text), id, file.name);
  doc.warnings.push('DocuWorks 文書は文字の位置が取れないため、照合はできますが枠付けは行いません（位置はページ・行で表示）');
  return doc;
}

async function readAny(file, id) {
  const ext = extOf(file.name);
  if (XDW_EXT.includes(ext) && !HOST) {
    throw new Error('ブラウザ版は DocuWorks 文書を読めません。exe 版を使うか、DocuWorks で文字情報付きの PDF に変換してから読み込んでください');
  }
  const bytes = new Uint8Array(await file.arrayBuffer());
  let doc;
  if (XDW_EXT.includes(ext)) doc = await readXdwViaHost(file, id);
  else if (PDF_EXT.includes(ext)) doc = await readPdf(bytes, id, file.name);
  else if (EXCEL_EXT.includes(ext)) doc = readExcel(bytes, id, file.name);
  else if (CSV_EXT.includes(ext)) doc = readCsv(bytes, id, file.name);
  else if (TEXT_EXT.includes(ext)) doc = readTextFile(bytes, id, file.name);
  else if (IMG_EXT.includes(ext)) doc = await readImage(bytes, id, file.name);
  else throw new Error('未対応の形式です: ' + ext);
  doc.bytes = bytes;
  doc.ext = ext;
  return doc;
}

// ---------------------------------------------------------------- PDF
class InlineCMapReaderFactory {
  constructor({ baseUrl = null, isCompressed = true } = {}) { this.baseUrl = baseUrl; this.isCompressed = isCompressed; }
  async fetch({ name }) {
    const b64 = (window.ZC_CMAPS || {})[name];
    if (!b64) throw new Error('CMap "' + name + '" は内蔵していません');
    const bin = atob(b64);
    const arr = new Uint8Array(bin.length);
    for (let i = 0; i < bin.length; i++) arr[i] = bin.charCodeAt(i);
    return { cMapData: arr, compressionType: (window.pdfjsLib.CMapCompressionType || { BINARY: 1 }).BINARY };
  }
}

function openPdf(bytes) {
  return window.pdfjsLib.getDocument({
    data: bytes.slice(), CMapReaderFactory: InlineCMapReaderFactory, cMapUrl: 'inline/', cMapPacked: true,
    useWorkerFetch: false, isEvalSupported: false, verbosity: 0,
  }).promise;
}

const WIDE_RE = /[ᄀ-ᅟ⺀-꓏가-힣豈-﫿︰-﹏＀-｠￠-￦]/;
function charWeight(ch) {
  if (WIDE_RE.test(ch)) return 1.0;
  if (/[il.,:;'!|`]/.test(ch)) return 0.3;
  if (/[mwMW@]/.test(ch)) return 0.85;
  if (/\s/.test(ch)) return 0.3;
  return 0.55;
}

// pdf.js の文字列片から語を作る。空白と大きな字間で区切り、各文字の x 位置を保持する
function pdfWords(items, view, pno) {
  const X = x => x - view[0];
  const Y = y => view[3] - y;
  const words = [];
  let cur = [], curF = null;
  const flush = () => {
    if (!cur.length) return;
    let text = '';
    const chars = [];
    for (const { s, bb } of cur) { text += s; for (let k = 0; k < s.length; k++) chars.push([bb[0], bb[2]]); }
    const bbox = [Math.min(...cur.map(c => c.bb[0])), Math.min(...cur.map(c => c.bb[1])),
                  Math.max(...cur.map(c => c.bb[2])), Math.max(...cur.map(c => c.bb[3]))];
    words.push(new Word(text, bbox, pno, chars));
    cur = [];
  };
  for (const it of items) {
    if (!it.str) { if (it.hasEOL) flush(); continue; }
    const [a, b, c, d, e, f] = it.transform;
    const size = Math.hypot(c, d) || Math.hypot(a, b) || 10;
    const chs = [...it.str];
    const weights = chs.map(charWeight);
    const total = weights.reduce((s, w) => s + w, 0) || 1;
    const len = it.width || chs.length * size * 0.6;
    const horiz = Math.abs(b) < 0.02 * Math.abs(a) && a > 0 && d > 0;
    if (horiz) {
      if (cur.length && curF !== null && Math.abs(f - curF) > 0.3 * size) flush();
      let x = e;
      chs.forEach((ch, k) => {
        const w = len * weights[k] / total;
        if (/\s/.test(ch)) { flush(); x += w; return; }
        const bb = [X(x), Y(f + 0.85 * size), X(x + w), Y(f - 0.18 * size)];
        if (cur.length) {
          const gap = bb[0] - cur[cur.length - 1].bb[2];
          if (gap > 1.0 * size || gap < -0.6 * size) flush();
        }
        const s = nfkc(ch);
        if (s.trim()) { cur.push({ s, bb }); curF = f; }
        x += w;
      });
      if (it.hasEOL) flush();
    } else {
      // 回転した文字（縦の寸法など）：語単位で枠を作る
      flush();
      const nu = Math.hypot(a, b) || 1, nn = Math.hypot(c, d) || 1;
      const u = [a / nu, b / nu], n = [c / nn, d / nn];
      let acc = 0;
      const cum = weights.map(w => (acc += w, acc - w));
      const re = /\S+/g;
      let m;
      while ((m = re.exec(it.str))) {
        const i0 = [...it.str.slice(0, m.index)].length, i1 = i0 + [...m[0]].length;
        const t0 = cum[i0] / total, t1 = (i1 < cum.length ? cum[i1] : total) / total;
        const pts = [];
        for (const t of [t0, t1]) for (const o of [0.85, -0.18]) {
          pts.push([e + u[0] * len * t + n[0] * size * o, f + u[1] * len * t + n[1] * size * o]);
        }
        const xs = pts.map(p => X(p[0])), ys = pts.map(p => Y(p[1]));
        words.push(new Word(nfkc(m[0]), [Math.min(...xs), Math.min(...ys), Math.max(...xs), Math.max(...ys)], pno, null));
      }
    }
  }
  flush();
  return words;
}

function clusterLines(words, page) {
  const ws = [...words].sort((p, q) => (p.yc - q.yc) || (p.bbox[0] - q.bbox[0]));
  const groups = [];
  for (const w of ws) {
    const g = groups[groups.length - 1];
    if (g) {
      const refY = g.reduce((s, x) => s + x.yc, 0) / g.length;
      const refH = Math.min(...g.map(x => x.h));
      if (Math.abs(w.yc - refY) <= 0.5 * Math.min(refH, w.h)) { g.push(w); continue; }
    }
    groups.push([w]);
  }
  return groups.map(g => new Line(g.sort((p, q) => p.bbox[0] - q.bbox[0]), page));
}

// ページの罫線（水平・垂直の線分）を描画命令から取り出す。座標は回転前・左上原点
const mulM = (a, b) => [a[0] * b[0] + a[2] * b[1], a[1] * b[0] + a[3] * b[1], a[0] * b[2] + a[2] * b[3],
  a[1] * b[2] + a[3] * b[3], a[0] * b[4] + a[2] * b[5] + a[4], a[1] * b[4] + a[3] * b[5] + a[5]];
async function pageSegments(page, view) {
  const OPS = window.pdfjsLib.OPS;
  const ol = await page.getOperatorList({ intent: 'print' });
  const fn = ol.fnArray, args = ol.argsArray;
  let ctm = [1, 0, 0, 1, 0, 0];
  const stack = [], h = [], v = [];
  const push = (x0, y0, x1, y1) => {
    const ax = ctm[0] * x0 + ctm[2] * y0 + ctm[4], ay = ctm[1] * x0 + ctm[3] * y0 + ctm[5];
    const bx = ctm[0] * x1 + ctm[2] * y1 + ctm[4], by = ctm[1] * x1 + ctm[3] * y1 + ctm[5];
    const X0 = ax - view[0], Y0 = view[3] - ay, X1 = bx - view[0], Y1 = view[3] - by;
    if (Math.abs(Y1 - Y0) < 0.8 && Math.abs(X1 - X0) >= 3) h.push([Math.min(X0, X1), Math.max(X0, X1), (Y0 + Y1) / 2]);
    else if (Math.abs(X1 - X0) < 0.8 && Math.abs(Y1 - Y0) >= 3) v.push([Math.min(Y0, Y1), Math.max(Y0, Y1), (X0 + X1) / 2]);
  };
  for (let i = 0; i < fn.length; i++) {
    const op = fn[i], a = args[i];
    if (op === OPS.save) stack.push(ctm);
    else if (op === OPS.restore) ctm = stack.pop() || ctm;
    else if (op === OPS.transform) ctm = mulM(ctm, a);
    else if (op === OPS.paintFormXObjectBegin) { stack.push(ctm); if (a && a[0]) ctm = mulM(ctm, a[0]); }
    else if (op === OPS.paintFormXObjectEnd) ctm = stack.pop() || ctm;
    else if (op === OPS.constructPath) {
      if (fn[i + 1] === OPS.endPath) continue;              // クリップ用の枠は線ではない
      const ops = a[0], co = a[1];
      let k = 0, cx = 0, cy = 0, sx = 0, sy = 0;
      for (const o of ops) {
        if (o === OPS.moveTo) { cx = co[k++]; cy = co[k++]; sx = cx; sy = cy; }
        else if (o === OPS.lineTo) { const x = co[k++], y = co[k++]; push(cx, cy, x, y); cx = x; cy = y; }
        else if (o === OPS.curveTo) { k += 4; cx = co[k++]; cy = co[k++]; }
        else if (o === OPS.curveTo2 || o === OPS.curveTo3) { k += 2; cx = co[k++]; cy = co[k++]; }
        else if (o === OPS.rectangle) {
          const x = co[k++], y = co[k++], w = co[k++], hh = co[k++];
          if (Math.abs(w) < 1.5) push(x + w / 2, y, x + w / 2, y + hh);          // 細い塗りの矩形も線として扱う
          else if (Math.abs(hh) < 1.5) push(x, y + hh / 2, x + w, y + hh / 2);
          else { push(x, y, x + w, y); push(x + w, y, x + w, y + hh); push(x + w, y + hh, x, y + hh); push(x, y + hh, x, y); }
          cx = sx = x; cy = sy = y;
        } else if (o === OPS.closePath) { push(cx, cy, sx, sy); cx = sx; cy = sy; }
      }
    }
    if (h.length + v.length > 300000) break;
  }
  return { h, v };
}

async function readPdf(bytes, id, name) {
  const doc = new SourceDoc(id, name, 'pdf');
  let pdf;
  try { pdf = await openPdf(bytes); }
  catch (e) {
    if (e && e.name === 'PasswordException') throw new Error('パスワード付きPDFのため読めません');
    throw e;
  }
  doc.pdf = pdf;
  for (let p = 1; p <= pdf.numPages; p++) {
    const page = await pdf.getPage(p);
    doc.pageInfo.push({ view: page.view, rotate: page.rotate });
    const tc = await page.getTextContent();
    const words = pdfWords(tc.items, page.view, p);
    if (!words.length) doc.warnings.push(`p.${p}: 文字情報がありません（スキャン画像、またはCADのSHXフォントで文字が線になっている可能性）`);
    doc.pages.push(clusterLines(words, p));
    let seg = { h: [], v: [] };
    if (words.length) { try { seg = await pageSegments(page, page.view); } catch (e) { console.warn('罫線の読み取りに失敗', e); } }
    doc.segments.push(seg);
    if (p % 3 === 0) await sleep(0);
  }
  return doc;
}

// ---------------------------------------------------------------- Excel / CSV
function fmtDate(d) {
  if (!(d instanceof Date) || isNaN(d)) return String(d);
  const z = n => String(n).padStart(2, '0');
  return `${d.getFullYear()}-${z(d.getMonth() + 1)}-${z(d.getDate())}`;
}

function sheetFromSheetJS(ws, name, hidden) {
  const sh = new Sheet(name, hidden);
  for (const addr of Object.keys(ws)) {
    if (addr[0] === '!') continue;
    const c = ws[addr];
    if (!c || (c.t === 'z' && !c.f)) continue;
    const rc = window.XLSX.utils.decode_cell(addr);
    const row = rc.r + 1, col = rc.c + 1;
    const formula = c.f ? '=' + c.f : null;
    let value = c.v;
    // 計算結果が保存されていない数式（Excel 以外のツールで作ったブック）は後で簡易計算する
    if (c.t === 'e' || c.t === 'z') value = null;
    if (value instanceof Date) value = fmtDate(value);
    if (value === undefined) value = null;
    if (value === null && !formula) continue;
    sh.set(new XCell(row, col, colLetter(col) + row, value, formula));
  }
  return sh;
}

function finishBook(doc) {
  doc.book = new Book(doc.sheets);
  let missing = 0;
  for (const sh of doc.sheets) {
    for (const cell of sh.cells.values()) {
      if (cell.formula && (cell.value === null || cell.value === undefined)) {
        cell.value = xlEvaluate(cell.formula, sh.name, doc.book);
        if (cell.value === null) missing++;
      }
    }
  }
  if (missing) doc.warnings.push(`計算結果を取得できない数式が ${missing} 個あります（Excelで開いて上書き保存すると改善します）`);
}

function readExcel(bytes, id, name) {
  const doc = new SourceDoc(id, name, 'excel');
  // sheetStubs: 計算結果の無い数式セルも読み飛ばさない
  const wb = window.XLSX.read(bytes, { type: 'array', cellFormula: true, cellDates: true, cellNF: false, cellText: false, sheetStubs: true });
  wb.SheetNames.forEach((sn, idx) => {
    const meta = wb.Workbook && wb.Workbook.Sheets && wb.Workbook.Sheets[idx];
    doc.sheets.push(sheetFromSheetJS(wb.Sheets[sn], sn, !!(meta && meta.Hidden)));
  });
  finishBook(doc);
  return doc;
}

function decodeText(bytes) {
  try { return new TextDecoder('utf-8', { fatal: true }).decode(bytes).replace(/^﻿/, ''); }
  catch (e) { return new TextDecoder('shift_jis').decode(bytes); }
}

function readCsv(bytes, id, name) {
  const doc = new SourceDoc(id, name, 'excel');
  const wb = window.XLSX.read(decodeText(bytes), { type: 'string', cellDates: false });
  const stem = name.replace(/\.[^.]+$/, '');
  doc.sheets.push(sheetFromSheetJS(wb.Sheets[wb.SheetNames[0]], stem, false));
  finishBook(doc);
  return doc;
}

// ---------------------------------------------------------------- 画像（スキャンした図面など。見た目の比較のみ）
async function readImage(bytes, id, name) {
  const doc = new SourceDoc(id, name, 'image');
  doc.image = await createImageBitmap(new Blob([bytes]));
  doc.pages = [[]];
  doc.pageInfo = [{ view: [0, 0, doc.image.width, doc.image.height], rotate: 0 }];
  doc.warnings.push('画像ファイルのため文字は読めません（見た目の比較のみ行います）');
  return doc;
}

// ---------------------------------------------------------------- テキスト
function readTextFile(bytes, id, name) {
  const doc = new SourceDoc(id, name, 'text');
  decodeText(bytes).split('\f').forEach((text, i) => {
    const pno = i + 1;
    const lines = [];
    text.split(/\r?\n/).forEach((raw, k) => {
      const parts = nfkc(raw).split(/\s+/).filter(Boolean);
      if (parts.length) lines.push(new Line(parts.map(p => new Word(p, null, pno)), pno, k + 1));
    });
    if (!lines.length) doc.warnings.push(`p.${pno}: 文字情報がありません`);
    doc.pages.push(lines);
  });
  return doc;
}
