# -*- coding: utf-8 -*-
"""見た目の比較（⑦）の確認。  python tests/test_visual.py"""
import os
import sys
import tempfile
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from core import visual as V                        # noqa: E402
from core.model import SourceDoc                    # noqa: E402
from core.readers import read_any                   # noqa: E402

S = os.path.join(ROOT, 'samples')
DRAWING = os.path.join(S, 'サンプル図面_擁壁工一般図.pdf')
DRAWING_REV = os.path.join(S, 'サンプル図面_擁壁工一般図_改訂1.pdf')

_CACHE = {}


def _sample_pair():
    """サンプルの新旧図面を1回だけ比較して使い回す。"""
    if 'pair' not in _CACHE:
        pairs = V.visual_pairs([read_any(DRAWING)], [read_any(DRAWING_REV)])
        assert len(pairs) == 1, pairs
        t = time.time()
        V.compute_visual(pairs[0])
        _CACHE['time'] = time.time() - t
        _CACHE['pair'] = pairs[0]
    return _CACHE['pair']


def test_pairs():
    p = _sample_pair()
    assert not p.by_order and p.old_page == 1 and p.new_page == 1
    assert p.label == '改訂前 サンプル図面_擁壁工一般図.pdf p.1 ⇔ 新図面 サンプル図面_擁壁工一般図_改訂1.pdf p.1', p.label


def test_compare():
    p = _sample_pair()
    assert p.done and p.error is None, p.error
    # 改訂版は少しずらして出力してある（ブラウザ版と同じ T：s=0.999625, θ=-0.0003125, tx=36.8125, ty=25.0625）
    assert abs(p.T['s'] - 1) < 0.005 and abs(p.T['th']) < 0.005, p.T
    assert abs(p.T['tx'] - 36.8) < 3 and abs(p.T['ty'] - 25.1) < 3, p.T
    assert 0.8 < p.ratio < 0.95, p.ratio
    assert (p.w, p.h) == (3600, 2548) and abs(p.pt_per_px - 1190 / 3600) < 1e-9
    assert abs(V.px_to_mm(p, 100) - 100 * 1190 / 3600 * 25.4 / 72) < 1e-9
    # 変更箇所：ブラウザ版は 7 か所（描画の違いで小さな箇所の数が前後する）
    assert 6 <= len(p.clusters) <= 9, p.clusters
    assert [c['no'] for c in p.clusters] == list(range(1, len(p.clusters) + 1))
    assert all(c['kind'] in ('変更', '削除', '追加') for c in p.clusters)
    # 寸法 2,500 → 2,800（縦書き）と、表題欄の変更が枠で囲まれている
    import pymupdf
    with pymupdf.open(DRAWING_REV) as d:
        words = d[0].get_text('words')
    k = 1 / p.pt_per_px

    def boxed(text):
        ws = [w for w in words if w[4] == text]
        assert ws, text
        x, y = (ws[0][0] + ws[0][2]) / 2 * k, (ws[0][1] + ws[0][3]) / 2 * k
        return any(c['box'][0] <= x <= c['box'][2] and c['box'][1] <= y <= c['box'][3] for c in p.clusters)
    assert boxed('2,800') and boxed('2026.12.10')
    assert not boxed('1,000') and not boxed('L=28.00m')      # 変更の無い寸法は囲まない


def test_same_page():
    d = read_any(DRAWING)
    p = V.compute_visual(V.visual_pairs([d], [d])[0])
    assert p.done and p.clusters == [] and p.ratio == 1.0, (p.clusters, p.ratio)
    assert abs(p.T['s'] - 1) < 1e-3 and abs(p.T['th']) < 1e-3 and abs(p.T['tx']) < 1 and abs(p.T['ty']) < 1, p.T


def test_outputs():
    p = _sample_pair()
    png = V.export_png(p)
    assert png[:8] == b'\x89PNG\r\n\x1a\n' and len(png) > 10000
    with tempfile.TemporaryDirectory() as tmp:
        out = os.path.join(tmp, '新旧比較_見た目.pdf')
        logs = []
        assert V.visual_pdf([p], out, log=logs.append) == out
        assert os.path.getsize(out) > 10000
        import pymupdf
        with pymupdf.open(out) as d:
            assert d.page_count == 1
            r = d[0].rect
            assert abs(r.width - 1190) < 1 and abs(r.height - 842) < 1, r
        # 比較できない組（DocuWorks・テキスト）は飛ばす
        bad = V.visual_pairs([read_any(DRAWING)], [SourceDoc(path='x.xdw', kind='text', pages=[[]])])
        assert len(bad) == 1 and bad[0].error and not bad[0].done
        assert V.visual_pdf(bad, os.path.join(tmp, 'none.pdf'), log=logs.append) is None
        assert not os.path.exists(os.path.join(tmp, 'none.pdf'))


if __name__ == '__main__':
    for name, fn in list(globals().items()):
        if name.startswith('test_'):
            fn()
            print('OK', name)
    p = _sample_pair()
    print('compute_visual %.1f 秒／変更箇所 %d か所／%s' % (_CACHE['time'], len(p.clusters), V.describe(p)))
