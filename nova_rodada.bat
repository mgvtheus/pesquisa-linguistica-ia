@echo off
chcp 65001 >nul
cd /d "%~dp0"
title Nova rodada do experimento
netstat -ano | findstr /r /c:":25565 .*LISTENING" >nul && (
  echo O servidor Minecraft esta ligado. Feche os agentes, a ponte e o servidor
  echo ^(digite "stop" na janela do servidor^) e abra este arquivo de novo.
  pause
  exit /b 1
)
.venv\Scripts\python -m linguagem nova-rodada %*
pause
