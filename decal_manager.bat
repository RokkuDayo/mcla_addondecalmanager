@echo off
cd /d "%~dp0"
where pyw >nul 2>nul && (start "" pyw -3 decal_manager.py) || (start "" pythonw decal_manager.py)
