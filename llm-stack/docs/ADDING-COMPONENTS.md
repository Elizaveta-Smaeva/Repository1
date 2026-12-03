# Добавление компонентов (Plug and Play)

После первоначальной настройки инфраструктура расширяется запуском новых
контейнеров **без правки исходного кода и конфигов работающих компонентов**.

## Метки (labels)

Discovery находит контейнеры по меткам:

| Метка | Роль контейнера | Обязательность |
|---|---|---|
| `llm-stack.role` | `inference` \| `mcp` \| `model` | да |
| `llm-stack.port` | порт сервиса внутри контейнера | для inference/mcp |
| `llm-stack.name` | логическое имя (имя MCP-сервера) | для mcp |
| `llm-stack.allowed-tools` | разрешённые инструменты через запятую | нет (для mcp) |

Требование: контейнер должен быть подключён к сети `llm-stack-net`
(`--network llm-stack-net` при `docker run`).

## 1. Новая модель на существующем инференсе (vLLM)

vLLM сообщает список моделей сам (`/v1/models`) — discovery регистрирует всё,
что сервер отдаёт. Способы:

**а) Несколько моделей в одном vLLM-контейнере** — добавьте в команду
`--served-model-name m1 m2` или запустите второй vLLM-процесс на другом порту
(пропишите оба в конфиге своего образа). Регистрация — автоматическая.

**б) Новый контейнер-инференс с другой моделью:**

```bash
docker run -d --name my-vllm --network llm-stack-net \
  -v llm-stack_models:/models \
  --label llm-stack.role=inference \
  --label llm-stack.port=8000 \
  --label llm-stack.name=my-vllm \
  vllm/vllm-openai-cpu:latest-x86_64 \
  --model /models/mymodel --served-model-name mymodel \
  --host 0.0.0.0 --port 8000
```

Через ~15–30 с модель появится в LiteLLM (`/v1/models`) и в OpenCode
(после следующего запуска агента). Несколько инференсов с одинаковым
`served-model-name` автоматически образуют группу балансировки нагрузки.

## 2. Новое хранилище весов

Скопируйте шаблон сервиса `model-qwen` в docker-compose.yml, замените
`MODEL_REPO`/`MODEL_NAME`, добавьте метку `llm-stack.role: model`. Discovery
учтёт его в реестре; vLLM найдёт веса через общий volume `models`.

Либо задайте новую модель целиком через `.env`:

```dotenv
MODEL_NAME=llama3.2-1b
MODEL_REPO=meta-llama/Llama-3.2-1B-Instruct
VLLM_CPU_KVCACHE_SPACE=2
VLLM_CPU_OMP_THREADS_BIND=0-10
```

и `docker compose up -d --force-recreate model-qwen vllm-cpu`.

## 3. Новый MCP-сервер

Любой MCP-сервер со streamable HTTP/SSE транспортом. Минимальный пример
(Dockerfile + `server.py` на FastMCP):

```python
from mcp.server.fastmcp import FastMCP
mcp = FastMCP(name="my-tools", host="0.0.0.0", port=9090, streamable_http_path="/mcp")

@mcp.tool()
def echo(text: str) -> str:
    """Вернуть текст обратно."""
    return text

mcp.run(transport="streamable-http")
```

Запуск контейнера:

```bash
docker run -d --name my-mcp --network llm-stack-net \
  --label llm-stack.role=mcp \
  --label llm-stack.port=9090 \
  --label llm-stack.name=my-tools \
  my-mcp-image
```

Что произойдёт автоматически:
1. discovery обнаружит сервер и дождётся его готовности;
2. конфиг LiteLLM дополнится секцией `mcp_servers.my-tools`;
3. LiteLLM перезапустится (только он, ~10 с) и подключится к серверу;
4. инструменты появятся у OpenCode (`/mcp/my-tools` через шлюз) с именами
   `my-tools-<tool>` (LiteLLM добавляет префикс имени сервера — см. логи
   `docker compose logs litellm | grep tools`);
5. при остановке сервера его инструменты исключаются из актуального списка.

Отключение инструментов: метка `llm-stack.allowed-tools: "my-tools-echo"`.
Полное отключение сервера от агента: удалите контейнер.

## 4. Отключение модели / сервера без остановки инфраструктуры

- Модель: остановите контейнер-инференс — discovery удалит модель из LiteLLM
  через API. Останется только служебный перезапуск **litellm при изменении
  набора MCP**; модели отключаются горячо.
- MCP-сервер: `docker stop <имя>` — инструменты исчезнут из списка после
  краткого перезапуска шлюза.

## 5. Виртуальные ключи и бюджеты (по желанию)

С master-ключом (`$LITELLM_MASTER_KEY`) через Admin API LiteLLM можно
создавать виртуальные ключи для агентов с ограничениями:

```bash
source .env
curl -s http://127.0.0.1:4000/key/generate \
  -H "Authorization: Bearer $LITELLM_MASTER_KEY" -H "Content-Type: application/json" \
  -d '{"max_budget": 10, "budget_duration": "30d", "models": ["qwen2.5-1.5b"], "rpm_limit": 30}'
```

Ключ, полученный агентом, можно ограничить и по MCP-инструментам
(раздел MCP Access Control в документации LiteLLM).

## 6. Замечания

- После изменения набора моделей перезапустите OpenCode (`docker compose
  run --rm opencode`), чтобы агент перечитал сгенерированный конфиг.
- Журнал запросов/ошибок: `docker compose logs -f litellm` и в БД
  (`postgres`, таблицы LiteLLM, в т.ч. spend-логи при использовании ключей).
