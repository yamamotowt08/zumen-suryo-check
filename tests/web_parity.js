// ブラウザ版の判定の確認（サンプルで期待どおりの結果になるか）。
//
//   1. リポジトリのフォルダで  python -m http.server 8765
//   2. http://localhost:8765/docs/index.html を開く
//   3. 開発者ツールのコンソールにこのファイルの中身を貼り付けて実行 → 最後に「OK」と出れば合格
(async () => {
  const get = async n => new File([await (await fetch('/samples/' + encodeURIComponent(n))).arrayBuffer()], n);
  const DR = await get('サンプル図面_擁壁工一般図.pdf'), DR1 = await get('サンプル図面_擁壁工一般図_改訂1.pdf');
  const CX = await get('サンプル数量計算書.xlsx'), CP = await get('サンプル数量計算書.pdf');
  const CV = await get('サンプル数量計算書_表記ゆれ.xlsx'), MT = await get('検証用_結合セルの数量表.pdf');
  const eq = (a, b, what) => { if (JSON.stringify(a) !== JSON.stringify(b)) throw new Error(`${what}: ${JSON.stringify(a)} != ${JSON.stringify(b)}`); };
  const has = (arr, re, what) => { if (!arr.some(s => re.test(s))) throw new Error(`${what}: ${re} が見つからない ${JSON.stringify(arr)}`); };
  const quiet = () => {};
  const byName = R => Object.fromEntries(R.qtyResults.map(m => [m.d.name.split(' ')[1], m.status]));

  // 1) 元のサンプル（Python 版と同じ判定）
  let R = await ZC.runCheck({ drawings: [DR], olds: [], calcs: [CX] }, ZC.defaultOptions(), quiet);
  eq(byName(R), { 掘削: '一致', 埋戻し: '一致', 擁壁本体: '数量不一致(計算書が多い)', 基礎コンクリート: '数量不一致(計算書が多い)',
    均しコンクリート: '一致', 擁壁: '数量不一致(計算書が少ない)', 基礎砕石: '一致', 水抜きパイプ: '未計上(計算書に無い)' }, '数量表照合');
  eq(R.dimResults.filter(m => m.status === '図面に見当たらない').map(m => m.dim.raw).sort(), ['0.35', '1.1', '1.288', '2.55'], '寸法照合');
  eq(R.checks.filter(c => c.ok === false).map(c => c.formula), ['1.00×0.10×25.00'], '検算');
  eq(R.calcSide.map(x => x.status), [], '計算書の側（元のサンプルは総括表と計算書が対応）');

  // 2) 表記ゆれ・余計上・重複・未転記
  R = await ZC.runCheck({ drawings: [DR], olds: [], calcs: [CV] }, ZC.defaultOptions(), quiet);
  eq(byName(R), { 掘削: '一致', 埋戻し: '一致', 擁壁本体: '数量不一致(計算書が多い)', 基礎コンクリート: '数量不一致(計算書が多い)',
    均しコンクリート: '一致', 擁壁: '数量不一致(計算書が少ない)', 基礎砕石: '一致', 水抜きパイプ: '未計上(計算書に無い)' }, '表記ゆれの照合');
  const pair = Object.fromEntries(R.qtyResults.filter(m => m.c).map(m => [m.d.name.split(' ')[1], m.c.name]));
  eq([pair['基礎コンクリート'], pair['均しコンクリート'], pair['埋戻し'], pair['基礎砕石']],
     ['コンクリート工 基礎コン 18-8-40BB', 'コンクリート工 均しコン 18-8-40', '土工 埋め戻し 土砂', '基礎工 基礎材 RC-40'], '対応付け');
  eq(R.calcSide.map(x => [x.c.name, x.status]),
     [['目地工 伸縮目地 t=10', '余計上(図面に無い)'], ['基礎工 基礎材 RC-40', '重複計上の可能性'], ['吸出し防止材', '総括表に未転記']], '計算書の側');
  const yw = R.qtyResults.find(m => m.d.name.includes('擁壁本体'));
  const iss = R.issues.find(x => x.title.startsWith(yw.d.name));
  has(iss.causes, /0\.35 を図面の 0\.30.*34\.4/, '原因：寸法を差し替えると一致');
  const kiso = R.issues.find(x => x.title.startsWith('コンクリート工 基礎コンクリート'));
  has(kiso.causes, /計算式どおりなら図面の数量と一致/, '原因：検算');
  if (!iss.ev.some(e => e.side === '計算書' && e.chain.some(l => /数量総括表!E6/.test(l)) && e.chain.some(l => /数量計算書!D8/.test(l)))) throw new Error('根拠：総括表→計算書のたどり');

  // 3) 罫線の表：縦に結合した工種、2行に折り返した名称
  const doc = await ZC.readAny(MT, 'mt');
  const ex = ZC.analyzeDrawing(doc);
  eq(ex.qtyRows.map(q => [q.name, q.unit, q.qtyRaw]), [
    ['コンクリート工 擁壁本体 18-8-40BB', 'm3', '34.4'],
    ['コンクリート工 基礎コンクリート (擁壁部) 18-8-40BB', 'm3', '2.5'],   // 全角の括弧は半角にそろえる
    ['コンクリート工 均しコンクリート 18-8-40', 'm3', '1.4'],
    ['型枠工 擁壁 一般型枠', 'm2', '130.0']], '結合セルの表');

  // 4) 合算（図面の2行の合計 = 計算書の1行）
  const fake = (name, qty, tier) => ({ name, parts: name.split(' ').map((t, i) => ({ role: ['kousyu', 'syubetu'][i] || 'kikaku', text: t })), unit: 'm3', qty, qtyRaw: String(qty),
    decimals: 1, isTotal: false, tier, refs: [], refBy: [], loc: { doc: { id: 'f', name: 'f' }, file: 'f', where: () => '', label: () => 'f' } });
  const [qr] = ZC.matchQuantities([fake('土工 掘削 A区間', 60.0), fake('土工 掘削 B区間', 65.0)], [fake('土工 掘削', 125.0, 'final')], ZC.defaultOptions());
  eq(qr.map(m => m.status), ['一致(合算)', '一致(合算)'], '合算');

  // 5) 改訂（Python 版と同じ）
  R = await ZC.runCheck({ drawings: [DR1], olds: [DR], calcs: [CX] }, ZC.defaultOptions(), quiet);
  const fixes = R.rev.impacts.filter(i => i.status === '要修正').map(i => `${i.dim.loc.where()} ${i.dim.raw}→${i.suggestion}`);
  eq(fixes.length, 11, '要修正の数');
  if (!fixes.includes('数量計算書!C5 2.50→2.80') || !fixes.includes('寸法表!D4 25→28')) throw new Error('修正候補: ' + fixes);
  has(R.issues.filter(x => x.cat === '過小計上').flatMap(x => x.causes), /改訂で数量表が .* に変わったが、計算書は改訂前の数量のまま/, '原因：改訂');

  // 6) 計算書PDF
  R = await ZC.runCheck({ drawings: [DR], olds: [], calcs: [CP] }, ZC.defaultOptions(), quiet);
  eq([R.calcs[0].ex.qtyRows.length, R.calcs[0].ex.dims.length, R.checks.filter(c => c.ok === false).length], [6, 18, 1], '計算書PDF');
  for (const j of ZC.outputJobs()) if (!(await ZC.produce(j)).length) throw new Error('出力が空: ' + j.name);
  console.log('OK');
})();
