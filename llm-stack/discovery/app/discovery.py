#!/usr/bin/env python3
# =============================================================================
# discovery — Service Discovery & Registration для llm-stack.
#
# Задачи:
#   1. Наблюдать за контейнерами Docker с метками llm-stack.*:
#        llm-stack.role    = inference | mcp | model
#        llm-stack.port    = порт сервиса внутри контейнера
#        llm-stack.name    = логическое имя (имя MCP-сервера / суффикс)
#        llm-stack.allowed-tools = разрешённые инструменты (для role=mcp)
#   2. Ждать готовности сервиса (health-check), определять его адрес в сети.
#   3. Регистрировать модели инференса в LiteLLM через Admin API
#      (/model/new, /model/delete) — БЕЗ перезапуска LiteLLM.
#   4. Регистрировать MCP-серверы в конфиге LiteLLM (секция mcp_servers);
#      при изменении набора MCP — перегенерировать конфиг и перезапустить
#      ТОЛЬКО контейнер litellm.
#   5. Восстанавливать состояние после перезапуска любого компонента
#      (периодический reconcile + подписка на события Docker).
#   6. Генерировать конфиг OpenCode (провайдер LiteLLM + модели + MCP-инструменты).
#
# Порядок запуска контейнеров не влияет на результат: полный цикл reconcile
# выполняется каждые RECONCILE_INTERVAL_SEC и при каждом событии Docker.
# =============================================================================

import hashlib
import json
import logging
import os
import socket
import threading
import time
from typing import Any

import docker
import requests
import yaml

# ----------------------------------------------------------------------------
# Конфигурация из окружения
# ----------------------------------------------------------------------------
LITELLM_URL = os.environ.get("LITELLM_URL", "http://litellm:4000").rstrip("/")
LITELLM_KEY = os.environ.get("LITELLM_MASTER_KEY", "")
OPENCODE_API_KEY = os.environ.get("OPENCODE_API_KEY", LITELLM_KEY)
LITELLM_CONTAINER_NAME = os.environ.get("LITELLM_CONTAINER_NAME", "litellm")
DOCKER_NETWORK = os.environ.get("DOCKER_NETWORK", "llm-stack-net")
RECONCILE_INTERVAL = int(os.environ.get("RECONCILE_INTERVAL_SEC", "10"))
HEALTH_TIMEOUT = int(os.environ.get("HEALTH_TIMEOUT_SEC", "300"))
MODEL_RPM_LIMIT = int(os.environ.get("MODEL_RPM_LIMIT", "60"))

OUT_DIR = "/out"
REGISTRY_FILE = os.path.join(OUT_DIR, "registry.json")
LITELLM_CONFIG_FILE = os.path.join(OUT_DIR, "litellm.yaml")
OPENCODE_CONFIG_FILE = os.path.join(OUT_DIR, "opencode.json")
BASE_LITELLM_CONFIG = "/base/litellm-base.yaml"
BASE_OPENCODE_CONFIG = "/base/opencode-base.json"

LOG = logging.getLogger("discovery")

# ----------------------------------------------------------------------------
# Вспомогательные функции
# ----------------------------------------------------------------------------


def file_hash(path: str) -> str | None:
    try:
        with open(path, "rb") as f:
            return hashlib.sha256(f.read()).hexdigest()
    except OSError:
        return None


def atomic_write(path: str, data: str) -> None:
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        f.write(data)
    os.replace(tmp, path)


def deep_merge(base: dict, override: dict) -> dict:
    out = dict(base)
    for k, v in override.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = deep_merge(out[k], v)
        else:
            out[k] = v
    return out


def tcp_ready(host: str, port: int, timeout: float = 2.0) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def http_ok(url: str, timeout: float = 3.0) -> bool:
    try:
        r = requests.get(url, timeout=timeout)
        return r.status_code < 500
    except requests.RequestException:
        return False


# ----------------------------------------------------------------------------
# Сканирование контейнеров с метками llm-stack.*
# ----------------------------------------------------------------------------


def scan_containers(dcli: docker.DockerClient) -> list[dict[str, Any]]:
    services = []
    for c in dcli.containers.list(all=True):
        try:
            labels = c.labels or {}
        except docker.errors.NotFound:
            continue  # контейнер исчез между list и inspect — не критично
        role = labels.get("llm-stack.role")
        if not role:
            continue
        try:
            name = (c.name or "").lstrip("/")
            nets = (c.attrs or {}).get("NetworkSettings") or {}
            net = (nets.get("Networks") or {}).get(DOCKER_NETWORK) or {}
            ip = net.get("IPAddress") or ""
        except (docker.errors.NotFound, KeyError):
            continue
        if not ip:
            continue  # контейнер ещё не подключён к нашей сети

        svc = {
            "container": name,
            "role": role,
            "labels": labels,
        }
        if role == "inference":
            port = int(labels.get("llm-stack.port", "8000"))
            svc.update({"host": ip, "port": port, "ready": False, "models": []})
        elif role == "mcp":
            port = int(labels.get("llm-stack.port", "9090"))
            svc.update(
                {
                    "host": ip,
                    "port": port,
                    "name": labels.get("llm-stack.name") or name,
                    "allowed_tools": [
                        t.strip()
                        for t in labels.get("llm-stack.allowed-tools", "").split(",")
                        if t.strip()
                    ],
                    "ready": False,
                }
            )
        elif role == "model":
            svc.update({"name": labels.get("llm-stack.model-name") or name})
        else:
            continue
        services.append(svc)
    return services


def probe_service(svc: dict[str, Any]) -> None:
    """Проверка доступности сервиса и, для инференса, получение списка моделей."""
    if svc["role"] == "inference":
        url = f"http://{svc['host']}:{svc['port']}/v1/models"
        try:
            r = requests.get(url, timeout=3.0)
            if r.status_code == 200:
                data = r.json().get("data") or []
                svc["models"] = [m.get("id") for m in data if m.get("id")]
                svc["ready"] = bool(svc["models"])
        except (requests.RequestException, ValueError):
            pass
    elif svc["role"] == "mcp":
        # MCP streamable-http отвечает на любой HTTP-запрос портом; достаточно TCP
        svc["ready"] = tcp_ready(svc["host"], svc["port"])


def wait_ready(services: list[dict[str, Any]]) -> None:
    deadline = time.time() + HEALTH_TIMEOUT
    while time.time() < deadline:
        pending = [s for s in services if not s.get("ready")]
        if not pending:
            return
        for s in pending:
            probe_service(s)
        pending = [s for s in services if not s.get("ready")]
        if not pending:
            return
        time.sleep(3)
    for s in services:
        if not s.get("ready"):
            LOG.warning("Сервис %s (role=%s) не стал доступен за %s c", s["container"], s["role"], HEALTH_TIMEOUT)


# ----------------------------------------------------------------------------
# Реестр (persistent state)
# ----------------------------------------------------------------------------


def load_registry() -> dict[str, Any]:
    try:
        with open(REGISTRY_FILE) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {"models": {}, "mcp": {}}


def save_registry(reg: dict[str, Any]) -> None:
    atomic_write(REGISTRY_FILE, json.dumps(reg, indent=2, ensure_ascii=False))


# ----------------------------------------------------------------------------
# Синхронизация моделей с LiteLLM (без перезапуска)
# ----------------------------------------------------------------------------


def litellm_api(method: str, path: str, **kw) -> requests.Response | None:
    headers = {"Authorization": f"Bearer {LITELLM_KEY}"}
    try:
        return requests.request(
            method, f"{LITELLM_URL}{path}", headers=headers, timeout=10, **kw
        )
    except requests.RequestException as e:
        LOG.debug("LiteLLM недоступен (%s %s): %s", method, path, e)
        return None


def litellm_alive() -> bool:
    r = litellm_api("GET", "/health/liveliness")
    return r is not None and r.status_code == 200


def sync_models(desired_models: dict[str, dict[str, Any]]) -> int:
    """
    desired_models: {model_name: {"api_bases": [...], "served_by": [...]}}
    Каждый (model_name, api_base) — отдельный деплоймент в LiteLLM-роутере.
    Несколько контейнеров с одной моделью автоматически превращаются в
    load-balancing группу с одинаковым именем модели.

    Добавление и удаление выполняются через Admin API (model/new, model/delete)
    — без перезапуска LiteLLM. Возвращает число удалённых моделей.
    """
    resp = litellm_api("GET", "/model/info")
    if resp is None or resp.status_code != 200:
        LOG.info("LiteLLM ещё не готов — регистрация моделей отложена до следующего цикла")
        return 0

    existing: dict[tuple[str, str], Any] = {}
    for m in resp.json().get("data", []):
        key = (m.get("model_name"), (m.get("litellm_params") or {}).get("api_base", ""))
        existing[key] = (m.get("model_info") or {}).get("id")

    # Добавление (без перезапуска, через Admin API)
    for name, info in desired_models.items():
        for api_base in info["api_bases"]:
            if (name, api_base) in existing:
                continue
            payload = {
                "model_name": name,
                "litellm_params": {
                    "model": f"openai/{name}",
                    "api_base": api_base,
                    "api_key": "sk-noauth-local",  # локальный vLLM — ключ не нужен
                    "rpm": MODEL_RPM_LIMIT,       # ограничение запросов на модель
                    "timeout": 600,
                },
                "model_info": {"llm_stack_served_by": ",".join(info["served_by"])},
            }
            r = litellm_api("POST", "/model/new", json=payload)
            if r is not None and r.status_code == 200:
                LOG.info("Зарегистрирована модель %s -> %s", name, api_base)
            else:
                LOG.warning("Не удалось зарегистрировать %s: %s", name, r.text if r else "нет связи")

    # Удаление (модель отключена / контейнер остановлен) — горячее, через API.
    # Модели, добавленные через /model/new, хранятся в БД и переживают рестарт,
    # поэтому удалять их нужно именно через /model/delete.
    removed = 0
    for (name, api_base), mid in list(existing.items()):
        if api_base and name in desired_models and api_base in desired_models[name]["api_bases"]:
            continue
        if not api_base:
            continue  # модели из статического конфига (не discovery) не трогаем
        r = litellm_api("POST", "/model/delete", json={"id": mid})
        if r is None or r.status_code == 422:
            # старые версии LiteLLM ждут {"model_info": {"id": ...}}
            r = litellm_api("POST", "/model/delete", json={"model_info": {"id": mid}})
        if r is not None and r.status_code == 200:
            LOG.info("Модель %s (%s) отключена", name, api_base)
            removed += 1
        else:
            LOG.warning(
                "Не удалось отключить модель %s (будет повторено в следующем цикле): %s",
                name, r.text[:120] if r else "нет связи",
            )
    return removed


# ----------------------------------------------------------------------------
# Генерация конфигураций
# ----------------------------------------------------------------------------


def build_litellm_config(reg: dict[str, Any]) -> dict[str, Any]:
    with open(BASE_LITELLM_CONFIG) as f:
        cfg = yaml.safe_load(f) or {}

    model_list = []
    for name, info in sorted(reg.get("models", {}).items()):
        for api_base in info.get("api_bases", []):
            model_list.append(
                {
                    "model_name": name,
                    "litellm_params": {
                        "model": f"openai/{name}",
                        "api_base": api_base,
                        "api_key": "sk-noauth-local",
                        "rpm": MODEL_RPM_LIMIT,
                        "timeout": 600,
                    },
                }
            )

    mcp_servers = {}
    for name, info in sorted(reg.get("mcp", {}).items()):
        entry: dict[str, Any] = {"url": info["url"], "transport": "http"}
        if info.get("allowed_tools"):
            entry["allowed_tools"] = info["allowed_tools"]
        if info.get("description"):
            entry["description"] = info["description"]
        mcp_servers[name] = entry

    override = {}
    if model_list:
        override["model_list"] = model_list
    if mcp_servers:
        override["mcp_servers"] = mcp_servers
    return deep_merge(cfg, override)


_last_mcp_snapshot: dict | None = None


def sync_litellm_config(reg: dict[str, Any], restart_needed: bool = False) -> None:
    """
    Перегенерирует конфиг LiteLLM при изменении реестра.
    Добавление моделей работает без перезапуска (Admin API), поэтому рестарт
    нужен при изменении НАБОРА MCP-серверов или ОТКЛЮЧЕНИИ модели.
    """
    global _last_mcp_snapshot
    cfg = build_litellm_config(reg)
    current_mcp = cfg.get("mcp_servers", {})
    mcp_changed = _last_mcp_snapshot is not None and current_mcp != _last_mcp_snapshot
    _last_mcp_snapshot = current_mcp

    text = yaml.safe_dump(cfg, sort_keys=False, allow_unicode=True)
    if file_hash(LITELLM_CONFIG_FILE) != hashlib.sha256(text.encode()).hexdigest():
        atomic_write(LITELLM_CONFIG_FILE, text)
        LOG.info("Конфиг LiteLLM обновлён (%s)", LITELLM_CONFIG_FILE)

    if mcp_changed or restart_needed:
        restart_litellm()
    else:
        LOG.debug("Конфиг LiteLLM без изменений")


def restart_litellm() -> None:
    try:
        dcli = docker.from_env()
        for c in dcli.containers.list(all=True, filters={"name": LITELLM_CONTAINER_NAME}):
            if c.name.lstrip("/") == LITELLM_CONTAINER_NAME:
                LOG.info("Перезапуск контейнера %s для применения конфига MCP", c.name)
                c.restart(timeout=10)
                return
        LOG.warning("Контейнер %s не найден — не перезапускается", LITELLM_CONTAINER_NAME)
    except docker.errors.DockerException as e:
        LOG.warning("Не удалось перезапустить LiteLLM: %s", e)


def build_opencode_config(reg: dict[str, Any]) -> dict[str, Any]:
    with open(BASE_OPENCODE_CONFIG) as f:
        cfg = json.load(f)

    cfg["provider"]["litellm"]["options"]["apiKey"] = OPENCODE_API_KEY
    cfg["provider"]["litellm"]["models"] = {
        name: {"name": name} for name in sorted(reg.get("models", {}))
    }

    mcp = {}
    for name, info in sorted(reg.get("mcp", {}).items()):
        mcp[name] = {
            "type": "remote",
            # MCP-шлюз LiteLLM: инструменты доступны через единый шлюз
            # ( LiteLLM предоставляет per-server endpoint /mcp/<server> )
            "url": f"{LITELLM_URL}/mcp/{name}",
            "headers": {"x-litellm-api-key": f"Bearer {OPENCODE_API_KEY}"},
            "enabled": True,
        }
    cfg["mcp"] = mcp
    return cfg


def sync_opencode_config(reg: dict[str, Any]) -> None:
    cfg = build_opencode_config(reg)
    text = json.dumps(cfg, indent=2, ensure_ascii=False)
    if file_hash(OPENCODE_CONFIG_FILE) != hashlib.sha256(text.encode()).hexdigest():
        atomic_write(OPENCODE_CONFIG_FILE, text)
        LOG.info("Конфиг OpenCode обновлён (%s)", OPENCODE_CONFIG_FILE)


# ----------------------------------------------------------------------------
# Reconcile
# ----------------------------------------------------------------------------

lock = threading.Lock()
docker_client: docker.DockerClient | None = None


def reconcile(trigger: str = "timer") -> None:
    global docker_client
    if not lock.acquire(blocking=False):
        LOG.debug("reconcile(%s): предыдущий цикл ещё выполняется — пропуск", trigger)
        return
    try:
        if docker_client is None:
            docker_client = docker.from_env()

        services = scan_containers(docker_client)
        inf = [s for s in services if s["role"] == "inference"]
        mcp = [s for s in services if s["role"] == "mcp"]
        models_storage = [s for s in services if s["role"] == "model"]

        wait_ready(inf + mcp)

        # --- построение целевого состояния ---
        reg = load_registry()
        desired_models: dict[str, dict[str, Any]] = {}
        for s in inf:
            if not s["ready"]:
                continue
            api_base = f"http://{s['host']}:{s['port']}/v1"
            for m in s["models"]:
                entry = desired_models.setdefault(m, {"api_bases": [], "served_by": []})
                if api_base not in entry["api_bases"]:
                    entry["api_bases"].append(api_base)
                if s["container"] not in entry["served_by"]:
                    entry["served_by"].append(s["container"])

        desired_mcp = {}
        for s in mcp:
            if not s["ready"]:
                continue
            desired_mcp[s["name"]] = {
                "url": f"http://{s['host']}:{s['port']}/mcp",
                "allowed_tools": s.get("allowed_tools", []),
                "container": s["container"],
            }

        reg["models"] = desired_models
        reg["mcp"] = desired_mcp
        reg["model_storage"] = [s["name"] for s in models_storage]
        save_registry(reg)

        LOG.info(
            "reconcile(%s): инференс=%d (моделей %d), MCP=%d, хранилищ весов=%d",
            trigger, len(inf), sum(len(i["models"]) for i in inf), len(desired_mcp), len(models_storage),
        )

        # --- регистрация/удаление моделей через Admin API (без перезапуска);
        #     вызывается всегда: пустой список = все модели отключены ---
        sync_models(desired_models)

        # --- конфиги: litellm (model_list+mcp) и opencode ---
        sync_litellm_config(reg)
        sync_opencode_config(reg)
    except Exception:
        LOG.exception("Ошибка в цикле reconcile")
    finally:
        lock.release()


# ----------------------------------------------------------------------------
# Слушатель событий Docker + таймер
# ----------------------------------------------------------------------------


def event_loop() -> None:
    while True:
        try:
            for ev in docker_client.events(decode=True, filters={"type": "container"}):
                action = ev.get("Action", "")
                # реагируем на ключевые события жизненного цикла
                if action in ("start", "stop", "die", "restart", "health_status: healthy", "health_status: unhealthy"):
                    threading.Thread(target=reconcile, args=(f"event:{action}",), daemon=True).start()
        except docker.errors.DockerException:
            LOG.warning("Поток событий Docker прервался, переподключение через 5 с")
            time.sleep(5)


def timer_loop() -> None:
    while True:
        time.sleep(RECONCILE_INTERVAL)
        reconcile("timer")


def main() -> None:
    logging.basicConfig(
        level=os.environ.get("LOG_LEVEL", "INFO"),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    LOG.info("discovery запущен: сеть=%s, LiteLLM=%s", DOCKER_NETWORK, LITELLM_URL)

    reconcile("startup")
    threading.Thread(target=timer_loop, daemon=True).start()
    event_loop()


if __name__ == "__main__":
    main()
