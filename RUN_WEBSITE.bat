@echo off
setlocal DisableDelayedExpansion
set "NODE="
for %%I in (node.exe) do set "NODE=%%~$PATH:I"
if defined NODE goto launch
echo Perlu Node.js x64 18+ pada PATH. 1>&2
exit /b 2
:launch
"%NODE%" "%~dp0scripts\npm-launcher.cjs" start
set "rc=%errorlevel%"
if not "%BEASISWA_NONINTERACTIVE%"=="1" if not "%rc%"=="0" pause
exit /b %rc%
