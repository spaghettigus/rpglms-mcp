from collections.abc import AsyncIterator

import pytest

from spec.signin.target import Standin, Target, chosen_target


@pytest.fixture
async def target() -> AsyncIterator[Target]:
    async with chosen_target() as chosen:
        yield chosen


@pytest.fixture
def standin(target: Target) -> Standin:
    if target.standin is None:
        pytest.skip("needs the clock or the signing key, which a live server keeps to itself")
    return target.standin
