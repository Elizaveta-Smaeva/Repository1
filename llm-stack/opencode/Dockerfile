# OpenCode — пользовательский ИИ-агент (контейнер)
#
# Конфиг /config-src/opencode.json генерируется службой discovery:
#   - провайдер "litellm" (OpenAI-совместимый API шлюза)
#   - актуальный список моделей (восстанавливается при каждом изменении)
#   - MCP-инструменты через шлюз LiteLLM (/mcp/<server>)
FROM node:22-slim

# Официальная CLI-версия OpenCode (плагин npm-пакета)
RUN npm install -g opencode-ai@latest && npm cache clean --force

# Аварийный конфиг-заглушка: discovery перезапишет volume
# до того, как пользователь откроет агент (litellm уже ждёт готовности).
WORKDIR /root

COPY entrypoint.sh /entrypoint.sh
RUN chmod +x /entrypoint.sh

ENTRYPOINT ["/entrypoint.sh"]
CMD ["opencode"]
