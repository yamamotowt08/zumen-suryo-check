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
  { key: 'drawings', title: '図面', sub: '改訂があるときは新しい図面', hint: 'CAD から出力した PDF' + (HOST ? '・DocuWorks' : '') + '。スキャン画像（PNG・JPG）は見た目の比較のみ', accept: '.pdf,.png,.jpg,.jpeg,.txt,.xdw,.xbd' },
  { key: 'olds', title: '改訂前の図面', optional: true, hint: '入れると新旧の図面を重ねて違いを色で表示し、計算書で直すべき箇所も出します', accept: '.pdf,.png,.jpg,.jpeg,.txt,.xdw,.xbd' },
  { key: 'calcs', title: '数量計算書', hint: 'Excel（.xlsx .xls）・PDF・CSV' + (HOST ? '・DocuWorks' : ''), accept: '.xlsx,.xlsm,.xls,.csv,.pdf,.txt,.xdw,.xbd' },
];

const state = {
  files: { drawings: [], olds: [], calcs: [] }, sample: false, R: null, running: false,
  tab: 'issues', onlyIssues: true, outputs: new Map(), issueSev: 0, issueCat: '',
  viewer: { doc: null, page: 1, zoom: 'fit', seq: 0, task: null, show: { qty: true, dim: true, rev: true, check: true } },
  vis: { pairs: [], idx: 0, mode: 'diff', tol: 2, zoom: 'fit', busy: false, sel: null },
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
    if (XDW_EXT.includes(ext) && !HOST) { setStatus(`「${f.name}」：ブラウザ版は DocuWorks を読めません。文字情報付きの PDF にするか、exe 版を使ってください。`, true); continue; }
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
  const syn = $('#opt-syn').value;
  try { localStorage.setItem('zc-synonyms', syn); } catch (e) { /* 保存できなくても動く */ }
  return Object.assign(defaultOptions(), {
    allowRound: $('#opt-round').checked, useCm: $('#opt-cm').checked, includeHidden: $('#opt-hidden').checked, excludeValues: vals,
    synonyms: syn,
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
    state.vis.pairs = visualPairsOf(R);
    state.vis.idx = 0;
    R.visualPairs = state.vis.pairs;
    // ページ数が少なければ、見た目の比較もここで済ませる
    if (state.vis.pairs.length && state.vis.pairs.length <= 4) {
      for (let i = 0; i < state.vis.pairs.length; i++) {
        log(`見た目の比較中（${i + 1} / ${state.vis.pairs.length}）: ${state.vis.pairs[i].label}`);
        await sleep(0);
        await computeVisual(state.vis.pairs[i], { tol: state.vis.tol });
        log(`  変更箇所 ${state.vis.pairs[i].clusters.length} か所／線の一致 ${Math.round(state.vis.pairs[i].ratio * 100)}%`);
      }
    }
    state.tab = 'issues';
    state.issueSev = 0; state.issueCat = '';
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
  const sev3 = counts(R.issues, x => x.sev === 3), sev2 = counts(R.issues, x => x.sev === 2);
  const none = counts(R.qtyResults, m => m.status === Q_NONE);
  const extra = counts(R.calcSide, x => x.status === C_EXTRA || x.status === C_EXTRA_Q || x.status === C_DUP);
  const diff = counts(R.qtyResults, m => isQtyDiff(m.status) || m.status === Q_SPEC);
  const okN = counts(R.qtyResults, m => [Q_OK, Q_ROUND, Q_SUM].includes(m.status));
  const goIssues = (sev, cat) => () => { state.issueSev = sev; state.issueCat = cat; setTab('issues'); };
  const tiles = [
    { go: goIssues(3, ''), k: '指摘（重要）', v: sev3, unit: '件', s: `要確認 ${sev2} 件`, tone: sev3 ? 'bad' : sev2 ? 'warn' : 'ok' },
    { go: goIssues(0, '未計上'), k: '未計上（図面にあって計算書に無い）', v: none, unit: '項目', s: `図面の数量表 ${R.qtyResults.length} 行中`, tone: none ? 'miss' : 'ok' },
    { go: goIssues(0, '余計上'), k: '余計上・重複（計算書だけにある）', v: extra, unit: '項目', s: `計算書の総括 ${counts(R.calcRows, c => c.tier !== 'detail' && !c.isTotal)} 行中`, tone: extra ? 'miss' : 'ok' },
    { go: goIssues(0, ''), k: '数量の過大・過小・規格違い', v: diff, unit: '項目', s: `一致 ${okN} / 全 ${R.qtyResults.length} 行`, tone: diff ? 'bad' : 'ok' },
  ];
  if (R.rev) {
    const fix = counts(R.rev.impacts, i => i.status === I_FIX);
    tiles.push({ go: goIssues(0, '改訂未反映'), k: '改訂が計算書に未反映', v: fix, unit: '箇所', s: `寸法の変更 ${counts(R.rev.changes, c => ![R_REF, R_TABLE].includes(c.status))} 件`, tone: fix ? 'rev' : 'ok' });
  }
  if (state.vis.pairs.length) {
    const done = state.vis.pairs.filter(p => p.done);
    const n = done.reduce((a, p) => a + p.clusters.length, 0);
    tiles.push({ tab: 'vis', k: '⑦見た目の変更箇所', v: done.length ? n : '—', unit: done.length ? 'か所' : '',
      s: done.length === state.vis.pairs.length ? `${state.vis.pairs.length} ページを比較` : `${done.length} / ${state.vis.pairs.length} ページ比較済み`, tone: n ? 'rev' : 'ok' });
  }
  $('#tiles').replaceChildren(...tiles.map(t => h('button', { class: `tile tone-${t.tone}`, onclick: t.go || (() => setTab(t.tab)) },
    h('span', { class: 'k' }, t.k), h('span', { class: 'v' }, t.v, h('small', {}, t.unit)), h('span', { class: 's' }, t.s))));
  renderDownloads();
  renderTabs();
}

const TABS = () => {
  const R = state.R;
  const t = [{ id: 'issues', label: '指摘一覧', n: counts(R.issues, x => x.sev >= 2) }];
  if (state.vis.pairs.length) {
    const done = state.vis.pairs.filter(p => p.done);
    t.push({ id: 'vis', label: '⑦見た目の比較', n: done.length ? done.reduce((a, p) => a + p.clusters.length, 0) : undefined });
  }
  t.push(
    { id: 'view', label: '図面ビュー' },
    { id: 'qty', label: '①数量表照合', n: counts(R.qtyResults, m => isIssue(m.status)) + counts(R.calcSide, x => isIssue(x.status)) },
    { id: 'dim', label: '②寸法照合', n: counts(R.dimResults, m => isIssue(m.status)) },
    { id: 'check', label: '③計算式検算', n: counts(R.checks, c => c.ok === false) });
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
  if (state.tab === 'vis') return renderVisual(panel);
  if (state.tab === 'issues') return renderIssues(panel);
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
    qty: { rows: [...R.qtyResults.map(m => Object.assign({ go: m.d.loc }, m)),
                  ...R.calcSide.map(x => ({ status: x.status, d: null, c: x.c, cs: [x.c], diff: null, ratio: null, reasons: x.reasons, go: x.c.loc }))],
      note: '計算書だけにある行（余計上など）は下にまとめています。行をクリックすると図面上の位置を表示します',
      cols: [['判定', r => chip(r.status)], ['図面の名称', r => r.d ? r.d.name : '—', 'long'], ['単位', r => (r.d || r.c).unit], ['図面数量', r => r.d ? r.d.qtyRaw : '', 'num'],
        ['計算書の名称', r => r.cs.map(c => c.name).join(' ＋ '), 'long'], ['計算書数量', r => r.cs.map(c => fmtNum(c.qty, c.decimals)).join(' + '), 'num'],
        ['差', r => (r.diff !== null && Math.abs(r.diff) > 1e-9) ? `${fmtNum(-r.diff)}（${(r.ratio * 100).toFixed(1)}%）` : '', 'num'],
        ['照合の根拠', r => r.reasons.join('／'), 'long'], ['計算書の位置', r => r.cs.map(c => L(c.loc)).join('、'), 'pos'], ['図面の位置', r => r.d ? L(r.d.loc) : '', 'pos']] },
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

// ---------------------------------------------------------------- 指摘一覧
function renderIssues(panel) {
  const R = state.R;
  const cats = [...new Set(R.issues.map(x => x.cat))];
  const list = R.issues.filter(x => (!state.issueSev || x.sev === state.issueSev) && (!state.issueCat || x.cat === state.issueCat));
  panel.append(h('div', { class: 'panel-tools' },
    h('span', { class: 'seg', role: 'group', 'aria-label': '重要度' }, [[0, 'すべて'], [3, '重要'], [2, '要確認'], [1, '参考']].map(([v, l]) =>
      h('button', { class: 'btn small' + (state.issueSev === v ? ' on' : ''), 'aria-pressed': state.issueSev === v ? 'true' : 'false', onclick: () => { state.issueSev = v; renderTabs(); } },
        `${l}（${v ? counts(R.issues, x => x.sev === v) : R.issues.length}）`))),
    h('select', { id: 'issue-cat', 'aria-label': '種類で絞り込む', onchange: e => { state.issueCat = e.target.value; renderTabs(); } },
      h('option', { value: '' }, 'すべての種類'), cats.map(c => h('option', { value: c, selected: c === state.issueCat }, `${c}（${counts(R.issues, x => x.cat === c)}）`))),
    h('span', {}, '各指摘に、根拠となる図面のページ・計算書のシートとセル、原因の候補を示しています')));
  if (!list.length) { panel.append(h('p', { class: 'empty' }, R.issues.length ? '条件に合う指摘はありません。' : '指摘はありません。図面と計算書は整合しています。')); return; }
  const box = h('div', { class: 'issues' });
  panel.append(box);
  for (const x of list.slice(0, 200)) box.append(issueCard(x));
}

function issueCard(x) {
  const sevTone = { 3: 'bad', 2: 'warn', 1: 'muted' }[x.sev];
  const evs = x.ev.map(ev => {
    const body = [];
    if (ev.cells && ev.cells.length) {
      body.push(h('div', { class: 'tablewrap ev-row' }, h('table', {}, h('thead', {}, h('tr', {}, ev.cells.map(([l]) => h('th', {}, l || '')))),
        h('tbody', {}, h('tr', {}, ev.cells.map(([, t]) => h('td', {}, t)))))));
    } else if (ev.text) body.push(h('p', { class: 'ev-text' }, ev.text));
    if (ev.chain && (ev.chain.length > 1 || /=/.test(ev.chain[0] || ''))) body.push(h('pre', { class: 'ev-chain' }, ev.chain.join('\n')));
    const fig = h('div', { class: 'ev-img' });
    if (ev.doc && ev.doc.kind === 'pdf' && ev.box) {
      evidenceCrop(ev).then(img => { if (img) fig.append(h('img', { src: img.url, alt: `${ev.label} の該当箇所`, width: img.w, height: img.h })); }).catch(() => {});
    }
    const canGo = ev.loc && ev.loc.kind === 'pdf' && ev.loc.bbox;
    return h('div', { class: 'ev' },
      h('div', { class: 'ev-head' }, h('span', { class: 'ev-side' }, ev.side), h('b', {}, ev.label), ev.note ? h('span', { class: 'ev-note' }, ev.note) : '',
        canGo ? h('button', { class: 'btn small', onclick: () => focusLoc(ev.loc) }, '図面ビューで見る') : ''),
      fig, ...body);
  });
  return h('article', { class: `issue tone-${sevTone}` },
    h('header', {}, h('span', { class: 'no' }, x.no), h('span', { class: `chip tone-${sevTone}` }, SEV_LABEL[x.sev]), h('span', { class: 'cat' }, x.cat), h('h3', {}, x.title)),
    h('div', { class: 'evs' }, evs),
    x.causes.length ? h('div', { class: 'causes' }, h('b', {}, '原因の候補・確認すること'), h('ul', {}, x.causes.map(c => h('li', {}, c)))) : '',
    x.hints && x.hints.length ? h('p', { class: 'hints' }, '照合の根拠：' + x.hints.join('／')) : '');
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

// ---------------------------------------------------------------- ⑦ 見た目の比較（新旧の重ね合わせ）
const VIS_MODES = [['diff', '色分け'], ['focus', '違いだけ強調'], ['new', '新図面'], ['old', '改訂前']];

function visPair() { return state.vis.pairs[state.vis.idx]; }

async function runVisual(fn) {
  const vs = state.vis;
  if (vs.busy) return;
  vs.busy = true;
  renderTabs();
  try { await sleep(30); await fn(); }
  catch (e) { console.error(e); setStatus('見た目の比較に失敗しました: ' + (e.message || e), true); }
  vs.busy = false;
  renderResults();
}

function renderVisual(panel) {
  const vs = state.vis, p = visPair();
  if (!p) { panel.append(h('p', { class: 'empty' }, '比較する新旧のページがありません。')); return; }
  const pairSel = h('select', { id: 'vis-pair', 'aria-label': '比較するページ', onchange: e => { vs.idx = +e.target.value; vs.sel = null; vs.zoom = 'fit'; if (!visPair().done) runVisual(() => computeVisual(visPair(), { tol: vs.tol })); else renderTabs(); } },
    vs.pairs.map((q, i) => h('option', { value: i, selected: i === vs.idx }, `${q.label}${q.done ? `（${q.clusters.length} か所）` : ''}`)));
  const modeBtns = h('span', { class: 'seg', role: 'group', 'aria-label': '表示' }, VIS_MODES.map(([k, lbl]) =>
    h('button', { class: 'btn small' + (vs.mode === k ? ' on' : ''), 'aria-pressed': vs.mode === k ? 'true' : 'false', onclick: () => { vs.mode = k; drawVisual(); renderVisModeButtons(); } }, lbl)));
  const tolSel = h('select', { id: 'vis-tol', 'aria-label': '許容するずれ', onchange: e => { vs.tol = +e.target.value; for (const q of vs.pairs) q.done = false; runVisual(() => computeVisual(p, { tol: vs.tol })); } },
    [1, 2, 3, 5].map(t => h('option', { value: t, selected: t === vs.tol }, `ずれ ${t}px まで同じとみなす`)));
  const nudge = (dx, dy) => runVisual(async () => { p.T = Object.assign({}, p.T, { tx: p.T.tx + dx, ty: p.T.ty + dy }); await computeVisual(p, { tol: vs.tol }); });
  panel.append(
    h('div', { class: 'vtools' }, pairSel,
      h('button', { class: 'btn small', disabled: vs.busy || vs.pairs.every(q => q.done), onclick: () => runVisual(async () => {
        for (const q of vs.pairs) if (!q.done) { setStatus('比較中: ' + q.label); await computeVisual(q, { tol: vs.tol }); }
        setStatus('すべてのページを比較しました。');
      }) }, 'すべてのページを比較'),
      modeBtns, tolSel),
    h('div', { class: 'vtools' },
      h('button', { class: 'btn small' + (vs.sel ? ' on' : ''), disabled: vs.busy || !p.done, onclick: () => { vs.sel = vs.sel ? null : { step: 'rect' }; renderTabs(); } },
        vs.sel ? '部分合わせをやめる' : '範囲を選んで合わせる（部分比較）'),
      h('span', { class: 'grp', 'aria-label': '改訂前の図面を動かす' }, '改訂前をずらす',
        ...[['←', -1, 0], ['↑', 0, -1], ['↓', 0, 1], ['→', 1, 0]].map(([l, dx, dy]) =>
          h('button', { class: 'btn small', disabled: vs.busy || !p.done, title: 'Shift を押しながらで 10px', onclick: e => nudge(dx * (e.shiftKey ? 10 : 1), dy * (e.shiftKey ? 10 : 1)) }, l))),
      h('button', { class: 'btn small', disabled: vs.busy || !p.done, onclick: () => runVisual(() => { p.regions = []; return computeVisual(p, { tol: vs.tol, realign: true }); }) }, '自動で合わせ直す'),
      h('span', { class: 'grp' }, h('button', { class: 'btn small', onclick: () => { vs.zoom = 'fit'; drawVisual(); } }, '幅に合わせる'),
        h('button', { class: 'btn small', 'aria-label': '縮小', onclick: () => { vs.zoom = (vs.lastScale || 0.3) / 1.5; drawVisual(); } }, '−'),
        h('button', { class: 'btn small', 'aria-label': '拡大', onclick: () => { vs.zoom = (vs.lastScale || 0.3) * 1.5; drawVisual(); } }, '＋'))),
    h('div', { class: 'legend' },
      h('span', {}, h('i', { class: 'sq', style: 'background:rgb(230,20,20)' }), '改訂前だけにある線（消えた）'),
      h('span', {}, h('i', { class: 'sq', style: 'background:rgb(0,90,255)' }), '新図面だけにある線（増えた）'),
      h('span', {}, h('i', { class: 'sq', style: 'background:rgb(110,116,124)' }), '共通の線'),
      h('span', { class: 'tone-warn' }, h('i'), '変更箇所（番号）')),
    h('p', { class: 'visinfo', id: 'vis-info' }),
    h('div', { class: 'visgrid' },
      h('div', { class: 'vislist', id: 'vis-list' }),
      h('div', { class: 'stage', id: 'vstage' }, h('div', { class: 'sheet', id: 'vsheet' }, h('canvas', { id: 'vcv' }), h('div', { class: 'marks', id: 'vov' })))));
  if (vs.busy || !p.done) {
    $('#vis-info').replaceChildren(h('span', { class: 'spin' }), ' 図面を重ねて比べています…（大きな図面は数十秒かかります）');
    if (!vs.busy && !p.done) runVisual(() => computeVisual(p, { tol: vs.tol }));
    return;
  }
  renderVisInfo();
  renderVisList();
  drawVisual();
}

function renderVisModeButtons() {
  document.querySelectorAll('.seg .btn').forEach((b, i) => {
    const on = VIS_MODES[i][0] === state.vis.mode;
    b.classList.toggle('on', on); b.setAttribute('aria-pressed', on ? 'true' : 'false');
  });
}

function renderVisInfo() {
  const p = visPair(), el = $('#vis-info');
  if (!el || !p || !p.done) return;
  const T = p.T, deg = T.th * 180 / Math.PI;
  const parts = [`位置合わせ：倍率 ${T.s.toFixed(4)}・回転 ${deg.toFixed(2)}°・移動 (${Math.round(T.tx)}, ${Math.round(T.ty)}) px`,
    `線の一致 ${Math.round(p.ratio * 100)}%`, `変更箇所 ${p.clusters.length} か所`];
  if (p.regions.length) parts.push(`部分合わせ ${p.regions.length} 範囲`);
  const kids = [parts.join('／')];
  if (p.ratio < 0.6) kids.push(h('b', { class: 'warnline' }, ' 位置合わせがずれている可能性があります。「改訂前をずらす」か「範囲を選んで合わせる」で調整してください。'));
  if (state.vis.sel) kids.push(h('b', { class: 'selhint' }, state.vis.sel.step === 'rect'
    ? ' 合わせたい範囲を図面の上でドラッグして囲んでください（Esc でやめる）'
    : ' 赤い範囲を、新図面の同じものがある位置の近くまでドラッグして離すと、自動で吸着します'));
  el.replaceChildren(...kids);
}

function renderVisList() {
  const p = visPair(), box = $('#vis-list');
  if (!box || !p) return;
  const mm = v => { const r = pxToMm(p, v); return r === null ? `${Math.round(v)}px` : `${Math.round(r)}mm`; };
  box.replaceChildren(
    h('b', {}, `変更箇所 ${p.clusters.length} か所`),
    p.clusters.length ? h('ol', {}, p.clusters.map(c => h('li', {},
      h('button', { class: 'linklike', onclick: () => zoomToBox(c.box) },
        h('span', { class: 'no' }, c.no), ` ${c.kind}`, h('small', {}, ` 左から${mm(c.box[0])}・上から${mm(c.box[1])}`))))) : h('p', { class: 'empty' }, '違いは見つかりませんでした。'),
    p.regions.length ? h('b', {}, '部分合わせした範囲') : '',
    p.regions.length ? h('ol', {}, p.regions.map((rg, i) => h('li', {},
      `範囲 ${i + 1}（移動 ${Math.round(regionDst(rg, p.T)[0] - rg.src[0])}, ${Math.round(regionDst(rg, p.T)[1] - rg.src[1])} px）`,
      h('button', { class: 'x', title: '部分合わせを取り消す', 'aria-label': `範囲 ${i + 1} の部分合わせを取り消す`,
        onclick: () => runVisual(() => { p.regions.splice(i, 1); return computeVisual(p, { tol: state.vis.tol }); }) }, '×')))) : '');
}

function drawVisual() {
  const vs = state.vis, p = visPair();
  const stage = $('#vstage'), cv = $('#vcv');
  if (!stage || !cv || !p || !p.done) return;
  const { w, h: hh } = p.v;
  if (cv.width !== w || cv.height !== hh) { cv.width = w; cv.height = hh; }
  const scale = vs.zoom === 'fit' ? Math.max(0.05, (stage.clientWidth - 26) / w) : Math.min(4, Math.max(0.05, vs.zoom));
  vs.lastScale = scale;
  cv.getContext('2d').putImageData(paintVisual(displayMasks(p, scale), vs.mode), 0, 0);
  const W = w * scale, H = hh * scale;
  cv.style.width = W + 'px'; cv.style.height = H + 'px';
  const sheet = $('#vsheet');
  sheet.style.width = W + 'px'; sheet.style.height = H + 'px';
  // 前回の操作のイベントが残らないよう、重ね用の層は毎回作り直す
  const old = $('#vov'), ov = old.cloneNode(false);
  old.replaceWith(ov);
  ov.className = 'marks' + (vs.sel ? ' selecting' : '');
  ov.replaceChildren(...p.clusters.map(c => {
    const [x0, y0, x1, y1] = c.box, pad = 4;
    const el = h('div', { class: 'vbox', style: `left:${x0 * scale - pad}px;top:${y0 * scale - pad}px;width:${(x1 - x0) * scale + pad * 2}px;height:${(y1 - y0) * scale + pad * 2}px` },
      h('span', {}, c.no));
    el.addEventListener('click', () => zoomToBox(c.box));
    return el;
  }));
  setupSelection(ov, p, scale);
}

// 縮小表示では細い線が消えてしまうので、表示用に太らせた差分を使う（判定には影響しない）
function displayMasks(p, scale) {
  const r = scale < 0.9 ? Math.min(4, Math.round(0.9 / scale)) : 0;
  if (!r) return p.v;
  if (p.disp && p.disp.r === r && p.disp.v === p.v) return p.disp.masks;
  const { w, h } = p.v;
  const grow = (m, rr) => { const dt = distTransform(m, w, h), t = rr * 3, out = new Uint8Array(m.length); for (let i = 0; i < m.length; i++) out[i] = dt[i] <= t ? 1 : 0; return out; };
  const masks = Object.assign({}, p.v, { del: grow(p.v.del, r), add: grow(p.v.add, r) });
  if (scale < 0.45) { masks.newM = grow(p.v.newM, 1); masks.oldW = grow(p.v.oldW, 1); }
  p.disp = { r, v: p.v, masks };
  return masks;
}

function zoomToBox(box) {
  const vs = state.vis, stage = $('#vstage');
  if (!stage) return;
  const bw = Math.max(60, box[2] - box[0]), bh = Math.max(60, box[3] - box[1]);
  vs.zoom = Math.min(4, Math.max(0.15, Math.min((stage.clientWidth - 40) / (bw * 1.8), (stage.clientHeight - 40) / (bh * 1.8))));
  drawVisual();
  const s = vs.lastScale;
  stage.scrollTo({ left: (box[0] + bw / 2) * s - stage.clientWidth / 2 + 12, top: (box[1] + bh / 2) * s - stage.clientHeight / 2 + 12, behavior: 'smooth' });
}

// 部分合わせ：範囲を囲む → 赤い範囲をドラッグ → 離すと吸着
function setupSelection(ov, p, scale) {
  const vs = state.vis;
  if (!vs.sel) return;
  const toImg = e => { const r = ov.getBoundingClientRect(); return [(e.clientX - r.left) / scale, (e.clientY - r.top) / scale]; };
  if (vs.sel.step === 'rect') {
    let start = null, box = null;
    ov.addEventListener('pointerdown', e => {
      if (e.target.closest('.vbox')) return;
      start = toImg(e); ov.setPointerCapture(e.pointerId);
      box = h('div', { class: 'selrect' }); ov.append(box);
    });
    ov.addEventListener('pointermove', e => {
      if (!start) return;
      const q = toImg(e);
      const x0 = Math.min(start[0], q[0]), y0 = Math.min(start[1], q[1]);
      box.style.cssText = `left:${x0 * scale}px;top:${y0 * scale}px;width:${Math.abs(q[0] - start[0]) * scale}px;height:${Math.abs(q[1] - start[1]) * scale}px`;
    });
    ov.addEventListener('pointerup', e => {
      if (!start) return;
      const q = toImg(e);
      const r = [Math.min(start[0], q[0]), Math.min(start[1], q[1]), Math.max(start[0], q[0]), Math.max(start[1], q[1])];
      start = null;
      if (r[2] - r[0] < 12 || r[3] - r[1] < 12) { box.remove(); return; }
      vs.sel = { step: 'drag', rect: r };
      drawVisual(); renderVisInfo();
    });
    return;
  }
  // 赤い範囲（改訂前の線）を作ってドラッグ
  const r = vs.sel.rect, rw = Math.ceil(r[2] - r[0]), rh = Math.ceil(r[3] - r[1]);
  const fl = document.createElement('canvas');
  fl.width = rw; fl.height = rh;
  const ctx = fl.getContext('2d'), img = ctx.createImageData(rw, rh);
  for (let y = 0; y < rh; y++) for (let x = 0; x < rw; x++) {
    const sx = Math.round(r[0] + x), sy = Math.round(r[1] + y);
    if (sx < 0 || sy < 0 || sx >= p.v.w || sy >= p.v.h || !p.v.oldW[sy * p.v.w + sx]) continue;
    const j = (y * rw + x) * 4;
    img.data[j] = 230; img.data[j + 1] = 20; img.data[j + 2] = 20; img.data[j + 3] = 255;
  }
  ctx.putImageData(img, 0, 0);
  const holder = h('div', { class: 'floater', style: `left:${r[0] * scale}px;top:${r[1] * scale}px;width:${rw * scale}px;height:${rh * scale}px` });
  fl.style.width = '100%'; fl.style.height = '100%';
  holder.append(fl);
  ov.append(holder);
  let start = null, d = [0, 0];
  holder.addEventListener('pointerdown', e => { start = toImg(e); holder.setPointerCapture(e.pointerId); e.preventDefault(); e.stopPropagation(); });
  holder.addEventListener('pointermove', e => {
    if (!start) return;
    const q = toImg(e);
    d = [q[0] - start[0], q[1] - start[1]];
    holder.style.transform = `translate(${d[0] * scale}px, ${d[1] * scale}px)`;
  });
  holder.addEventListener('pointerup', () => {
    if (!start) return;
    start = null;
    vs.sel = null;
    runVisual(async () => {
      const rg = snapRegion(p, r, d[0], d[1], 40 / scale);   // 画面で約40px以内を探す
      if (!rg) { setStatus('選んだ範囲に改訂前の線がありません。', true); return; }
      await computeVisual(p, { tol: vs.tol });
      setStatus('範囲を吸着させて比べ直しました。');
    });
  });
}

document.addEventListener('keydown', e => {
  if (e.key === 'Escape' && state.vis.sel) { state.vis.sel = null; renderTabs(); }
});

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
  const jobs = [{ name: '照合結果.xlsx', type: XLSX_TYPE, fresh: true, make: () => makeReportXlsx(R) }];
  if (state.vis.pairs.length) {
    jobs.push({ name: '新旧比較_見た目.pdf', type: 'application/pdf', fresh: true,
      make: () => visualPdf(state.vis.pairs, m => setStatus(m)) });
  }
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
  if (job.fresh || !state.outputs.has(job.name)) state.outputs.set(job.name, await job.make());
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
// exe 版：版の表示と、ウィンドウを閉じたら exe も終わるための合図
function startHost() {
  $('#edition').textContent = `exe 版 v${VERSION}`;
  $('#formats').textContent = 'PDF・Excel・CSV・DocuWorks';
  $('#foot-dw').textContent = 'DocuWorks 文書も読めます（文字の位置が取れないため、枠付けは行いません）。';
  const ping = () => hostFetch('/api/ping', { cache: 'no-store' }).catch(() => {});
  ping();
  setInterval(ping, 5000);
  window.addEventListener('pagehide', () => { try { navigator.sendBeacon('/api/bye?t=' + encodeURIComponent(HOST.token)); } catch (e) { /* 何もしない */ } });
}

function boot() {
  let syn = null;
  try { syn = localStorage.getItem('zc-synonyms'); } catch (e) { /* 使えなければ初期値 */ }
  $('#opt-syn').value = syn || DEFAULT_SYNONYMS;
  $('#opt-syn-reset').addEventListener('click', () => { $('#opt-syn').value = DEFAULT_SYNONYMS; });
  $('#run').addEventListener('click', run);
  $('#sample').addEventListener('click', loadSample);
  if (HOST) startHost();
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

window.ZC = { state, runCheck, buildIssues, nameMatch, NameContext, matchQuantities, computeVisual, snapRegion, visualPdf, defaultOptions, analyzeDrawing, analyzeCalc, readAny, matchDims, findFormulas, findNumbers, makeReportXlsx, markPdf, markCalcExcel, outputJobs, produce };
if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', boot); else boot();
