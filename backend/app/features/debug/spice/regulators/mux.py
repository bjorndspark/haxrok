"""Probes the vendor model of each mux or load switch before it goes into a
regulator's circuit (plan 008 step 1).

The probe is a short run with a fixed load. A model whose input doesn't
draw its load current (TI's TPS2121) is marked ``wrap``, and ``cut`` adds a
sense source and an F-source that draw the current from the input. A model
that stays off from a ramped input is probed again from a stepped one. When
the probe fails, ``cut`` puts in an ideal switch with the reason.
"""

import asyncio
import re
from collections.abc import Iterable, Sequence

from app.core.logging import get_logger
from app.features.debug.circuit.values import is_ground, named_voltage
from app.features.debug.kicad.design import Design
from app.features.debug.schemas import PowerPart, PowerTree, SpiceModelStatus
from app.features.debug.spice.convert import MODES, ModelFiles, model_files, ngspice_error
from app.features.debug.spice.rc import one_line
from app.features.debug.spice.regulators.cut import _SOURCE_RANK, _mux_pins, _passives, _safe
from app.features.debug.spice.regulators.types import _RAMP, _STEP, _SWITCHING_OPTIONS, Mux, _v
from app.features.debug.spice.runner import ModelRunner, Run

logger = get_logger(__name__)

# A mux's model probe (plan 008 step 1): a fixed load for a short run; its
# model is wrapped when the input draws under ``_WRAP_BELOW`` of the output
# current, averaged over the run's end.
_PROBE_LOAD = 0.1  # A
_PROBE_STOP = 1e-3
_PROBE_AVERAGE = 0.2e-3
_PROBE_UP = 0.5  # the output came up: it draws at least this share of the load
_WRAP_BELOW = 0.1
# ``meas tran iin AVG …`` prints "iin = 1.000e-01 from= … to= …".
_PROBE_MEAS = re.compile(r"^(iin|iout)\s*=\s*(\S+)", re.MULTILINE | re.IGNORECASE)


def _probe_deck(
    design: Design, tree: PowerTree, part: PowerPart, m: ModelFiles, stepped: bool = False
) -> str:
    """The probe deck for mux ``part``'s model (plan 008 step 1): the mux
    alone with its passives, its best-ranked input with a voltage ramped
    to that voltage (``stepped``: held at it from 0 s), and
    ``_PROBE_LOAD`` on its output through ``Vam_out``. It measures the
    input's and output's mean current over the run's last
    ``_PROBE_AVERAGE`` (``iin``, ``iout`` in the log). Raises ValueError
    with why it can't be built."""
    rails = {r.net: r for r in tree.rails}

    def voltage(net: str) -> float | None:
        r = rails.get(net)
        if r is not None and r.min is not None and r.max is not None:
            return (r.min + r.max) / 2
        return named_voltage(net)

    def rank(net: str) -> int:
        source = rails[net].source if net in rails else None
        return _SOURCE_RANK.get(source or "", len(_SOURCE_RANK))

    powered = [(n, v) for n in sorted(part.inputs, key=rank) if (v := voltage(n))]
    if not powered:
        raise ValueError("none of its inputs has a voltage to probe it from")
    net_in, vin = powered[0]
    nodes = {net_in: "vin", part.output: "out"}
    got = _mux_pins(design, part.ref, m, nodes)
    if isinstance(got, str):
        raise ValueError(got)
    pins, nodes = got
    for net in design.nets:
        if is_ground(net):
            nodes[net] = "0"
    leaks = sorted({n for n in nodes.values() if n not in ("0", "vin")})
    t0 = _PROBE_STOP - _PROBE_AVERAGE
    return "\n".join(
        [
            one_line(
                f"{part.ref}'s model probe from {net_in} at {_v(vin)}"
                + (" stepped" if stepped else "")
                + f", {_PROBE_LOAD:g} A"
            ),
            f'.include "{m.name}"',
            _SWITCHING_OPTIONS,
            f"Vsrc src 0 PWL(0 {vin if stepped else 0:g} {_RAMP:g} {vin:g})",
            "Vam_in src vin 0",
            f"X{_safe(part.ref)} {' '.join(pins)} {m.subckt}",
            "Vam_out out lo 0",
            f"Rprobe lo 0 {vin / _PROBE_LOAD:g}",
            *_passives(design, nodes, {part.ref}, 1.0),
            *(f"Rleak_{n} {n} 0 1G" for n in leaks),
            ".control",
            "save v(out) i(vam_in) i(vam_out)",
            f"tran {_STEP:g} {_PROBE_STOP:g} uic",
            f"meas tran iin AVG i(vam_in) from={t0:g} to={_PROBE_STOP:g}",
            f"meas tran iout AVG i(vam_out) from={t0:g} to={_PROBE_STOP:g}",
            "linearize",
            "wrdata out.txt v(out)",
            "quit",
            ".endc",
            ".end",
            "",
        ]
    )


def _down(run: Run | None) -> bool:
    """Whether a probe run finished but its output didn't come up: the
    one failure a stepped probe may get past."""
    got = {k.lower(): v for k, v in _PROBE_MEAS.findall(run.log)} if run else {}
    try:
        return (
            run is not None
            and run.code is not None
            and not (float(got["iout"]) >= _PROBE_UP * _PROBE_LOAD)
        )
    except (KeyError, ValueError):
        return False


def probed(m: ModelFiles, run: Run | None, stepped: bool = False) -> Mux | str:
    """The mux model as its probe run found it: wrapped when its input
    draws under ``_WRAP_BELOW`` of its output current, ``stepped`` as the
    run's input was; or why it stays an ideal switch (the run failed, or
    its output didn't come up)."""
    if run is None:
        return "ngspice isn't installed to probe its model"
    if run.code is None:
        return "its model's probe run timed out"
    got = {k.lower(): v for k, v in _PROBE_MEAS.findall(run.log)}
    try:
        iin, iout = float(got["iin"]), float(got["iout"])
    except (KeyError, ValueError):
        error = ngspice_error(run.log) or f"ngspice exited with {run.code}"
        return f"its model's probe run failed: {error}"
    if not iout >= _PROBE_UP * _PROBE_LOAD:
        return (
            f"its model's output didn't come up in its probe run "
            f"({iout * 1e3:.0f} mA of {_PROBE_LOAD * 1e3:g} mA)"
        )
    share = iin / iout
    return Mux(m, share < _WRAP_BELOW, share, stepped)


async def probe_muxes(
    statuses: Sequence[SpiceModelStatus],
    upload: dict[str, bytes],
    design: Design,
    tree: PowerTree,
    runner: ModelRunner,
) -> dict[str, Mux | str]:
    """Each mux or load switch in ``tree`` with a loading model, probed
    once (``_probe_deck``; the runner's cache keeps the run), and again
    from a stepped input when its output didn't come up from the ramp:
    its ``Mux``, or why it stays an ideal switch on the chains through it."""
    found = {s.ref: s for s in _runnable(statuses)}
    out: dict[str, Mux | str] = {}
    for part in tree.parts:
        s = found.get(part.ref)
        if part.kind != "switch" or s is None or part.ref in out:
            continue
        m = await asyncio.to_thread(model_files, s, upload)
        if not isinstance(m, ModelFiles):
            out[part.ref] = f"its model isn't ready: {m[1]}"
            continue
        try:
            deck = _probe_deck(design, tree, part, m)
        except ValueError as e:
            out[part.ref] = str(e)
            continue
        run = await runner.transient(deck, m.files)
        out[part.ref] = probed(m, run)
        if _down(run):
            # Some models (TI's TPS2121) latch off from a ramped input and
            # start only from a step: the chain's source then steps too.
            deck = _probe_deck(design, tree, part, m, stepped=True)
            got = probed(m, await runner.transient(deck, m.files), stepped=True)
            if isinstance(got, Mux):
                out[part.ref] = got
        logger.info("spice circuits: mux %s probed: %s", part.ref, out[part.ref])
    return out


def _runnable(statuses: Iterable[SpiceModelStatus]) -> list[SpiceModelStatus]:
    return [s for s in statuses if s.loads and s.status in MODES and s.subckt]
