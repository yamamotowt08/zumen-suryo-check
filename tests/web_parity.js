// ブラウザ版の判定が Python 版（tests/test_samples.py）と同じになるかの確認。
//
//   1. リポジトリのフォルダで  python -m http.server 8765
//   2. http://localhost:8765/docs/index.html を開く
//   3. 開発者ツールのコンソールにこのファイルの中身を貼り付けて実行 → 最後に「OK」と出れば合格
(async () => {
  const get = async n => new File([await (await fetch('/samples/' + encodeURIComponent(n))).arrayBuffer()], n);
  const DR = await get('サンプル図面_擁壁工一般図.pdf'), DR1 = await get('サンプル図面_擁壁工一般図_改訂1.pdf');
  const CX = await get('サンプル数量計算書.xlsx'), CP = await get('サンプル数量計算書.pdf');
  const eq = (a, b, what) => { if (JSON.stringify(a) !== JSON.stringify(b)) throw new Error(`${what}: ${JSON.stringify(a)} != ${JSON.stringify(b)}`); };
  const quiet = () => {};

  let R = await ZC.runCheck({ drawings: [DR], olds: [], calcs: [CX] }, ZC.defaultOptions(), quiet);
  eq(Object.fromEntries(R.qtyResults.map(m => [m.d.name.split(' ')[1], m.status])),
     { 掘削: '一致', 埋戻し: '一致', 擁壁本体: '数量不一致', 基礎コンクリート: '数量不一致', 均しコンクリート: '一致',
       擁壁: '数量不一致', 基礎砕石: '一致', 水抜きパイプ: '計算書に該当なし' }, '数量表照合');
  eq(R.dimResults.filter(m => m.status === '図面に見当たらない').map(m => m.dim.raw).sort(), ['0.35', '1.1', '1.288', '2.55'], '寸法照合');
  eq(R.checks.filter(c => c.ok === false).map(c => c.formula), ['1.00×0.10×25.00'], '検算');

  R = await ZC.runCheck({ drawings: [DR], olds: [], calcs: [CP] }, ZC.defaultOptions(), quiet);
  eq([R.calcs[0].ex.qtyRows.length, R.calcs[0].ex.dims.length, R.checks.filter(c => c.ok === false).length], [6, 18, 1], '計算書PDF');

  R = await ZC.runCheck({ drawings: [DR1], olds: [DR], calcs: [CX] }, ZC.defaultOptions(), quiet);
  eq(Object.fromEntries(R.rev.changes.filter(c => !/^(数量表|参考)/.test(c.status)).map(c => [`${c.old.raw}→${c.new.raw}`, c.status])),
     { '2,000→1,500': '要確認（旧値が新図面の別箇所にも有り）', '2,500→2,800': '計算書に旧値（要修正）', '25.00→28.00': '計算書に旧値（要修正）' }, '改訂差分');
  const fixes = R.rev.impacts.filter(i => i.status === '要修正').map(i => `${i.dim.loc.where()} ${i.dim.raw}→${i.suggestion}`);
  eq(fixes.length, 11, '要修正の数');
  if (!fixes.includes('数量計算書!C5 2.50→2.80') || !fixes.includes('寸法表!D4 25→28')) throw new Error('修正候補: ' + fixes);
  eq(R.rev.tableChanges.filter(t => t.status.startsWith('計算書が旧')).length, 4, '数量表の変更');
  for (const j of ZC.outputJobs()) if (!(await ZC.produce(j)).length) throw new Error('出力が空: ' + j.name);
  console.log('OK');
})();
