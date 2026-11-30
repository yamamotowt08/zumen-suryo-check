// ============================================================ model：照合に使うデータ構造

// 図面・計算書上の位置
class Loc {
  constructor(doc, kind, o = {}) {
    this.doc = doc;                 // SourceDoc（file 名の表示用）
    this.kind = kind;               // 'pdf' / 'excel' / 'text'
    this.page = o.page ?? null;     // 1始まり
    this.sheet = o.sheet ?? null;
    this.cell = o.cell ?? null;
    this.bbox = o.bbox ?? null;     // [x0, y0, x1, y1]（回転前のページ座標・上が原点）
    this.line = o.line ?? null;
  }
  get path() { return this.doc.id; }
  get file() { return this.doc.name; }
  where() {
    if (this.kind === 'excel') return this.cell ? `${this.sheet}!${this.cell}` : (this.sheet || '');
    const parts = [];
    if (this.page) parts.push(`p.${this.page}`);
    if (this.line !== null && this.kind === 'text') parts.push(`${this.line}行`);
    return parts.join(' ');
  }
  label() { const w = this.where(); return w ? `${this.file} ${w}` : this.file; }
}

class Word {
  constructor(text, bbox, page, chars = null) {
    this.text = text; this.bbox = bbox; this.page = page;
    this.chars = chars;             // 横書きのとき各文字の [x0, x1]（text と同じ長さ）
  }
  get xc() { return (this.bbox[0] + this.bbox[2]) / 2; }
  get yc() { return (this.bbox[1] + this.bbox[3]) / 2; }
  get h() { return Math.max(1, this.bbox[3] - this.bbox[1]); }
  charSpanBbox(start, end) {
    const [x0, y0, x1, y1] = this.bbox;
    if (this.chars && this.chars.length === this.text.length && start >= 0 && start < end && end <= this.chars.length) {
      return [this.chars[start][0], y0, this.chars[end - 1][1], y1];
    }
    const n = Math.max(1, this.text.length);
    if ((x1 - x0) >= (y1 - y0)) return [x0 + (x1 - x0) * start / n, y0, x0 + (x1 - x0) * end / n, y1];
    return this.bbox;
  }
  splitIndex(k) {
    if (!this.chars || this.chars.length !== this.text.length || !(k > 0 && k < this.text.length)) return null;
    const y0 = this.bbox[1], y1 = this.bbox[3];
    return [
      new Word(this.text.slice(0, k), [this.chars[0][0], y0, this.chars[k - 1][1], y1], this.page, this.chars.slice(0, k)),
      new Word(this.text.slice(k), [this.chars[k][0], y0, this.chars[this.chars.length - 1][1], y1], this.page, this.chars.slice(k)),
    ];
  }
}

class Line {
  constructor(words, page, lineNo = null) { this.words = words; this.page = page; this.lineNo = lineNo; }
  get text() { return this.words.map(w => w.text).join(' '); }
}

class XCell {
  constructor(row, col, coord, value, formula = null) {
    this.row = row; this.col = col; this.coord = coord; this.value = value; this.formula = formula;
  }
  get isNumber() { return typeof this.value === 'number' && Number.isFinite(this.value); }
  get text() {
    const v = this.value;
    if (v === null || v === undefined) return '';
    if (typeof v === 'number' && Number.isInteger(v)) return String(v);
    return clean(String(v));
  }
}

class Sheet {
  constructor(name, hidden = false) { this.name = name; this.cells = new Map(); this.hidden = hidden; }
  key(r, c) { return r * 100000 + c; }
  get(r, c) { return this.cells.get(this.key(r, c)) || null; }
  set(cell) { this.cells.set(this.key(cell.row, cell.col), cell); }
  rows() {
    const rows = new Map();
    for (const cell of this.cells.values()) {
      if (!rows.has(cell.row)) rows.set(cell.row, []);
      rows.get(cell.row).push(cell);
    }
    return [...rows.keys()].sort((a, b) => a - b).map(r => [r, rows.get(r).sort((a, b) => a.col - b.col)]);
  }
}

class SourceDoc {
  constructor(id, name, kind) {
    this.id = id; this.name = name; this.kind = kind;  // 'pdf' / 'excel' / 'text'
    this.pages = [];        // pdf/text: ページごとの Line[]
    this.pageInfo = [];     // pdf: { view, rotate }
    this.segments = [];     // pdf: ページごとの罫線 { h: [[x0, x1, y]], v: [[y0, y1, x]] }
    this.sheets = [];       // excel
    this.warnings = [];
    this.book = null;       // excel: 参照解決
    this.bytes = null;      // 元ファイル（出力用）
    this.pdf = null;        // pdf.js の文書（画面表示用）
    this.ext = '';
  }
}

// 数量表・計算書の「名称・単位・数量」の1行
function makeQtyRow(o) {
  return Object.assign({ isTotal: false }, o, { key: nameKey(o.name) });
}
