# -*- coding: utf-8 -*-
"""見た目の比較（⑦）：新旧図面を画像にして重ね、自動で位置を合わせて違う線を色分けする。

ブラウザ版 web/src/compare.js の移植（部分合わせは画面操作用のため無し）。

座標：どちらの図面も長辺 CMP_LONG px の画像にして比べる。変換 T は「改訂前の画素 → 新図面の画素」で
  xn = s(cosθ·xo − sinθ·yo) + tx,  yn = s(sinθ·xo + cosθ·yo) + ty

1. 画像化してインク（線）のマスクを作る（PDF はしきい値 200、画像は大津の方法）
2. 距離変換（3-4 チャンファー）とピラミッド（1/16 → 等倍）で T を推定（両方向の平均距離が最小）
3. 改訂前の線を T で新図面の座標へ写し、許容ずれ tol px を超えて離れた線を 削除／追加 とする
4. 差分のかたまりを 16px のセルでまとめ、変更箇所として番号を振る
"""
import math
import os
import zlib

import numpy as np

CMP_LONG = 3600
DEFAULT_TOL = 2
PDF_INK_THRESHOLD = 200
IMAGE_EXT = ('.png', '.jpg', '.jpeg')
CLUSTER_CELL = 16

VIS_COLORS = {'del': (230, 20, 20), 'add': (0, 90, 255), 'common': (110, 116, 124), 'faint': (214, 218, 224)}
BOX_COLOR = (242, 140, 0)          # 変更箇所の枠（不透明度 0.95）
LEGEND = (('改訂前だけにある線（削除）', 'del'), ('新図面だけにある線（追加）', 'add'), ('共通の線', 'common'))

_INF = 65000
# 画素ごとの情報（ビット）：新図面の線・写した改訂前の線・削除・追加
_F_NEW, _F_OLD, _F_DEL, _F_ADD = 1, 2, 4, 8


class VisualPair:
    """比較する1組（改訂前ページ ⇔ 新図面ページ）と、その比較結果。"""

    def __init__(self, old_doc, old_page, new_doc, new_page, sim=0.0, by_order=False):
        self.old_path, self.old_page = old_doc.path, old_page
        self.new_path, self.new_page = new_doc.path, new_page
        self.old_kind, self.new_kind = _visual_kind(old_doc), _visual_kind(new_doc)
        self.sim = sim
        self.by_order = by_order
        self.label = '改訂前 %s p.%d ⇔ 新図面 %s p.%d' % (old_doc.file, old_page, new_doc.file, new_page)
        self.done = False
        self.T = None                  # {'s', 'th', 'tx', 'ty'}（改訂前 px → 新図面 px）
        self.ratio = 0.0               # 改訂前の線のうち新図面の線から tol px 以内にある割合
        self.clusters = []             # [{'no', 'kind', 'box': [x0, y0, x1, y1](新図面 px), 'del', 'add'}]
        self.regions = []              # 部分合わせ（Python 版では使わない）
        self.pt_per_px = None          # 新図面 1px あたりの pt（画像ファイルのときは None）
        self.w = self.h = 0            # 新図面の画像の大きさ（px）
        self.tol = DEFAULT_TOL
        self.error = None
        self._flags = None             # 画素ごとの情報（zlib 圧縮。出力用）
        bad = [side for side, kind in (('改訂前', self.old_kind), ('新図面', self.new_kind)) if kind is None]
        if bad:
            self.error = '%sが PDF・画像ではない（DocuWorks・テキスト等）ため、見た目の比較はできません' % '・'.join(bad)

    def __repr__(self):
        return '<VisualPair %s done=%s clusters=%d>' % (self.label, self.done, len(self.clusters))


def _visual_kind(doc):
    if doc.kind == 'image' or os.path.splitext(doc.path)[1].lower() in IMAGE_EXT:
        return 'image'
    if doc.kind == 'pdf':
        return 'pdf'
    return None


# ---------------------------------------------------------------- 新旧ページの組み合わせ

def visual_pairs(old_docs, new_docs):
    """比較するページの組。文字の類似度で対応付けた組と、文字の無いページ（スキャン画像など）を並び順で組んだもの。"""
    from .revision import pair_pages
    pairs, un_old, un_new = pair_pages(old_docs, new_docs)
    out = [VisualPair(o[0], o[1], n[0], n[1], sim=s) for o, n, s in pairs]

    def blank(d, p):
        return p - 1 >= len(d.pages) or not d.pages[p - 1]
    for (od, op), (nd, np_) in zip(un_old, un_new):
        if not blank(od, op) and not blank(nd, np_):
            continue
        out.append(VisualPair(od, op, nd, np_, sim=0.0, by_order=True))
    return out


# ---------------------------------------------------------------- 画像化・マスク

def _render_gray(path, page_no, is_image=False, long=CMP_LONG):
    """長辺 long px のグレー画像（RGB の最小値＝色付きの線も拾う）と pt/px（画像ファイルは None）。"""
    import pymupdf
    with pymupdf.open(path) as doc:
        if doc.needs_pass:
            raise ValueError('パスワード付きのため開けません')
        page = doc[page_no - 1]
        r = page.rect
        sc = long / max(r.width, r.height)
        pix = page.get_pixmap(matrix=pymupdf.Matrix(sc, sc), colorspace=pymupdf.csRGB, alpha=False)
        w, h = pix.width, pix.height
        a = np.frombuffer(pix.samples, dtype=np.uint8).reshape(h, pix.stride)[:, :w * 3].reshape(h, w, 3)
        g = np.minimum(np.minimum(a[..., 0], a[..., 1]), a[..., 2])
        pt_per_px = None if is_image else 1 / sc
    return g, pt_per_px


def otsu(g):
    """大津の方法のしきい値（60〜220）。"""
    hist = np.bincount(g.ravel(), minlength=256).tolist()
    total = g.size
    s = 0
    for t in range(256):
        s += t * hist[t]
    sum_b = w_b = 0
    best, thr = 0, 160
    for t in range(256):
        w_b += hist[t]
        if not w_b:
            continue
        w_f = total - w_b
        if not w_f:
            break
        sum_b += t * hist[t]
        m_b, m_f = sum_b / w_b, (s - sum_b) / w_f
        between = w_b * w_f * (m_b - m_f) * (m_b - m_f)
        if between > best:
            best, thr = between, t
    return min(220, max(60, thr))


def _half(m):
    """2×2 のブロックに1画素でも線があれば線（大きさは切り上げ）。"""
    h, w = m.shape
    if h % 2 or w % 2:
        p = np.zeros((h + h % 2, w + w % 2), dtype=bool)
        p[:h, :w] = m
        m = p
    b = m[0::2] | m[1::2]
    return b[:, 0::2] | b[:, 1::2]


def _pyramid(m, levels):
    """f×f のブロックに1画素でも線があれば線（f は 2 のべき乗。大きさは切り上げ）。
    ブロックは入れ子なので 1/2 を繰り返して作っても、compare.js の downsample(m, f) と同じになる。"""
    out, cur, f = {1: m}, m, 1
    while f < max(levels):
        cur, f = _half(cur), f * 2
        out[f] = cur
    return [out[f] for f in levels]


def dist_transform(mask):
    """チャンファー距離変換（3-4 重み。値 / 3 ≒ 画素距離、線の無い画像は 65000）。uint16 の (h, w)。

    2パス法を行ごとにベクトル化：行内の左→右の伝播 v[x] = min(c[x], v[x-1]+3) は
    v = 3x + 累積最小(c − 3x) で厳密に求まる。3-4 重みの2パス法は最短経路距離そのものなので、
    縦長の画像は転置して（行数を減らして）計算しても結果は同じ。
    """
    if mask.shape[0] > mask.shape[1]:
        return np.ascontiguousarray(_chamfer34(np.ascontiguousarray(mask.T)).T)
    return _chamfer34(mask)


def _chamfer34(mask):
    h, w = mask.shape
    d = np.where(mask, 0, _INF).astype(np.int32)
    ramp = np.arange(w, dtype=np.int32) * 3
    for y in range(h):                          # 上・左上・右上・左から
        if y:
            up = d[y - 1]
            c = np.minimum(d[y], up + 3)
            if w > 1:
                np.minimum(c[1:], up[:-1] + 4, out=c[1:])
                np.minimum(c[:-1], up[1:] + 4, out=c[:-1])
            c -= ramp
        else:
            c = d[0] - ramp
        np.minimum.accumulate(c, out=c)
        c += ramp
        d[y] = c
    for y in range(h - 1, -1, -1):              # 下・右下・左下・右から
        if y < h - 1:
            dn = d[y + 1]
            c = np.minimum(d[y], dn + 3)
            if w > 1:
                np.minimum(c[:-1], dn[1:] + 4, out=c[:-1])
                np.minimum(c[1:], dn[:-1] + 4, out=c[1:])
        else:
            c = d[y].copy()
        r = c[::-1] - ramp
        np.minimum.accumulate(r, out=r)
        r += ramp
        d[y] = r[::-1]
    return d.astype(np.uint16)


# ---------------------------------------------------------------- 位置合わせ

_SEED_FRAC = None


def _seed_frac(n):
    """compare.js の間引き用の擬似乱数（倍精度の掛け算を含めて同じ値）の (seed % 1000) / 1000。"""
    global _SEED_FRAC
    if _SEED_FRAC is None or len(_SEED_FRAC) < n:
        out, seed = [], 12345
        for _ in range(max(n, 20000)):
            seed = int(float(seed) * 1103515245.0 + 12345.0) & 0x7fffffff
            out.append(seed % 1000)
        _SEED_FRAC = np.array(out, dtype=np.float64) / 1000
    return _SEED_FRAC[:n]


def _ink_points(m, max_n):
    """線の点 (xs, ys)（行順。多すぎるときは compare.js と同じ点に間引く）。"""
    ys, xs = np.nonzero(m)
    n = len(xs)
    if n > max_n:
        step = n / max_n
        k = np.arange(max_n, dtype=np.float64)
        idx = np.minimum(n - 1, np.floor(k * step + _seed_frac(max_n) * step).astype(np.int64))
        xs, ys = xs[idx], ys[idx]
    return xs.astype(np.float64), ys.astype(np.float64)


def _js_round(v):
    """JavaScript の Math.round（.5 は +∞ 側）。"""
    f = np.floor(v)
    return f + ((v - f) >= 0.5)


def _apply(T, x, y):
    c, s = math.cos(T['th']) * T['s'], math.sin(T['th']) * T['s']
    return c * x - s * y + T['tx'], s * x + c * y + T['ty']


def _chamfer_score(pts, T, dt, cap, inverse=False):
    """点を T（inverse なら T の逆）で写したときの、相手の線までの平均距離（px、cap で打ち切り。双一次補間）。"""
    xs, ys = pts
    n = len(xs)
    if not n:
        return 0.0
    h, w = dt.shape
    if inverse:
        c, s = math.cos(T['th']) / T['s'], math.sin(T['th']) / T['s']
        dx, dy = xs - T['tx'], ys - T['ty']
        fx, fy = c * dx + s * dy, -s * dx + c * dy
    else:
        c, s = math.cos(T['th']) * T['s'], math.sin(T['th']) * T['s']
        fx, fy = c * xs - s * ys + T['tx'], s * xs + c * ys + T['ty']
    x0, y0 = np.floor(fx), np.floor(fy)
    ok = (x0 >= 0) & (y0 >= 0) & (x0 < w - 1) & (y0 < h - 1)
    cap3 = cap * 3
    ax, ay = fx - x0, fy - y0
    i = np.clip(y0, 0, max(0, h - 2)).astype(np.intp) * w + np.clip(x0, 0, max(0, w - 2)).astype(np.intp)
    flat = dt.ravel()
    bx = 1 - ax
    if w > 1 and h > 1:
        d = (flat[i] * bx + flat[i + 1] * ax) * (1 - ay) + (flat[i + w] * bx + flat[i + w + 1] * ax) * ay
        vals = np.where(ok, np.minimum(d, cap3), cap3)
    else:
        vals = np.full(n, float(cap3))
    # 足す順番も compare.js と同じ（先頭から順に）
    return float(np.add.accumulate(vals)[-1]) / max(1, n) / 3


def _refine(pts, dt, T, step, min_t, cap, inv=None):
    """パターン探索で T を詰める。inv=(新図面の点, 改訂前の距離変換) なら逆方向の距離も足す。"""
    def score(T2):
        v = _chamfer_score(pts, T2, dt, cap)
        if inv is not None:
            v = v + _chamfer_score(inv[0], T2, inv[1], cap, inverse=True)
        return v
    best = score(T)
    st = dict(step)
    for _ in range(400):
        improved = False
        for k, d in (('tx', st['t']), ('ty', st['t']), ('s', st['s']), ('th', st['th'])):
            if not d:
                continue
            for sign in (1, -1):
                T2 = dict(T)
                T2[k] = T[k] + sign * d
                if T2['s'] < 0.3 or T2['s'] > 3:
                    continue
                sc = score(T2)
                if sc < best - 1e-7:
                    best, T, improved = sc, T2, True
        if not improved:
            st['t'] /= 2
            st['s'] /= 2
            st['th'] /= 2
            if st['t'] < min_t:
                break
    return T, best


def _ink_box(m):
    """線の範囲（両端 0.3% ずつを除く）。"""
    h, w = m.shape
    cols, rows = m.sum(axis=0), m.sum(axis=1)
    n = int(cols.sum())
    if not n:
        return [0, 0, w, h]

    def lim(arr, p):
        hit = np.nonzero(np.cumsum(arr) >= p * n)[0]
        return int(hit[0]) if len(hit) else len(arr) - 1
    return [lim(cols, 0.003), lim(rows, 0.003), lim(cols, 0.997) + 1, lim(rows, 0.997) + 1]


def _scale_t(T, f):
    return {'s': T['s'], 'th': T['th'], 'tx': T['tx'] / f, 'ty': T['ty'] / f}


def _unscale_t(T, f):
    return {'s': T['s'], 'th': T['th'], 'tx': T['tx'] * f, 'ty': T['ty'] * f}


def auto_align(om, nm, dt_new=None):
    """自動位置合わせ（90°単位の向き → 粗い画像 → 細かい画像）。om / nm：改訂前・新図面の線のマスク。"""
    levels = [16, 8, 4, 2, 1]
    caps = [6, 4, 3, 2, 2]
    pyr_o, pyr_n = _pyramid(om, levels), _pyramid(nm, levels)
    # 最も粗い段：向きと拡大率・移動の初期値
    f0 = levels[0]
    o0, n0 = pyr_o[0], pyr_n[0]
    dt0 = dist_transform(n0)
    pts0 = _ink_points(o0, 3000)
    ob, nb = _ink_box(o0), _ink_box(n0)
    ow, oh, nw, nh = ob[2] - ob[0], ob[3] - ob[1], nb[2] - nb[0], nb[3] - nb[1]
    oc, nc = ((ob[0] + ob[2]) / 2, (ob[1] + ob[3]) / 2), ((nb[0] + nb[2]) / 2, (nb[1] + nb[3]) / 2)
    best = None
    for k in range(4):
        th = k * math.pi / 2
        rw, rh = (oh, ow) if k % 2 else (ow, oh)
        s = min(3, max(0.3, ((nw / max(1, rw)) + (nh / max(1, rh))) / 2))
        T0 = {'s': s, 'th': th, 'tx': 0, 'ty': 0}
        mx, my = _apply(T0, oc[0], oc[1])
        T0['tx'], T0['ty'] = nc[0] - mx, nc[1] - my
        # 移動量を格子状に探してから詰める
        cand_t, cand_s = T0, _chamfer_score(pts0, T0, dt0, 6)
        R = 10
        for dy in range(-R, R + 1, 2):
            for dx in range(-R, R + 1, 2):
                T1 = dict(T0, tx=T0['tx'] + dx, ty=T0['ty'] + dy)
                sc = _chamfer_score(pts0, T1, dt0, 6)
                if sc < cand_s:
                    cand_t, cand_s = T1, sc
        cand_t, cand_s = _refine(pts0, dt0, cand_t, {'t': 2, 's': 0.04, 'th': 0.02}, 0.25, 6)
        if best is None or cand_s < best[1]:
            best = (cand_t, cand_s)
    T = _unscale_t(best[0], f0)
    # 細かい段ほど打ち切り距離を小さくして、変更された部分に引っ張られないようにする
    for li in range(1, len(levels)):
        f = levels[li]
        last = li == len(levels) - 1
        o, n = pyr_o[li], pyr_n[li]
        dt_n = dt_new if (f == 1 and dt_new is not None) else dist_transform(n)
        dt_o = dist_transform(o)
        pts_o = _ink_points(o, 12000 if last else 6000)
        pts_n = _ink_points(n, 12000 if last else 6000)
        r, _ = _refine(pts_o, dt_n, _scale_t(T, f), {'t': 2, 's': 0.004, 'th': 0.002}, 0.06 if last else 0.25,
                       caps[li], inv=(pts_n, dt_o))
        T = _unscale_t(r, f)
    return T


def _match_ratio(om, T, dt_new, tol):
    """一致度：改訂前の線のうち、新図面の線から tol px 以内にあるものの割合。"""
    xs, ys = _ink_points(om, 20000)
    n = len(xs)
    if not n:
        return 0.0
    h, w = dt_new.shape
    c, s = math.cos(T['th']) * T['s'], math.sin(T['th']) * T['s']
    xi, yi = _js_round(c * xs - s * ys + T['tx']), _js_round(s * xs + c * ys + T['ty'])
    ok = (xi >= 0) & (yi >= 0) & (xi < w) & (yi < h)
    d = dt_new[yi[ok].astype(np.intp), xi[ok].astype(np.intp)]
    return int(np.count_nonzero(d <= tol * 3)) / n


# ---------------------------------------------------------------- 差分

def _warp_old(om, nw, nh, T, chunk=256):
    """改訂前の線を新図面の座標に写す（最近傍）。"""
    oh, ow = om.shape
    flat = om.ravel()
    c, s = math.cos(T['th']) / T['s'], math.sin(T['th']) / T['s']
    dx = np.arange(nw, dtype=np.float64) - T['tx']
    cdx, sdx = c * dx, -s * dx
    out = np.zeros((nh, nw), dtype=bool)
    for y0 in range(0, nh, chunk):
        dy = (np.arange(y0, min(nh, y0 + chunk), dtype=np.float64) - T['ty'])[:, None]
        xo = _js_round(cdx + s * dy)
        yo = _js_round(sdx + c * dy)
        ok = (xo >= 0) & (yo >= 0) & (xo < ow) & (yo < oh)
        idx = np.clip(yo, 0, oh - 1).astype(np.intp) * ow + np.clip(xo, 0, ow - 1).astype(np.intp)
        out[y0:y0 + len(dy)] = flat[idx] & ok
    return out


def _change_clusters(dele, add, cell=CLUSTER_CELL):
    """差分のかたまりを変更箇所としてまとめる（セル内の差分画素 4 以上、1セル膨張でつなぎ、合計 25 画素以上）。"""
    h, w = dele.shape
    H, W = -(-h // cell), -(-w // cell)

    def count(m):
        p = np.zeros((H * cell, W * cell), dtype=np.uint8)
        p[:h, :w] = m
        return p.reshape(H, cell, W, cell).sum(axis=(1, 3), dtype=np.int64)
    cd, ca = count(dele), count(add)
    on = (cd + ca) >= 4
    g = np.zeros((H + 2, W + 2), dtype=bool)        # 近いかたまりはつなげる（1セル膨張）
    for dy in range(3):
        for dx in range(3):
            g[dy:dy + H, dx:dx + W] |= on
    grow = g[1:H + 1, 1:W + 1].ravel().tolist()
    on_l, cd_l, ca_l = on.ravel().tolist(), cd.ravel().tolist(), ca.ravel().tolist()
    seen = bytearray(W * H)
    res = []
    for i0 in range(W * H):
        if not grow[i0] or seen[i0]:
            continue
        seen[i0] = 1
        stack = [i0]
        x0 = y0 = math.inf
        x1 = y1 = -1
        nd = na = 0
        while stack:
            j = stack.pop()
            y, x = divmod(j, W)
            if on_l[j]:
                x0, y0, x1, y1 = min(x0, x), min(y0, y), max(x1, x), max(y1, y)
                nd += cd_l[j]
                na += ca_l[j]
            for k, inside in ((j + 1, x + 1 < W), (j - 1, x > 0), (j + W, y + 1 < H), (j - W, y > 0)):
                if inside and grow[k] and not seen[k]:
                    seen[k] = 1
                    stack.append(k)
        if x1 < 0 or nd + na < 25:
            continue
        res.append({'box': [x0 * cell, y0 * cell, min(w, (x1 + 1) * cell), min(h, (y1 + 1) * cell)], 'del': nd, 'add': na})
    res.sort(key=lambda c: (float(_js_round(c['box'][1] / 200)), c['box'][0]))
    for i, c in enumerate(res):
        c['no'] = i + 1
        c['kind'] = '変更' if c['del'] and c['add'] else '削除' if c['del'] else '追加'
    return res


def compute_visual(pair, tol=DEFAULT_TOL, realign=False):
    """1組を比較して pair を埋める（done / T / ratio / clusters / w / h / pt_per_px）。失敗したら pair.error に理由。

    既に T があれば（realign=False のとき）その位置合わせを使う。大きな配列は持たず、出力用の画素情報だけを圧縮して保持する。
    """
    if pair.old_kind is None or pair.new_kind is None:
        return pair
    try:
        og, _ = _render_gray(pair.old_path, pair.old_page, pair.old_kind == 'image')
        om = og < (otsu(og) if pair.old_kind == 'image' else PDF_INK_THRESHOLD)
        del og
        ng, pt_per_px = _render_gray(pair.new_path, pair.new_page, pair.new_kind == 'image')
        nm = ng < (otsu(ng) if pair.new_kind == 'image' else PDF_INK_THRESHOLD)
        del ng
        dt_new = dist_transform(nm)
        if pair.T is None or realign:
            pair.T = auto_align(om, nm, dt_new)
        h, w = nm.shape
        old_w = _warp_old(om, w, h, pair.T)
        t3 = tol * 3
        dele = old_w & (dt_new > t3)
        add = nm & (dist_transform(old_w) > t3)
        pair.clusters = _change_clusters(dele, add)
        pair.ratio = _match_ratio(om, pair.T, dt_new, tol)
        flags = nm.astype(np.uint8)
        flags |= old_w.astype(np.uint8) << 1
        flags |= dele.astype(np.uint8) << 2
        flags |= add.astype(np.uint8) << 3
        pair._flags = zlib.compress(flags.tobytes(), 1)
        pair.w, pair.h, pair.pt_per_px, pair.tol = w, h, pt_per_px, tol
        pair.done, pair.error = True, None
    except Exception as e:          # noqa: BLE001  1組の失敗で全体を止めない
        pair.done = False
        pair.error = '見た目の比較に失敗しました: %s' % e
    return pair


def px_to_mm(pair, px):
    """新図面上の長さ・位置（px）を mm に（PDF のときのみ。画像は None）。"""
    return px * pair.pt_per_px * 25.4 / 72 if pair.pt_per_px else None


def describe(pair):
    """位置合わせの要約（ブラウザ版の結果Excelと同じ書き方）。"""
    if not pair.done:
        return pair.error or '未比較'
    return '倍率 %.4f・回転 %.2f°・線の一致 %d%%' % (pair.T['s'], pair.T['th'] * 180 / math.pi,
                                               int(_js_round(pair.ratio * 100)))


# ---------------------------------------------------------------- 表示・出力

def paint(pair, mode='diff'):
    """表示用の RGB 画像 (h, w, 3) uint8。mode：'diff'（色分け）/ 'focus'（共通の線を薄く）/ 'new' / 'old'。"""
    f = np.frombuffer(zlib.decompress(pair._flags), dtype=np.uint8).reshape(pair.h, pair.w)
    img = np.full((pair.h, pair.w, 3), 255, dtype=np.uint8)
    if mode == 'new':
        img[(f & _F_NEW) != 0] = (40, 40, 40)
    elif mode == 'old':
        img[(f & _F_OLD) != 0] = (40, 40, 40)
    else:
        img[(f & (_F_NEW | _F_OLD)) != 0] = VIS_COLORS['faint' if mode == 'focus' else 'common']
        img[(f & _F_DEL) != 0] = VIS_COLORS['del']
        img[(f & _F_ADD) != 0] = VIS_COLORS['add']
    return img


def _rgb(c):
    return tuple(v / 255 for v in c)


def _draw_export(page, pair, k):
    """page（新図面の画像 × k の大きさ）に、色分けした画像・変更箇所の番号付きの枠・凡例を描く。"""
    import pymupdf
    w, h = pair.w, pair.h
    img = paint(pair, 'diff')
    pix = pymupdf.Pixmap(pymupdf.csRGB, w, h, img.tobytes(), False)
    del img
    page.insert_image(page.rect, pixmap=pix)
    pix = None

    def R(x0, y0, x1, y1):
        return pymupdf.Rect(x0 * k, y0 * k, x1 * k, y1 * k)
    orange = _rgb(BOX_COLOR)
    lw = max(2, int(_js_round(w / 900)))
    fsz = int(_js_round(w / 90))
    sh = page.new_shape()
    for c in pair.clusters:
        x0, y0, x1, y1 = c['box']
        sh.draw_rect(R(x0 - lw * 2, y0 - lw * 2, x1 + lw * 2, y1 + lw * 2))
        sh.finish(color=orange, width=lw * k, stroke_opacity=0.95)
        tw = pymupdf.get_text_length(str(c['no']), fontname='hebo', fontsize=fsz) + lw * 4
        th = fsz + lw * 2
        sh.draw_rect(R(x0 - lw * 2, y0 - lw * 2 - th, x0 - lw * 2 + tw, y0 - lw * 2))
        sh.finish(color=None, fill=orange, fill_opacity=0.95)
    sh.commit()
    for c in pair.clusters:
        x0, y0 = c['box'][0], c['box'][1]
        page.insert_text((x0 * k, (y0 - lw * 3) * k), str(c['no']), fontname='hebo', fontsize=fsz * k, color=(1, 1, 1))
    # 凡例
    fs = int(_js_round(w / 110))
    pad = fs * 0.6
    font = pymupdf.Font('japan')
    box_w = max(font.text_length(t, fontsize=fs) for t, _ in LEGEND) + fs * 2.6
    box_h = len(LEGEND) * fs * 1.5 + pad * 2
    top = h - box_h - pad
    sh = page.new_shape()
    sh.draw_rect(R(pad, top, pad + box_w, top + box_h))
    sh.finish(color=_rgb((0x33, 0x33, 0x33)), fill=(1, 1, 1), fill_opacity=0.92, width=1 * k)
    for i, (_, key) in enumerate(LEGEND):
        y = top + pad + i * fs * 1.5
        sh.draw_rect(R(pad * 2, y + fs * 0.25, pad * 2 + fs * 1.4, y + fs * 0.95))
        sh.finish(color=None, fill=_rgb(VIS_COLORS[key]))
    sh.commit()
    for i, (text, _) in enumerate(LEGEND):
        y = top + pad + i * fs * 1.5
        page.insert_text(((pad * 2 + fs * 1.8) * k, (y + fs * 0.95) * k), text, fontname='japan', fontsize=fs * k,
                         color=_rgb((0x22, 0x22, 0x22)))


def export_png(pair, tol=DEFAULT_TOL):
    """比較結果の画像（新図面と同じ大きさ。色分け・番号付きの枠・凡例）を PNG のバイト列で。"""
    import pymupdf
    if not pair.done:
        compute_visual(pair, tol)
        if not pair.done:
            raise ValueError(pair.error or '比較できませんでした')
    doc = pymupdf.open()
    try:
        page = doc.new_page(width=pair.w, height=pair.h)
        _draw_export(page, pair, 1)
        pix = page.get_pixmap(matrix=pymupdf.Identity, colorspace=pymupdf.csRGB, alpha=False)
        return pix.tobytes('png')
    finally:
        doc.close()


def visual_pdf(pairs, out_path, log=print, tol=DEFAULT_TOL):
    """1組1ページの比較結果 PDF（ページの大きさは新図面と同じ。画像のときは 0.24pt/px）。

    未比較の組はここで比較する。比較できない組は飛ばしてログに理由を出す。書いたページが無ければ何も作らず None。
    """
    import pymupdf
    out = pymupdf.open()
    toc = []
    try:
        for i, p in enumerate(pairs):
            if not p.done and p.error is None:
                log('見た目の比較中（%d / %d）: %s' % (i + 1, len(pairs), p.label))
                compute_visual(p, tol)
                if p.done:
                    log('  変更箇所 %d か所／線の一致 %d%%' % (len(p.clusters), int(_js_round(p.ratio * 100))))
            if not p.done:
                log('  ※%s: %s' % (p.label, p.error or '比較できませんでした'))
                continue
            k = p.pt_per_px or 0.24
            page = out.new_page(width=p.w * k, height=p.h * k)
            _draw_export(page, p, k)
            toc.append([1, '%s（%d か所）' % (p.label, len(p.clusters)), out.page_count])
        if not out.page_count:
            return None
        out.set_toc(toc)
        out.save(out_path, garbage=3, deflate=True)
        return out_path
    finally:
        out.close()
