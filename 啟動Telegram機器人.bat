@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo ========================================================
echo   picOrganize Telegram 雙向選單機器人 (@weijie_pic_bot)
echo   支援：【📸 傳照片寫貼文模式】與【🤖 遙控 AI 助理模式】
echo ========================================================
uv run pic bot
pause
