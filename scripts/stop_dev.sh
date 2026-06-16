#!/usr/bin/env bash
#
# Останавливает хостовые dev-процессы (бот + email/negotiation/timocom воркеры + api),
# запущенные scripts/reset_dev.sh. Контейнеры (postgres/redis) НЕ трогает —
# для них: docker compose down (или stop).
#
# Сначала мягко (SIGTERM), через паузу добивает выживших (SIGKILL).
# Перед kill сверяет, что pid всё ещё наш процесс (а не переиспользованный
# системой) — чтобы не убить постороннее по устаревшему pid.

set -euo pipefail

cd "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/.."

PID_FILE=".dev-pids"

if [[ ! -s "$PID_FILE" ]]; then
  echo "Нет $PID_FILE (или пуст) — нечего останавливать."
  exit 0
fi

# 0 (успех), если pid — действительно наш бот/воркер.
# Имена модулей — как в start_proc из reset_dev.sh; при добавлении
# нового процесса обновить оба места.
is_ours() {
  ps -p "$1" -o command= 2>/dev/null \
    | grep -qE 'app\.((telegram|email|negotiation|timocom)\.worker|api)'
}

# SIGTERM по всем нашим pid.
while read -r pid; do
  [[ -n "$pid" ]] || continue
  if is_ours "$pid"; then
    kill "$pid" 2>/dev/null && echo "TERM → $pid" || true
  fi
done <"$PID_FILE"

sleep 2

# Добить тех, кто не завершился.
while read -r pid; do
  [[ -n "$pid" ]] || continue
  if is_ours "$pid"; then
    kill -9 "$pid" 2>/dev/null && echo "KILL → $pid" || true
  fi
done <"$PID_FILE"

: >"$PID_FILE"
echo "Готово. Контейнеры не трогал — остановить БД/Redis: docker compose down"
