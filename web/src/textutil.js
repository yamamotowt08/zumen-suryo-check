// ============================================================ textutil：文字列の正規化と、数値・単位・計算式の解析
const hasOwn = (o, k) => Object.prototype.hasOwnProperty.call(o, k);

// ハイフン・ダッシュ類は '-' に統一（長音「ー」はそのまま）
const DASH_RE = /[‐‑‒–—―−﹣－]/g;

function nfkc(s) {
  if (s === null || s === undefined) return '';
  return String(s).normalize('NFKC').replace(DASH_RE, '-');
}
function clean(s) { return nfkc(s).replace(/\s+/g, ' ').trim(); }
const KEY_DROP = /[\s・･,、。.\-‐―−–—_/\\()[\]{}「」『』【】〔〕<>《》:;"'`~!?#&*+=|]/g;
function nameKey(s) { return nfkc(s).toLowerCase().replace(KEY_DROP, ''); }
function nospace(s) { return nfkc(s).replace(/\s+/g, ''); }
const escapeRe = s => s.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');

// ---------------------------------------------------------------- 単位
const UNIT_ALIASES = {
  'mm': 'mm', 'cm': 'cm', 'm': 'm', 'km': 'km',
  'm2': 'm2', 'm3': 'm3', 'm^2': 'm2', 'm^3': 'm3', 'ha': 'ha',
  't': 't', 'トン': 't', 'kg': 'kg',
  '本': '本', '箇所': '箇所', 'ヶ所': '箇所', 'ケ所': '箇所', 'カ所': '箇所',
  'か所': '箇所', 'ヵ所': '箇所', '個所': '箇所',
  '個': '個', '基': '基', '枚': '枚', '組': '組', '式': '式', '台': '台',
  '回': '回', '日': '日', '人': '人', '袋': '袋', '束': '束', '巻': '巻',
  '孔': '孔', '穴': '穴', '区画': '区画', '箱': '箱', '缶': '缶',
  'l': 'L', 'L': 'L', 'kl': 'kL', 'kL': 'kL',
  '空m3': '空m3', '掛m2': '掛m2', '延m': '延m',
  '立米': 'm3', '立方メートル': 'm3', '平米': 'm2', '平方メートル': 'm2', 'メートル': 'm',
  'M': 'm', 'M2': 'm2', 'M3': 'm3', 'MM': 'mm', 'CM': 'cm', 'KM': 'km', 'KG': 'kg',
};
const LENGTH_SCALE = { 'mm': 1000, 'cm': 100, 'm': 1, 'km': 0.001, '延m': 1 };
const UNIT_ALT = Object.keys(UNIT_ALIASES).sort((a, b) => b.length - a.length).map(escapeRe).join('|');
const UNIT_FULL_RE = new RegExp('^(?:' + UNIT_ALT + ')$');
const UNIT_SUFFIX_RE = new RegExp('^\\s?(' + UNIT_ALT + ')(?![A-Za-z0-9])');
const UNIT_PAREN_RE = new RegExp('[(\\[]\\s*(' + UNIT_ALT + ')\\s*[)\\]]');

function normUnit(s) {
  s = nospace(s);
  if (!s) return '';
  if (hasOwn(UNIT_ALIASES, s)) return UNIT_ALIASES[s];
  const m = UNIT_PAREN_RE.exec(s);
  return m ? UNIT_ALIASES[m[1]] : '';
}
function isUnit(s) { return !!normUnit(s) && UNIT_FULL_RE.test(nospace(s)); }

// ---------------------------------------------------------------- 数値
const NUM_PAT = '(?:\\d{1,3}(?:,\\d{3})+|\\d+)(?:\\.\\d+)?';
const NUM_FULL_RE = new RegExp('^[+\\-]?' + NUM_PAT + '$');
const NUM_UNIT_FULL_RE = new RegExp('^(' + NUM_PAT + ')\\s?(' + UNIT_ALT + ')$');

function numValue(raw) { return parseFloat(raw.replace(/,/g, '')); }
function decimalsOf(raw) {
  raw = raw.replace(/,/g, '');
  const i = raw.indexOf('.');
  return i >= 0 ? raw.length - i - 1 : 0;
}
function decimalsOfFloat(v, maxd = 6) {
  const s = v.toFixed(maxd).replace(/0+$/, '').replace(/\.$/, '');
  return decimalsOf(s);
}
// 数量欄の文字列を数値に。「△12.5」「▲12.5」は負、「(12.5)」「12.5※」「12.5*」も読む
function parseNumber(s) {
  let t = nospace(s);
  if (!t) return null;
  let sign = 1;
  t = t.replace(/^[(]([^()]+)[)]$/, '$1').replace(/(?:[※*†‡]|注\d*)+$/, '');
  if (/^[△▲]/.test(t)) { sign = -1; t = t.slice(1); }
  if (NUM_FULL_RE.test(t)) {
    if (t[0] === '-') sign = -sign;
    const raw = t.replace(/^[+\-]+/, '');
    return { value: sign * numValue(raw), raw: (sign < 0 ? '-' : '') + raw, decimals: decimalsOf(raw), unit: '' };
  }
  const m = NUM_UNIT_FULL_RE.exec(t);
  if (m) return { value: sign * numValue(m[1]), raw: (sign < 0 ? '-' : '') + m[1], decimals: decimalsOf(m[1]), unit: UNIT_ALIASES[m[2]] };
  return null;
}

// 図面上で寸法ではないと判断する接頭辞
const NON_DIM_PREFIX = /(?:No\.?|NO\.?|№|S=|S=1:|S=1\/|1\/|[(（]?図|第|改訂|改定|変更|Rev\.?|REV\.?|版|ver\.?|Ver\.?)$/;
const STATION = /(?:No|NO|№)\.?\s*\d+\+$/;
const DATE_RE = /(?<!\d)(?:\d{4}|[RHS]\d{1,2})[./]\d{1,2}[./]\d{1,2}(?!\d)/g;
const DIM_LETTERS = 'RLHWBTt';
const isAsciiAlpha = ch => /^[A-Za-z]$/.test(ch);
const isAlnum = ch => /^[\p{L}\p{N}]$/u.test(ch);

function findNumbers(text) {
  const s = nfkc(text);
  const dates = [];
  for (const m of s.matchAll(DATE_RE)) dates.push([m.index, m.index + m[0].length]);
  const out = [];
  const re = new RegExp('(?<![\\d.])' + NUM_PAT + '(?!\\d)', 'g');
  let m;
  while ((m = re.exec(s))) {
    const raw = m[0], start = m.index, end = start + raw.length;
    const prefix = s.slice(Math.max(0, start - 4), start);
    const um = UNIT_SUFFIX_RE.exec(s.slice(end));
    const unit = um ? UNIT_ALIASES[um[1]] : '';
    let nonDim = NON_DIM_PREFIX.test(prefix);
    const pre1 = start > 0 ? s[start - 1] : '';
    const pre2 = start > 1 ? s[start - 2] : '';
    // m3・D13・RC40 など英字に続く数字は単位・記号の一部
    if (pre1 && isAsciiAlpha(pre1)) {
      if (!(DIM_LETTERS.includes(pre1) && !(pre2 && isAsciiAlpha(pre2)))) nonDim = true;
    }
    // 18-8-40 のような規格表記
    if ((pre1 === '-' && pre2 && isAlnum(pre2)) || (s[end] === '-' && /\d/.test(s[end + 1] || ''))) nonDim = true;
    if (STATION.test(s.slice(0, start))) nonDim = true;
    if (s[end] === ':') nonDim = true;               // 勾配・比率の「1:」の 1
    if (dates.some(([a, b]) => a <= start && start < b)) nonDim = true;
    const tail = s[end] || '';
    if ('年月日時分%°度号/'.includes(tail) && tail) nonDim = true;
    if (unit === '日' || unit === '人' || unit === '回') nonDim = true;
    out.push({ start, end, value: numValue(raw), raw, decimals: decimalsOf(raw), unit, prefix, nonDim });
  }
  return out;
}

// ---------------------------------------------------------------- 計算式（文字列）
function toFormulaText(s) {
  s = nfkc(s).replace(/[×✕✖]/g, '*').replace(/÷/g, '/').replace(/[−–—‐]/g, '-');
  // 数字の間の x / X を掛け算に（文字数は変えない）
  return s.replace(/(?<=[\d)])(\s*)[xX](\s*)(?=[\d(])/g, (_, a, b) => a + '*' + b);
}

const FTOK = new RegExp('(\\s+)|(' + NUM_PAT + ')|([+\\-*/^])|(\\()|(\\))|(=)|([\\s\\S])', 'g');
const FTOK_KINDS = [null, 'ws', 'num', 'op', 'lp', 'rp', 'eq', 'other'];

function findFormulas(text) {
  const s = toFormulaText(text);
  const toks = [];
  let m;
  FTOK.lastIndex = 0;
  while ((m = FTOK.exec(s))) {
    let k = 1;
    while (m[k] === undefined) k++;
    toks.push({ kind: FTOK_KINDS[k], text: m[0], start: m.index, end: m.index + m[0].length });
  }
  const runs = [];
  let cur = [], last = null;
  for (const t of toks) {
    if (t.kind === 'other') { if (cur.length) runs.push(cur); cur = []; last = null; continue; }
    if (t.kind === 'ws') { cur.push(t); continue; }
    // 「1.5*2.0 30.0」のように演算子なしで数値が並んだら別の式
    if ((t.kind === 'num' || t.kind === 'lp') && (last === 'num' || last === 'rp')) { runs.push(cur); cur = []; }
    cur.push(t);
    last = t.kind;
  }
  if (cur.length) runs.push(cur);

  const found = [];
  for (const run of runs) {
    const body = run.filter(t => t.kind !== 'ws');
    while (body.length && ['eq', 'op', 'rp'].includes(body[0].kind) &&
           !(body[0].kind === 'op' && body[0].text === '-' && body.length > 1 && body[1].kind === 'num')) body.shift();
    if (!body.length) continue;
    const segs = [];
    let seg = [];
    for (const t of body) { if (t.kind === 'eq') { segs.push(seg); seg = []; } else seg.push(t); }
    segs.push(seg);
    const lhs = segs[0];
    const results = segs.slice(1).flat().filter(t => t.kind === 'num');
    const nums = lhs.filter(t => t.kind === 'num');
    const ops = lhs.filter(t => t.kind === 'op').map(t => t.text);
    if (nums.length < 2 || !ops.some(o => '*/+^'.includes(o))) continue;
    while (lhs.length && (lhs[lhs.length - 1].kind === 'op' || lhs[lhs.length - 1].kind === 'lp')) lhs.pop();
    const numbers = [];
    lhs.forEach((t, i) => {
      if (t.kind !== 'num') return;
      const prev = lhs[i - 1], nxt = lhs[i + 1];
      const v = numValue(t.text);
      let role = 'dim';
      if (prev && prev.kind === 'op' && prev.text === '/' && v === 2) role = 'const';   // (a+b)/2 の 2
      if (nxt && nxt.kind === 'op' && nxt.text === '/' && v === 1) role = 'const';     // 1/2 の 1
      if (prev && prev.kind === 'op' && prev.text === '^') role = 'const';
      numbers.push({ start: t.start, end: t.end, value: v, raw: t.text, decimals: decimalsOf(t.text), role });
    });
    for (const t of results) {
      numbers.push({ start: t.start, end: t.end, value: numValue(t.text), raw: t.text, decimals: decimalsOf(t.text), role: 'result' });
    }
    found.push({
      start: lhs[0].start,
      end: results.length ? results[results.length - 1].end : lhs[lhs.length - 1].end,
      value: evalArith(lhs),
      result: results.length ? numValue(results[results.length - 1].text) : null,
      numbers,
    });
  }
  return found;
}

// 四則演算（+ - * / ^ と括弧）のみ評価。失敗時 null
function evalArith(toks) {
  let i = 0;
  const peek = () => toks[i];
  const isOp = (t, ops) => t && t.kind === 'op' && ops.includes(t.text);
  function expr() {
    let v = term();
    while (isOp(peek(), '+-')) { const op = toks[i++].text; const r = term(); v = op === '+' ? v + r : v - r; }
    return v;
  }
  function term() {
    let v = factor();
    while (isOp(peek(), '*/')) { const op = toks[i++].text; const r = factor(); v = op === '*' ? v * r : v / r; }
    return v;
  }
  function factor() {
    if (isOp(peek(), '+-')) { const op = toks[i++].text; const v = factor(); return op === '-' ? -v : v; }
    let v = primary();
    if (isOp(peek(), '^')) { i++; v = Math.pow(v, factor()); }
    return v;
  }
  function primary() {
    const t = toks[i++];
    if (!t) throw new Error('eof');
    if (t.kind === 'num') return numValue(t.text);
    if (t.kind === 'lp') { const v = expr(); if (!peek() || peek().kind !== 'rp') throw new Error('paren'); i++; return v; }
    throw new Error('bad');
  }
  try {
    const v = expr();
    if (i !== toks.length) return null;
    return Number.isFinite(v) ? v : null;
  } catch (e) { return null; }
}

function roundHalfUp(v, nd) {
  const q = Math.pow(10, nd);
  return Math.floor(Math.abs(v) * q + 0.5 + 1e-9) / q * (v >= 0 ? 1 : -1);
}
function hasLetters(s, minlen = 2) {
  const m = nfkc(s).match(/[A-Za-z぀-ヿ㐀-鿿]/g);
  return (m ? m.length : 0) >= minlen;
}
function fmtNum(v, nd) {
  if (v === null || v === undefined || Number.isNaN(v)) return '';
  if (nd !== undefined && nd !== null) return v.toFixed(Math.max(0, nd));
  return v.toFixed(6).replace(/0+$/, '').replace(/\.$/, '');
}
