# llm-stack — команды управления
# Использование: make <цель>  (или просто скопируйте команды из файла)

.PHONY: up down logs models chat agent tools ps

up:            ## Запустить всю инфраструктуру (CPU-инференс)
	docker compose up -d

down:          ## Остановить инфраструктуру (данные сохраняются в volumes)
	docker compose --profile test down

logs:          ## Логи всех сервисов
	docker compose logs -f litellm discovery vllm-cpu model-qwen

models:        ## Зарегистрированные в шлюзе модели
	@bash -c 'source .env; curl -s -H "Authorization: Bearer $$LITELLM_MASTER_KEY" http://127.0.0.1:4000/model/info | python3 -c "import json,sys; [print(m[\"model_name\"], \"->\", m[\"litellm_params\"][\"api_base\"]) for m in json.load(sys.stdin)[\"data\"]]"'

chat:          ## Тестовый запрос к модели через шлюз (MODEL=<имя> make chat)
	@bash -c 'source .env; curl -s http://127.0.0.1:4000/v1/chat/completions -H "Content-Type: application/json" -H "Authorization: Bearer $$LITELLM_MASTER_KEY" -d "{\"model\":\"${MODEL:-$(shell bash -c "source .env; echo $$MODEL_NAME")}\",\"messages\":[{\"role\":\"user\",\"content\":\"Привет! Ответь одним предложением.\"}]}" | python3 -c "import json,sys; print(json.load(sys.stdin)[\"choices\"][0][\"message\"][\"content\"])"'

agent:         ## Запустить OpenCode (интерактивно)
	docker compose run --rm opencode

tools:         ## Инструменты, зарегистрированные в MCP-шлюзе LiteLLM
	@bash -c 'docker compose logs litellm 2>&1 | grep -oE "listed [0-9]+ tools from [^:]+: .*" | tail -5'

ps:            ## Состояние контейнеров
	docker compose ps
