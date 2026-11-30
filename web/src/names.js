// ============================================================ names：工種名・名称の表記ゆれ
//
// 名称は「工種・種別・細別・規格」の欄ごとに分けて比べる。各欄は次の順に正規化する。
//   全角半角・記号の除去 → 辞書の言い換え → 送り仮名の除去 → 末尾の「工」の除去
// 規格（コンクリートの配合、砕石の種類、管径、鉄筋径、厚さ、寸法）は別に取り出し、違えば「規格違い」とする。

// 代表表記 = 別表記, 別表記, …（1行に1組）
const DEFAULT_SYNONYMS = [
  '埋戻し = 埋め戻し, 埋戻土, 埋め戻し土, 埋戻し土',
  '床掘り = 床堀り, 床掘, 床堀',
  '均しコンクリート = 均しコン, 均コン, レベルコンクリート, 捨てコンクリート, 捨コン, 捨てコン, 均しコンクリ',
  '基礎コンクリート = 基礎コン',
  '基礎砕石 = 基礎材, 砕石基礎, 基礎砕石工',
  '型枠 = 型わく',
  '生コンクリート = 生コン, レディーミクストコンクリート',
  '再生クラッシャーラン = 再生砕石',
  '吸出し防止材 = 吸出防止材, 吸出し防止シート',
  '水抜きパイプ = 水抜パイプ, 水抜き管, 水抜管, 水抜孔, 水抜き孔',
  '伸縮目地 = 伸縮目地材, 目地材',
  '止水板 = 止水材',
  '法面 = のり面',
  'ボックスカルバート = 函渠, ボックス',
  'アスファルト舗装 = As舗装, アスファルト',
  'U型側溝 = U字溝, U形側溝, U側溝',
  '残土処理 = 残土運搬, 建設発生土運搬',
  '取壊し = 取り壊し, 取りこわし',
].join('\n');

const HIRA = /[ぁ-ゟ]/;
const KANJI = /[㐀-鿿々]/;

// 送り仮名（漢字に続く 2 文字以下のひらがな）を除く
function stripOkurigana(s) {
  let out = '';
  for (let i = 0; i < s.length; i++) {
    if (HIRA.test(s[i]) && i > 0 && KANJI.test(s[i - 1])) {
      let j = i;
      while (j < s.length && HIRA.test(s[j])) j++;
      if (j - i <= 2) { i = j - 1; continue; }
    }
    out += s[i];
  }
  return out;
}

const isLatin = s => /^[a-z0-9]+$/.test(s);

class NameContext {
  constructor(synText = DEFAULT_SYNONYMS) {
    this.rawPairs = [];     // [別表記の key, 代表表記の key, 表示用]
    this.canonPairs = [];
    for (const line of (synText || '').split(/\r?\n/)) {
      const m = /^\s*([^=#]+?)\s*=\s*(.+?)\s*$/.exec(line);
      if (!m) continue;
      const rep = m[1];
      for (const alt of m[2].split(/[,、，]/).map(x => x.trim()).filter(Boolean)) {
        const ak = nameKey(alt), rk = nameKey(rep);
        if (ak && rk && ak !== rk) this.rawPairs.push([ak, rk, `${alt}→${rep}`]);
        const ac = stripOkurigana(ak), rc = stripOkurigana(rk);
        if (ac.length >= 2 && ac !== rc) this.canonPairs.push([ac, rc, `${alt}→${rep}`]);
      }
    }
    const byLen = (a, b) => b[0].length - a[0].length;
    this.rawPairs.sort(byLen); this.canonPairs.sort(byLen);
    this.cache = new Map();
  }
  replace(s, pairs, notes) {
    for (const [alt, rep, label] of pairs) {
      if (!s.includes(alt) || s.includes(rep) && rep.includes(alt)) continue;
      if (isLatin(alt) && s !== alt && !s.startsWith(alt)) continue;
      s = s.split(alt).join(rep);
      notes.add('辞書：' + label);
    }
    return s;
  }
  // 1つの欄の正規化。戻り値 { c: 正規化後, notes: Set }
  canonPart(text) {
    if (this.cache.has(text)) return this.cache.get(text);
    const notes = new Set();
    const k0 = nameKey(stripSpecs(text));
    let k = this.replace(k0, this.rawPairs, notes);
    const k1 = stripOkurigana(k);
    if (k1 !== k) notes.add('送り仮名');
    k = this.replace(k1, this.canonPairs, notes);
    if (k.length >= 3 && k.endsWith('工')) { k = k.slice(0, -1); notes.add('「工」の有無'); }
    const r = { c: k, notes };
    this.cache.set(text, r);
    return r;
  }
}

// ---------------------------------------------------------------- 規格
const SPEC_LABEL = { concrete: 'コンクリート配合', stone: '砕石', pipe: '管径', rebar: '鉄筋径', t: '厚さ', size: '寸法' };
function specsOf(name) {
  const s = nfkc(name).toUpperCase().replace(/\s+/g, '').replace(/[（]/g, '(').replace(/[）]/g, ')');
  const out = {};
  let m;
  if ((m = /(\d{2})-(\d{1,2}(?:\.\d)?)-(\d{2})\(?([A-Z]{1,2})?\)?/.exec(s))) out.concrete = `${m[1]}-${m[2]}-${m[3]}${m[4] || ''}`;
  if ((m = /(?:^|[^A-Z])(RC|RM|C|M)-?(\d{2,3})(?!\d)/.exec(s))) out.stone = `${m[1]}-${m[2]}`;
  if ((m = /(?:VU|VP|HP|PE|Φ|∅)-?(\d{2,4})(?!\d)/.exec(s))) out.pipe = 'φ' + m[1];
  if ((m = /(?:^|[^A-Z])D(\d{2})(?!\d)/.exec(s))) out.rebar = 'D' + m[1];
  if ((m = /T=(\d+(?:\.\d+)?)/.exec(s))) out.t = 't=' + m[1];
  if ((m = /(\d{2,4})[X×*](\d{2,4})(?!\d)/.exec(s))) out.size = `${m[1]}×${m[2]}`;
  return out;
}
// 名称の比較から規格の文字を除く（規格は specsOf で別に比べる）
function stripSpecs(text) {
  return nfkc(text)
    .replace(/\d{2}-\d{1,2}(?:\.\d)?-\d{2}\s*[(（]?\s*[A-Za-z]{0,2}\s*[)）]?/g, ' ')
    .replace(/(?:^|[^A-Za-z])(?:RC|RM|C|M)-?\d{2,3}(?!\d)/gi, ' ')
    .replace(/(?:VU|VP|HP|PE|φ|Φ|∅)\s*-?\s*\d{2,4}/gi, ' ')
    .replace(/[tT]\s*=\s*\d+(?:\.\d+)?/g, ' ');
}
function specCompare(a, b) {
  const sa = specsOf(a), sb = specsOf(b);
  const same = [], diff = [];
  for (const k of Object.keys(sa)) {
    if (!(k in sb)) continue;
    if (sa[k] === sb[k]) same.push(k); else diff.push(`${SPEC_LABEL[k]}が違う（${sa[k]} ⇔ ${sb[k]}）`);
  }
  return { same, diff };
}

// ---------------------------------------------------------------- 欄の役割
const PART_ROLE = [
  ['kousyu', /工種/],
  ['saibetu', /細別|形状寸法|寸法|仕様|区分|部位|位置|断面|測点|区間/],
  ['kikaku', /規格|材質/],
  ['syubetu', /種別|名称|品名|項目|品目|材料|種類|レベル/],
];
function partRole(label) {
  const s = nospace(label || '');
  for (const [r, re] of PART_ROLE) if (re.test(s)) return r;
  return 'name';
}
const ROLE_W = { kousyu: 1, syubetu: 4, saibetu: 2, kikaku: 1.5, name: 3 };

function basicSim(x, y) {
  if (x === y) return 1;
  const [s, l] = x.length <= y.length ? [x, y] : [y, x];
  if (l.includes(s)) return 0.55 + 0.45 * s.length / l.length;
  return 0.6 * coverage(s, l) * (s.length / l.length) ** 0.25 + 0.4 * seqRatio(x, y);
}
// 「コンクリート」のような共通の材料名は、名称を見分ける手掛かりにならない。
// それを除いた残り（基礎／均し 等）が違えば別の項目とみなす
const GENERIC = /コンクリート|モルタル/g;
function partSim(x, y) {
  if (!x || !y) return 0;
  if (x === y) return 1;
  const sim = basicSim(x, y);
  const rx = x.replace(GENERIC, ''), ry = y.replace(GENERIC, '');
  if ((rx !== x || ry !== y) && rx && ry && rx !== ry && basicSim(rx, ry) < 0.5) return Math.min(sim, 0.3);
  return sim;
}

// 2つの数量行の名称の似かた。戻り値 { score, nameScore, reasons:[], specDiff:[] }
function nameMatch(a, b, ctx) {
  const pa = (a.parts && a.parts.length ? a.parts : [{ role: 'name', text: a.name }]).map(p => Object.assign({}, p, ctx.canonPart(p.text)));
  const pb = (b.parts && b.parts.length ? b.parts : [{ role: 'name', text: b.name }]).map(p => Object.assign({}, p, ctx.canonPart(p.text)));
  const keyA = pa.map(p => p.c).join(''), keyB = pb.map(p => p.c).join('');
  const notes = new Set();
  // 欄ごと（同じ役割どうし）
  let wsum = 0, ssum = 0;
  for (const p of pa) {
    if (!p.c) continue;
    const q = pb.find(x => x.role === p.role && x.c);
    if (!q || p.role === 'name') continue;
    const s = partSim(p.c, q.c);
    wsum += ROLE_W[p.role]; ssum += ROLE_W[p.role] * s;
    if (s > 0.99 && p.text !== q.text) { p.notes.forEach(n => notes.add(n)); q.notes.forEach(n => notes.add(n)); }
  }
  // 欄の対応が取れない部分は、名称全体で比べる
  const whole = keyA === keyB ? 1 : (0.6 * coverage(keyA.length <= keyB.length ? keyA : keyB, keyA.length <= keyB.length ? keyB : keyA) + 0.4 * seqRatio(keyA, keyB));
  if (keyA === keyB && nameKey(a.name) !== nameKey(b.name)) {
    pa.forEach(p => p.notes.forEach(n => notes.add(n))); pb.forEach(p => p.notes.forEach(n => notes.add(n)));
  }
  let nameScore = wsum >= 3 ? 0.8 * (ssum / wsum) + 0.2 * whole : whole;
  if (keyA === keyB) nameScore = 1;
  const sc = specCompare(a.name, b.name);
  let score = nameScore;
  const reasons = [];
  if (nameScore > 0.999) reasons.push(notes.size ? '名称一致（表記ゆれ：' + [...notes].join('・') + '）' : '名称一致');
  else if (nameScore >= 0.6) reasons.push(`名称が類似（${Math.round(nameScore * 100)}%）` + (notes.size ? '・' + [...notes].join('・') : ''));
  if (sc.diff.length) score -= 0.5;
  else if (sc.same.length) { score = Math.min(1, score + 0.05); reasons.push('規格一致（' + sc.same.map(k => SPEC_LABEL[k]).join('・') + '）'); }
  return { score, nameScore, reasons, specDiff: sc.diff, key: keyA };
}

function canonKey(row, ctx) {
  const parts = row.parts && row.parts.length ? row.parts : [{ role: 'name', text: row.name }];
  return parts.map(p => ctx.canonPart(p.text).c).join('') + '|' + Object.values(specsOf(row.name)).join(',');
}
