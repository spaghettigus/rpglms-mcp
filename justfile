default: verify

# Format, lint, strict types, tests, both demos and a recorded run of the agent. CI runs this, then builds the image.
verify: install
    uv run ruff format --check .
    uv run ruff check .
    uv run mypy --strict src demo spec study agent tests
    uv run pytest -q
    uv run python -m demo > /dev/null
    uv run python -m demo signin > /dev/null
    uv run python -m agent --play --runs "$(mktemp -d)" < /dev/null > /dev/null || test $? -eq 11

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

# Watch the agent draft a unit, fix it and stop for your yes. It plays a recorded run, so it's free.
demo-agent: install
    uv run python -m agent --play || { code=$?; test $code -eq 10 || test $code -eq 11; }

# Print the table of the agent's measured runs from agent/results.json.
agent-results: install
    uv run python -m agent.report

# Have the agent draft a unit: just agent "a unit on inequalities for Algebra 1". It calls Claude and costs money.
[positional-arguments]
agent *args: install
    uv run python -m agent "$@"

# Take each of the agent's rules out in turn, and see a test fail for it. Takes a minute or two.
break-agent: install
    uv run python -m tests.break_the_agent
