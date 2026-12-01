@echo off
title Project Bailey (Hybrid Auto-Failover) — Udo Bot
color 0A
cd /d "D:\PycharmProjects\autobot-bailey"

echo ===================================================
echo   PROJECT BAILEY — HYBRID UDO BOT SUPERVISOR
echo   Primary: Baileys (No Chrome) ^| Backup: Selenium
echo ===================================================
echo Optional flags:
echo   start_udo.bat --pair-phone 2348012345678
echo   start_udo.bat --mode baileys
echo   start_udo.bat --mode selenium
echo ===================================================
echo.

:loop
"C:\Users\HP PAVILION\AppData\Local\Programs\Python\Python314\python.exe" "D:\PycharmProjects\autobot-bailey\run_udo.py" %*

echo.
echo [INFO] Supervisor exited. Restarting in 5s... (Press Ctrl+C to stop)
timeout /t 5

goto loop
