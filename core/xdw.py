# -*- coding: utf-8 -*-
"""DocuWorks（.xdw / .xbd）からページごとのテキストを取り出す。

DocuWorks に同梱の API（xdwapi.dll）を ctypes で呼び出す。Windows かつ
DocuWorks がインストールされている PC でのみ動作する。
取得できるのは「アプリケーションテキスト＋OCRテキスト」で、座標は取れない
（アノテーションの文字は対象外）。
"""
import atexit
import ctypes
import os
import sys


class XDWError(Exception):
    pass


_DLL = None


class _OPEN_MODE_EX(ctypes.Structure):
    _pack_ = 8
    _fields_ = [('nSize', ctypes.c_int), ('nOption', ctypes.c_int), ('nAuthMode', ctypes.c_int)]

    def __init__(self):
        super().__init__()
        self.nSize = ctypes.sizeof(self)


class _DOCUMENT_INFO(ctypes.Structure):
    _pack_ = 8
    _fields_ = [('nSize', ctypes.c_int), ('nPages', ctypes.c_int), ('nVersion', ctypes.c_int),
                ('nOriginalData', ctypes.c_int), ('nDocType', ctypes.c_int),
                ('nPermission', ctypes.c_int), ('nShowAnnotations', ctypes.c_int),
                ('nDocuments', ctypes.c_int), ('nBinderColor', ctypes.c_int),
                ('nBinderSize', ctypes.c_int)]

    def __init__(self):
        super().__init__()
        self.nSize = ctypes.sizeof(self)


_ERRORS = {
    0x80040001: 'DocuWorks がインストールされていません',
    0x80070002: 'ファイルが見つかりません',
    0x80070005: 'アクセスが拒否されました（パスワード・セキュリティ付き文書の可能性）',
    0x8007000B: 'ファイル形式が正しくありません',
    0x80070020: '他のアプリケーションがファイルを使用中です',
    0x800E0004: 'より新しい DocuWorks で作成された文書です',
    0x800E0010: '署名付き文書のため開けません',
    0x800E0012: 'セキュリティ保護された文書のため開けません',
}


def _check(rc, what):
    rc &= 0xFFFFFFFF
    if rc & 0x80000000:
        msg = _ERRORS.get(rc, 'エラーコード 0x%08X' % rc)
        raise XDWError('%s に失敗: %s' % (what, msg))
    return rc


def _load():
    global _DLL
    if _DLL is not None:
        return _DLL
    if sys.platform != 'win32':
        raise XDWError('DocuWorks 文書の読込は Windows（DocuWorks インストール済み）でのみ利用できます')
    candidates = ['xdwapi.dll']
    for base in (os.environ.get('ProgramFiles'), os.environ.get('ProgramFiles(x86)'),
                 os.environ.get('ProgramW6432')):
        if not base:
            continue
        for vendor in ('FUJIFILM', 'Fuji Xerox', 'FUJIFILM Business Innovation'):
            candidates.append(os.path.join(base, vendor, 'DocuWorks', 'bin', 'xdwapi.dll'))
    last = None
    for c in candidates:
        try:
            _DLL = ctypes.windll.LoadLibrary(c)
            atexit.register(_finalize)
            return _DLL
        except OSError as e:
            last = e
    bits = 64 if sys.maxsize > 2 ** 32 else 32
    raise XDWError('DocuWorks API（xdwapi.dll）を読み込めません。DocuWorks が未インストールか、'
                   '本ツール(%dbit)と DocuWorks の 32bit/64bit が一致していない可能性があります。（%s）'
                   % (bits, last))


def _finalize():
    try:
        if _DLL is not None:
            _DLL.XDW_Finalize(None)
    except Exception:
        pass


def _open(dll, path):
    mode = _OPEN_MODE_EX()
    mode.nOption = 0       # XDW_OPEN_READONLY
    mode.nAuthMode = 0     # XDW_AUTH_NONE
    handle = ctypes.POINTER(ctypes.c_int)()
    for fname, arg in (('XDW_OpenDocumentHandleExW', path), ('XDW_OpenDocumentHandleW', path),
                       ('XDW_OpenDocumentHandle', path.encode('mbcs', 'replace'))):
        fn = getattr(dll, fname, None)
        if fn is None:
            continue
        _check(fn(arg, ctypes.byref(handle), ctypes.byref(mode)), '文書を開く')
        return handle
    raise XDWError('DocuWorks API に文書を開く関数が見つかりません')


def read_xdw_pages(path):
    """ページごとのテキスト（list of str）を返す。バインダー(.xbd)は全ページ通し。"""
    dll = _load()
    handle = _open(dll, os.path.abspath(path))
    try:
        info = _DOCUMENT_INFO()
        _check(dll.XDW_GetDocumentInformation(handle, ctypes.byref(info)), '文書情報の取得')
        pages = []
        for p in range(1, info.nPages + 1):
            n = _check(dll.XDW_GetPageTextToMemoryW(handle, p, None, 0, None), '%dページ目のテキスト取得' % p)
            if n <= 0:
                pages.append('')
                continue
            buf = ctypes.create_unicode_buffer(n + 1)
            _check(dll.XDW_GetPageTextToMemoryW(handle, p, buf, n + 1, None), '%dページ目のテキスト取得' % p)
            pages.append(buf.value)
        return pages
    finally:
        try:
            dll.XDW_CloseDocumentHandle(handle, None)
        except Exception:
            pass
