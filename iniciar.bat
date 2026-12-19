@echo off
chcp 65001 >nul
cd /d "%~dp0"
title Pesquisa linguistica com IA
if not exist .venv (
  echo Primeira vez: instalando tudo...
  call instalar.bat || exit /b 1
)
findstr /r "API_KEY.*=." .env chaves.txt >nul 2>nul || (
  echo.
  echo Nenhuma chave de IA no arquivo .env ainda. Abrindo o arquivo para voce colar as chaves...
  echo Salve, feche o Bloco de Notas e abra o iniciar.bat de novo.
  notepad .env
  pause
  exit /b 1
)
echo [1/3] Ligando o servidor Minecraft (janela nova)...
start "Servidor Minecraft" /min cmd /k iniciar_servidor.bat
.venv\Scripts\python -m linguagem esperar-servidor || (pause & exit /b 1)
echo [2/3] Ligando a ponte dos bots (janela nova)...
start "Ponte dos bots" /min cmd /k "cd bridge && node ponte.js"
timeout /t 3 >nul
echo [3/3] Iniciando os agentes. O painel abre no navegador.
echo Para parar: botao "Encerrar agentes" no painel, ou feche esta janela.
.venv\Scripts\python -m linguagem rodar %*
pause
