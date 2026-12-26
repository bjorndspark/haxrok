"""What a vendor-model run stands on, for its report (``spice.report``): each
value with where it comes from, and what the run leaves out.

The values are the ones ``cut`` and ``decks`` put in the deck and the limits;
nothing is worked out again here but the wording.
"""

from collections.abc import Sequence

from app.features.debug.circuit.values import format_seconds
from app.features.debug.datasheets.regulator import Ratings
from app.features.debug.kicad.design import Design
from app.features.debug.schemas import SimAnalysis, SimGrounds, SimValue, SpiceModelStatus
from app.features.debug.spice.regulators.cut import _between, _element, _head
from app.features.debug.spice.regulators.types import (
    _RAMP,
    Corner,
    Limits,
    Supply,
    _Cut,
    _v,
    pages,
)

_PASSIVES = ("R", "C", "L", "D")


def grounds(
    design: Design,
    status: SpiceModelStatus,
    cut: _Cut,
    rate: Ratings,
    corner: Corner,
    analysis: SimAnalysis,
    limits: Limits,
    supply: Supply,
    timing: Sequence[SimValue],
    deck: str,
) -> SimGrounds:
    """The grounds of ``status.ref``'s run at ``corner``. ``timing`` is what
    the analysis itself sets: the run's length, the load step, the sweep."""
    ref = status.ref
    net_out = next(net for net, node in cut.nodes.items() if node == "out")
    parts, left_out = _parts(design, ref, cut)
    values = [
        SimValue(
            name="Source voltage",
            value=_v(cut.vin),
            source=cut.vin_from[0],
            where=cut.vin_from[1],
        ),
        SimValue(
            name="Source's rise",
            value=f"stepped on at 0 s, {_v(cut.vin)}"
            if cut.stepped
            else f"0 to {_v(cut.vin)} in {format_seconds(_RAMP)}",
            source="assumption",
            where="the mux's model doesn't start from a ramp" if cut.stepped else "a fixed ramp",
        ),
    ]
    if corner.limit is not None:
        values.append(
            SimValue(
                name="Source's current limit",
                value=f"{corner.limit:g} A",
                source="assumption",
                where="a bench supply's setting (`BENCH_CURRENT_LIMIT_A`)",
            )
        )
    values += [
        SimValue(
            name="On the way from the source", value=said, source="schematic", where="the netlist"
        )
        for said in cut.via
    ]
    values.append(
        SimValue(
            name="Output voltage",
            value=_v(cut.vout),
            source="schematic",
            where=f"the name of the net {net_out}",
        )
    )
    accuracy = f"{_v(limits.lo)}–{_v(limits.hi)} (±{rate.accuracy * 100:g} %)"
    values.append(
        SimValue(
            name="Output's band",
            value=accuracy,
            source="datasheet" if rate.accuracy_cited else "assumption",
            where=pages(ref, rate.accuracy_page)
            if rate.accuracy_cited
            else f"no accuracy among {ref}'s datasheet facts",
        )
    )
    if analysis == "startup":
        values.append(_limit("Ceiling for the output", supply.over, supply.over_from))
        values.append(_limit("Load switches on at", supply.droop, supply.droop_from))
    elif analysis == "load_step":
        values.append(_limit("Floor for the output", supply.droop, supply.droop_from))
    if cut.switches:
        cited = rate.switch_limit is not None
        values.append(
            SimValue(
                name="Switch current limit",
                value=f"{limits.switch_limit:g} A",
                source="datasheet" if cited else "assumption",
                where=pages(ref, rate.switch_page) if cited else limits.switch_label,
            )
        )
    values += [*cut.load, *timing, *parts]
    return SimGrounds(
        why=f"{ref}'s SPICE model loads in ngspice, and its pins are a regulator's: "
        f"one input net and one output net, {net_out}.",
        corner=_corner(corner),
        model=_model(status),
        plotted=f"{ref}'s output, {net_out}",
        deck=deck,
        values=values,
        unmodelled=_unmodelled(cut, corner, left_out),
    )


def _limit(name: str, volts: float, origin: tuple[str, str]) -> SimValue:
    return SimValue.model_validate(
        {"name": name, "value": _v(volts), "source": origin[0], "where": origin[1]}
    )


def _corner(corner: Corner) -> str:
    if corner.limit is not None:
        return f"{corner.name}: the source's nominal voltage, behind a current limit"
    derated = (
        f", ceramic capacitors and inductors at {corner.derate * 100:g} % of their value"
        if corner.derate != 1
        else ""
    )
    return f"{corner.name}: the source's {corner.name} voltage{derated}"


def _model(status: SpiceModelStatus) -> str:
    origin = (
        "from the project's files"
        if status.source == "upload"
        else f"downloaded from {status.url}"
        if status.url
        else "source not known"
    )
    note = f" ({status.reason})" if status.reason else ""
    return f"{status.subckt} in {status.file}, {origin}{note}"


def _parts(design: Design, ref: str, cut: _Cut) -> tuple[list[SimValue], list[str]]:
    """The passives in the deck, each with the value the deck has, and the
    refs of those on the same nets that the deck leaves out."""
    named = {
        _element(_head(p.ref), p.ref): p for p in design.parts.values() if _head(p.ref) in _PASSIVES
    }
    values: list[SimValue] = []
    names = {line.split()[0] for line in cut.lines}
    for line in cut.lines:
        name, *_, last = line.split()
        if (part := named.get(name)) is None:
            continue
        if last == "hx_d":
            # The deck has ngspice's own diode, whatever the part is.
            values.append(
                SimValue(
                    name=part.ref,
                    value="ngspice's default diode",
                    source="assumption",
                    where=f"in place of {part.value}",
                )
            )
        else:
            values.append(
                SimValue(
                    name=part.ref,
                    value=f"{part.value} ({last} in the deck)",
                    source="schematic",
                    where=part.ref,
                )
            )
    left_out = [
        f"{part.ref} ({part.value})"
        for part, _, _ in _between(design, cut.nodes, {ref})
        if not {_element(_head(part.ref), part.ref), _element("V", f"sw_{part.ref}")} & names
    ]
    return values, left_out


def _unmodelled(cut: _Cut, corner: Corner, left_out: Sequence[str]) -> list[str]:
    said = [
        "The vendor's model is taken as right: nothing compares it with the datasheet "
        "or with a real part.",
        "The ICs on the output are one plain load. Their own current peaks, and what they do "
        "while the rail rises, aren't simulated.",
        "Resistors, capacitors and inductors are ideal: no ESR, no saturation. Traces and "
        "planes have no resistance or inductance.",
        "The run is at ngspice's default temperature, 27 °C.",
    ]
    if corner.derate == 1:
        said.append("Ceramic capacitors keep their full value: no loss from DC bias.")
    said += [f"{x}: its own voltage drop isn't simulated." for x in cut.via if " as an ideal " in x]
    if cut.unknown:
        said.append(f"The load leaves out {', '.join(cut.unknown)}: no supply current is known.")
    if left_out:
        said.append(f"Not in the deck, because the value couldn't be read: {', '.join(left_out)}.")
    return said
