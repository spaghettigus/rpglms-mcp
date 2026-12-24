"""The one function that sends a request to Claude.

Everything else works with plain JSON: a request goes in and a reply comes out. So a test can
stand in for Claude with a list of replies, and a recording can stand in with a file.
"""

from collections.abc import Callable
from typing import Any, cast

import httpx2
from ed_eval.harness import JsonObject

# The same shape as `ed_eval.harness.Model`, so its recorder can wrap one.
type Ask = Callable[[JsonObject], JsonObject]

MODEL = "claude-opus-5-6"
EFFORT = "medium"
EFFORTS = ("low", "medium", "high", "xhigh", "max")


class ClaudeFailed(Exception):
    """A call that got no reply. Its message is fit to show a person."""


def build_request(
    *,
    model: str,
    effort: str,
    system: str,
    tools: list[JsonObject],
    messages: list[JsonObject],
    max_tokens: int,
) -> JsonObject:
    """Thinking is left at the model's default. Effort is set, because its default isn't `high`
    on every model. `cache_control` asks for the five-minute cache on whatever came before."""
    return {
        "model": model,
        "max_tokens": max_tokens,
        "system": system,
        "tools": cast(Any, tools),
        "messages": cast(Any, messages),
        "output_config": {"effort": effort},
        "cache_control": {"type": "ephemeral"},
    }


def ask_claude() -> Ask:
    """Finds a sign-in the way the `anthropic` package does: a key in the environment, or the
    profile from `ant auth login`. Nothing here falls back to another model when one refuses,
    because a fallback bills at its own price and the cap is worked out for one."""
    import anthropic

    client = anthropic.Anthropic()

    def ask(request: JsonObject) -> JsonObject:
        try:
            # Streamed, so a long draft doesn't run into a timeout. The package puts the reply
            # back together.
            with client.messages.stream(**cast(Any, request)) as stream:
                reply = stream.get_final_message()
        except anthropic.AuthenticationError:
            raise ClaudeFailed(
                "Claude didn't accept the sign-in. Run `ant auth login`, or set ANTHROPIC_API_KEY."
            ) from None
        except anthropic.RateLimitError:
            raise ClaudeFailed(
                "Claude is turning requests away for now. Try again later."
            ) from None
        except anthropic.APIStatusError as error:
            raise ClaudeFailed(
                f"Claude answered with an error (status {error.status_code}): {error.message}"
            ) from None
        except anthropic.APIConnectionError:
            raise ClaudeFailed("Claude couldn't be reached.") from None
        except anthropic.AnthropicError as error:  # No sign-in at all is one of these.
            raise ClaudeFailed(str(error)) from None
        except httpx2.HTTPError as error:  # A reply that broke off partway.
            raise ClaudeFailed(f"Claude's reply broke off ({type(error).__name__}).") from None
        return cast(JsonObject, reply.to_dict(mode="json"))

    return ask
