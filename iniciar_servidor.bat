@echo off
cd /d "%~dp0servidor"
rem 16 GB de RAM: 4 GB para o servidor. Com 8 GB, troque para -Xmx2G.
java -Xms1G -Xmx4G -jar server.jar nogui
pause
