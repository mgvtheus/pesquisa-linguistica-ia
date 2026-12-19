@echo off
chcp 65001 >nul
cd /d "%~dp0"
title Pesquisa linguistica com IA
netstat -ano | findstr /r /c:":8770 .*LISTENING" >nul && (
  echo Os agentes ja estao rodando. Abrindo o painel...
  start "" http://127.0.0.1:8770
  timeout /t 5 >nul
  exit /b 0
)
if not exist .venv (
  echo Primeira vez: instalando tudo...
  call instalar.bat || exit /b 1
)
findstr /r "API_KEY.*=." .env chaves.txt >nul 2>nul || (
  echo.
  echo Nenhuma chave de IA ainda. Abrindo o arquivo chaves.txt para voce colar as chaves...
  echo Salve, feche o Bloco de Notas e abra o iniciar.bat de novo.
  if not exist chaves.txt copy chaves_exemplo.txt chaves.txt >nul
  notepad chaves.txt
  pause
  exit /b 1
)
netstat -ano | findstr /r /c:":25565 .*LISTENING" >nul && (
  echo [1/3] Servidor Minecraft ja esta ligado.
) || (
  echo [1/3] Ligando o servidor Minecraft ^(janela nova^)...
  start "Servidor Minecraft" /min cmd /k iniciar_servidor.bat
)
.venv\Scripts\python -m linguagem esperar-servidor || (pause & exit /b 1)
netstat -ano | findstr /r /c:":8765 .*LISTENING" >nul || (
  echo [2/3] Ligando a ponte dos bots ^(janela nova^)...
  start "Ponte dos bots" /min cmd /k bridge\rodar_ponte.bat
  timeout /t 3 >nul
)
echo [3/3] Iniciando os agentes. O painel abre no navegador.
echo Para parar: botao "Encerrar agentes" no painel, ou feche esta janela.
.venv\Scripts\python -m linguagem rodar %*
pause
