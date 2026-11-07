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
rem Paketlenmis uygulamanin oz-testi. Dedev.exe pencereli bir program: "start /wait"
rem bitmesini bekler ve cikis kodunu verir. Eski bir sonuc dosyasi yaniltmasin diye silinir.
del /q selftest.txt 2>nul
start "" /wait dist\Dedev.exe --selftest selftest.txt
if errorlevel 1 goto :selftest_failed
findstr /x /c:"ok" selftest.txt >nul 2>nul || goto :selftest_failed
echo Oz-test gecti.
echo Hazir: dist\Dedev.exe ve dist\dedev-vscode-*.vsix
exit /b 0
:selftest_failed
echo Paketlenmis uygulamanin oz-testi basarisiz:
if exist selftest.txt type selftest.txt
:error
echo Derleme basarisiz oldu.
exit /b 1
