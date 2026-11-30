# -*- coding: utf-8 -*-
"""文字列の正規化と、数値・単位・計算式の解析。"""
import ast
import math
import operator
import re
import unicodedata

# ---------------------------------------------------------------- 正規化

# ハイフン・ダッシュ類は '-' に統一（長音「ー」はそのまま）
_DASHES = str.maketrans({c: '-' for c in '‐‑‒–—―−﹣－'})


def nfkc(s):
    if s is None:
        return ''
    return unicodedata.normalize('NFKC', str(s)).translate(_DASHES)


def clean(s):
    """表示用：全角→半角、連続空白を1つに。"""
    return re.sub(r'\s+', ' ', nfkc(s)).strip()


_KEY_DROP = re.compile(r"[\s・･,、。.\-‐―−–—_/\\()\[\]{}「」『』【】〔〕<>《》:;\"'`~!?#&*+=|]")


def name_key(s):
    """名称比較用キー：記号・空白を除去。"""
    return _KEY_DROP.sub('', nfkc(s).lower())


def nospace(s):
    return re.sub(r'\s+', '', nfkc(s))


# ---------------------------------------------------------------- 単位

UNIT_ALIASES = {
    'mm': 'mm', 'cm': 'cm', 'm': 'm', 'km': 'km',
    'm2': 'm2', 'm3': 'm3', 'm^2': 'm2', 'm^3': 'm3', 'ha': 'ha',
    't': 't', 'トン': 't', 'kg': 'kg',
    '本': '本', '箇所': '箇所', 'ヶ所': '箇所', 'ケ所': '箇所', 'カ所': '箇所',
    'か所': '箇所', 'ヵ所': '箇所', '個所': '箇所', 'ヶ所': '箇所',
    '個': '個', '基': '基', '枚': '枚', '組': '組', '式': '式', '台': '台',
    '回': '回', '日': '日', '人': '人', '袋': '袋', '束': '束', '巻': '巻',
    '孔': '孔', '穴': '穴', '区画': '区画', '箱': '箱', '缶': '缶',
    'l': 'L', 'L': 'L', 'kl': 'kL', 'kL': 'kL',
    '空m3': '空m3', '掛m2': '掛m2', '延m': '延m',
    '立米': 'm3', '立方メートル': 'm3', '平米': 'm2', '平方メートル': 'm2', 'メートル': 'm',
    'M': 'm', 'M2': 'm2', 'M3': 'm3', 'MM': 'mm', 'CM': 'cm', 'KM': 'km', 'KG': 'kg',
}
LENGTH_SCALE = {'mm': 1000.0, 'cm': 100.0, 'm': 1.0, 'km': 0.001, '延m': 1.0}

_UNIT_ALT = '|'.join(re.escape(u) for u in sorted(UNIT_ALIASES, key=len, reverse=True))
UNIT_FULL_RE = re.compile(r'^(?:' + _UNIT_ALT + r')$')
UNIT_SUFFIX_RE = re.compile(r'^\s?(' + _UNIT_ALT + r')(?![A-Za-z0-9])')
# 「数量(m3)」のような見出しに付いた単位
UNIT_PAREN_RE = re.compile(r'[(\[]\s*(' + _UNIT_ALT + r')\s*[)\]]')


def norm_unit(s):
    s = nospace(s)
    if not s:
        return ''
    if s in UNIT_ALIASES:
        return UNIT_ALIASES[s]
    m = UNIT_PAREN_RE.search(s)
    if m:
        return UNIT_ALIASES[m.group(1)]
    return ''


def is_unit(s):
    return bool(norm_unit(s)) and bool(UNIT_FULL_RE.match(nospace(s)))


# ---------------------------------------------------------------- 数値

NUM_PAT = r'(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?'
NUM_RE = re.compile(r'(?<![\d.])' + NUM_PAT + r'(?![\d])')
NUM_FULL_RE = re.compile(r'^[+\-]?' + NUM_PAT + r'$')
NUM_UNIT_FULL_RE = re.compile(r'^(' + NUM_PAT + r')\s?(' + _UNIT_ALT + r')$')


def num_value(raw):
    raw = raw.replace(',', '')
    return float(raw)


def decimals_of(raw):
    raw = raw.replace(',', '')
    return len(raw.split('.', 1)[1]) if '.' in raw else 0


def decimals_of_float(v, maxd=6):
    """Excel の数値セルから小数桁数を推定（0.30 は 0.3 になってしまうので下限扱い）。"""
    s = ('%.' + str(maxd) + 'f') % v
    s = s.rstrip('0').rstrip('.')
    return decimals_of(s)


def parse_number(s):
    """文字列全体が数値（単位付き可）なら (value, raw, decimals, unit) を返す。
    「△12.5」「▲12.5」は負、「(12.5)」「12.5※」「12.5*」も読む。"""
    t = nospace(s)
    if not t:
        return None
    sign = 1
    t = re.sub(r'(?:[※*†‡]|注\d*)+$', '', re.sub(r'^[(]([^()]+)[)]$', r'\1', t))
    if t[:1] in ('△', '▲'):
        sign = -1
        t = t[1:]
    if NUM_FULL_RE.match(t):
        if t[0] == '-':
            sign = -sign
        raw = t.lstrip('+-')
        return sign * num_value(raw), ('-' if sign < 0 else '') + raw, decimals_of(raw), ''
    m = NUM_UNIT_FULL_RE.match(t)
    if m:
        raw = m.group(1)
        return sign * num_value(raw), ('-' if sign < 0 else '') + raw, decimals_of(raw), UNIT_ALIASES[m.group(2)]
    return None


# 図面上で寸法ではないと判断する接頭辞
_NON_DIM_PREFIX = re.compile(r'(?:No\.?|NO\.?|№|S=|S=1:|S=1/|1/|[(（]?図|第|改訂|改定|変更|Rev\.?|REV\.?|版|ver\.?|Ver\.?)$')
_STATION = re.compile(r'(?:No|NO|№)\.?\s*\d+\+$')
_DATE = re.compile(r'(?<!\d)(?:\d{4}|[RHS]\d{1,2})[./]\d{1,2}[./]\d{1,2}(?!\d)')
_DIM_LETTERS = set('RLHWBTt')     # R500, L25 のような寸法表記は残す


def find_numbers(text):
    """text 中の数値をすべて拾う。

    戻り値: list of dict(start, end, value, raw, decimals, unit, prefix, non_dim)
    """
    s = nfkc(text)
    dates = [m.span() for m in _DATE.finditer(s)]
    out = []
    for m in NUM_RE.finditer(s):
        raw = m.group(0)
        start, end = m.span()
        prefix = s[max(0, start - 4):start]
        um = UNIT_SUFFIX_RE.match(s[end:])
        unit = UNIT_ALIASES[um.group(1)] if um else ''
        non_dim = bool(_NON_DIM_PREFIX.search(prefix))
        pre1 = s[start - 1] if start > 0 else ''
        pre2 = s[start - 2] if start > 1 else ''
        # m3・D13・RC40 など英字に続く数字は単位・記号の一部
        if pre1.isascii() and pre1.isalpha():
            if not (pre1 in _DIM_LETTERS and not (pre2.isascii() and pre2.isalpha())):
                non_dim = True
        # 18-8-40 のような規格表記
        if (pre1 == '-' and pre2.isalnum()) or (s[end:end + 1] == '-' and s[end + 1:end + 2].isdigit()):
            non_dim = True
        if _STATION.search(s[:start]):
            non_dim = True
        # 勾配・比率の「1:」の 1（1:0.5 の 0.5 は残す）
        if s[end:end + 1] == ':':
            non_dim = True
        if any(a <= start < b for a, b in dates):
            non_dim = True
        # 日付（2026.11.27 / 令和8年）や時刻らしきものは除外
        tail = s[end:end + 1]
        if tail in ('年', '月', '日', '時', '分', '%', '°', '度', '号', '/'):
            non_dim = True
        if unit and unit not in LENGTH_SCALE and unit in ('日', '人', '回'):
            non_dim = True
        out.append(dict(start=start, end=end, value=num_value(raw), raw=raw,
                        decimals=decimals_of(raw), unit=unit, prefix=prefix,
                        non_dim=non_dim))
    return out


# ---------------------------------------------------------------- 計算式（文字列）

def to_formula_text(s):
    """× ÷ x などを演算子に置換（文字数は変えない）。"""
    s = nfkc(s)
    s = (s.replace('×', '*').replace('✕', '*').replace('✖', '*')
          .replace('÷', '/').replace('−', '-').replace('–', '-').replace('—', '-')
          .replace('‐', '-'))
    s = re.sub(r'(?<=[\d)])(\s*)[xX](\s*)(?=[\d(])', lambda m: m.group(1) + '*' + m.group(2), s)
    return s


_FTOK = re.compile(r'(?P<ws>\s+)|(?P<num>' + NUM_PAT + r')|(?P<op>[+\-*/^])|(?P<lp>\()|(?P<rp>\))|(?P<eq>=)|(?P<other>.)')


def find_formulas(text):
    """文字列中の計算式（例: (0.30+0.50)/2×2.50×25.00=25.0）を検出。

    戻り値: list of dict(
        start, end, expr(str: Python式), value(評価値 or None),
        result(右辺の数値 or None),
        numbers=[dict(start,end,value,raw,decimals,role)]  role: dim/const/result
    )
    """
    s = to_formula_text(text)
    toks = []
    for m in _FTOK.finditer(s):
        kind = m.lastgroup
        toks.append((kind, m.group(0), m.start(), m.end()))

    runs, cur, last = [], [], None
    for t in toks:
        if t[0] == 'other':
            if cur:
                runs.append(cur)
            cur, last = [], None
            continue
        if t[0] == 'ws':
            cur.append(t)
            continue
        # 「1.5*2.0 30.0」のように演算子なしで数値が並んだら別の式
        if t[0] in ('num', 'lp') and last in ('num', 'rp'):
            runs.append(cur)
            cur = []
        cur.append(t)
        last = t[0]
    if cur:
        runs.append(cur)

    found = []
    for run in runs:
        body = [t for t in run if t[0] != 'ws']
        # 先頭の = や演算子は捨てる（"V=1.5*2" の "=" 以降など）
        while body and body[0][0] in ('eq', 'op', 'rp') and not (body[0][0] == 'op' and body[0][1] == '-' and len(body) > 1 and body[1][0] == 'num'):
            body.pop(0)
        if not body:
            continue
        # = で左右に分割（左辺：計算式、右辺：結果）
        segs, seg = [], []
        for t in body:
            if t[0] == 'eq':
                segs.append(seg)
                seg = []
            else:
                seg.append(t)
        segs.append(seg)
        lhs = segs[0]
        results = [t for sg in segs[1:] for t in sg if t[0] == 'num']
        nums = [t for t in lhs if t[0] == 'num']
        ops = [t[1] for t in lhs if t[0] == 'op']
        if len(nums) < 2 or not any(o in '*/+^' for o in ops):
            continue
        # 末尾の演算子・開き括弧を落とす
        while lhs and lhs[-1][0] in ('op', 'lp'):
            lhs.pop()
        expr = ''.join(t[1].replace(',', '') if t[0] == 'num' else ('**' if t[1] == '^' else t[1])
                       for t in lhs)
        numbers = []
        for i, t in enumerate(lhs):
            if t[0] != 'num':
                continue
            prev = lhs[i - 1] if i > 0 else None
            nxt = lhs[i + 1] if i + 1 < len(lhs) else None
            v = num_value(t[1])
            role = 'dim'
            # (a+b)/2 の 2、1/2 の 1 と 2 は定数扱い
            if prev and prev[0] == 'op' and prev[1] == '/' and v == 2:
                role = 'const'
            if nxt and nxt[0] == 'op' and nxt[1] == '/' and v == 1:
                role = 'const'
            if prev and prev[0] == 'op' and prev[1] == '^':
                role = 'const'
            numbers.append(dict(start=t[2], end=t[3], value=v, raw=t[1],
                                decimals=decimals_of(t[1]), role=role))
        for t in results:
            numbers.append(dict(start=t[2], end=t[3], value=num_value(t[1]), raw=t[1],
                                decimals=decimals_of(t[1]), role='result'))
        found.append(dict(start=lhs[0][2], end=(results[-1][3] if results else lhs[-1][3]),
                          expr=expr, value=safe_eval(expr),
                          result=(num_value(results[-1][1]) if results else None),
                          numbers=numbers))
    return found


_BIN = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul,
        ast.Div: operator.truediv, ast.Pow: operator.pow}


def safe_eval(expr):
    """四則演算のみ評価。失敗時 None。"""
    try:
        node = ast.parse(expr, mode='eval').body
    except SyntaxError:
        return None

    def ev(n):
        if isinstance(n, ast.Constant) and isinstance(n.value, (int, float)):
            return float(n.value)
        if isinstance(n, ast.BinOp) and type(n.op) in _BIN:
            return _BIN[type(n.op)](ev(n.left), ev(n.right))
        if isinstance(n, ast.UnaryOp) and isinstance(n.op, (ast.USub, ast.UAdd)):
            v = ev(n.operand)
            return -v if isinstance(n.op, ast.USub) else v
        raise ValueError
    try:
        v = ev(node)
        if math.isfinite(v):
            return v
    except (ValueError, ZeroDivisionError, OverflowError, TypeError):
        pass
    return None


def round_half_up(v, nd):
    q = 10 ** nd
    return math.floor(abs(v) * q + 0.5 + 1e-9) / q * (1 if v >= 0 else -1)


def has_letters(s, minlen=2):
    """名称として意味のある文字（漢字・かな・英字）を含むか。"""
    letters = re.findall(r'[A-Za-z぀-ヿ㐀-鿿]', nfkc(s))
    return len(letters) >= minlen
