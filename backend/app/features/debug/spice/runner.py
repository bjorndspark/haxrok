"""What the simulations ask of ngspice: the protocols the service and the
checks take, so tests can fake them, and what a run gives back.
``ngspice.Ngspice`` is the real one.
"""

from dataclasses import dataclass
from typing import Protocol


class SpiceRunner(Protocol):
    async def run(self, netlist: str) -> str | None:
        """The ``wrdata`` output of ``netlist`` (time and value columns), or
        None if the simulation couldn't run."""
        ...


@dataclass(frozen=True)
class Log:
    """What one ngspice run printed. ``code`` is its exit status, None when
    it was stopped for taking too long."""

    code: int | None
    text: str


class SpiceLoader(Protocol):
    async def load(self, netlist: str, files: dict[str, bytes]) -> Log | None:
        """Run ``netlist`` with ``files`` (relative path -> content, such as
        model files and a ``.spiceinit``) beside it; None if ngspice isn't
        installed."""
        ...


class RunnerAndLoader(SpiceRunner, SpiceLoader, Protocol):
    """Runs an RC deck and checks that a model loads."""


@dataclass(frozen=True)
class Run:
    """One vendor-model transient: the ``wrdata`` output (None when there
    is none) and the log, with ngspice's exit status (None when it was
    stopped for taking too long)."""

    code: int | None
    data: str | None
    log: str


class ModelRunner(Protocol):
    async def transient(self, netlist: str, files: dict[str, bytes]) -> Run | None:
        """Run ``netlist`` (it writes ``out.txt``) with ``files`` (model
        files and a ``.spiceinit``) beside it; None if ngspice isn't
        installed."""
        ...
