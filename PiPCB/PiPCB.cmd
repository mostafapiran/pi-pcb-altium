@echo off
rem Finds a Python and runs run_review.py with it. PiPCB.pas starts this file with the folder for the answer.
rem
rem The first Python 3.9 or later of these is used:
rem   1. the python.exe that PI_PCB_PYTHON names
rem   2. python\python.exe beside this file; the release archive brings it
rem   3. the one that comes with KiCad
rem   4. py -3 or python, as installed from python.org or the Microsoft Store
title Pi PCB
setlocal EnableExtensions DisableDelayedExpansion
set "PYTHON="
if defined PI_PCB_PYTHON call :try "%PI_PCB_PYTHON%"
call :try "%~dp0python\python.exe"
for /d %%F in ("%ProgramFiles%\KiCad\*") do call :try "%%~F\bin\python.exe"
if not defined PYTHON for /f "usebackq delims=" %%P in (`py -3 -c "import sys; print(sys.executable)" 2^>nul`) do call :try "%%~P"
if not defined PYTHON for /f "usebackq delims=" %%P in (`python -c "import sys; print(sys.executable)" 2^>nul`) do call :try "%%~P"
if not defined PYTHON goto :missing
"%PYTHON%" "%~dp0run_review.py" "%~1"
exit /b %errorlevel%

:try
if defined PYTHON exit /b 0
if not exist "%~1" exit /b 0
"%~1" -c "import sys; sys.exit(sys.version_info < (3, 9))" >nul 2>nul && set "PYTHON=%~1"
exit /b 0

:missing
(
    echo 1
    echo Python 3.9 or later was not found. Use the archive of the releases page, which brings it,
    echo or install Python from https://www.python.org/downloads/ or the Microsoft Store.
) > "%~1\done.part"
move /y "%~1\done.part" "%~1\done.txt" >nul
exit /b 1
