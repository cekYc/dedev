@echo off
rem Dedev.exe ve VS Code eklentisini derler (Windows, Python 3.9+ gerekir).
rem Cikti: dist\Dedev.exe ve dist\dedev-vscode-<surum>.vsix
setlocal
cd /d "%~dp0"
python -m pip install -r requirements.txt pyinstaller || goto :error
python tools\make_icon.py dedev.ico || goto :error
rem VS Code eklentisi: ayri .vsix olarak ve Dedev.exe'nin icinde ("VS Code eklentisini kur")
python tools\build_vsix.py || goto :error
python tools\build_vsix.py --cikti build-vsix\dedev-vscode.vsix || goto :error
python -m PyInstaller --noconfirm --clean --onefile --windowed --name Dedev --icon dedev.ico ^
    --add-data "build-vsix\dedev-vscode.vsix;." ^
    --hidden-import pystray._win32 --hidden-import PIL._tkinter_finder run_dedev.py || goto :error
dist\Dedev.exe --selftest selftest.txt
type selftest.txt
echo.
echo Hazir: dist\Dedev.exe ve dist\dedev-vscode-*.vsix
exit /b 0
:error
echo Derleme basarisiz oldu.
exit /b 1
