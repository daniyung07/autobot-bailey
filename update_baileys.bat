@echo off
title Project Bailey — Update @whiskeysockets/baileys
color 0B
cd /d "D:\PycharmProjects\autobot-bailey\baileys_worker"

echo ===================================================
echo   UPDATING @whiskeysockets/baileys TO LATEST...
echo ===================================================
del /f /q "_baileys_version_cache.json" 2>nul
call npm install @whiskeysockets/baileys@latest
echo.
echo Done! Press any key to close.
pause >nul
