#!/bin/bash
# Ежедневная копия данных пользователей бота (bot.db: места, рассылки, предупреждения, настройки).
# Устанавливается в /usr/local/bin/weather-bot-backup, запускается cron'ом в 03:30.
# Хранятся последние 14 копий в /var/backups/weather-bot, latest.tar.gz — самая свежая.
set -euo pipefail
SRC=/opt/weather-bot/data
DST=/var/backups/weather-bot
KEEP=14
mkdir -p "$DST"
chmod 700 "$DST"
file="$DST/weather-bot-$(date +%Y-%m-%d_%H%M).tar.gz"
# bot.db (SQLite) копируем через backup API: простое копирование файла посреди записи может дать
# испорченную копию. Снимок кладём во временную папку и пакуем вместо живого файла.
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
if [ -f "$SRC/bot.db" ]; then
  python3 - "$SRC/bot.db" "$tmp/bot.db" <<'PY'
import sqlite3, sys
src = sqlite3.connect(f"file:{sys.argv[1]}?mode=ro", uri=True, timeout=30)
dst = sqlite3.connect(sys.argv[2])
src.backup(dst)
dst.close()
src.close()
PY
  tar -czf "$file" -C "$SRC" --exclude=./bot.db --exclude=./bot.db-journal . -C "$tmp" bot.db
else
  tar -czf "$file" -C "$SRC" .
fi
cp -f "$file" "$DST/latest.tar.gz"
ls -1t "$DST"/weather-bot-*.tar.gz | tail -n +$((KEEP + 1)) | xargs -r rm -f
echo "$(date -Is) backup $(du -h "$file" | cut -f1) $file"
