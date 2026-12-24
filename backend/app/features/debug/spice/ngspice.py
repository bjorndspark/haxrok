"""The feature's I/O edge for ngspice: each deck runs in its own temp dir
with ``ngspice -b``. ``Ngspice`` implements the protocols of ``runner.py``.
"""

import asyncio
import tempfile
from pathlib import Path

from app.core.config import settings
from app.core.logging import get_logger
from app.features.debug.spice.runner import Log, Run

logger = get_logger(__name__)


class Ngspice:
    """Writes the deck to a temp dir and runs ``ngspice -b`` there."""

    def __init__(self, binary: str | None = None, timeout_s: float | None = None) -> None:
        self.binary = binary or settings.NGSPICE
        self.timeout_s = timeout_s or settings.NGSPICE_TIMEOUT_S

    async def run(self, netlist: str) -> str | None:
        with tempfile.TemporaryDirectory(prefix="haxrok-spice-") as tmp:
            work = Path(tmp)
            (work / "line.cir").write_text(netlist, "utf-8")
            log = await self._exec(work, "-b", "line.cir")
            data = work / "out.txt"
            if log is None or log.code is None:
                return None
            if log.code != 0 or not data.exists():
                logger.warning("ngspice failed (%s): %s", log.code, log.text.strip()[-1000:])
                return None
            return data.read_text("utf-8")

    async def load(self, netlist: str, files: dict[str, bytes]) -> Log | None:
        """Run ``netlist`` with ``files`` beside it, for a load check: the
        log ngspice wrote and printed. Raises ValueError for a file path
        that leaves the work dir."""
        with tempfile.TemporaryDirectory(prefix="haxrok-spice-") as tmp:
            work = Path(tmp)
            _write(work, files)
            (work / "load.cir").write_text(netlist, "utf-8")
            # ``-o`` writes the log to a file, so a run stopped by the
            # timeout still says how far it got.
            if (log := await self._exec(work, "-b", "-o", "load.log", "load.cir")) is None:
                return None
            kept = work / "load.log"
            text = kept.read_text("utf-8", errors="replace") if kept.exists() else ""
            return Log(log.code, text + log.text)

    async def transient(self, netlist: str, files: dict[str, bytes]) -> Run | None:
        """Run a vendor-model deck with ``files`` beside it. Raises
        ValueError for a file path that leaves the work dir."""
        with tempfile.TemporaryDirectory(prefix="haxrok-spice-") as tmp:
            work = Path(tmp)
            _write(work, files)
            (work / "circuit.cir").write_text(netlist, "utf-8")
            if (log := await self._exec(work, "-b", "-o", "run.log", "circuit.cir")) is None:
                return None
            kept, data = work / "run.log", work / "out.txt"
            text = kept.read_text("utf-8", errors="replace") if kept.exists() else ""
            out = data.read_text("utf-8") if data.exists() else None
            return Run(log.code, out, text + log.text)

    async def version(self) -> str | None:
        """ngspice's version banner (``ngspice -v``), for the run cache's
        key; None if it isn't installed or doesn't say."""
        with tempfile.TemporaryDirectory(prefix="haxrok-spice-") as tmp:
            log = await self._exec(Path(tmp), "-v")
        if log is None or log.code != 0 or not log.text.strip():
            return None
        return log.text.strip()

    async def _exec(self, work: Path, *args: str) -> Log | None:
        """Run ngspice in ``work``: its exit status (None after the timeout)
        and stdout and stderr together; None if it isn't installed."""
        try:
            proc = await asyncio.create_subprocess_exec(
                self.binary,
                *args,
                cwd=work,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.STDOUT,
            )
        except FileNotFoundError:
            logger.info("ngspice isn't installed; skipping the simulation")
            return None
        try:
            out, _ = await asyncio.wait_for(proc.communicate(), self.timeout_s)
        except TimeoutError:
            proc.kill()
            await proc.wait()
            logger.warning("ngspice took longer than %.0f s", self.timeout_s)
            return Log(None, "")
        except asyncio.CancelledError:
            # The client went away mid-run: don't leave ngspice behind.
            proc.kill()
            raise
        return Log(proc.returncode, out.decode("utf-8", errors="replace"))


def _write(work: Path, files: dict[str, bytes]) -> None:
    """Put ``files`` (relative path -> content) in ``work``; ValueError for
    a path that leaves it."""
    for name, data in files.items():
        path = (work / name).resolve()
        if not path.is_relative_to(work.resolve()):
            raise ValueError(f"{name!r} is outside the work dir")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
