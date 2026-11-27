from contextlib import ExitStack
from types import SimpleNamespace
from unittest.mock import patch


class NoVNCFakeClock:
    """A monotonic clock that moves only when the monitor sleeps, so its deadline passes only after polls."""

    def __init__(self, now: float) -> None:
        self.now = now
        self.sleeps: list[float] = []

    def monotonic(self) -> float:
        return self.now

    async def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds

    def installed(self) -> ExitStack:
        stack = ExitStack()
        stack.enter_context(
            patch("src.reader.strategies.novnc_strategy.time", new=SimpleNamespace(monotonic=self.monotonic))
        )
        stack.enter_context(patch("src.reader.strategies.novnc_strategy.asyncio.sleep", new=self.sleep))

        return stack
