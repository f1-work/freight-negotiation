#!/usr/bin/env bash
#
# Полный ресет dev-окружения + запуск стека на хосте:
#   1) clean_dev       — снести топики в Telegram (по telegram_links) и данные БД,
#                        ПОКА контейнеры подняты и telegram_links ещё живы;
#   2) down -v         — удалить контейнеры вместе с томами (БД/Redis обнуляются);
#   3) up -d --wait    — поднять postgres/redis и дождаться healthy;
#   4) alembic head    — накатить схему на свежую БД;
#   5) init_streams    — создать consumer-группы стрима ДО старта продюсера:
#                        XGROUP CREATE '$' не видит прошлых событий, и события,
#                        опубликованные раньше создания группы, для неё потеряны;
#   6) старт процессов — бот + email/negotiation/timocom воркеры + api в фоне,
#                        логи в logs/. Порядок старта уже не важен (см. шаг 5).
#
# Офферы в систему даёт ЖИВОЙ поллер TimoCom (шаг 6). Шаг 1 зовёт `clean_dev` —
# чистку Telegram-топиков прошлого прогона по telegram_links (до сноса БД на шаге 2).
#
# Предусловие: запускать, пока сервисы подняты (иначе шаг 1 не дотянется до
# Telegram и топики прошлого прогона останутся висеть — дубликаты при следующем прогоне).
# Порядок «clean → down -v» важен: чистка Telegram идёт по telegram_links из БД,
# а том с БД сносится только на шаге 2 (см. scripts/clean_dev.py).
#
# Процессы остаются в фоне после выхода скрипта.
#   логи: tail -f logs/*.log
#   стоп: scripts/stop_dev.sh

set -euo pipefail

# Работаем из корня проекта независимо от текущей директории:
# docker compose ищет docker-compose.yml в cwd, alembic — alembic.ini в cwd.
cd "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/.."

LOG_DIR="logs"
PID_FILE=".dev-pids"

# 0 (успех), если pid — действительно наш бот/воркер (а не переиспользованный
# системой по стейл-.dev-pids). Тот же guard, что в stop_dev.sh; имена модулей —
# как в start_proc ниже, при добавлении процесса обновить оба места.
is_ours() {
  ps -p "$1" -o command= 2>/dev/null \
    | grep -qE 'app\.((telegram|email|negotiation|timocom)\.worker|api)'
}

echo "==> [1/6] clean_dev (Telegram-топики + данные БД)"
# clean по природе best-effort: удаление топиков не валит скрипт (warning per-topic),
# но require_telegram()/недоступная БД дадут ненулевой код — тогда предупреждаем и
# продолжаем, окружение всё равно пересоздаётся ниже.
if ! uv run python -m scripts.clean_dev; then
  echo "    !! clean_dev упал — продолжаю ресет (Telegram-топики могли остаться)." >&2
fi

echo "==> [2/6] docker compose down -v (снос контейнеров + томов)"
docker compose down -v

echo "==> [3/6] docker compose up -d --wait (ждём postgres/redis до healthy)"
docker compose up -d --wait

echo "==> [4/6] alembic upgrade head"
uv run alembic upgrade head

echo "==> [5/6] init_streams (consumer-группы стрима до старта продюсера)"
uv run python -m scripts.init_streams

echo "==> [6/6] старт процессов: бот + email/negotiation/timocom воркеры + api (фон, логи в $LOG_DIR/)"
mkdir -p "$LOG_DIR"
# Остановить процессы прошлого запуска: два бота/воркера на одних consumer-группах
# (одинаковые имена consumer'ов) конфликтуют и плодят дубли. Делает скрипт
# идемпотентным — можно гонять повторно, не убивая прошлый стек вручную.
# Бьём только если pid ВСЁ ЕЩЁ наш процесс: стейл-.dev-pids (ребут / ручная чистка /
# упавший воркер) мог указывать на pid, переиспользованный посторонним процессом —
# is_ours() (как в stop_dev.sh) защищает от случайного SIGTERM чужому.
if [[ -f "$PID_FILE" ]]; then
  while read -r oldpid; do
    [[ -n "$oldpid" ]] || continue
    if is_ours "$oldpid"; then
      kill "$oldpid" 2>/dev/null || true
    fi
  done <"$PID_FILE"
fi
: >"$PID_FILE"
start_proc() {  # $1 = имя/лог, $2 = python-модуль
  local name="$1" module="$2"
  nohup uv run python -m "$module" >"$LOG_DIR/$name.log" 2>&1 &
  echo "$!" >>"$PID_FILE"
  echo "    $name → pid $! (лог: $LOG_DIR/$name.log)"
}
start_proc bot                 app.telegram.worker
start_proc email-worker        app.email.worker
start_proc negotiation-worker  app.negotiation.worker
# api: HTTP-процесс редактора фильтров TimoCom (uvicorn на API_HOST:API_PORT,
# по умолчанию 127.0.0.1:8000). Не в consumer-группах — конфликтов нет; старый
# инстанс убит выше по .dev-pids, так что порт освобождён перед рестартом.
start_proc api                 app.api
# Поллер биржи (продюсер офферов): группы уже созданы init_streams, поэтому
# его события не теряются независимо от порядка старта. Fail-fast без кредов
# (TIMOCOM_USERNAME/PASSWORD, REDIS_URL) — тогда просто упадёт в свой лог.
start_proc timocom-worker      app.timocom.worker

echo ""
echo "==> Готово. Стек поднят, процессы в фоне."
echo "    редактор фильтров TimoCom: http://127.0.0.1:8000/ (или http://API_HOST:API_PORT/)"
echo "    логи: tail -f $LOG_DIR/*.log"
echo "    стоп: scripts/stop_dev.sh   (или kill \$(cat $PID_FILE))"
