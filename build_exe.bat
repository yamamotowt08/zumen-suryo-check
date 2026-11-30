@echo off
rem ============================================================
rem  図面・数量計算書 整合チェック  exe 作成スクリプト
rem  使い方: このファイルをダブルクリック
rem          （DocuWorks が32bit版で読めない場合は「build_exe.bat 32」）
rem ============================================================
setlocal
cd /d "%~dp0"

set "PY=python"
set "VENV=.venv"
where py >nul 2>nul && set "PY=py -3"
if "%~1"=="32" (
  set "PY=py -3-32"
  set "VENV=.venv32"
)

%PY% --version >nul 2>nul
if errorlevel 1 (
  echo.
  echo [エラー] Python が見つかりません。
  echo   https://www.python.org/downloads/ から Python 3.10 以降をインストールしてください。
  echo   インストール時に「Add python.exe to PATH」にチェックを入れてください。
  pause
  exit /b 1
)

echo [1/3] 作業用の Python 環境を準備しています...
if not exist "%VENV%\Scripts\python.exe" %PY% -m venv "%VENV%"
if errorlevel 1 goto :fail
call "%VENV%\Scripts\activate.bat"

echo [2/3] 必要なライブラリをインストールしています（初回は数分かかります）...
python -m pip install --upgrade pip >nul
python -m pip install -r requirements.txt pyinstaller
if errorlevel 1 goto :fail

echo [3/3] exe を作成しています...
pyinstaller --noconfirm --clean --onefile --windowed --name ZumenSuryoCheck --collect-all tkinterdnd2 --hidden-import core.visual app.py
if errorlevel 1 goto :fail

echo.
echo ============================================================
echo  完了しました: %~dp0dist\ZumenSuryoCheck.exe
echo  この exe 1つを配布すれば、Python の無いPCでも動きます。
echo ============================================================
pause
exit /b 0

:fail
echo.
echo [エラー] 途中で失敗しました。上のメッセージを確認してください。
pause
exit /b 1
