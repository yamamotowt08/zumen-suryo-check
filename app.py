# -*- coding: utf-8 -*-
"""図面・数量計算書 整合チェック（GUI）。"""
import base64
import json
import os
import queue
import subprocess
import sys
import threading
import traceback
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
from tkinter.scrolledtext import ScrolledText

from core.issues import SEV_LABEL, CropMaker
from core.matcher import Options
from core.names import DEFAULT_SYNONYMS
from core.readers import SUPPORTED_EXT
from core.runner import VERSION, run_check

try:
    from tkinterdnd2 import DND_FILES, TkinterDnD
    HAS_DND = True
except Exception:          # ドラッグ＆ドロップ無しでも動く
    HAS_DND = False

APP_NAME = '図面・数量計算書 整合チェック'
DRAWING_TYPES = [('図面', '*.pdf *.xdw *.xbd *.txt'), ('PDF', '*.pdf'), ('DocuWorks', '*.xdw *.xbd'),
                 ('すべて', '*.*')]
CALC_TYPES = [('数量計算書', '*.xlsx *.xlsm *.xls *.csv *.pdf *.xdw *.xbd *.txt'),
              ('Excel', '*.xlsx *.xlsm *.xls'), ('PDF', '*.pdf'), ('DocuWorks', '*.xdw *.xbd'),
              ('すべて', '*.*')]


def settings_path():
    base = os.environ.get('APPDATA') or os.path.expanduser('~/.config')
    return os.path.join(base, 'ZumenSuryoCheck', 'settings.json')


def load_settings():
    try:
        with open(settings_path(), encoding='utf-8') as f:
            return json.load(f)
    except Exception:
        return {}


def save_settings(data):
    try:
        os.makedirs(os.path.dirname(settings_path()), exist_ok=True)
        with open(settings_path(), 'w', encoding='utf-8') as f:
            json.dump(data, f, ensure_ascii=False, indent=1)
    except Exception:
        pass


def open_path(path):
    if sys.platform == 'win32':
        os.startfile(path)
    elif sys.platform == 'darwin':
        subprocess.Popen(['open', path])
    else:
        subprocess.Popen(['xdg-open', path])


class FileList(ttk.LabelFrame):
    """ファイル一覧（追加・削除・クリア・ドラッグ＆ドロップ）。"""

    def __init__(self, master, title, filetypes, log, initialdir, height=4):
        super().__init__(master, text=title, padding=6)
        self.filetypes = filetypes
        self.log = log
        self.initialdir = initialdir
        self.paths = []
        body = ttk.Frame(self)
        body.pack(fill='both', expand=True)
        self.lb = tk.Listbox(body, height=height, selectmode='extended', activestyle='none')
        sb = ttk.Scrollbar(body, orient='vertical', command=self.lb.yview)
        self.lb.configure(yscrollcommand=sb.set)
        self.lb.pack(side='left', fill='both', expand=True)
        sb.pack(side='left', fill='y')
        btns = ttk.Frame(body)
        btns.pack(side='left', fill='y', padx=(6, 0))
        ttk.Button(btns, text='追加…', width=8, command=self.add_dialog).pack(pady=1)
        ttk.Button(btns, text='削除', width=8, command=self.remove_selected).pack(pady=1)
        ttk.Button(btns, text='クリア', width=8, command=self.clear).pack(pady=1)
        if HAS_DND:
            for w in (self.lb, self):
                w.drop_target_register(DND_FILES)
                w.dnd_bind('<<Drop>>', self.on_drop)
            self.lb.insert('end', '（ここにファイルをドラッグ＆ドロップできます）')
            self.lb.itemconfig(0, foreground='gray')
            self._hint = True
        else:
            self._hint = False

    def add_dialog(self):
        files = filedialog.askopenfilenames(parent=self, filetypes=self.filetypes,
                                            initialdir=self.initialdir() or None)
        self.add(files)

    def on_drop(self, event):
        self.add(self.tk.splitlist(event.data))
        return event.action

    def add(self, files):
        for p in files:
            p = os.path.normpath(p)
            if os.path.isdir(p):
                inner = sorted(os.path.join(p, f) for f in os.listdir(p)
                               if os.path.splitext(f)[1].lower() in SUPPORTED_EXT)
                self.add(inner)
                continue
            if os.path.splitext(p)[1].lower() not in SUPPORTED_EXT:
                self.log('未対応の形式のため追加しません: %s' % os.path.basename(p))
                continue
            if p in self.paths:
                continue
            if self._hint:
                self.lb.delete(0, 'end')
                self._hint = False
            self.paths.append(p)
            self.lb.insert('end', os.path.basename(p) + '    ― ' + os.path.dirname(p))

    def remove_selected(self):
        if self._hint:
            return
        for i in reversed(self.lb.curselection()):
            self.lb.delete(i)
            del self.paths[i]

    def clear(self):
        if self._hint:
            return
        self.lb.delete(0, 'end')
        self.paths.clear()


class App:
    def __init__(self, root):
        self.root = root
        self.q = queue.Queue()
        self.worker = None
        self.last_result = None
        self.crops = None
        self.photo = None
        self.settings = load_settings()
        root.title('%s  v%s' % (APP_NAME, VERSION))
        try:        # 高DPI画面では既定サイズを拡大
            f = max(1.0, float(root.tk.call('tk', 'scaling')) / 1.3333)
        except Exception:
            f = 1.0
        root.geometry(self.settings.get('geometry', '%dx%d' % (960 * f, 860 * f)))
        root.minsize(int(720 * f), int(640 * f))
        self._set_font()

        main = ttk.Frame(root, padding=10)
        main.pack(fill='both', expand=True)

        self.drawings = FileList(main, '図面（PDF ／ DocuWorks）　※改訂がある場合は新しい図面', DRAWING_TYPES,
                                 self.log, lambda: self.settings.get('last_dir'))
        self.drawings.pack(fill='x')
        self.olds = FileList(main, '改訂前の図面（任意：入れると新旧の数値差分と、計算書で直すべき箇所を出力）',
                             DRAWING_TYPES, self.log, lambda: self.settings.get('last_dir'), height=2)
        self.olds.pack(fill='x', pady=(8, 0))
        self.calcs = FileList(main, '数量計算書（Excel ／ PDF ／ DocuWorks ／ CSV）', CALC_TYPES, self.log,
                              lambda: self.settings.get('last_dir'))
        self.calcs.pack(fill='x', pady=(8, 0))

        out = ttk.LabelFrame(main, text='出力先フォルダ（空欄のときは最初の計算書と同じフォルダ）', padding=6)
        out.pack(fill='x', pady=(8, 0))
        self.out_var = tk.StringVar(value=self.settings.get('out_dir', ''))
        ttk.Entry(out, textvariable=self.out_var).pack(side='left', fill='x', expand=True)
        ttk.Button(out, text='参照…', width=8, command=self.choose_out).pack(side='left', padx=(6, 0))

        opt = ttk.LabelFrame(main, text='オプション', padding=6)
        opt.pack(fill='x', pady=(8, 0))
        s = self.settings
        self.var_mark = tk.BooleanVar(value=s.get('mark', True))
        self.var_round = tk.BooleanVar(value=s.get('allow_round', True))
        self.var_cm = tk.BooleanVar(value=s.get('use_cm', False))
        self.var_hidden = tk.BooleanVar(value=s.get('hidden', False))
        self.var_exclude = tk.StringVar(value=s.get('exclude', '3.14, 3.1416, 3.14159'))
        self.var_visual = tk.BooleanVar(value=s.get('visual', True))
        ttk.Checkbutton(opt, text='マーク付きPDF・色分けした計算書を出力する', variable=self.var_mark).grid(
            row=0, column=0, sticky='w')
        ttk.Checkbutton(opt, text='丸め一致を許容する（例: 0.33 ⇔ 333）', variable=self.var_round).grid(
            row=0, column=1, sticky='w', padx=(20, 0))
        ttk.Checkbutton(opt, text='図面の単位なし数値を cm としても照合する', variable=self.var_cm).grid(
            row=1, column=0, sticky='w')
        ttk.Checkbutton(opt, text='Excel の非表示シートも対象にする', variable=self.var_hidden).grid(
            row=1, column=1, sticky='w', padx=(20, 0))
        ttk.Checkbutton(opt, text='改訂前の図面があるとき、見た目の比較（新旧の重ね合わせ）も行う',
                        variable=self.var_visual).grid(row=2, column=0, columnspan=2, sticky='w')
        ex = ttk.Frame(opt)
        ex.grid(row=3, column=0, columnspan=2, sticky='we', pady=(4, 0))
        ttk.Label(ex, text='寸法照合から除外する値（カンマ区切り）:').pack(side='left')
        ttk.Entry(ex, textvariable=self.var_exclude, width=30).pack(side='left', padx=(6, 0))
        ttk.Button(ex, text='表記ゆれの辞書…', command=self.edit_synonyms).pack(side='left', padx=(16, 0))

        bar = ttk.Frame(main)
        bar.pack(fill='x', pady=(10, 0))
        self.btn_run = ttk.Button(bar, text='▶ チェック実行', command=self.start)
        self.btn_run.pack(side='left', ipadx=10, ipady=3)
        self.btn_report = ttk.Button(bar, text='結果Excelを開く', command=self.open_report, state='disabled')
        self.btn_report.pack(side='left', padx=(10, 0))
        self.btn_folder = ttk.Button(bar, text='結果フォルダを開く', command=self.open_folder, state='disabled')
        self.btn_folder.pack(side='left', padx=(6, 0))
        self.progress = ttk.Progressbar(bar, mode='indeterminate', length=160)
        self.progress.pack(side='right')

        self.tabs = ttk.Notebook(main)
        self.tabs.pack(fill='both', expand=True, pady=(8, 0))
        logf = ttk.Frame(self.tabs, padding=4)
        self.tabs.add(logf, text='実行ログ')
        self.logbox = ScrolledText(logf, height=10, state='disabled', wrap='char')
        self.logbox.pack(fill='both', expand=True)
        self.logbox.tag_configure('err', foreground='#C00000')
        self.logbox.tag_configure('head', foreground='#1F4E79')
        self._build_issues_tab()

        self.log('図面と数量計算書を追加して「チェック実行」を押してください。')
        if not HAS_DND:
            self.log('（ドラッグ＆ドロップは利用できません。「追加…」ボタンを使ってください）')
        root.protocol('WM_DELETE_WINDOW', self.on_close)
        root.after(100, self.poll)

    # ---- 指摘一覧（根拠つき）
    def _build_issues_tab(self):
        tab = ttk.Frame(self.tabs, padding=4)
        self.tabs.add(tab, text='指摘一覧')
        self.issues_tab = tab
        bar = ttk.Frame(tab)
        bar.pack(fill='x')
        ttk.Label(bar, text='重要度:').pack(side='left')
        self.var_sev = tk.StringVar(value='すべて')
        cb = ttk.Combobox(bar, textvariable=self.var_sev, values=['すべて', '重要', '要確認', '参考'],
                          state='readonly', width=8)
        cb.pack(side='left', padx=(4, 0))
        cb.bind('<<ComboboxSelected>>', lambda e: self.fill_issues())
        self.issue_count = ttk.Label(bar, text='チェックを実行すると、不整合の一覧と根拠（図面のページ・計算書のシートとセル）が出ます')
        self.issue_count.pack(side='left', padx=(12, 0))
        pw = ttk.PanedWindow(tab, orient='vertical')
        pw.pack(fill='both', expand=True, pady=(4, 0))
        top = ttk.Frame(pw)
        cols = ('no', 'sev', 'cat', 'title')
        self.tree = ttk.Treeview(top, columns=cols, show='headings', height=7, selectmode='browse')
        for c, t, w, st in zip(cols, ('No', '重要度', '種類', '内容'), (44, 64, 110, 600), (False, False, False, True)):
            self.tree.heading(c, text=t)
            self.tree.column(c, width=w, stretch=st, anchor='w')
        self.tree.tag_configure('sev3', background='#FFC7CE')
        self.tree.tag_configure('sev2', background='#FFEB9C')
        self.tree.tag_configure('sev1', background='#EDEDED')
        sb = ttk.Scrollbar(top, orient='vertical', command=self.tree.yview)
        self.tree.configure(yscrollcommand=sb.set)
        self.tree.pack(side='left', fill='both', expand=True)
        sb.pack(side='left', fill='y')
        self.tree.bind('<<TreeviewSelect>>', lambda e: self.show_issue())
        pw.add(top, weight=1)
        bottom = ttk.Frame(pw)
        self.detail = ScrolledText(bottom, height=10, wrap='char', state='disabled')
        self.detail.pack(side='left', fill='both', expand=True)
        import tkinter.font as tkfont
        self.bold_font = tkfont.nametofont('TkDefaultFont').copy()
        self.bold_font.configure(weight='bold')
        self.detail.tag_configure('h', foreground='#1F4E79', font=self.bold_font)
        self.detail.tag_configure('sub', foreground='#595959')
        self.img_label = ttk.Label(bottom, anchor='n')
        self.img_label.pack(side='left', fill='y', padx=(6, 0))
        pw.add(bottom, weight=2)
        self.shown_issues = []

    def show_issues(self, res):
        """チェック結果の指摘を一覧に出す。"""
        if self.crops is not None:
            self.crops.close()
        self.crops = CropMaker()
        self.issues = list(res.issues) if res is not None else []
        self.fill_issues()
        if self.issues:
            self.tabs.select(self.issues_tab)

    def fill_issues(self):
        self.tree.delete(*self.tree.get_children())
        want = self.var_sev.get()
        self.shown_issues = [x for x in getattr(self, 'issues', []) if want == 'すべて' or x.sev_label == want]
        for i, x in enumerate(self.shown_issues):
            self.tree.insert('', 'end', iid=str(i), values=(x.no, x.sev_label, x.cat, x.title), tags=('sev%d' % x.sev,))
        n = [x.sev for x in getattr(self, 'issues', [])]
        self.issue_count.configure(text='重要 %d ／ 要確認 %d ／ 参考 %d　（行を選ぶと根拠と原因の候補を表示）' % (
            n.count(3), n.count(2), n.count(1)) if n else '指摘はありません')
        if self.shown_issues:
            self.tree.selection_set('0')
            self.tree.focus('0')
        else:
            self._set_detail([])

    def _set_detail(self, parts):
        self.detail.configure(state='normal')
        self.detail.delete('1.0', 'end')
        for text, tag in parts:
            self.detail.insert('end', text, tag)
        self.detail.configure(state='disabled')

    def show_issue(self):
        sel = self.tree.selection()
        if not sel:
            return
        x = self.shown_issues[int(sel[0])]
        parts = [('No.%d【%s・%s】%s\n\n' % (x.no, x.sev_label, x.cat, x.title), 'h')]
        for e in x.ev:
            parts.append(('■ %s　%s%s\n' % (e.side, e.label, '　' + e.note if e.note else ''), 'h'))
            if e.cells:
                parts.append(('　' + '　'.join(('%s：' % l if l else '') + t for l, t in e.cells) + '\n', ''))
            elif e.text:
                parts.append(('　' + e.text + '\n', ''))
            if len(e.chain) > 1 or (e.chain and '=' in e.chain[0]):
                parts.append(('　数式のたどり：\n', 'sub'))
                parts += [('　　' + l + '\n', 'sub') for l in e.chain]
            parts.append(('\n', ''))
        if x.causes:
            parts.append(('■ 原因の候補・確認すること\n', 'h'))
            parts += [('・' + c + '\n', '') for c in x.causes]
        if x.hints:
            parts += [('（%s）\n' % c, 'sub') for c in x.hints]
        self._set_detail(parts)
        # 図面の該当箇所の切り抜き
        self.photo = None
        pe = next((e for e in x.ev if e.loc is not None and e.loc.kind == 'pdf' and e.box), None)
        if pe is not None and self.crops is not None:
            try:
                img = self.crops.png(pe, 360)
                if img:
                    self.photo = tk.PhotoImage(data=base64.b64encode(img[0]).decode('ascii'))
            except Exception as ex:
                self.log('切り抜きを表示できません: %s' % ex)
        self.img_label.configure(image=self.photo or '', text='' if self.photo else '（PDF の根拠が無いため画像なし）')

    # ---- 表記ゆれの辞書
    def synonyms(self):
        return self.settings.get('synonyms') or DEFAULT_SYNONYMS

    def edit_synonyms(self):
        win = tk.Toplevel(self.root)
        win.title('表記ゆれの辞書')
        win.transient(self.root)
        ttk.Label(win, padding=(8, 8, 8, 0), justify='left', text=(
            '1行に1組、「代表の表記 = 別の表記, 別の表記」の形で書きます。例：均しコンクリート = 均しコン, 捨てコン\n'
            '送り仮名（埋戻し／埋め戻し）、末尾の「工」、全角・半角、単位の書き方（㎥／立米／m3）の違いは辞書が無くても同じとみなします。'
        )).pack(fill='x')
        txt = ScrolledText(win, width=80, height=20, wrap='none')
        txt.pack(fill='both', expand=True, padx=8, pady=8)
        txt.insert('1.0', self.synonyms())
        btns = ttk.Frame(win, padding=(8, 0, 8, 8))
        btns.pack(fill='x')

        def save():
            v = txt.get('1.0', 'end').strip()
            self.settings['synonyms'] = '' if v == DEFAULT_SYNONYMS.strip() else v
            save_settings(self.settings)
            win.destroy()

        def reset():
            txt.delete('1.0', 'end')
            txt.insert('1.0', DEFAULT_SYNONYMS)
        ttk.Button(btns, text='保存', command=save).pack(side='right')
        ttk.Button(btns, text='キャンセル', command=win.destroy).pack(side='right', padx=6)
        ttk.Button(btns, text='既定に戻す', command=reset).pack(side='left')

    def _set_font(self):
        import tkinter.font as tkfont
        fams = set(tkfont.families(self.root))
        for fam in ('Meiryo UI', 'Yu Gothic UI', 'BIZ UDPGothic', 'MS UI Gothic', 'Noto Sans CJK JP'):
            if fam in fams:
                for name in ('TkDefaultFont', 'TkTextFont', 'TkMenuFont', 'TkHeadingFont'):
                    try:
                        tkfont.nametofont(name).configure(family=fam, size=10)
                    except tk.TclError:
                        pass
                break

    # ---- ログ
    def log(self, msg):
        self.q.put(('log', msg))

    def _write_log(self, msg):
        tag = ()
        if '✖' in msg or 'エラー' in msg:
            tag = ('err',)
        elif msg.startswith('【'):
            tag = ('head',)
        self.logbox.configure(state='normal')
        self.logbox.insert('end', msg + '\n', tag)
        self.logbox.see('end')
        self.logbox.configure(state='disabled')

    def poll(self):
        try:
            while True:
                kind, payload = self.q.get_nowait()
                if kind == 'log':
                    self._write_log(payload)
                elif kind == 'done':
                    self.finish(payload)
        except queue.Empty:
            pass
        self.root.after(100, self.poll)

    # ---- 操作
    def choose_out(self):
        d = filedialog.askdirectory(parent=self.root, initialdir=self.out_var.get() or None)
        if d:
            self.out_var.set(os.path.normpath(d))

    def options(self):
        vals = []
        for x in self.var_exclude.get().replace('、', ',').split(','):
            x = x.strip()
            if x:
                try:
                    vals.append(float(x))
                except ValueError:
                    raise ValueError('除外する値に数値でないものがあります: %s' % x)
        return Options(use_cm=self.var_cm.get(), allow_round=self.var_round.get(),
                       include_hidden_sheets=self.var_hidden.get(), exclude_values=vals,
                       synonyms=self.synonyms())

    def start(self):
        if self.worker and self.worker.is_alive():
            return
        if not self.drawings.paths or not self.calcs.paths:
            messagebox.showwarning(APP_NAME, '図面と数量計算書をそれぞれ1つ以上追加してください。', parent=self.root)
            return
        try:
            opt = self.options()
        except ValueError as e:
            messagebox.showwarning(APP_NAME, str(e), parent=self.root)
            return
        out = self.out_var.get().strip() or os.path.dirname(self.calcs.paths[0])
        if not os.path.isdir(out):
            messagebox.showwarning(APP_NAME, '出力先フォルダが見つかりません:\n%s' % out, parent=self.root)
            return
        self.save()
        self.btn_run.configure(state='disabled')
        self.btn_report.configure(state='disabled')
        self.btn_folder.configure(state='disabled')
        self.progress.start(12)
        self._write_log('―' * 40)
        drawings, calcs, mark = list(self.drawings.paths), list(self.calcs.paths), self.var_mark.get()
        olds, visual = list(self.olds.paths), self.var_visual.get()
        self.tabs.select(0)

        def work():
            try:
                res = run_check(drawings, calcs, out, opt, log=self.log, mark=mark, old_drawings=olds,
                                visual=visual)
                self.q.put(('done', res))
            except Exception as e:
                self.log('✖ エラーが発生しました: %s' % e)
                self.log(traceback.format_exc())
                self.q.put(('done', None))

        self.worker = threading.Thread(target=work, daemon=True)
        self.worker.start()

    def finish(self, res):
        self.progress.stop()
        self.btn_run.configure(state='normal')
        self.last_result = res
        if res is None:
            messagebox.showerror(APP_NAME, 'チェック中にエラーが発生しました。ログを確認してください。', parent=self.root)
            return
        self.btn_report.configure(state='normal')
        self.btn_folder.configure(state='normal')
        self.show_issues(res)
        sev = [x.sev for x in res.issues]
        cats = {}
        for x in res.issues:
            cats[x.cat] = cats.get(x.cat, 0) + 1
        msg = 'チェックが完了しました。\n\n指摘：%s %d 件／%s %d 件／%s %d 件\n' % (
            SEV_LABEL[3], sev.count(3), SEV_LABEL[2], sev.count(2), SEV_LABEL[1], sev.count(1))
        if cats:
            msg += '（%s）\n' % '、'.join('%s %d' % kv for kv in cats.items())
        msg += '\n根拠（図面のページ・計算書のシートとセル）は「指摘一覧」タブで確認できます。\n結果Excelを開きますか？'
        if res.errors:
            msg = '一部のファイルでエラーがありました（ログ参照）。\n\n' + msg
        if messagebox.askyesno(APP_NAME, msg, parent=self.root):
            self.open_report()

    def open_report(self):
        if self.last_result and os.path.exists(self.last_result.report_path):
            open_path(self.last_result.report_path)

    def open_folder(self):
        if self.last_result and os.path.isdir(self.last_result.out_dir):
            open_path(self.last_result.out_dir)

    def save(self):
        last_dir = os.path.dirname(self.calcs.paths[0]) if self.calcs.paths else self.settings.get('last_dir', '')
        self.settings.update(out_dir=self.out_var.get().strip(), mark=self.var_mark.get(),
                             allow_round=self.var_round.get(), use_cm=self.var_cm.get(),
                             hidden=self.var_hidden.get(), exclude=self.var_exclude.get(),
                             visual=self.var_visual.get(),
                             last_dir=last_dir, geometry=self.root.geometry())
        save_settings(self.settings)

    def on_close(self):
        if self.worker and self.worker.is_alive():
            if not messagebox.askyesno(APP_NAME, '処理中です。終了しますか？', parent=self.root):
                return
        self.save()
        if self.crops is not None:
            self.crops.close()
        self.root.destroy()


def main():
    # exe（コンソール無し）では標準出力が無いので、ログファイルへ向ける
    if sys.stdout is None or sys.stderr is None:
        try:
            os.makedirs(os.path.dirname(settings_path()), exist_ok=True)
            f = open(os.path.join(os.path.dirname(settings_path()), 'error.log'), 'a', encoding='utf-8')
        except Exception:
            f = open(os.devnull, 'w')
        sys.stdout = sys.stdout or f
        sys.stderr = sys.stderr or f
    if sys.platform == 'win32':
        try:        # 高DPI でぼやけないように
            import ctypes
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            pass
    root = TkinterDnD.Tk() if HAS_DND else tk.Tk()
    App(root)
    root.mainloop()


if __name__ == '__main__':
    main()
