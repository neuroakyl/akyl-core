#!/bin/bash
# Установка akyl-core на Mac. Ставит в ~/.akyl (или в AKYL_HOME), ничего не трогает вне этой папки.
#
#   bash install.sh              код в ~/.akyl/core, окружение ~/.akyl/venv (+ telethon), настройки-пример
#   bash install.sh --launchd    плюс автозапуск напоминаний (launchd)
#   bash install.sh --offline    без скачивания пакетов (tg-send не заработает, остальное — да)
#
# Повторный запуск безопасен: обновляет код, твои config.yaml, .env и данные не трогает.
set -euo pipefail

SRC="$(cd "$(dirname "$0")" && pwd)"
AKYL_HOME="${AKYL_HOME:-$HOME/.akyl}"
LAUNCHD=0
OFFLINE=0
for a in "$@"; do
  case "$a" in
    --launchd) LAUNCHD=1 ;;
    --offline) OFFLINE=1 ;;
    -h|--help) sed -n '2,9p' "$0"; exit 0 ;;
    *) echo "не знаю флаг: $a" >&2; exit 2 ;;
  esac
done

PY=""
for c in /usr/bin/python3 "$(command -v python3 2>/dev/null || true)"; do
  if [ -n "$c" ] && [ -x "$c" ] && "$c" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 9) else 1)' 2>/dev/null; then
    PY="$c"; break
  fi
done
if [ -z "$PY" ]; then
  echo "✗ нужен Python 3.9+. На Mac: xcode-select --install (появится окно — нажми «Установить»), потом запусти снова." >&2
  exit 1
fi

echo "→ ставлю akyl-core в $AKYL_HOME"
mkdir -p "$AKYL_HOME"/{core,data,logs,bin}
chmod 700 "$AKYL_HOME"

# 1. код (обновляется при каждом запуске)
for d in akyl launchd hooks bin; do
  mkdir -p "$AKYL_HOME/core/$d"
  rsync -a --delete --exclude __pycache__ "$SRC/$d/" "$AKYL_HOME/core/$d/"
done
for f in requirements.txt config.example.yaml .env.example README.md CLAUDE.md LICENSE; do
  cp "$SRC/$f" "$AKYL_HOME/core/$f"
done
chmod +x "$AKYL_HOME/core/bin/akyl" "$AKYL_HOME/core/hooks/pre-commit"

# 2. команда akyl
cat > "$AKYL_HOME/bin/akyl" <<EOF
#!/bin/bash
export AKYL_HOME="\${AKYL_HOME:-$AKYL_HOME}"
exec "\$AKYL_HOME/core/bin/akyl" "\$@"
EOF
chmod +x "$AKYL_HOME/bin/akyl"

# 3. настройки и ключи — только если их ещё нет
NEW_CFG=0
if [ ! -f "$AKYL_HOME/config.yaml" ] && [ ! -f "$AKYL_HOME/config.json" ]; then
  cp "$SRC/config.example.yaml" "$AKYL_HOME/config.yaml"; NEW_CFG=1
fi
if [ ! -f "$AKYL_HOME/.env" ]; then
  cp "$SRC/.env.example" "$AKYL_HOME/.env"
fi
chmod 600 "$AKYL_HOME/.env"

# 4. окружение Python
if [ ! -x "$AKYL_HOME/venv/bin/python3" ]; then
  echo "→ окружение Python: $AKYL_HOME/venv"
  "$PY" -m venv "$AKYL_HOME/venv"
fi
if [ "$OFFLINE" = 0 ]; then
  echo "→ пакеты из requirements.txt"
  "$AKYL_HOME/venv/bin/python3" -m pip install -q --disable-pip-version-check -r "$SRC/requirements.txt"
else
  echo "! --offline: пакеты не ставлю (tg-send заработает после: bash install.sh)"
fi

# 5. автозапуск — только по флагу
if [ "$LAUNCHD" = 1 ]; then
  "$AKYL_HOME/bin/akyl" launchd install napomni
fi

cat <<EOF

✓ akyl-core стоит в $AKYL_HOME

Что заполнить:
  1. $AKYL_HOME/.env         — TELEGRAM_BOT_TOKEN (бот от @BotFather); для файлов до 2 ГБ — TG_API_ID и TG_API_HASH
  2. $AKYL_HOME/config.yaml  — owner_name, tz, telegram.chat_id, тихие часы$( [ "$NEW_CFG" = 1 ] && echo " (создан из примера)" )
  Как получить ключи — README, раздел «Ключи».

Команда akyl: добавь в PATH (один раз):
  echo 'export PATH="$AKYL_HOME/bin:\$PATH"' >> ~/.zshrc && source ~/.zshrc

Проверка:
  akyl doctor
  akyl notify "проверка" --dry-run      (ничего не отправит, покажет, что ушло бы)
  akyl notify "привет с Mac"            (настоящее сообщение в Telegram)
EOF
if [ "$LAUNCHD" = 0 ]; then
  echo "Автозапуск напоминаний: bash install.sh --launchd  (или akyl launchd install napomni)"
fi
