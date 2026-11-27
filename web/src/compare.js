// ============================================================ compare：新旧図面の見た目の比較（重ね合わせ・自動位置合わせ・部分合わせ）
//
// 座標：どちらの図面も長辺 CMP_LONG px の画像にして比べる。変換 T は「改訂前の画素 → 新図面の画素」で
//   xn = s(cosθ·xo − sinθ·yo) + tx,  yn = s(sinθ·xo + cosθ·yo) + ty
const CMP_LONG = 3600;

async function renderGray(doc, pageNo, long = CMP_LONG) {
  const canvas = document.createElement('canvas');
  let w, h, ptPerPx = null;
  if (doc.kind === 'image') {
    const img = doc.image;
    const sc = long / Math.max(img.width, img.height);
    w = Math.max(1, Math.round(img.width * sc)); h = Math.max(1, Math.round(img.height * sc));
    canvas.width = w; canvas.height = h;
    const ctx = canvas.getContext('2d', { willReadFrequently: true });
    ctx.fillStyle = '#fff'; ctx.fillRect(0, 0, w, h);
    ctx.drawImage(img, 0, 0, w, h);
  } else {
    const page = await doc.pdf.getPage(pageNo);
    const v1 = page.getViewport({ scale: 1 });
    const sc = long / Math.max(v1.width, v1.height);
    const vp = page.getViewport({ scale: sc });
    w = Math.ceil(vp.width); h = Math.ceil(vp.height);
    ptPerPx = 1 / sc;
    canvas.width = w; canvas.height = h;
    const ctx = canvas.getContext('2d', { willReadFrequently: true });
    ctx.fillStyle = '#fff'; ctx.fillRect(0, 0, w, h);
    // intent:'print' は画面の描画タイミング（requestAnimationFrame）を待たないので、別タブを見ている間も進む
    await page.render({ canvasContext: ctx, viewport: vp, intent: 'print' }).promise;
  }
  const data = canvas.getContext('2d', { willReadFrequently: true }).getImageData(0, 0, w, h).data;
  const g = new Uint8Array(w * h);
  // 色付きの線（黄色など）も拾えるよう、RGB の最小値を「濃さ」に使う
  for (let i = 0, j = 0; i < g.length; i++, j += 4) {
    const r = data[j], gg = data[j + 1], b = data[j + 2];
    g[i] = r < gg ? (r < b ? r : b) : (gg < b ? gg : b);
  }
  canvas.width = canvas.height = 1;
  return { g, w, h, ptPerPx };
}

function otsu(g) {
  const hist = new Float64Array(256);
  for (let i = 0; i < g.length; i++) hist[g[i]]++;
  const total = g.length;
  let sum = 0;
  for (let t = 0; t < 256; t++) sum += t * hist[t];
  let sumB = 0, wB = 0, best = 0, thr = 160;
  for (let t = 0; t < 256; t++) {
    wB += hist[t]; if (!wB) continue;
    const wF = total - wB; if (!wF) break;
    sumB += t * hist[t];
    const mB = sumB / wB, mF = (sum - sumB) / wF;
    const between = wB * wF * (mB - mF) * (mB - mF);
    if (between > best) { best = between; thr = t; }
  }
  return Math.min(220, Math.max(60, thr));
}

function inkMask(g, thr) {
  const m = new Uint8Array(g.length);
  for (let i = 0; i < g.length; i++) m[i] = g[i] < thr ? 1 : 0;
  return m;
}

function downsample(mask, w, h, f) {
  const W = Math.ceil(w / f), H = Math.ceil(h / f);
  const m = new Uint8Array(W * H);
  for (let y = 0; y < h; y++) {
    const row = ((y / f) | 0) * W, base = y * w;
    for (let x = 0; x < w; x++) if (mask[base + x]) m[row + ((x / f) | 0)] = 1;
  }
  return { m, w: W, h: H };
}

// チャンファー距離変換（3-4 重み。値 / 3 ≒ 画素距離）
function distTransform(mask, w, h) {
  const INF = 65000;
  const d = new Uint16Array(w * h);
  for (let i = 0; i < d.length; i++) d[i] = mask[i] ? 0 : INF;
  for (let y = 0; y < h; y++) {
    for (let x = 0; x < w; x++) {
      const i = y * w + x;
      let v = d[i];
      if (!v) continue;
      if (x > 0 && d[i - 1] + 3 < v) v = d[i - 1] + 3;
      if (y > 0) {
        if (d[i - w] + 3 < v) v = d[i - w] + 3;
        if (x > 0 && d[i - w - 1] + 4 < v) v = d[i - w - 1] + 4;
        if (x < w - 1 && d[i - w + 1] + 4 < v) v = d[i - w + 1] + 4;
      }
      d[i] = v;
    }
  }
  for (let y = h - 1; y >= 0; y--) {
    for (let x = w - 1; x >= 0; x--) {
      const i = y * w + x;
      let v = d[i];
      if (!v) continue;
      if (x < w - 1 && d[i + 1] + 3 < v) v = d[i + 1] + 3;
      if (y < h - 1) {
        if (d[i + w] + 3 < v) v = d[i + w] + 3;
        if (x < w - 1 && d[i + w + 1] + 4 < v) v = d[i + w + 1] + 4;
        if (x > 0 && d[i + w - 1] + 4 < v) v = d[i + w - 1] + 4;
      }
      d[i] = v;
    }
  }
  return d;
}

// インクの点（多すぎるときは間引く）。filter(x, y) が false の点は除く
function inkPoints(mask, w, h, maxN, filter = null, box = null) {
  const [x0, y0, x1, y1] = box || [0, 0, w, h];
  const xs = [];
  for (let y = Math.max(0, y0 | 0); y < Math.min(h, Math.ceil(y1)); y++) {
    const base = y * w;
    for (let x = Math.max(0, x0 | 0); x < Math.min(w, Math.ceil(x1)); x++) {
      if (mask[base + x] && (!filter || filter(x, y))) xs.push(x, y);
    }
  }
  const n = xs.length / 2;
  if (n <= maxN) return Float32Array.from(xs);
  const out = new Float32Array(maxN * 2);
  let seed = 12345;
  const step = n / maxN;
  for (let k = 0; k < maxN; k++) {
    seed = (seed * 1103515245 + 12345) & 0x7fffffff;
    const idx = Math.min(n - 1, Math.floor(k * step + (seed % 1000) / 1000 * step));
    out[2 * k] = xs[2 * idx]; out[2 * k + 1] = xs[2 * idx + 1];
  }
  return out;
}

const applyT = (T, x, y) => {
  const c = Math.cos(T.th) * T.s, s = Math.sin(T.th) * T.s;
  return [c * x - s * y + T.tx, s * x + c * y + T.ty];
};
const invT = (T, x, y) => {
  const c = Math.cos(T.th) / T.s, s = Math.sin(T.th) / T.s;
  const dx = x - T.tx, dy = y - T.ty;
  return [c * dx + s * dy, -s * dx + c * dy];
};

// 改訂前の点を T で写したときの、新図面の線までの平均距離（px、cap で打ち切り）。
// 距離は周りの4画素から補間して、1画素より細かく合わせられるようにする
function chamferScore(pts, T, dt, w, h, cap) {
  const c = Math.cos(T.th) * T.s, s = Math.sin(T.th) * T.s, cap3 = cap * 3;
  let sum = 0;
  const n = pts.length >> 1;
  for (let k = 0; k < n; k++) {
    const x = pts[2 * k], y = pts[2 * k + 1];
    const fx = c * x - s * y + T.tx, fy = s * x + c * y + T.ty;
    const x0 = Math.floor(fx), y0 = Math.floor(fy);
    if (x0 < 0 || y0 < 0 || x0 >= w - 1 || y0 >= h - 1) { sum += cap3; continue; }
    const ax = fx - x0, ay = fy - y0, i = y0 * w + x0;
    const d = (dt[i] * (1 - ax) + dt[i + 1] * ax) * (1 - ay) + (dt[i + w] * (1 - ax) + dt[i + w + 1] * ax) * ay;
    sum += d < cap3 ? d : cap3;
  }
  return sum / Math.max(1, n) / 3;
}

// 新図面の点を T の逆で写したときの、改訂前の線までの平均距離
function chamferScoreInv(pts, T, dt, w, h, cap) {
  const c = Math.cos(T.th) / T.s, s = Math.sin(T.th) / T.s, cap3 = cap * 3;
  let sum = 0;
  const n = pts.length >> 1;
  for (let k = 0; k < n; k++) {
    const dx = pts[2 * k] - T.tx, dy = pts[2 * k + 1] - T.ty;
    const fx = c * dx + s * dy, fy = -s * dx + c * dy;
    const x0 = Math.floor(fx), y0 = Math.floor(fy);
    if (x0 < 0 || y0 < 0 || x0 >= w - 1 || y0 >= h - 1) { sum += cap3; continue; }
    const ax = fx - x0, ay = fy - y0, i = y0 * w + x0;
    const d = (dt[i] * (1 - ax) + dt[i + 1] * ax) * (1 - ay) + (dt[i + w] * (1 - ax) + dt[i + w + 1] * ax) * ay;
    sum += d < cap3 ? d : cap3;
  }
  return sum / Math.max(1, n) / 3;
}

// パターン探索で T を詰める。inv を渡すと「新図面→改訂前」の距離も足す（両方向で合わせる）
function refineT(pts, dt, w, h, T, step, minT, cap, inv = null) {
  const score = T2 => chamferScore(pts, T2, dt, w, h, cap) + (inv ? chamferScoreInv(inv.pts, T2, inv.dt, inv.w, inv.h, cap) : 0);
  let best = score(T);
  const st = Object.assign({}, step);
  for (let it = 0; it < 400; it++) {
    let improved = false;
    for (const [k, d] of [['tx', st.t], ['ty', st.t], ['s', st.s], ['th', st.th]]) {
      if (!d) continue;
      for (const sign of [1, -1]) {
        const T2 = Object.assign({}, T, { [k]: T[k] + sign * d });
        if (T2.s < 0.3 || T2.s > 3) continue;
        const sc = score(T2);
        if (sc < best - 1e-7) { best = sc; T = T2; improved = true; }
      }
    }
    if (!improved) {
      st.t /= 2; st.s /= 2; st.th /= 2;
      if (st.t < minT) break;
    }
  }
  return { T, score: best };
}

function inkBox(m, w, h) {
  const cols = new Float64Array(w), rows = new Float64Array(h);
  let n = 0;
  for (let y = 0; y < h; y++) for (let x = 0; x < w; x++) if (m[y * w + x]) { cols[x]++; rows[y]++; n++; }
  if (!n) return [0, 0, w, h];
  const lim = (arr, p) => { let a = 0; for (let i = 0; i < arr.length; i++) { a += arr[i]; if (a >= p * n) return i; } return arr.length - 1; };
  return [lim(cols, 0.003), lim(rows, 0.003), lim(cols, 0.997) + 1, lim(rows, 0.997) + 1];
}

const scaleT = (T, f) => ({ s: T.s, th: T.th, tx: T.tx / f, ty: T.ty / f });
const unscaleT = (T, f) => ({ s: T.s, th: T.th, tx: T.tx * f, ty: T.ty * f });

// 自動位置合わせ（90°単位の向き → 粗い画像 → 細かい画像）
function autoAlign(o, n) {
  const levels = [16, 8, 4, 2, 1];
  const pyr = levels.map(f => f === 1 ? { o: { m: o.m, w: o.w, h: o.h }, n: { m: n.m, w: n.w, h: n.h } }
    : { o: downsample(o.m, o.w, o.h, f), n: downsample(n.m, n.w, n.h, f) });
  // 最も粗い段：向きと拡大率・移動の初期値
  const c0 = pyr[0], f0 = levels[0];
  const dt0 = distTransform(c0.n.m, c0.n.w, c0.n.h);
  const pts0 = inkPoints(c0.o.m, c0.o.w, c0.o.h, 3000);
  const ob = inkBox(c0.o.m, c0.o.w, c0.o.h), nb = inkBox(c0.n.m, c0.n.w, c0.n.h);
  const ow = ob[2] - ob[0], oh = ob[3] - ob[1], nw = nb[2] - nb[0], nh = nb[3] - nb[1];
  const oc = [(ob[0] + ob[2]) / 2, (ob[1] + ob[3]) / 2], nc = [(nb[0] + nb[2]) / 2, (nb[1] + nb[3]) / 2];
  let best = null;
  for (let k = 0; k < 4; k++) {
    const th = k * Math.PI / 2;
    const [rw, rh] = k % 2 ? [oh, ow] : [ow, oh];
    const s = Math.min(3, Math.max(0.3, ((nw / Math.max(1, rw)) + (nh / Math.max(1, rh))) / 2));
    const T0 = { s, th, tx: 0, ty: 0 };
    const [mx, my] = applyT(T0, oc[0], oc[1]);
    T0.tx = nc[0] - mx; T0.ty = nc[1] - my;
    // 移動量を格子状に探してから詰める
    let cand = { T: T0, score: chamferScore(pts0, T0, dt0, c0.n.w, c0.n.h, 6) };
    const R = 10;
    for (let dy = -R; dy <= R; dy += 2) for (let dx = -R; dx <= R; dx += 2) {
      const T1 = Object.assign({}, T0, { tx: T0.tx + dx, ty: T0.ty + dy });
      const sc = chamferScore(pts0, T1, dt0, c0.n.w, c0.n.h, 6);
      if (sc < cand.score) cand = { T: T1, score: sc };
    }
    cand = refineT(pts0, dt0, c0.n.w, c0.n.h, cand.T, { t: 2, s: 0.04, th: 0.02 }, 0.25, 6);
    if (!best || cand.score < best.score) best = cand;
  }
  let T = unscaleT(best.T, f0);
  // 細かい段ほど打ち切り距離を小さくして、変更された部分に引っ張られないようにする
  const caps = [6, 4, 3, 2, 2];
  for (let li = 1; li < levels.length; li++) {
    const f = levels[li], c = pyr[li];
    const last = li === levels.length - 1;
    const dtN = distTransform(c.n.m, c.n.w, c.n.h), dtO = distTransform(c.o.m, c.o.w, c.o.h);
    const ptsO = inkPoints(c.o.m, c.o.w, c.o.h, last ? 12000 : 6000);
    const ptsN = inkPoints(c.n.m, c.n.w, c.n.h, last ? 12000 : 6000);
    const r = refineT(ptsO, dtN, c.n.w, c.n.h, scaleT(T, f), { t: 2, s: 0.004, th: 0.002 }, last ? 0.06 : 0.25, caps[li],
                      { pts: ptsN, dt: dtO, w: c.o.w, h: c.o.h });
    T = unscaleT(r.T, f);
  }
  return T;
}

// 一致度：改訂前の線のうち、新図面の線から tol px 以内にあるものの割合
function matchRatio(o, T, dtNew, w, h, tol) {
  const pts = inkPoints(o.m, o.w, o.h, 20000);
  const c = Math.cos(T.th) * T.s, s = Math.sin(T.th) * T.s;
  let ok = 0;
  const n = pts.length >> 1;
  for (let k = 0; k < n; k++) {
    const x = pts[2 * k], y = pts[2 * k + 1];
    const xi = Math.round(c * x - s * y + T.tx), yi = Math.round(s * x + c * y + T.ty);
    if (xi >= 0 && yi >= 0 && xi < w && yi < h && dtNew[yi * w + xi] <= tol * 3) ok++;
  }
  return n ? ok / n : 0;
}

const regionDst = (rg, T) => {
  // 部分合わせした範囲（新図面座標の src）が移った先の外接矩形
  const [x0, y0, x1, y1] = rg.src;
  const pts = [[x0, y0], [x1, y0], [x0, y1], [x1, y1]].map(([x, y]) => { const q = invT(T, x, y); return applyT(rg.T, q[0], q[1]); });
  return [Math.min(...pts.map(p => p[0])), Math.min(...pts.map(p => p[1])), Math.max(...pts.map(p => p[0])), Math.max(...pts.map(p => p[1]))];
};

// 改訂前の線を新図面の座標に写す（部分合わせした範囲はその範囲の変換で写す）
function warpOld(o, nw, nh, T, regions) {
  const out = new Uint8Array(nw * nh);
  const rs = regions.map(rg => ({ src: rg.src, T: rg.T, dst: regionDst(rg, T) }));
  const c = Math.cos(T.th) / T.s, s = Math.sin(T.th) / T.s;
  const inBox = (b, x, y) => x >= b[0] && x < b[2] && y >= b[1] && y < b[3];
  for (let y = 0; y < nh; y++) {
    for (let x = 0; x < nw; x++) {
      let handled = false, v = 0;
      for (let k = rs.length - 1; k >= 0; k--) {
        const r = rs[k];
        if (!inBox(r.dst, x, y)) continue;
        const q = invT(r.T, x, y);
        const p = applyT(T, q[0], q[1]);
        if (inBox(r.src, p[0], p[1])) {
          const xo = Math.round(q[0]), yo = Math.round(q[1]);
          v = (xo >= 0 && yo >= 0 && xo < o.w && yo < o.h) ? o.m[yo * o.w + xo] : 0;
          handled = true;
          break;
        }
      }
      if (!handled) {
        if (rs.some(r => inBox(r.src, x, y))) v = 0;   // 別の場所へ移した範囲
        else {
          const dx = x - T.tx, dy = y - T.ty;
          const xo = Math.round(c * dx + s * dy), yo = Math.round(-s * dx + c * dy);
          v = (xo >= 0 && yo >= 0 && xo < o.w && yo < o.h) ? o.m[yo * o.w + xo] : 0;
        }
      }
      out[y * nw + x] = v;
    }
  }
  return out;
}

// 差分：改訂前だけ（削除）・新図面だけ（追加）
function diffMasks(oldW, newM, dtNew, w, h, tol) {
  const dtOld = distTransform(oldW, w, h);
  const t3 = tol * 3;
  const del = new Uint8Array(w * h), add = new Uint8Array(w * h);
  let nDel = 0, nAdd = 0;
  for (let i = 0; i < del.length; i++) {
    if (oldW[i] && dtNew[i] > t3) { del[i] = 1; nDel++; }
    if (newM[i] && dtOld[i] > t3) { add[i] = 1; nAdd++; }
  }
  return { del, add, nDel, nAdd };
}

// 差分のかたまりを変更箇所としてまとめる
function changeClusters(del, add, w, h, cell = 16) {
  const W = Math.ceil(w / cell), H = Math.ceil(h / cell);
  const cd = new Uint32Array(W * H), ca = new Uint32Array(W * H);
  for (let y = 0; y < h; y++) {
    const row = ((y / cell) | 0) * W, base = y * w;
    for (let x = 0; x < w; x++) {
      const i = base + x;
      if (del[i]) cd[row + ((x / cell) | 0)]++;
      if (add[i]) ca[row + ((x / cell) | 0)]++;
    }
  }
  const on = new Uint8Array(W * H);
  for (let i = 0; i < on.length; i++) if (cd[i] + ca[i] >= 4) on[i] = 1;
  // 近いかたまりはつなげる（1セル膨張）
  const grow = new Uint8Array(W * H);
  for (let y = 0; y < H; y++) for (let x = 0; x < W; x++) {
    if (!on[y * W + x]) continue;
    for (let dy = -1; dy <= 1; dy++) for (let dx = -1; dx <= 1; dx++) {
      const xx = x + dx, yy = y + dy;
      if (xx >= 0 && yy >= 0 && xx < W && yy < H) grow[yy * W + xx] = 1;
    }
  }
  const label = new Int32Array(W * H).fill(-1);
  const out = [];
  for (let i = 0; i < grow.length; i++) {
    if (!grow[i] || label[i] >= 0) continue;
    const id = out.length;
    const stack = [i];
    label[i] = id;
    let x0 = Infinity, y0 = Infinity, x1 = -1, y1 = -1, nd = 0, na = 0;
    while (stack.length) {
      const j = stack.pop();
      const x = j % W, y = (j / W) | 0;
      if (on[j]) { x0 = Math.min(x0, x); y0 = Math.min(y0, y); x1 = Math.max(x1, x); y1 = Math.max(y1, y); nd += cd[j]; na += ca[j]; }
      for (const [dx, dy] of [[1, 0], [-1, 0], [0, 1], [0, -1]]) {
        const xx = x + dx, yy = y + dy;
        if (xx < 0 || yy < 0 || xx >= W || yy >= H) continue;
        const k = yy * W + xx;
        if (grow[k] && label[k] < 0) { label[k] = id; stack.push(k); }
      }
    }
    if (x1 < 0 || nd + na < 25) { out.push(null); continue; }
    out.push({ box: [x0 * cell, y0 * cell, Math.min(w, (x1 + 1) * cell), Math.min(h, (y1 + 1) * cell)], del: nd, add: na });
  }
  const res = out.filter(Boolean);
  res.sort((a, b) => (Math.round(a.box[1] / 200) - Math.round(b.box[1] / 200)) || (a.box[0] - b.box[0]));
  res.forEach((c, i) => {
    c.no = i + 1;
    c.kind = c.del && c.add ? '変更' : c.del ? '削除' : '追加';
  });
  return res;
}

// 表示用の画像
const VIS_COLORS = { del: [230, 20, 20], add: [0, 90, 255], common: [110, 116, 124], faint: [214, 218, 224] };
function paintVisual(v, mode) {
  const { w, h } = v;
  const img = new ImageData(w, h);
  const d = img.data;
  const C = VIS_COLORS;
  for (let i = 0, j = 0; i < w * h; i++, j += 4) {
    let c = null;
    if (mode === 'new') c = v.newM[i] ? [40, 40, 40] : null;
    else if (mode === 'old') c = v.oldW[i] ? [40, 40, 40] : null;
    else {
      if (v.add[i]) c = C.add;
      else if (v.del[i]) c = C.del;
      else if (v.newM[i] || v.oldW[i]) c = mode === 'focus' ? C.faint : C.common;
    }
    if (c) { d[j] = c[0]; d[j + 1] = c[1]; d[j + 2] = c[2]; } else { d[j] = d[j + 1] = d[j + 2] = 255; }
    d[j + 3] = 255;
  }
  return img;
}

// 1組（改訂前ページ ⇔ 新図面ページ）を比較する
async function computeVisual(pair, opt = {}) {
  const tol = opt.tol ?? 2;
  if (!pair.o) {
    const og = await renderGray(pair.oldDoc, pair.oldPage);
    await sleep(0);
    const ng = await renderGray(pair.newDoc, pair.newPage);
    await sleep(0);
    const othr = pair.oldDoc.kind === 'image' ? otsu(og.g) : 200;
    const nthr = pair.newDoc.kind === 'image' ? otsu(ng.g) : 200;
    pair.o = { m: inkMask(og.g, othr), w: og.w, h: og.h };
    pair.n = { m: inkMask(ng.g, nthr), w: ng.w, h: ng.h, ptPerPx: ng.ptPerPx };
    pair.dtNew = distTransform(pair.n.m, pair.n.w, pair.n.h);
    pair.regions = [];
  }
  if (!pair.T || opt.realign) {
    await sleep(0);
    pair.T = autoAlign(pair.o, pair.n);
    pair.autoT = Object.assign({}, pair.T);
  }
  await sleep(0);
  const { w, h } = pair.n;
  const oldW = warpOld(pair.o, w, h, pair.T, pair.regions);
  const dm = diffMasks(oldW, pair.n.m, pair.dtNew, w, h, tol);
  pair.v = { w, h, newM: pair.n.m, oldW, del: dm.del, add: dm.add };
  pair.clusters = changeClusters(dm.del, dm.add, w, h);
  pair.ratio = matchRatio(pair.o, pair.T, pair.dtNew, w, h, tol);
  pair.tol = tol;
  pair.done = true;
  return pair;
}

// 部分合わせ：src（新図面座標）の範囲を (dx, dy) だけ動かした位置の近く（radius px 以内）で一致する所に吸着させる
function snapRegion(pair, src, dx, dy, radius = 24) {
  const T = pair.T;
  const corners = [[src[0], src[1]], [src[2], src[1]], [src[0], src[3]], [src[2], src[3]]].map(([x, y]) => invT(T, x, y));
  const box = [Math.min(...corners.map(p => p[0])), Math.min(...corners.map(p => p[1])), Math.max(...corners.map(p => p[0])), Math.max(...corners.map(p => p[1]))];
  const pts = inkPoints(pair.o.m, pair.o.w, pair.o.h, 8000, (x, y) => {
    const p = applyT(T, x, y);
    return p[0] >= src[0] && p[0] < src[2] && p[1] >= src[1] && p[1] < src[3];
  }, box);
  if (pts.length < 20) return null;
  // 落とした位置のまわりを、1/4 に縮めた画像で広く探してから詰める
  const f = 4;
  if (!pair.n4) { const d = downsample(pair.n.m, pair.n.w, pair.n.h, f); pair.n4 = Object.assign(d, { dt: distTransform(d.m, d.w, d.h) }); }
  const step = Math.max(1, Math.floor(pts.length / 2 / 2500));
  const pts4 = [];
  for (let k = 0; k < pts.length / 2; k += step) pts4.push(pts[2 * k] / f, pts[2 * k + 1] / f);
  const P4 = Float32Array.from(pts4);
  const base = scaleT(Object.assign({}, T, { tx: T.tx + dx, ty: T.ty + dy }), f);
  let bestT = base, best = chamferScore(P4, base, pair.n4.dt, pair.n4.w, pair.n4.h, 4);
  const R4 = Math.ceil(Math.min(800, Math.max(24, radius)) / f);
  for (let oy = -R4; oy <= R4; oy++) for (let ox = -R4; ox <= R4; ox++) {
    const T1 = Object.assign({}, base, { tx: base.tx + ox, ty: base.ty + oy });
    const sc = chamferScore(P4, T1, pair.n4.dt, pair.n4.w, pair.n4.h, 4);
    // 同じくらい合うなら、落とした位置に近い方を選ぶ
    if (sc < best - 1e-3 || (Math.abs(sc - best) <= 1e-3 && Math.hypot(ox, oy) < Math.hypot(bestT.tx - base.tx, bestT.ty - base.ty))) { best = sc; bestT = T1; }
  }
  const T0 = unscaleT(bestT, f);
  let r = refineT(pts, pair.dtNew, pair.n.w, pair.n.h, T0, { t: 2, s: 0.002, th: 0.001 }, 0.25, 4);
  r = refineT(pts, pair.dtNew, pair.n.w, pair.n.h, r.T, { t: 0.5, s: 0.0005, th: 0.0003 }, 0.06, 2);
  const rg = { src, T: r.T, score: r.score };
  pair.regions.push(rg);
  return rg;
}

// 新図面上の位置（mm、PDF のときのみ）
function pxToMm(pair, px) { return pair.n.ptPerPx ? px * pair.n.ptPerPx * 25.4 / 72 : null; }

function visualPairsOf(R) {
  if (!R.rev) return [];
  const out = R.rev.pairs.map(p => Object.assign({}, p));
  // 文字の無いページ（スキャン画像など）は並び順で組み合わせる
  const blank = (d, p) => !d.pages[p - 1] || !d.pages[p - 1].length;
  const uo = R.rev.unOld, un = R.rev.unNew;
  for (let i = 0; i < Math.min(uo.length, un.length); i++) {
    if (!blank(uo[i].d, uo[i].p) && !blank(un[i].d, un[i].p)) continue;
    out.push({ oldDoc: uo[i].d, oldPage: uo[i].p, newDoc: un[i].d, newPage: un[i].p, sim: 0, byOrder: true });
  }
  out.forEach(p => { p.label = `改訂前 ${p.oldDoc.name} p.${p.oldPage} ⇔ 新図面 ${p.newDoc.name} p.${p.newPage}`; });
  return out;
}

// 比較結果を1枚の画像に（凡例と変更箇所の番号付き）
function visualExportCanvas(pair) {
  const { w, h } = pair.v;
  const cv = document.createElement('canvas');
  cv.width = w; cv.height = h;
  const ctx = cv.getContext('2d');
  ctx.putImageData(paintVisual(pair.v, 'diff'), 0, 0);
  const lw = Math.max(2, Math.round(w / 900));
  ctx.lineWidth = lw;
  ctx.font = `bold ${Math.round(w / 90)}px sans-serif`;
  for (const c of pair.clusters) {
    const [x0, y0, x1, y1] = c.box;
    ctx.strokeStyle = 'rgba(242, 140, 0, 0.95)';
    ctx.strokeRect(x0 - lw * 2, y0 - lw * 2, x1 - x0 + lw * 4, y1 - y0 + lw * 4);
    const label = String(c.no);
    const tw = ctx.measureText(label).width + lw * 4, th = Math.round(w / 90) + lw * 2;
    ctx.fillStyle = 'rgba(242, 140, 0, 0.95)';
    ctx.fillRect(x0 - lw * 2, y0 - lw * 2 - th, tw, th);
    ctx.fillStyle = '#fff';
    ctx.fillText(label, x0, y0 - lw * 3);
  }
  // 凡例
  const fs = Math.round(w / 110), pad = fs * 0.6;
  ctx.font = `${fs}px sans-serif`;
  const items = [['改訂前だけにある線（削除）', VIS_COLORS.del], ['新図面だけにある線（追加）', VIS_COLORS.add], ['共通の線', VIS_COLORS.common]];
  const boxW = Math.max(...items.map(([t]) => ctx.measureText(t).width)) + fs * 2.6, boxH = items.length * fs * 1.5 + pad * 2;
  ctx.fillStyle = 'rgba(255,255,255,0.92)'; ctx.strokeStyle = '#333'; ctx.lineWidth = 1;
  ctx.fillRect(pad, h - boxH - pad, boxW, boxH); ctx.strokeRect(pad, h - boxH - pad, boxW, boxH);
  items.forEach(([t, c], i) => {
    const y = h - boxH - pad + pad + i * fs * 1.5;
    ctx.fillStyle = `rgb(${c.join(',')})`; ctx.fillRect(pad * 2, y + fs * 0.25, fs * 1.4, fs * 0.7);
    ctx.fillStyle = '#222'; ctx.fillText(t, pad * 2 + fs * 1.8, y + fs * 0.95);
  });
  return cv;
}

const canvasPng = cv => new Promise(res => cv.toBlob(b => b.arrayBuffer().then(a => res(new Uint8Array(a))), 'image/png'));

async function visualPdf(pairs, progress = () => {}) {
  const { PDFDocument } = window.PDFLib;
  const pdf = await PDFDocument.create();
  for (let i = 0; i < pairs.length; i++) {
    const p = pairs[i];
    progress(`比較中 ${i + 1} / ${pairs.length}`);
    if (!p.done) await computeVisual(p);
    const cv = visualExportCanvas(p);
    const png = await pdf.embedPng(await canvasPng(cv));
    const ptw = p.n.ptPerPx ? p.v.w * p.n.ptPerPx : p.v.w * 0.24, pth = p.n.ptPerPx ? p.v.h * p.n.ptPerPx : p.v.h * 0.24;
    const page = pdf.addPage([ptw, pth]);
    page.drawImage(png, { x: 0, y: 0, width: ptw, height: pth });
    cv.width = cv.height = 1;
    await sleep(0);
  }
  return await pdf.save();
}
