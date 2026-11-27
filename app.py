# -*- coding: utf-8 -*-
"""図面・数量計算書 整合チェック（GUI）。"""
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

from core.matcher import Options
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
        self.settings = load_settings()
        root.title('%s  v%s' % (APP_NAME, VERSION))
        try:        # 高DPI画面では既定サイズを拡大
            f = max(1.0, float(root.tk.call('tk', 'scaling')) / 1.3333)
        except Exception:
            f = 1.0
        root.geometry(self.settings.get('geometry', '%dx%d' % (900 * f, 800 * f)))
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
        ttk.Checkbutton(opt, text='マーク付きPDF・色分けした計算書を出力する', variable=self.var_mark).grid(
            row=0, column=0, sticky='w')
        ttk.Checkbutton(opt, text='丸め一致を許容する（例: 0.33 ⇔ 333）', variable=self.var_round).grid(
            row=0, column=1, sticky='w', padx=(20, 0))
        ttk.Checkbutton(opt, text='図面の単位なし数値を cm としても照合する', variable=self.var_cm).grid(
            row=1, column=0, sticky='w')
        ttk.Checkbutton(opt, text='Excel の非表示シートも対象にする', variable=self.var_hidden).grid(
            row=1, column=1, sticky='w', padx=(20, 0))
        ex = ttk.Frame(opt)
        ex.grid(row=2, column=0, columnspan=2, sticky='we', pady=(4, 0))
        ttk.Label(ex, text='寸法照合から除外する値（カンマ区切り）:').pack(side='left')
        ttk.Entry(ex, textvariable=self.var_exclude, width=40).pack(side='left', padx=(6, 0))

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

        logf = ttk.LabelFrame(main, text='実行ログ', padding=4)
        logf.pack(fill='both', expand=True, pady=(8, 0))
        self.logbox = ScrolledText(logf, height=10, state='disabled', wrap='char')
        self.logbox.pack(fill='both', expand=True)
        self.logbox.tag_configure('err', foreground='#C00000')
        self.logbox.tag_configure('head', foreground='#1F4E79')

        self.log('図面と数量計算書を追加して「チェック実行」を押してください。')
        if not HAS_DND:
            self.log('（ドラッグ＆ドロップは利用できません。「追加…」ボタンを使ってください）')
        root.protocol('WM_DELETE_WINDOW', self.on_close)
        root.after(100, self.poll)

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
                       include_hidden_sheets=self.var_hidden.get(), exclude_values=vals)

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
        olds = list(self.olds.paths)

        def work():
            try:
                res = run_check(drawings, calcs, out, opt, log=self.log, mark=mark, old_drawings=olds)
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
        q, d = res.qty_counts, res.dim_counts
        bad_q = q.get('数量不一致', 0) + q.get('計算書に該当なし', 0) + q.get('数量のみ一致(名称要確認)', 0)
        bad_d = d.get('図面に見当たらない', 0)
        msg = ('チェックが完了しました。\n\n'
               '数量表照合：要確認 %d 件\n寸法照合：図面に見当たらない %d 件\n計算式検算：NG %d 件\n') % (
                   bad_q, bad_d, res.check_ng)
        if res.rev is not None:
            fix = sum(1 for i in res.rev.impacts if i.status == '要修正')
            chk = sum(1 for i in res.rev.impacts if i.status == '要確認')
            msg += '改訂の影響：計算書 要修正 %d 箇所／要確認 %d 箇所\n' % (fix, chk)
        msg += '\n結果Excelを開きますか？'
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
                             last_dir=last_dir, geometry=self.root.geometry())
        save_settings(self.settings)

    def on_close(self):
        if self.worker and self.worker.is_alive():
            if not messagebox.askyesno(APP_NAME, '処理中です。終了しますか？', parent=self.root):
                return
        self.save()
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
