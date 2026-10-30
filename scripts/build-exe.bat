@echo off
call conda activate py310
cd /d "%~dp0.."

:: Build with the spec file (unused Qt modules/translations are stripped to reduce size)
pyinstaller --clean packaging\ComfyUILauncher.spec

:: Copy the icon to the dist folder for use as a shortcut icon
copy /Y assets\icon.ico dist\

echo Done
pause
