"""
MCP-сервер «math» — математические вычисления.

Streamable HTTP MCP-сервер: http://<container>:9090/mcp
Автоматически обнаруживается службой discovery (метки llm-stack.* в
docker-compose.yml) и регистрируется в шлюзе LiteLLM.
"""

import math

from mcp.server.fastmcp import FastMCP

mcp = FastMCP(
    name="math",
    host="0.0.0.0",
    port=9090,
    streamable_http_path="/mcp",
)


@mcp.tool()
def calc_add(a: float, b: float) -> float:
    """Сложить два числа."""
    return a + b


@mcp.tool()
def calc_subtract(a: float, b: float) -> float:
    """Вычесть b из a."""
    return a - b


@mcp.tool()
def calc_multiply(a: float, b: float) -> float:
    """Умножить два числа."""
    return a * b


@mcp.tool()
def calc_divide(a: float, b: float) -> float:
    """Разделить a на b."""
    if b == 0:
        raise ValueError("Деление на ноль")
    return a / b


@mcp.tool()
def calc_power(a: float, b: float) -> float:
    """Возвести a в степень b."""
    return a ** b


@mcp.tool()
def calc_sqrt(a: float) -> float:
    """Квадратный корень из a."""
    if a < 0:
        raise ValueError("Отрицательное число")
    return math.sqrt(a)


@mcp.tool()
def calc_factorial(n: int) -> int:
    """Факториал неотрицательного целого n."""
    if n < 0 or n > 500:
        raise ValueError("n должно быть в диапазоне 0..500")
    return math.factorial(n)


@mcp.tool()
def calc_is_prime(n: int) -> bool:
    """Проверить, является ли n простым числом."""
    if n < 2:
        return False
    if n % 2 == 0:
        return n == 2
    for i in range(3, int(math.isqrt(n)) + 1, 2):
        if n % i == 0:
            return False
    return True


if __name__ == "__main__":
    mcp.run(transport="streamable-http")
