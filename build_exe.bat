@echo off
setlocal
cd /d "%~dp0"
set "PY=python"
where py >nul 2>nul && set "PY=py -3"

for %%F in (decal_manager.py png2xshp.py xshp2dds.py streamables.xlist DecalManager.spec) do if not exist "%%F" (
    echo Missing %%F next to this file.
    goto end
)

%PY% -m pip install --upgrade pillow pyinstaller || goto failed
%PY% -m PyInstaller --noconfirm --clean DecalManager.spec || goto failed
echo.
echo Done: %~dp0dist\DecalManager.exe
goto end

:failed
echo.
echo Build failed, see the messages above.

:end
pause
