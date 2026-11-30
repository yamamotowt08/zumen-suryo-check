# -*- coding: utf-8 -*-
"""工種名・名称の表記ゆれ。

名称は「工種・種別・細別・規格」の欄ごとに分けて比べる。各欄は次の順に正規化する。
  全角半角・記号の除去 → 辞書の言い換え → 送り仮名の除去 → 末尾の「工」の除去
規格（コンクリートの配合、砕石の種類、管径、鉄筋径、厚さ、寸法）は別に取り出し、違えば「規格違い」とする。
"""
import re
from difflib import SequenceMatcher

from .textutil import name_key, nfkc, nospace

# 代表表記 = 別表記, 別表記, …（1行に1組）
DEFAULT_SYNONYMS = '\n'.join([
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
])

_HIRA = re.compile(r'[ぁ-ゟ]')
_KANJI = re.compile(r'[㐀-鿿々]')


def _matched(a, b):
    return sum(x.size for x in SequenceMatcher(None, a, b, autojunk=False).get_matching_blocks())


def coverage(short, long_):
    if not short:
        return 0.0
    return _matched(short, long_) / len(short)


def seq_ratio(a, b):
    t = len(a) + len(b)
    return 1.0 if not t else 2.0 * _matched(a, b) / t


def strip_okurigana(s):
    """送り仮名（漢字に続く 2 文字以下のひらがな）を除く。"""
    out = []
    i = 0
    while i < len(s):
        if _HIRA.match(s[i]) and i > 0 and _KANJI.match(s[i - 1]):
            j = i
            while j < len(s) and _HIRA.match(s[j]):
                j += 1
            if j - i <= 2:
                i = j
                continue
        out.append(s[i])
        i += 1
    return ''.join(out)


def _is_latin(s):
    return re.match(r'^[a-z0-9]+$', s) is not None


class NameContext:
    def __init__(self, syn_text=DEFAULT_SYNONYMS):
        self.raw_pairs = []       # (別表記の key, 代表表記の key, 表示用)
        self.canon_pairs = []
        for line in (syn_text or '').splitlines():
            m = re.match(r'^\s*([^=#]+?)\s*=\s*(.+?)\s*$', line)
            if not m:
                continue
            rep = m.group(1)
            for alt in [x.strip() for x in re.split(r'[,、，]', m.group(2)) if x.strip()]:
                ak, rk = name_key(alt), name_key(rep)
                if ak and rk and ak != rk:
                    self.raw_pairs.append((ak, rk, '%s→%s' % (alt, rep)))
                ac, rc = strip_okurigana(ak), strip_okurigana(rk)
                if len(ac) >= 2 and ac != rc:
                    self.canon_pairs.append((ac, rc, '%s→%s' % (alt, rep)))
        self.raw_pairs.sort(key=lambda p: -len(p[0]))
        self.canon_pairs.sort(key=lambda p: -len(p[0]))
        self.cache = {}

    @staticmethod
    def _replace(s, pairs, notes):
        for alt, rep, label in pairs:
            if alt not in s or (rep in s and alt in rep):
                continue
            if _is_latin(alt) and s != alt and not s.startswith(alt):
                continue
            s = s.replace(alt, rep)
            notes.append('辞書：' + label)
        return s

    def canon_part(self, text):
        """1つの欄の正規化。戻り値 (正規化後, 注記のリスト)"""
        if text in self.cache:
            return self.cache[text]
        notes = []
        k = self._replace(name_key(strip_specs(text)), self.raw_pairs, notes)
        k1 = strip_okurigana(k)
        if k1 != k:
            notes.append('送り仮名')
        k = self._replace(k1, self.canon_pairs, notes)
        if len(k) >= 3 and k.endswith('工'):
            k = k[:-1]
            notes.append('「工」の有無')
        r = (k, notes)
        self.cache[text] = r
        return r


# ---------------------------------------------------------------- 規格

SPEC_LABEL = {'concrete': 'コンクリート配合', 'stone': '砕石', 'pipe': '管径', 'rebar': '鉄筋径', 't': '厚さ', 'size': '寸法'}


def specs_of(name):
    s = re.sub(r'\s+', '', nfkc(name).upper()).replace('（', '(').replace('）', ')')
    out = {}
    m = re.search(r'(\d{2})-(\d{1,2}(?:\.\d)?)-(\d{2})\(?([A-Z]{1,2})?\)?', s)
    if m:
        out['concrete'] = '%s-%s-%s%s' % (m.group(1), m.group(2), m.group(3), m.group(4) or '')
    m = re.search(r'(?:^|[^A-Z])(RC|RM|C|M)-?(\d{2,3})(?!\d)', s)
    if m:
        out['stone'] = '%s-%s' % (m.group(1), m.group(2))
    m = re.search(r'(?:VU|VP|HP|PE|Φ|∅)-?(\d{2,4})(?!\d)', s)
    if m:
        out['pipe'] = 'φ' + m.group(1)
    m = re.search(r'(?:^|[^A-Z])D(\d{2})(?!\d)', s)
    if m:
        out['rebar'] = 'D' + m.group(1)
    m = re.search(r'T=(\d+(?:\.\d+)?)', s)
    if m:
        out['t'] = 't=' + m.group(1)
    m = re.search(r'(\d{2,4})[X×*](\d{2,4})(?!\d)', s)
    if m:
        out['size'] = '%s×%s' % (m.group(1), m.group(2))
    return out


def strip_specs(text):
    """名称の比較から規格の文字を除く（規格は specs_of で別に比べる）。"""
    s = nfkc(text)
    s = re.sub(r'\d{2}-\d{1,2}(?:\.\d)?-\d{2}\s*[(（]?\s*[A-Za-z]{0,2}\s*[)）]?', ' ', s)
    s = re.sub(r'(?:^|[^A-Za-z])(?:RC|RM|C|M)-?\d{2,3}(?!\d)', ' ', s, flags=re.I)
    s = re.sub(r'(?:VU|VP|HP|PE|φ|Φ|∅)\s*-?\s*\d{2,4}', ' ', s, flags=re.I)
    s = re.sub(r'[tT]\s*=\s*\d+(?:\.\d+)?', ' ', s)
    return s


def spec_compare(a, b):
    sa, sb = specs_of(a), specs_of(b)
    same, diff = [], []
    for k in sa:
        if k not in sb:
            continue
        if sa[k] == sb[k]:
            same.append(k)
        else:
            diff.append('%sが違う（%s ⇔ %s）' % (SPEC_LABEL[k], sa[k], sb[k]))
    return same, diff


# ---------------------------------------------------------------- 欄の役割

PART_ROLE = [
    ('kousyu', re.compile(r'工種')),
    ('saibetu', re.compile(r'細別|形状寸法|寸法|仕様|区分|部位|位置|断面|測点|区間')),
    ('kikaku', re.compile(r'規格|材質')),
    ('syubetu', re.compile(r'種別|名称|品名|項目|品目|材料|種類|レベル')),
]
ROLE_W = {'kousyu': 1.0, 'syubetu': 4.0, 'saibetu': 2.0, 'kikaku': 1.5, 'name': 3.0}


def part_role(label):
    s = nospace(label or '')
    for r, rx in PART_ROLE:
        if rx.search(s):
            return r
    return 'name'


def basic_sim(x, y):
    if x == y:
        return 1.0
    s, l = (x, y) if len(x) <= len(y) else (y, x)
    if s in l:
        return 0.55 + 0.45 * len(s) / len(l)
    return 0.6 * coverage(s, l) * (len(s) / len(l)) ** 0.25 + 0.4 * seq_ratio(x, y)


# 「コンクリート」のような共通の材料名は、名称を見分ける手掛かりにならない。
# それを除いた残り（基礎／均し 等）が違えば別の項目とみなす
_GENERIC = re.compile(r'コンクリート|モルタル')


def part_sim(x, y):
    if not x or not y:
        return 0.0
    if x == y:
        return 1.0
    sim = basic_sim(x, y)
    rx, ry = _GENERIC.sub('', x), _GENERIC.sub('', y)
    if (rx != x or ry != y) and rx and ry and rx != ry and basic_sim(rx, ry) < 0.5:
        return min(sim, 0.3)
    return sim


def _parts(row, ctx):
    ps = row.parts if getattr(row, 'parts', None) else [{'role': 'name', 'text': row.name}]
    out = []
    for p in ps:
        c, notes = ctx.canon_part(p['text'])
        out.append(dict(p, c=c, notes=notes))
    return out


def _add(seq, items):
    for x in items:
        if x not in seq:
            seq.append(x)


class NameScore:
    __slots__ = ('score', 'name_score', 'reasons', 'spec_diff', 'key')

    def __init__(self, score, name_score, reasons, spec_diff, key):
        self.score, self.name_score, self.reasons, self.spec_diff, self.key = score, name_score, reasons, spec_diff, key


def name_match(a, b, ctx):
    """2つの数量行の名称の似かた。"""
    pa, pb = _parts(a, ctx), _parts(b, ctx)
    key_a, key_b = ''.join(p['c'] for p in pa), ''.join(p['c'] for p in pb)
    notes = []
    # 欄ごと（同じ役割どうし）
    wsum = ssum = 0.0
    for p in pa:
        if not p['c']:
            continue
        q = next((x for x in pb if x['role'] == p['role'] and x['c']), None)
        if not q or p['role'] == 'name':
            continue
        s = part_sim(p['c'], q['c'])
        wsum += ROLE_W[p['role']]
        ssum += ROLE_W[p['role']] * s
        if s > 0.99 and p['text'] != q['text']:
            _add(notes, p['notes'])
            _add(notes, q['notes'])
    # 欄の対応が取れない部分は、名称全体で比べる
    if key_a == key_b:
        whole = 1.0
    else:
        s, l = (key_a, key_b) if len(key_a) <= len(key_b) else (key_b, key_a)
        whole = 0.6 * coverage(s, l) + 0.4 * seq_ratio(key_a, key_b)
    if key_a == key_b and name_key(a.name) != name_key(b.name):
        for p in pa + pb:
            _add(notes, p['notes'])
    name_score = 0.8 * (ssum / wsum) + 0.2 * whole if wsum >= 3 else whole
    if key_a == key_b:
        name_score = 1.0
    same, diff = spec_compare(a.name, b.name)
    score = name_score
    reasons = []
    if name_score > 0.999:
        reasons.append('名称一致（表記ゆれ：' + '・'.join(notes) + '）' if notes else '名称一致')
    elif name_score >= 0.6:
        reasons.append('名称が類似（%d%%）' % round(name_score * 100) + ('・' + '・'.join(notes) if notes else ''))
    if diff:
        score -= 0.5
    elif same:
        score = min(1.0, score + 0.05)
        reasons.append('規格一致（' + '・'.join(SPEC_LABEL[k] for k in same) + '）')
    return NameScore(score, name_score, reasons, diff, key_a)


def canon_key(row, ctx):
    ps = row.parts if getattr(row, 'parts', None) else [{'role': 'name', 'text': row.name}]
    return ''.join(ctx.canon_part(p['text'])[0] for p in ps) + '|' + ','.join(specs_of(row.name).values())
