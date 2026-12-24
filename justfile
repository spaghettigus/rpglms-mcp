default: verify

# Format, lint, strict types, tests, and both demos. CI runs this, then builds the image.
verify: install
    uv run ruff format --check .
    uv run ruff check .
    uv run mypy --strict src demo spec study agent tests
    uv run pytest -q
    uv run python -m demo > /dev/null
    uv run python -m demo signin > /dev/null

install:
    uv sync --quiet --locked --group agent

# Watch an assistant get the format, fail a check, fix the draft and pass. No account or key needed.
demo: install
    uv run python -m demo

# Watch a made-up teacher sign in, over real HTTP, and the assistant use one of their courses.
demo-signin: install
    uv run python -m demo signin

# Leave the demo running so a real assistant can sign in and connect to http://127.0.0.1:8000/mcp.
demo-serve: install
    uv run python -m demo serve

# Attack the sign-in. It aims at the stand-in, or at a live server (spec/signin/target.py says how).
attack: install
    uv run pytest -q spec/signin

# Print the study's table from its recorded results. Makes no model call.
study: install
    uv run python -m study.report
