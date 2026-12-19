#!/bin/sh
# PostgreSQL TCP 认证验收脚本（在 postgres 容器内执行）
# 用法：docker compose exec -T postgres sh -s < infra/scripts/verify-pg.sh
set -u

echo "== 1) TCP 不带密码（应被拒绝）=="
psql -h 127.0.0.1 -U "$POSTGRES_USER" -d "$POSTGRES_DB" -tAc "select 1" 2>&1 | head -n 3

echo "== 2) TCP 带密码（应成功）=="
PGPASSWORD="$POSTGRES_PASSWORD" psql -h 127.0.0.1 -U "$POSTGRES_USER" -d "$POSTGRES_DB" \
  -tAc "select current_user || ' / ' || current_database() || ' / ' || split_part(version(),' ',2)"

echo "== 3) 服务端认证方法 =="
PGPASSWORD="$POSTGRES_PASSWORD" psql -h 127.0.0.1 -U "$POSTGRES_USER" -d "$POSTGRES_DB" \
  -tAc "select 'ssl=' || current_setting('ssl')"
