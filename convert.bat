@echo off
setlocal
if "%~1"=="" goto usage
set "PY=python"
where py >nul 2>nul && set "PY=py -3"

:next
if "%~1"=="" goto done
echo.
if /i "%~x1"==".xshp" goto todds
if /i "%~x1"==".xtd" goto todds
if /i "%~x1"==".png" goto totext
if /i "%~x1"==".tga" goto totext
echo Skipped "%~nx1": only .xshp, .xtd, .png and .tga are supported.
goto shift

:todds
%PY% "%~dp0xshp2dds.py" "%~f1"
goto shift

:totext
%PY% "%~dp0png2xshp.py" "%~f1"
%PY% "%~dp0png2xtd.py" "%~f1"

:shift
shift
goto next

:usage
echo Drag and drop files onto this batch file.
echo   .xshp / .xtd  converts to .dds
echo   .png / .tga   converts to .xshp and 64x64 .xtd thumbnail

:done
echo.
pause