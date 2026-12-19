@echo off
cd /d "%~dp0servidor"
rem Com 8 GB de RAM no PC, mantenha -Xmx2G. Com 16 GB, pode usar -Xmx4G.
java -Xms1G -Xmx2G -jar server.jar nogui
pause
