@echo off
setlocal
cd /d "%~dp0"
set "PY=python"
where py >nul 2>nul && set "PY=py -3"

for %%F in (decal_manager.py png2xshp.py xshp2dds.py streamables.xlist vinyl_shapes.list vinyl_aspect_ratios.list vinyls.sc.xml DecalManager.spec) do if not exist "%%F" (
    echo Missing %%F next to this file.
    goto end
)

rem never leave an older EXE behind to be run by mistake
if exist "dist\DecalManager.exe" del "dist\DecalManager.exe" || goto failed

%PY% -m pip install --upgrade pillow pyinstaller || goto failed
rem refuse to pack game files that already have added decals
%PY% -c "import decal_manager as d, tempfile; d.create_mod(tempfile.mkdtemp(), '.')" || goto failed
%PY% -m PyInstaller --noconfirm --clean DecalManager.spec || goto failed
echo.
echo Done: %~dp0dist\MCLADecalManager.exe
goto end

:failed
echo.
echo Build failed, see the messages above.

:end
pause
