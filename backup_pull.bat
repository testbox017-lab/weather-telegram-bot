@echo off
rem Скачать свежую копию данных бота с сервера в папку backups (рядом с этим файлом).
cd /d "%~dp0"
if not exist backups mkdir backups
for /f %%d in ('powershell -NoProfile -Command "Get-Date -Format yyyy-MM-dd"') do set D=%%d
rem Бэкапы читает только root, а вход root по ключу закрыт: заходим как ubuntu и читаем через sudo
ssh ubuntu@57.129.160.122 "sudo cat /var/backups/weather-bot/latest.tar.gz" > backups\weather-bot-%D%.tar.gz && echo Saved backups\weather-bot-%D%.tar.gz
