@echo off
rem A2 ECU Tool - grafische Oberflaeche unter Windows starten / start the GUI on Windows
cd /d "%~dp0"
where py >nul 2>nul && (start "" pyw -3 a2gui.py) || (start "" pythonw a2gui.py)
