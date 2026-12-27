# 灵感罗盘 TrackLens · 常用命令（Windows 可用 Git Bash 运行）
# 使用 .RECIPEPREFIX 避免 tab 缩进问题

.RECIPEPREFIX = >
.PHONY: up down restart build ps logs health config reset

up:
> docker compose up -d --build

down:
> docker compose down

restart: down up

build:
> docker compose build

ps:
> docker compose ps

logs:
> docker compose logs -f --tail=100

health:
> @curl -fsS http://127.0.0.1:$${API_PORT:-8100}/api/health && echo

config:
> docker compose config --quiet && echo "compose config ok"

# 危险：会删除本机开发数据卷（pgdata / redisdata）
reset:
> docker compose down -v
