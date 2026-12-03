"""
MCP-сервер «files» — работа с файлами в изолированной песочнице /data.

Streamable HTTP MCP-сервер: http://<container>:9091/mcp
Все операции строго внутри /data (общий volume `workspace`) — доступ
вне песочницы невозможен. Обнаруживается discovery и регистрируется
в шлюзе LiteLLM автоматически.
"""

import os
import shutil

from mcp.server.fastmcp import FastMCP

mcp = FastMCP(
    name="files",
    host="0.0.0.0",
    port=9091,
    streamable_http_path="/mcp",
)

ROOT = "/data"
os.makedirs(ROOT, exist_ok=True)


def _safe_path(rel_path: str) -> str:
    """Запрещает выход за пределы песочницы /data."""
    p = os.path.realpath(os.path.join(ROOT, rel_path.lstrip("/")))
    if not (p == ROOT or p.startswith(ROOT + os.sep)):
        raise ValueError(f"Путь вне песочницы запрещён: {rel_path}")
    return p


@mcp.tool()
def list_dir(path: str = ".") -> list[str]:
    """Список файлов и папок в песочнице (/data)."""
    p = _safe_path(path)
    return sorted(os.listdir(p))


@mcp.tool()
def read_file(path: str) -> str:
    """Прочитать текстовый файл из песочницы."""
    p = _safe_path(path)
    with open(p, encoding="utf-8", errors="replace") as f:
        return f.read(1_000_000)


@mcp.tool()
def write_file(path: str, content: str) -> str:
    """Создать/перезаписать текстовый файл в песочнице."""
    p = _safe_path(path)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w", encoding="utf-8") as f:
        f.write(content)
    return f"OK: записано {len(content)} символов в {path}"


@mcp.tool()
def append_file(path: str, content: str) -> str:
    """Дописать текст в конец файла."""
    p = _safe_path(path)
    with open(p, "a", encoding="utf-8") as f:
        f.write(content)
    return "OK"


@mcp.tool()
def delete_file(path: str) -> str:
    """Удалить файл или пустую папку в песочнице."""
    p = _safe_path(path)
    if os.path.isdir(p):
        os.rmdir(p)
    else:
        os.remove(p)
    return "OK"


@mcp.tool()
def make_dir(path: str) -> str:
    """Создать папку в песочнице."""
    os.makedirs(_safe_path(path), exist_ok=True)
    return "OK"


@mcp.tool()
def copy_file(src: str, dst: str) -> str:
    """Скопировать файл внутри песочницы."""
    shutil.copy(_safe_path(src), _safe_path(dst))
    return "OK"


@mcp.tool()
def move_file(src: str, dst: str) -> str:
    """Переместить файл внутри песочницы."""
    shutil.move(_safe_path(src), _safe_path(dst))
    return "OK"


@mcp.tool()
def file_info(path: str) -> dict:
    """Размер и время изменения файла."""
    st = os.stat(_safe_path(path))
    return {"size": st.st_size, "modified": st.st_mtime}


if __name__ == "__main__":
    mcp.run(transport="streamable-http")
