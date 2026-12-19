@echo off
cd /d "%~dp0"
:loop
node --expose-gc --max-old-space-size=3072 ponte.js
echo A ponte parou. Reiniciando em 5 segundos (feche esta janela para parar)...
timeout /t 5 >nul
goto loop
