# -*- coding: utf-8 -*-
"""ブラウザ版を HTML 1ファイルにまとめる。

  python web/build.py        → docs/index.html（GitHub Pages 用・ダウンロードしてオフラインでも使える）

ライブラリ（pdf.js / SheetJS / ExcelJS / pdf-lib / JSZip）と日本語 CMap、サンプルを埋め込む。
ライブラリは npm から取得して web/vendor/ に置いておく（無ければ自動で取得）。
"""
import base64
import io
import json
import os
import re
import sys
import tarfile
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
SRC = os.path.join(HERE, 'src')
VENDOR = os.path.join(HERE, 'vendor')
OUT = os.path.join(ROOT, 'docs', 'index.html')

# (npm パッケージ, バージョン, パッケージ内のファイル)
LIBS = [
    ('pdfjs-dist', '3.11.174', 'build/pdf.min.js'),
    ('pdfjs-dist', '3.11.174', 'build/pdf.worker.min.js'),   # 本体と同じスレッドで動かす（file:// でも動くように）
    ('xlsx', '0.18.5', 'dist/xlsx.full.min.js'),
    ('exceljs', '4.4.0', 'dist/exceljs.min.js'),
    ('pdf-lib', '1.17.1', 'dist/pdf-lib.min.js'),
    ('jszip', '3.10.1', 'dist/jszip.min.js'),
]
APP_ORDER = ['textutil.js', 'model.js', 'names.js', 'xlformula.js', 'readers.js', 'extract.js', 'matcher.js', 'compare.js',
             'revision.js', 'issues.js', 'runner.js', 'report.js', 'ui.js']
JP_CMAP = re.compile(r'^(78|83pv|90|Add|Adobe-Japan1|EUC|Ext|H\.|V\.|Hankaku|Hiragana|Katakana|NWP|RKSJ|Roman|UniJIS|WP-Symbol)')
SAMPLES = {
    'drawing': ('samples/サンプル図面_擁壁工一般図_改訂1.pdf', 'application/pdf'),
    'old': ('samples/サンプル図面_擁壁工一般図.pdf', 'application/pdf'),
    'calc': ('samples/サンプル数量計算書_表記ゆれ.xlsx', 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'),
}


def fetch_package(name, version):
    """npm のパッケージを web/vendor/<name>-<version>/ に展開。"""
    dst = os.path.join(VENDOR, '%s-%s' % (name, version))
    if os.path.isdir(dst):
        return dst
    url = 'https://registry.npmjs.org/%s/-/%s-%s.tgz' % (name, name, version)
    print('download', url)
    data = urllib.request.urlopen(url, timeout=120).read()
    with tarfile.open(fileobj=io.BytesIO(data)) as tf:
        for m in tf.getmembers():
            if m.isfile() and m.name.startswith('package/'):
                path = os.path.join(dst, m.name[len('package/'):])
                os.makedirs(os.path.dirname(path), exist_ok=True)
                with open(path, 'wb') as f:
                    f.write(tf.extractfile(m).read())
    return dst


def script_safe(js):
    """<script> の中に埋め込んでも HTML として壊れないようにする。"""
    return js.replace('</script', '<\\/script').replace('<!--', '<\\!--')


def main():
    os.makedirs(VENDOR, exist_ok=True)
    vendor_tags = []
    for name, ver, path in LIBS:
        base = fetch_package(name, ver)
        with open(os.path.join(base, path), encoding='utf-8') as f:
            js = f.read()
        vendor_tags.append('<script>/* %s@%s %s */\n%s\n</script>' % (name, ver, path, script_safe(js)))

    cmap_dir = os.path.join(fetch_package('pdfjs-dist', '3.11.174'), 'cmaps')
    cmaps = {}
    for fn in sorted(os.listdir(cmap_dir)):
        if fn.endswith('.bcmap') and JP_CMAP.match(fn):
            with open(os.path.join(cmap_dir, fn), 'rb') as f:
                cmaps[fn[:-len('.bcmap')]] = base64.b64encode(f.read()).decode('ascii')
    samples = {}
    for key, (rel, typ) in SAMPLES.items():
        with open(os.path.join(ROOT, rel), 'rb') as f:
            samples[key] = {'name': os.path.basename(rel), 'type': typ, 'b64': base64.b64encode(f.read()).decode('ascii')}
    data = 'window.ZC_CMAPS = %s;\nwindow.ZC_SAMPLES = %s;' % (json.dumps(cmaps), json.dumps(samples, ensure_ascii=False))

    app = []
    for fn in APP_ORDER:
        with open(os.path.join(SRC, fn), encoding='utf-8') as f:
            app.append('// ---- %s\n%s' % (fn, f.read()))
    app_js = "(function () {\n'use strict';\n%s\n})();" % '\n'.join(app)
    version = re.search(r"const VERSION = '([^']+)'", app_js).group(1)

    with open(os.path.join(SRC, 'index.html'), encoding='utf-8') as f:
        html = f.read()
    with open(os.path.join(SRC, 'style.css'), encoding='utf-8') as f:
        css = f.read()
    html = (html.replace('/*@@CSS@@*/', css)
                .replace('/*@@VERSION@@*/', version)
                .replace('<!--@@VENDOR@@-->', '\n'.join(vendor_tags))
                .replace('/*@@DATA@@*/', script_safe(data))
                .replace('/*@@APP@@*/', script_safe(app_js)))
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, 'w', encoding='utf-8', newline='\n') as f:
        f.write(html)
    print('wrote %s (%.1f MB, CMap %d 個)' % (os.path.relpath(OUT, ROOT), os.path.getsize(OUT) / 1e6, len(cmaps)))
    build_guide(version)


def build_guide(version):
    """使い方ページ（docs/guide.html）。画面写真は埋め込んで1ファイルにする。"""
    with open(os.path.join(SRC, 'guide.html'), encoding='utf-8') as f:
        html = f.read().replace('@@VERSION@@', version)

    def img(m):
        path = os.path.join(HERE, 'guide', m.group(1) + '.jpg')
        with open(path, 'rb') as f:
            return 'data:image/jpeg;base64,' + base64.b64encode(f.read()).decode('ascii')
    html = re.sub(r'@@IMG:([a-z_]+)@@', img, html)
    out = os.path.join(ROOT, 'docs', 'guide.html')
    with open(out, 'w', encoding='utf-8', newline='\n') as f:
        f.write(html)
    print('wrote %s (%.0f KB)' % (os.path.relpath(out, ROOT), os.path.getsize(out) / 1e3))


if __name__ == '__main__':
    sys.exit(main())
