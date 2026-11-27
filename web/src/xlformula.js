// ============================================================ xlformula：Excel 数式の解析・簡易計算
const XL_TOK = /("[^"]*")|((?:(?:'(?:[^']|'')+'|[^\s'!()=+\-*/^,:;&<>"]+)!)?\$?[A-Za-z]{1,3}\$?\d+(?::\$?[A-Za-z]{1,3}\$?\d+)?)(?![A-Za-z0-9(])|([A-Za-z_][A-Za-z0-9_.]*)\s*\(|(\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)|(<=|>=|<>|[+\-*/^&=<>%])|(\()|(\))|(,)|(\s+)|([\s\S])/g;
const XL_KINDS = [null, 'str', 'ref', 'func', 'num', 'op', 'lp', 'rp', 'comma', 'ws', 'other'];

function xlTokenize(formula) {
  const s = formula.startsWith('=') ? formula.slice(1) : formula;
  const out = [];
  let m;
  XL_TOK.lastIndex = 0;
  while ((m = XL_TOK.exec(s))) {
    let k = 1;
    while (m[k] === undefined) k++;
    out.push({ kind: XL_KINDS[k], text: m[0], fname: k === 3 ? m[3] : null });
  }
  return out;
}

function colIndex(letters) {
  let n = 0;
  for (const ch of letters.toUpperCase()) n = n * 26 + (ch.charCodeAt(0) - 64);
  return n;
}
function colLetter(idx) {
  let s = '';
  while (idx > 0) { const r = (idx - 1) % 26; s = String.fromCharCode(65 + r) + s; idx = Math.floor((idx - 1) / 26); }
  return s;
}

const REF_PARTS = /^(?:('(?:[^']|'')+'|[^!]+)!)?(\$?[A-Za-z]{1,3}\$?\d+)(?::(\$?[A-Za-z]{1,3}\$?\d+))?$/;
const CELL_RE = /^\$?([A-Za-z]{1,3})\$?(\d+)$/;

function parseRef(text, curSheet) {
  const m = REF_PARTS.exec(text);
  if (!m) return null;
  let sheet = m[1];
  if (sheet) { if (sheet.startsWith("'")) sheet = sheet.slice(1, -1).replace(/''/g, "'"); }
  else sheet = curSheet;
  const rc = a => { const mm = CELL_RE.exec(a); return [parseInt(mm[2], 10), colIndex(mm[1])]; };
  return { sheet, a: rc(m[2]), b: m[3] ? rc(m[3]) : null };
}

const flat = args => args.flatMap(a => Array.isArray(a) ? a : [a]);
const roundup = (x, n = 0) => { const q = 10 ** Math.trunc(n); return Math.ceil(Math.abs(x) * q - 1e-9) / q * (x >= 0 ? 1 : -1); };
const rounddown = (x, n = 0) => { const q = 10 ** Math.trunc(n); return Math.floor(Math.abs(x) * q + 1e-9) / q * (x >= 0 ? 1 : -1); };
const XL_FUNCS = {
  SUM: (...a) => flat(a).reduce((s, v) => s + v, 0),
  PRODUCT: (...a) => flat(a).reduce((s, v) => s * v, 1),
  MAX: (...a) => Math.max(...flat(a)), MIN: (...a) => Math.min(...flat(a)),
  AVERAGE: (...a) => { const v = flat(a); return v.reduce((s, x) => s + x, 0) / v.length; },
  ROUND: (x, n = 0) => roundHalfUp(x, Math.trunc(n)), ROUNDUP: roundup, ROUNDDOWN: rounddown, TRUNC: rounddown,
  INT: x => Math.floor(x), ABS: Math.abs, SQRT: Math.sqrt, PI: () => Math.PI, POWER: (x, y) => x ** y,
  RADIANS: x => x * Math.PI / 180, DEGREES: x => x * 180 / Math.PI,
  SIN: Math.sin, COS: Math.cos, TAN: Math.tan, ATAN: Math.atan,
};

class Book {
  constructor(sheets) { this.sheets = new Map(sheets.map(s => [s.name, s])); }
  cell(sheet, r, c) { const sh = this.sheets.get(sheet); return sh ? sh.get(r, c) : null; }
  number(sheet, r, c, depth) {
    const cell = this.cell(sheet, r, c);
    if (!cell) return 0;
    if ((cell.value === null || cell.value === undefined) && cell.formula && depth < 30) {
      cell.value = xlEvaluate(cell.formula, sheet, this, depth + 1);
    }
    const v = cell.value;
    if (typeof v === 'boolean') return v ? 1 : 0;
    if (typeof v === 'number') return v;
    if (v === null || v === undefined || v === '') return 0;
    throw new Error('non-number');
  }
}

// 四則演算と主な関数のみ対応。評価できなければ null
function xlEvaluate(formula, sheet, book, depth = 0) {
  if (depth > 30) return null;
  const toks = xlTokenize(formula).filter(t => t.kind !== 'ws');
  let i = 0;
  const peek = () => toks[i];
  const fail = () => { throw new Error('unsupported'); };
  const num = v => { if (Array.isArray(v) || typeof v !== 'number') fail(); return v; };
  const isOp = (t, ops) => t && t.kind === 'op' && ops.includes(t.text);
  function expr() {
    let v = term();
    while (isOp(peek(), '+-')) { const op = toks[i++].text; const r = term(); v = op === '+' ? num(v) + num(r) : num(v) - num(r); }
    return v;
  }
  function term() {
    let v = factor();
    while (isOp(peek(), '*/')) { const op = toks[i++].text; const r = factor(); v = op === '*' ? num(v) * num(r) : num(v) / num(r); }
    return v;
  }
  function factor() {
    if (isOp(peek(), '+-')) { const op = toks[i++].text; const v = num(factor()); return op === '-' ? -v : v; }
    let v = primary();
    if (isOp(peek(), '^')) { i++; v = num(v) ** num(factor()); }
    return v;
  }
  function refValue(text) {
    const ref = parseRef(text, sheet);
    if (!ref) fail();
    if (!ref.b) return book.number(ref.sheet, ref.a[0], ref.a[1], depth);
    const vals = [];
    for (let r = Math.min(ref.a[0], ref.b[0]); r <= Math.max(ref.a[0], ref.b[0]); r++) {
      for (let c = Math.min(ref.a[1], ref.b[1]); c <= Math.max(ref.a[1], ref.b[1]); c++) {
        const cell = book.cell(ref.sheet, r, c);
        if (!cell) continue;
        if ((cell.value === null || cell.value === undefined) && cell.formula) cell.value = xlEvaluate(cell.formula, ref.sheet, book, depth + 1);
        if (typeof cell.value === 'number') vals.push(cell.value);
      }
    }
    return vals;
  }
  function primary() {
    const t = toks[i++];
    if (!t) fail();
    if (t.kind === 'num') return parseFloat(t.text);
    if (t.kind === 'ref') return refValue(t.text);
    if (t.kind === 'lp') { const v = expr(); if (!peek() || peek().kind !== 'rp') fail(); i++; return v; }
    if (t.kind === 'func') {
      const fn = XL_FUNCS[t.fname.toUpperCase()];
      if (!fn) fail();
      const args = [];
      if (peek() && peek().kind === 'rp') { i++; }
      else {
        for (;;) {
          args.push(expr());
          const n = toks[i++];
          if (!n) fail();
          if (n.kind === 'comma') continue;
          if (n.kind === 'rp') break;
          fail();
        }
      }
      return fn(...args);
    }
    return fail();
  }
  try {
    const v = expr();
    if (i !== toks.length) return null;
    return (typeof v === 'number' && Number.isFinite(v)) ? v : null;
  } catch (e) { return null; }
}

const ROUND_FUNCS = new Set(['ROUND', 'ROUNDUP', 'ROUNDDOWN', 'TRUNC', 'POWER', 'FLOOR', 'CEILING']);

// 数式中の寸法値候補（直接書かれた定数／参照先の数値セル）
function formulaDims(formula, sheet, book) {
  const toks = xlTokenize(formula).filter(t => t.kind !== 'ws');
  // =数量計算書!D9 のような単純な転記は計算ではないので対象外
  if (toks.filter(t => !['op', 'lp', 'rp'].includes(t.kind)).length <= 1 && !toks.some(t => t.kind === 'num')) return [];
  const out = [];
  const stack = [];
  toks.forEach((t, i) => {
    const prev = toks[i - 1];
    if (t.kind === 'func') { stack.push([t.fname.toUpperCase(), 0]); return; }
    if (t.kind === 'lp') { stack.push(['', 0]); return; }
    if (t.kind === 'rp') { stack.pop(); return; }
    if (t.kind === 'comma') { if (stack.length) stack[stack.length - 1][1]++; return; }
    const top = stack[stack.length - 1];
    const inRoundArg = !!top && ROUND_FUNCS.has(top[0]) && top[1] >= 1;
    if (t.kind === 'num') {
      const v = parseFloat(t.text);
      if (inRoundArg) return;
      const prevOp = prev && prev.kind === 'op' ? prev.text : '';
      if ((prevOp === '/' && v === 2) || prevOp === '^') return;
      const nxt = toks[i + 1];
      if (v === 1 && nxt && nxt.kind === 'op' && nxt.text === '/') return;
      out.push({ kind: 'const', value: v, raw: t.text, decimals: decimalsOf(t.text), sheet, row: null, col: null });
    } else if (t.kind === 'ref') {
      if (inRoundArg) return;
      const ref = parseRef(t.text, sheet);
      if (!ref || ref.b) return;            // 範囲参照（SUM等）は対象外
      const cell = book.cell(ref.sheet, ref.a[0], ref.a[1]);
      if (!cell || cell.formula || !cell.isNumber) return;
      out.push({ kind: 'ref', value: cell.value, raw: cell.text, decimals: decimalsOfFloat(cell.value),
                 sheet: ref.sheet, row: ref.a[0], col: ref.a[1] });
    }
  });
  return out;
}
