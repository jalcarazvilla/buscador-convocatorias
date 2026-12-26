@echo off
cd /d "%~dp0"
echo Buscador Convocatorias en marcha. Cierra esta ventana para apagarlo.
"%LOCALAPPDATA%\Programs\Python\Python312\python.exe" buscador.py --servir 8780 --abrir
pause
