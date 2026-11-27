// ============================================================ ui：画面
const $ = (s, root = document) => root.querySelector(s);
function h(tag, attrs = {}, ...kids) {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v === false || v === null || v === undefined) continue;
    if (k === 'class') e.className = v;
    else if (k.startsWith('on')) e.addEventListener(k.slice(2), v);
    else e.setAttribute(k, v === true ? '' : v);
  }
  for (const k of kids.flat(Infinity)) if (k !== null && k !== undefined && k !== false) e.append(k instanceof Node ? k : document.createTextNode(String(k)));
  return e;
}
const chip = st => h('span', { class: `chip tone-${toneOf(st)}` }, st);
const isIssue = st => ['bad', 'miss', 'warn', 'rev'].includes(toneOf(st));
const stem = n => n.replace(/\.[^.]+$/, '');

const TRAYS = [
  { key: 'drawings', title: '図面', sub: '改訂があるときは新しい図面', hint: '文字情報のある PDF（CAD から出力したもの）', accept: '.pdf,.txt,.xdw,.xbd' },
  { key: 'olds', title: '改訂前の図面', optional: true, hint: '入れると新旧で変わった数値と、計算書で直すべき箇所を出します', accept: '.pdf,.txt,.xdw,.xbd' },
  { key: 'calcs', title: '数量計算書', hint: 'Excel（.xlsx .xls）・PDF・CSV', accept: '.xlsx,.xlsm,.xls,.csv,.pdf,.txt,.xdw,.xbd' },
];

const state = {
  files: { drawings: [], olds: [], calcs: [] }, sample: false, R: null, running: false,
  tab: 'view', onlyIssues: true, outputs: new Map(),
  viewer: { doc: null, page: 1, zoom: 'fit', seq: 0, task: null, show: { qty: true, dim: true, rev: true, check: true } },
};

// ---------------------------------------------------------------- 入力トレイ
function renderTrays() {
  const box = $('#trays');
  box.replaceChildren(...TRAYS.map(t => {
    const input = h('input', { type: 'file', id: `in-${t.key}`, multiple: true, accept: t.accept, hidden: true,
      onchange: e => { addFiles(t.key, e.target.files); e.target.value = ''; } });
    const drop = h('div', { class: 'drop' },
      h('label', { class: 'btn', for: `in-${t.key}` }, 'ファイルを選択'),
      h('p', {}, 'またはここへドラッグ＆ドロップ'), input);
    for (const ev of ['dragenter', 'dragover']) drop.addEventListener(ev, e => { e.preventDefault(); drop.classList.add('over'); });
    for (const ev of ['dragleave', 'drop']) drop.addEventListener(ev, () => drop.classList.remove('over'));
    drop.addEventListener('drop', e => { e.preventDefault(); addFiles(t.key, e.dataTransfer.files); });
    const list = h('ul', { class: 'files' }, state.files[t.key].map((f, i) => h('li', {},
      h('span', { class: 'fname', title: f.name }, f.name),
      state.sample ? h('span', { class: 'tag' }, 'サンプル') : '',
      h('button', { class: 'x', title: '外す', 'aria-label': `${f.name} を外す`, onclick: () => { state.files[t.key].splice(i, 1); renderTrays(); } }, '×'))));
    return h('section', { class: 'tray' },
      h('h2', {}, t.title, t.optional ? h('span', { class: 'opt' }, '任意') : '', t.sub ? h('span', { class: 'hint' }, t.sub) : ''),
      h('p', { class: 'hint' }, t.hint), drop, list);
  }));
  $('#run').disabled = state.running || !state.files.drawings.length || !state.files.calcs.length;
}

function addFiles(key, fileList) {
  if (state.sample) {             // 自分のファイルを入れたらサンプルは外す
    state.files = { drawings: [], olds: [], calcs: [] };
    state.sample = false;
    $('#banner').hidden = true;
  }
  for (const f of fileList) {
    const ext = extOf(f.name);
    if (XDW_EXT.includes(ext)) { setStatus(`「${f.name}」：ブラウザ版は DocuWorks を読めません。文字情報付きの PDF にするか、exe 版を使ってください。`, true); continue; }
    if (!SUPPORTED_EXT.includes(ext)) { setStatus(`「${f.name}」は対応していない形式です。`, true); continue; }
    if (!state.files[key].some(g => g.name === f.name && g.size === f.size)) state.files[key].push(f);
  }
  renderTrays();
}

function setStatus(msg, warn = false) {
  const s = $('#status');
  s.textContent = msg;
  s.style.color = warn ? 'var(--bad)' : '';
}

function log(msg, cls = '') {
  const li = h('li', { class: cls || (msg.includes('✖') ? 'err' : '') }, msg || ' ');
  $('#log').append(li);
  $('#log').scrollTop = 1e9;
  if (msg.trim()) setStatus(msg.trim());
}

function options() {
  const vals = $('#opt-exclude').value.replace(/、/g, ',').split(',').map(s => s.trim()).filter(Boolean).map(Number).filter(Number.isFinite);
  return Object.assign(defaultOptions(), {
    allowRound: $('#opt-round').checked, useCm: $('#opt-cm').checked, includeHidden: $('#opt-hidden').checked, excludeValues: vals,
  });
}

// ---------------------------------------------------------------- 実行
async function run() {
  if (state.running) return;
  state.running = true;
  renderTrays();
  $('#run').replaceChildren(h('span', { class: 'spin' }), ' チェック中…');
  $('#log').replaceChildren();
  $('#log').hidden = false;
  state.outputs = new Map();
  try {
    const R = await runCheck({ drawings: state.files.drawings, olds: state.files.olds, calcs: state.files.calcs }, options(), log);
    state.R = R;
    const firstPdf = [...R.draws, ...R.calcs, ...R.olds].map(x => x.doc).find(d => d.kind === 'pdf');
    state.viewer.doc = firstPdf || null;
    state.viewer.page = 1;
    state.tab = firstPdf ? 'view' : 'qty';
    renderResults();
    setStatus(R.errors.length ? `完了（${R.errors.length} 件のファイルでエラー。ログを確認してください）` : '完了しました。');
  } catch (e) {
    console.error(e);
    log('✖ エラーが発生しました: ' + (e.message || e), 'err');
  } finally {
    state.running = false;
    $('#run').textContent = 'チェック実行';
    renderTrays();
  }
}

// ---------------------------------------------------------------- 結果
function counts(arr, pred) { return arr.filter(pred).length; }

function renderResults() {
  const R = state.R;
  $('#results').hidden = false;
  const qBad = counts(R.qtyResults, m => isIssue(m.status));
  const dNone = counts(R.dimResults, m => m.status === D_NONE);
  const ng = counts(R.checks, c => c.ok === false);
  const tiles = [
    { tab: 'qty', k: '①数量表照合 要確認', v: qBad, unit: '行', s: `一致 ${counts(R.qtyResults, m => m.status === Q_OK || m.status === Q_ROUND)} / 全 ${R.qtyResults.length} 行`, tone: qBad ? 'bad' : 'ok' },
    { tab: 'dim', k: '②図面に見当たらない寸法', v: dNone, unit: '個', s: `一致 ${counts(R.dimResults, m => m.status === D_OK || m.status === D_ROUND)} / 全 ${R.dimResults.length} 個`, tone: dNone ? 'bad' : 'ok' },
    { tab: 'check', k: '③計算式の検算 NG', v: ng, unit: '式', s: `全 ${R.checks.length} 式`, tone: ng ? 'bad' : 'ok' },
  ];
  if (R.rev) {
    const fix = counts(R.rev.impacts, i => i.status === I_FIX);
    const tOld = counts(R.rev.tableChanges, t => t.status === T_OLD || t.status === T_DEL_LEFT);
    tiles.push({ tab: 'impact', k: '⑤改訂で計算書の要修正', v: fix, unit: '箇所', s: `要確認 ${counts(R.rev.impacts, i => i.status === I_CHECK)} / 寸法の変更 ${counts(R.rev.changes, c => ![R_REF, R_TABLE].includes(c.status))} 件`, tone: fix ? 'rev' : 'ok' });
    tiles.push({ tab: 'tchg', k: '⑥数量表の変更が未反映', v: tOld, unit: '行', s: `数量表の変更 ${R.rev.tableChanges.length} 行`, tone: tOld ? 'rev' : 'ok' });
  }
  $('#tiles').replaceChildren(...tiles.map(t => h('button', { class: `tile tone-${t.tone}`, onclick: () => setTab(t.tab) },
    h('span', { class: 'k' }, t.k), h('span', { class: 'v' }, t.v, h('small', {}, t.unit)), h('span', { class: 's' }, t.s))));
  renderDownloads();
  renderTabs();
}

const TABS = () => {
  const R = state.R;
  const t = [
    { id: 'view', label: '図面ビュー' },
    { id: 'qty', label: '①数量表照合', n: counts(R.qtyResults, m => isIssue(m.status)) },
    { id: 'dim', label: '②寸法照合', n: counts(R.dimResults, m => isIssue(m.status)) },
    { id: 'check', label: '③計算式検算', n: counts(R.checks, c => c.ok === false) },
  ];
  if (R.rev) {
    t.push({ id: 'rev', label: '④改訂差分', n: counts(R.rev.changes, c => isIssue(c.status)) });
    t.push({ id: 'impact', label: '⑤計算書への影響', n: R.rev.impacts.length });
    t.push({ id: 'tchg', label: '⑥数量表の変更', n: counts(R.rev.tableChanges, x => isIssue(x.status)) });
  }
  t.push({ id: 'files', label: '読込ファイル', n: R.errors.length });
  return t;
};

function setTab(id) { state.tab = id; renderTabs(); $('#tabs').scrollIntoView({ block: 'nearest', behavior: 'smooth' }); }

function renderTabs() {
  $('#tabs').replaceChildren(...TABS().map(t => h('button', {
    class: 'tab', role: 'tab', 'aria-selected': state.tab === t.id ? 'true' : 'false', onclick: () => setTab(t.id) },
    t.label, t.n !== undefined ? h('span', { class: 'cnt' + (t.n ? '' : ' zero') }, t.n) : '')));
  const panel = $('#panel');
  panel.replaceChildren();
  if (state.tab === 'view') return renderViewer(panel);
  const def = tableDefs()[state.tab];
  if (!def) return;
  const all = def.rows;
  const rows = (def.filterable !== false && state.onlyIssues) ? all.filter(r => isIssue(r.status)) : all;
  const tools = h('div', { class: 'panel-tools' }, h('span', {}, def.note || ''));
  if (def.filterable !== false) {
    tools.prepend(h('label', {}, h('input', { type: 'checkbox', id: 'only-issues', checked: state.onlyIssues,
      onchange: e => { state.onlyIssues = e.target.checked; renderTabs(); } }), ` 要確認の行だけ表示（${rows.length} / ${all.length} 行）`));
  }
  panel.append(tools);
  if (!rows.length) { panel.append(h('p', { class: 'empty' }, all.length ? '要確認の行はありません。チェックを外すとすべての行を表示します。' : '該当する行はありません。')); return; }
  const table = h('table', {}, h('thead', {}, h('tr', {}, def.cols.map(c => h('th', {}, c[0])))),
    h('tbody', {}, rows.map(r => {
      const loc = r.go && r.go.kind === 'pdf' && r.go.bbox ? r.go : null;
      return h('tr', { class: loc ? 'go' : '', title: loc ? 'クリックで図面上の位置を表示' : null, onclick: loc ? () => focusLoc(loc) : null },
        def.cols.map(c => { const v = c[1](r); return h('td', { class: c[2] || '' }, v); }));
    })));
  panel.append(h('div', { class: 'tablewrap' }, table));
}

function tableDefs() {
  const R = state.R;
  const L = l => l ? l.label() : '';
  const d = {
    qty: { rows: R.qtyResults.map(m => Object.assign({ go: m.d.loc }, m)), note: '行をクリックすると図面上の位置を表示します',
      cols: [['判定', r => chip(r.status)], ['図面の名称', r => r.d.name, 'long'], ['単位', r => r.d.unit], ['図面数量', r => r.d.qtyRaw, 'num'],
        ['計算書の名称', r => r.c ? r.c.name : '', 'long'], ['計算書数量', r => r.c ? fmtNum(r.c.qty, r.c.decimals) : '', 'num'],
        ['差', r => (r.c && r.status !== Q_OK) ? fmtNum(r.diff) : '', 'num'], ['計算書の位置', r => L(r.c && r.c.loc), 'pos'], ['図面の位置', r => L(r.d.loc), 'pos'], ['備考', r => r.note]] },
    dim: { rows: R.dimResults.map(m => Object.assign({ go: m.hits[0] ? m.hits[0].tok.loc : m.dim.loc }, m)), note: '計算式に使われている寸法を図面から探した結果です',
      cols: [['判定', r => chip(r.status)], ['名称（行）', r => r.dim.rowName, 'long'], ['計算式', r => r.dim.formula, 'long'], ['寸法値', r => r.dim.raw, 'num'],
        ['図面の該当', r => r.nHits, 'num'], ['図面の該当箇所', r => r.hits.slice(0, 3).map(x => `${x.tok.loc.where()}「${x.tok.context}」`).join(' / '), 'long'],
        ['計算書の位置', r => L(r.dim.loc), 'pos'], ['備考', r => r.note]] },
    check: { rows: R.checks.map(c => Object.assign({ status: checkStatus(c), go: c.loc }, c)), note: '計算式を計算し直して数量欄と比べた結果です',
      cols: [['判定', r => chip(r.status)], ['名称（行）', r => r.rowName, 'long'], ['計算式', r => r.formula, 'long'], ['計算式の値', r => fmtNum(r.calcValue), 'num'],
        ['記載数量', r => fmtNum(r.stated, r.statedDecimals), 'num'], ['差', r => (r.calcValue !== null && r.stated !== null) ? fmtNum(r.stated - r.calcValue) : '', 'num'], ['位置', r => L(r.loc), 'pos']] },
    files: { filterable: false, rows: R.files.map(f => Object.assign({ status: '' }, f)),
      cols: [['区分', r => r.role], ['ファイル', r => r.file, 'long'], ['数量行', r => r.qtyRows, 'num'], ['寸法値／数値', r => r.numbers, 'num'], ['表', r => r.tables, 'num'], ['警告・注記', r => r.messages.join(' ／ '), 'long']] },
  };
  if (R.rev) {
    d.rev = { rows: R.rev.changes.map(c => Object.assign({ go: (c.new || c.old).loc }, c)), note: '改訂前と新図面で変わった数値です',
      cols: [['判定', r => chip(r.status)], ['種類', r => r.kind], ['改訂前', r => r.old ? r.old.raw : '', 'num'], ['新図面', r => r.new ? r.new.raw : '', 'num'],
        ['改訂前の文字列', r => r.old ? r.old.context : ''], ['新図面の文字列', r => r.new ? r.new.context : ''], ['計算書で旧値を使用', r => dimsLabel(r.calcOld), 'long'], ['位置', r => tokWhere(r.new || r.old), 'pos']] };
    d.impact = { rows: R.rev.impacts.map(im => Object.assign({ go: (im.change.new || im.change.old).loc }, im)), note: '改訂前の値のまま残っている計算書の箇所です。修正候補は新図面の値を計算書の単位に換算したものです',
      cols: [['判定', r => chip(r.status)], ['計算書の位置', r => L(r.dim.loc), 'pos'], ['名称（行）', r => r.dim.rowName, 'long'], ['計算式', r => r.dim.formula, 'long'],
        ['現在の値', r => r.dim.raw, 'num'], ['図面の変更', r => `${changeLabel(r.change)}（${r.change.kind}）`], ['修正候補', r => r.suggestion ? h('b', {}, r.suggestion) : '', 'num']] };
    d.tchg = { rows: R.rev.tableChanges.map(t => Object.assign({ go: (t.new || t.old).loc }, t)), note: '図面の数量表で変わった行と、計算書への反映状況です',
      cols: [['判定', r => chip(r.status)], ['種類', r => r.kind], ['名称', r => (r.new || r.old).name, 'long'], ['単位', r => (r.new || r.old).unit],
        ['改訂前', r => r.old ? r.old.qtyRaw : '', 'num'], ['新図面', r => r.new ? r.new.qtyRaw : '', 'num'], ['計算書', r => r.calc ? fmtNum(r.calc.qty, r.calc.decimals) : '', 'num'], ['計算書の位置', r => L(r.calc && r.calc.loc), 'pos']] };
  }
  return d;
}

// ---------------------------------------------------------------- 図面ビュー
const MARK_GROUP = { '数量表照合': 'qty', '寸法照合': 'dim', '改訂比較': 'rev', '改訂の影響': 'rev', '計算式検算': 'check' };

function viewerDocs() {
  const R = state.R;
  return [...R.draws.map(x => ['図面', x.doc]), ...R.olds.map(x => ['改訂前', x.doc]), ...R.calcs.map(x => ['計算書', x.doc])]
    .filter(([, d]) => d.kind === 'pdf');
}

function renderViewer(panel) {
  const v = state.viewer;
  const docs = viewerDocs();
  if (!docs.length || !v.doc) { panel.append(h('p', { class: 'empty' }, '表示できる PDF がありません（図面ビューは PDF のみ）。')); return; }
  const n = v.doc.pageInfo.length;
  const docSel = h('select', { id: 'v-doc', 'aria-label': '表示するファイル', onchange: e => { v.doc = docs[+e.target.value][1]; v.page = 1; renderTabs(); } },
    docs.map(([role, d], i) => h('option', { value: i, selected: d === v.doc }, `${role}：${d.name}`)));
  const go = p => { v.page = Math.min(n, Math.max(1, p)); renderTabs(); };
  const zoom = z => { v.zoom = z; drawViewer(); };
  const curScale = () => v.lastScale || 1;
  const toggles = [['qty', '数量表照合'], ['dim', '寸法照合'], ['rev', '改訂比較'], ['check', '検算']].map(([k, lbl]) =>
    h('label', {}, h('input', { type: 'checkbox', id: `v-show-${k}`, checked: v.show[k], onchange: e => { v.show[k] = e.target.checked; drawViewer(); } }), ' ' + lbl));
  panel.append(
    h('div', { class: 'vtools' }, docSel,
      h('span', { class: 'grp' }, h('button', { class: 'btn small', onclick: () => go(v.page - 1), disabled: v.page <= 1, 'aria-label': '前のページ' }, '‹'),
        h('span', { class: 'data' }, `${v.page} / ${n}`), h('button', { class: 'btn small', onclick: () => go(v.page + 1), disabled: v.page >= n, 'aria-label': '次のページ' }, '›')),
      h('span', { class: 'grp' }, h('button', { class: 'btn small', onclick: () => zoom('fit') }, '幅に合わせる'),
        h('button', { class: 'btn small', onclick: () => zoom(curScale() / 1.4), 'aria-label': '縮小' }, '−'),
        h('button', { class: 'btn small', onclick: () => zoom(curScale() * 1.4), 'aria-label': '拡大' }, '＋')),
      h('span', { class: 'grp' }, toggles)),
    h('div', { class: 'legend' }, ['ok', 'okish', 'warn', 'miss', 'bad'].map(k => h('span', { class: `tone-${k}` }, h('i'), TONES[k].label)),
      h('span', { class: 'tone-rev' }, h('i', { class: 'dash' }), '改訂で変わった数値・要修正'), h('span', {}, '枠にカーソルを合わせると詳細を表示')),
    h('div', { class: 'stage', id: 'stage' }, h('div', { class: 'sheet', id: 'sheet' }, h('canvas', { id: 'cv' }), h('div', { class: 'marks', id: 'marks' }))));
  drawViewer();
}

async function drawViewer() {
  const v = state.viewer, doc = v.doc;
  const stage = $('#stage');
  if (!doc || !stage) return;
  const seq = ++v.seq;
  const page = await doc.pdf.getPage(v.page);
  if (seq !== v.seq) return;
  const base = page.getViewport({ scale: 1 });
  const scale = v.zoom === 'fit' ? Math.max(0.1, (stage.clientWidth - 26) / base.width) : Math.min(8, Math.max(0.1, v.zoom));
  v.lastScale = scale;
  const vp = page.getViewport({ scale });
  let px = scale * Math.min(window.devicePixelRatio || 1, 2);
  if (base.width * base.height * px * px > 16e6) px = Math.sqrt(16e6 / (base.width * base.height));
  const vpPx = page.getViewport({ scale: px });
  const cv = $('#cv'), sheet = $('#sheet'), layer = $('#marks');
  cv.width = Math.floor(vpPx.width); cv.height = Math.floor(vpPx.height);
  cv.style.width = vp.width + 'px'; cv.style.height = vp.height + 'px';
  sheet.style.width = vp.width + 'px'; sheet.style.height = vp.height + 'px';
  // 枠
  const view = doc.pageInfo[v.page - 1].view;
  const marks = (state.R.marks.get(doc) || []).filter(m => m.page === v.page && v.show[MARK_GROUP[m.title] || 'dim']);
  layer.replaceChildren(...marks.map(m => {
    const r = vp.convertToViewportRectangle([m.bbox[0] - m.pad + view[0], view[3] - (m.bbox[3] + m.pad), m.bbox[2] + m.pad + view[0], view[3] - (m.bbox[1] - m.pad)]);
    const x = Math.min(r[0], r[2]), y = Math.min(r[1], r[3]);
    const el = h('div', { class: `mk tone-${m.tone}` + (m.dashed ? ' dashed' : ''),
      style: `left:${x}px;top:${y}px;width:${Math.max(4, Math.abs(r[2] - r[0]))}px;height:${Math.max(4, Math.abs(r[3] - r[1]))}px` });
    el._mark = m;
    return el;
  }));
  if (v.task) { try { v.task.cancel(); } catch (e) { /* 前の描画を中止 */ } }
  v.task = page.render({ canvasContext: cv.getContext('2d'), viewport: vpPx });
  try { await v.task.promise; } catch (e) { if (!e || e.name !== 'RenderingCancelledException') console.warn(e); }
  if (v.pendingFocus) { const f = v.pendingFocus; v.pendingFocus = null; flashAt(f); }
}

function focusLoc(loc) {
  const v = state.viewer;
  v.doc = loc.doc; v.page = loc.page;
  v.pendingFocus = loc;
  if (state.tab !== 'view') state.tab = 'view';
  renderTabs();
  $('#tabs').scrollIntoView({ block: 'start', behavior: 'smooth' });
}

function flashAt(loc) {
  const layer = $('#marks');
  if (!layer) return;
  const els = [...layer.children];
  const c = [(loc.bbox[0] + loc.bbox[2]) / 2, (loc.bbox[1] + loc.bbox[3]) / 2];
  let best = null, bd = Infinity;
  for (const el of els) {
    const b = el._mark.bbox;
    const d = ((b[0] + b[2]) / 2 - c[0]) ** 2 + ((b[1] + b[3]) / 2 - c[1]) ** 2;
    if (d < bd) { bd = d; best = el; }
  }
  if (!best) return;
  best.classList.remove('flash'); void best.offsetWidth; best.classList.add('flash');
  const stage = $('#stage');
  stage.scrollTo({ left: best.offsetLeft - stage.clientWidth / 2 + 12, top: best.offsetTop - stage.clientHeight / 2 + 12, behavior: 'smooth' });
}

// 枠の詳細（ツールチップ）
function setupTip() {
  const tip = $('#tip');
  const show = (el, x, y) => {
    const m = el._mark;
    tip.replaceChildren(h('b', {}, m.title), m.text);
    tip.hidden = false;
    const r = tip.getBoundingClientRect();
    tip.style.left = Math.min(x + 14, window.innerWidth - r.width - 8) + 'px';
    tip.style.top = (y + 16 + r.height > window.innerHeight ? y - r.height - 10 : y + 16) + 'px';
  };
  document.addEventListener('mousemove', e => {
    const el = e.target.closest && e.target.closest('.mk');
    if (el) show(el, e.clientX, e.clientY); else tip.hidden = true;
  });
  document.addEventListener('click', e => {
    const el = e.target.closest && e.target.closest('.mk');
    if (el) show(el, e.clientX, e.clientY);
  });
  let t = null;
  window.addEventListener('resize', () => { clearTimeout(t); t = setTimeout(() => { if (state.tab === 'view' && state.viewer.zoom === 'fit') drawViewer(); }, 200); });
}

// ---------------------------------------------------------------- ダウンロード
function saveBlob(bytes, name, type) {
  const url = URL.createObjectURL(new Blob([bytes], { type }));
  const a = h('a', { href: url, download: name });
  document.body.append(a); a.click(); a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 10000);
}
const XLSX_TYPE = 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet';

function outputJobs() {
  const R = state.R;
  const jobs = [{ name: '照合結果.xlsx', type: XLSX_TYPE, make: () => makeReportXlsx(R) }];
  for (const [doc, marks] of R.marks) {
    if (doc.kind !== 'pdf') continue;
    const suffix = doc.role === 'o' ? '_改訂前_差分マーク.pdf' : '_照合マーク.pdf';
    jobs.push({ name: stem(doc.name) + suffix, type: 'application/pdf', make: () => markPdf(doc, marks) });
  }
  for (const { doc } of R.calcs) {
    if (doc.kind === 'excel' && ['.xlsx', '.xlsm'].includes(doc.ext)) {
      jobs.push({ name: stem(doc.name) + '_照合マーク.xlsx', type: XLSX_TYPE, make: async () => (await markCalcExcel(doc, R)).bytes });
    }
  }
  return jobs;
}

async function produce(job) {
  if (!state.outputs.has(job.name)) state.outputs.set(job.name, await job.make());
  return state.outputs.get(job.name);
}

function renderDownloads() {
  const jobs = outputJobs();
  const btn = (label, fn, primary) => {
    const b = h('button', { class: 'btn small' + (primary ? ' primary' : '') }, label);
    b.addEventListener('click', async () => {
      const old = [...b.childNodes];
      b.disabled = true; b.replaceChildren(h('span', { class: 'spin' }), ' 作成中…');
      try { await fn(); } catch (e) { console.error(e); setStatus('出力に失敗しました: ' + (e.message || e), true); }
      b.disabled = false; b.replaceChildren(...old);
    });
    return b;
  };
  $('#downloads').replaceChildren(h('span', { class: 'lbl' }, '結果を保存：'),
    btn('すべて（ZIP）', async () => {
      const zip = new window.JSZip();
      for (const j of jobs) zip.file(j.name, await produce(j));
      const t = state.R.time, z = n => String(n).padStart(2, '0');
      const name = `照合結果_${t.getFullYear()}${z(t.getMonth() + 1)}${z(t.getDate())}_${z(t.getHours())}${z(t.getMinutes())}.zip`;
      saveBlob(await zip.generateAsync({ type: 'uint8array' }), name, 'application/zip');
    }, true),
    ...jobs.map(j => btn(j.name, async () => saveBlob(await produce(j), j.name, j.type))));
}

// ---------------------------------------------------------------- サンプル
function b64bytes(b64) { const bin = atob(b64); const a = new Uint8Array(bin.length); for (let i = 0; i < bin.length; i++) a[i] = bin.charCodeAt(i); return a; }
function sampleFile(s) { return new File([b64bytes(s.b64)], s.name, { type: s.type }); }

async function loadSample() {
  const S = window.ZC_SAMPLES;
  if (!S) return;
  state.files = { drawings: [sampleFile(S.drawing)], olds: [sampleFile(S.old)], calcs: [sampleFile(S.calc)] };
  state.sample = true;
  $('#banner').hidden = false;
  renderTrays();
  await run();
}

// ---------------------------------------------------------------- 起動
function boot() {
  $('#run').addEventListener('click', run);
  $('#sample').addEventListener('click', loadSample);
  setupTip();
  renderTrays();
  // ページ全体へのドロップでファイルを開いてしまわないように
  window.addEventListener('dragover', e => e.preventDefault());
  window.addEventListener('drop', e => e.preventDefault());
  if (!window.pdfjsLib || !window.XLSX || !window.ExcelJS || !window.PDFLib) {
    setStatus('部品の読み込みに失敗しました。ページを再読み込みしてください。', true);
    return;
  }
  loadSample();
}

window.ZC = { state, runCheck, defaultOptions, analyzeDrawing, analyzeCalc, readAny, matchDims, findFormulas, findNumbers, makeReportXlsx, markPdf, markCalcExcel, outputJobs, produce };
if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', boot); else boot();
