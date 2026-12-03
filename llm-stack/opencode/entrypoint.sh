#!/bin/bash
# Entrypoint контейнера OpenCode.
# Конфиг генерируется discovery в volume /config-src; OPENCODE_CONFIG
# указывает прямо на него, поэтому пересборка не требуется — достаточно
# заново запустить opencode, чтобы увидеть новые модели/инструменты.
set -e
export TERM="${TERM:-xterm-256color}"

exec "$@"
