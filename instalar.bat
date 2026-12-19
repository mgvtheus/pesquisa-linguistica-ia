@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo === 1/3 Servidor Minecraft ===
powershell -ExecutionPolicy Bypass -File servidor\preparar_servidor.ps1 || goto erro
echo === 2/3 Ponte (Node.js) ===
where node >nul 2>nul || (echo Instale o Node.js 22 LTS ou mais novo: https://nodejs.org & goto erro)
pushd bridge && call npm install --no-audit --no-fund && popd || goto erro
echo === 3/3 Orquestrador (Python) ===
where python >nul 2>nul || (echo Instale o Python 3.11+ em https://python.org marcando "Add to PATH" & goto erro)
if not exist .venv python -m venv .venv
call .venv\Scripts\python -m pip install -q -r requirements.txt || goto erro
if not exist .env copy chaves_exemplo.txt .env >nul
echo.
echo Tudo instalado. Agora coloque suas chaves no arquivo .env e seu nome do Minecraft em "operador" no config.yaml.
pause
exit /b 0
:erro
echo.
echo Algo falhou. Leia a mensagem acima.
pause
exit /b 1
