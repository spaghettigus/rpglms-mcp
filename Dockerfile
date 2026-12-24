# The server and nothing else: no demo, no tests, no key. Its settings come from where it runs.
FROM python:3.14-slim

COPY --from=ghcr.io/astral-sh/uv:0.14 /uv /usr/local/bin/uv

WORKDIR /app
COPY pyproject.toml uv.lock README.md LICENSE ./
COPY src ./src
RUN uv sync --locked --no-dev --no-editable --compile-bytecode --python /usr/local/bin/python3

USER nobody
ENV PATH="/app/.venv/bin:$PATH" HOST=0.0.0.0
CMD ["python", "-m", "rpglms_mcp"]
