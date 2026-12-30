@echo off
rem OpenComa arayuzu: cift tikla. Ilk calistirmada ekran\.venv kurulur.
setlocal
set "VENV=%~dp0ekran\.venv"
set "VPY=%~dp0ekran\.venv\Scripts\python.exe"
set "GEREK=%~dp0ekran\requirements.txt"

rem Yonetici degilse UAC ile bir kez yeniden acilir.
fltmc >nul 2>&1
if not errorlevel 1 goto yonetici
if "%~1"=="yukseltildi" goto yetkiyok
set "OC_CMD=%~f0"
powershell -NoProfile -Command "$q=[char]34; Start-Process -Verb RunAs -WindowStyle Maximized -FilePath $env:ComSpec -ArgumentList ('/s /c '+$q+$q+$env:OC_CMD+$q+' yukseltildi'+$q)"
if errorlevel 1 goto yetkiyok
exit /b 0

:yonetici
rem kurulu.txt yalnizca kurulum bitince yazilir; yarim veya bozuk kurulum yeniden yapilir.
"%VPY%" -c "import textual" >nul 2>&1
if errorlevel 1 goto kur
fc /b "%GEREK%" "%VENV%\kurulu.txt" >nul 2>&1
if errorlevel 1 goto kur
goto calistir

:kur
set "SINA=import sys; sys.exit(sys.version_info < (3, 12))"
set PY=py -3
%PY% -c "%SINA%" >nul 2>&1
if not errorlevel 1 goto pythonvar
set PY="%LOCALAPPDATA%\Python\bin\python.exe"
%PY% -c "%SINA%" >nul 2>&1
if not errorlevel 1 goto pythonvar
echo Python 3.12 veya yenisi bulunamadi. Kur: https://www.python.org/downloads/
goto bekle

:pythonvar
echo Ilk kurulum, internetten paket iniyor...
%PY% -m venv --clear "%VENV%"
if errorlevel 1 goto kurulamadi
"%VPY%" -m pip install --disable-pip-version-check --only-binary=:all: --require-hashes -r "%GEREK%"
if errorlevel 1 goto kurulamadi
copy /y "%GEREK%" "%VENV%\kurulu.txt" >nul

:calistir
"%VPY%" "%~dp0ekran\opencoma.py"
if errorlevel 1 pause
exit /b

:kurulamadi
echo Kurulum yarim kaldi. Internet baglantisini kontrol edip yeniden calistir.
goto bekle

:yetkiyok
echo Yonetici izni alinamadi.

:bekle
pause
exit /b 1
