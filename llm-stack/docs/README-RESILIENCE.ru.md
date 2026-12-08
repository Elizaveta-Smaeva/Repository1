# Discovery — обновление постоянного состояния и восстановления

## Было / стало

| Раньше | После обновления |
| --- | --- |
| `_last_mcp_snapshot` только в памяти | Состояния desired, observed, applied, pending в отдельной схеме PostgreSQL discovery |
| Реестр записывался до применения | Намерение фиксируется до изменения конфигурации, applied — после проверки API шлюза и записи файлов |
| Проверка TCP-порта MCP | Протокольная проверка initialize и tools/list |
| Атомарный rename без fsync | fsync файла и каталога, атомарная замена |
| Нет истории | Версии реестра, события синхронизации, агрегаты каждые 5 минут |
| Нет снимков | JSON-снимки управляющего состояния каждые 15 минут; по умолчанию 96 последних |
| Ожидание готовности до 300 секунд | Один проход по сервисам; недоступные проверяются в следующем цикле |
| Ключ в генерируемом OpenCode JSON | Ссылка на переменную окружения |

Discovery по-прежнему автоматически находит контейнеры по меткам. Опрос по умолчанию каждые 10 секунд плюс события Docker. Модели регистрируются через Admin API LiteLLM. Изменение состава MCP пока требует рестарта LiteLLM; после него проверяется MCP через шлюз. URL MCP приведён к /{server}/mcp, см. [LiteLLM MCP configuration](https://docs.litellm.ai/docs/mcp_config_reference). OpenCode получает новую конфигурацию при новом запуске. Подстановка ключа из окружения описана в [OpenCode Config](https://opencode.ai/docs/config/).

## Изменённые и новые файлы

Номера строк относятся к этой версии ветки. Базовый коммит: ef8939f77469287d2337c671836d06a8df1e55f0.

| Файл и строки | Что изменено |
| --- | --- |
| [discovery/app/discovery.py:38–72](../discovery/app/discovery.py#L38-L72) | Импорты и интервалы |
| [discovery/app/discovery.py:81–84](../discovery/app/discovery.py#L81-L84) | Надёжная запись |
| [discovery/app/discovery.py:116–166](../discovery/app/discovery.py#L116-L166) | Только работающие контейнеры |
| [discovery/app/discovery.py:167–213](../discovery/app/discovery.py#L167-L213) | Проверка MCP по протоколу |
| [discovery/app/discovery.py:347–435](../discovery/app/discovery.py#L347-L435) | Применение, проверка и откат |
| [discovery/app/discovery.py:436–458](../discovery/app/discovery.py#L436-L458) | MCP URL и ссылка на ключ из окружения |
| [discovery/app/discovery.py:475–576](../discovery/app/discovery.py#L475-L576) | Observed/Desired/Applied и повтор синхронизации |
| [discovery/app/discovery.py:577–592](../discovery/app/discovery.py#L577-L592) | Ожидание Docker API |
| [discovery/app/discovery.py:599–630](../discovery/app/discovery.py#L599-L630) | Периодические снимки и статистика |
| [discovery/app/state_store.py:17–37](../discovery/app/state_store.py#L17-L37) | fsync |
| [discovery/app/state_store.py:38–118](../discovery/app/state_store.py#L38-L118) | Схема, версии и журнал |
| [discovery/app/state_store.py:119–136](../discovery/app/state_store.py#L119-L136) | Статистика |
| [discovery/app/state_store.py:137–145](../discovery/app/state_store.py#L137-L145) | Снимки и ротация |
| [docker-compose.yml:30–36](../docker-compose.yml#L30-L36) | Volume |
| [docker-compose.yml:49–67](../docker-compose.yml#L49-L67) | БД и интервалы |
| [docker-compose.yml:275–276](../docker-compose.yml#L275-L276) | Ключ OpenCode |
| [discovery/requirements.txt:4–5](../discovery/requirements.txt#L4-L5) | Зависимости |
| [discovery/app/test_recovery.py:11–52](../discovery/app/test_recovery.py#L11-L52) | Unit-тесты |
| [README.md:8–11](../README.md#L8-L11) | Ссылка на описание |

## Обновление работающей инфраструктуры

Сохрани существующий .env и volumes. Не используй docker compose down -v. Перед обновлением сделай pg_dump существующей базы. Архив содержит чувствительные данные: держи его вне Git, в защищённом каталоге. Команды из llm-stack:

```bash
umask 077
docker compose exec -T postgres pg_dump -U litellm -d litellm -Fc > "$HOME/litellm-before.dump"
docker compose build discovery
docker compose run --rm --entrypoint python discovery -m unittest discover -s /app/app -p 'test_*.py'
docker compose up -d postgres discovery
docker compose up -d litellm
docker compose logs -f discovery
```

Переменные в .env (необязательно):

```env
RECONCILE_INTERVAL_SEC=10
STATISTICS_INTERVAL_SEC=300
BACKUP_INTERVAL_SEC=900
BACKUP_KEEP=96
```

Для смены интервала статистики после начала сбора нужна миграция исторических интервалов. Ключ OpenCode можно задавать отдельно как OPENCODE_API_KEY; если не задан, для совместимости сохранён прежний master key (не рекомендуется для эксплуатации). После замены ключа заново запусти OpenCode. Ранее созданные файлы или резервные копии могут содержать старый ключ; при необходимости ротируй его.

## Проверка без GPU (на хосте с Docker)

```bash
docker compose up -d --build postgres discovery litellm mcp-math mcp-files
docker compose --profile test up -d mock-openai
docker compose run --rm opencode mcp list
docker compose exec -T postgres psql -U litellm -d litellm -c "SELECT kind, updated_at, payload->>'version' AS version FROM discovery.state;"
docker compose exec -T postgres psql -U litellm -d litellm -c "SELECT id,kind,created_at,payload FROM discovery.events ORDER BY id DESC LIMIT 20;"
docker compose exec -T postgres psql -U litellm -d litellm -c "SELECT * FROM discovery.statistics ORDER BY period_start DESC LIMIT 5;"
docker compose exec discovery ls -l /backups
```

После успешной синхронизации версии desired и applied совпадают, pending отсутствует. Статистика агрегирует завершённые временные окна с защитной задержкой 60 секунд. Пустое окно не означает бесперебойную работу. Снимки хранятся в Docker volume discovery-backups.

Тесты восстановления на тестовом окружении (прерывают работающие сервисы):

```bash
docker compose kill -s SIGKILL discovery
docker compose up -d discovery
docker compose stop mcp-math
docker compose start mcp-math
docker compose stop postgres
docker compose start postgres
```

После каждого шага дождись следующей успешной синхронизации и проверь версии, MCP list и журнал. Во время остановки БД Discovery не применяет новые настройки; после её запуска синхронизация возобновляется. Для проверки сбоя между записью pending и applied надо прервать процесс в этот момент и проверить повторное применение. Для проверки MCP-вызова (не только списка) используй OpenCode с подходящей моделью или MCP-клиент, вызывающий math-calc_add(21,21).

## Ограничения и статус проверки

Это первый этап отказоустойчивости, не распределённая транзакция. Best-effort откат YAML не откатывает уже выполненные вызовы, операции model API или пользовательские сессии. При недоступной БД события ошибок остаются в Docker logs. При старте без БД и без ранее созданного volume шлюз ожидает конфигурацию. Проверки MCP последовательные и могут задерживать один цикл; при нестабильном MCP возможны повторные рестарты. Проверка доступных моделей подтверждает наличие ожидаемых имён, а не успешный инференс каждой модели. Проверка MCP подтверждает список ожидаемых инструментов, но не их выполнение. Нет метрик CPU/RAM, запросов LLM и MCP-вызовов (сейчас только события Discovery). Снимки в отдельном volume не защищают от потери всего хоста; полный pg_dump, автоматическое восстановление снимков и вынос копий нужно реализовать отдельно. Полный Docker socket доступ и master key — известные ограничения безопасности. Не выполняй down -v. Полноценный Docker-прогон этой версии не проводился; тесты добавлены для запуска на хосте. Документ VERIFICATION.md описывает прежнюю версию.
