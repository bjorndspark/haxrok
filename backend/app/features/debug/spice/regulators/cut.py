"""Cuts a regulator's circuit out of the netlist, as deck lines (plan 004
step 6).

The circuit is the regulator's pin nets and the chain from its source
(``chain``, plan 006 step 2), with the passives (R, C, L, D) whose both
ends are on them or on ground. The chain follows the power tree upstream
through muxes, load switches and pass parts to one source: the battery
when one feeds it, else USB, else an input, else an upstream regulator's
rail, each an ideal source at the middle of its range. A mux or load
switch on it goes in as its vendor model when that loads and its probe
(``mux``) comes up; without one, or when the probe fails, it's an ideal
switch with the reason; a fuse or ferrite is a wire. All labelled. A reset
RC on the output to another IC's pin is kept and probed.

Ammeters (zero-volt sources) sit on each switch-node pin (LX, SW, a
buck-boost's L1/L2; plan 006 step 1). A PG pin on its own net is probed.
"""

import re
from collections.abc import Mapping, Sequence

from app.core.logging import get_logger
from app.features.debug.circuit.values import (
    is_ground,
    named_voltage,
    parse_farads,
    parse_henries,
    parse_ohms,
)
from app.features.debug.datasheets.regulator import Ratings
from app.features.debug.kicad.design import Design, Part, is_inductor
from app.features.debug.schemas import (
    PowerPart,
    PowerRail,
    PowerTree,
    RailBudget,
    SimSource,
    SimValue,
    SpiceModelStatus,
    VoltageBasis,
)
from app.features.debug.spice.convert import ModelFiles
from app.features.debug.spice.regulators.types import (
    NOMINAL,
    Chain,
    Corner,
    Mux,
    Origin,
    Switch,
    _Cut,
    _v,
    pages,
)

logger = get_logger(__name__)

# The chain's source, best first (plan 006 step 2); an upstream regulator's
# rail comes after these.
_SOURCE_RANK = {"battery": 0, "usb": 1, "input": 2}
# A capacitor that isn't ceramic (no DC-bias derating): polarized,
# electrolytic or tantalum, by symbol or footprint.
_POLARIZED = re.compile(r"(^|[:_\s])CP($|[_:\s])|polari|elec|tantal", re.IGNORECASE)

# Pin names, normalized to uppercase letters and digits.
_IN_PIN = re.compile(r"P?V?IN\d*|VI")
_OUT_PIN = re.compile(r"V?OUT\d*|VO")
# A switch node: a buck's LX/SW, a buck-boost's L1/L2 (TPS63070).
_SW_PIN = re.compile(r"LX\d*|SW\d*|L\d")
_PG_PIN = re.compile(r"PG|PGOOD|POWERGOOD|PWRGD")
_ENABLE_PIN = re.compile(r"(EN|CE|SHDN|ON|ENABLE)\d*")
_GROUND_PIN = re.compile(r"(A|D|P|S)?GND\d*|VSS\d*|EP|E?PAD|THERMALPAD")
_IC_REF = re.compile(r"(U|IC)\d+", re.IGNORECASE)


def _norm(pin: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", pin.upper())


def _head(ref: str) -> str:
    m = re.match(r"[A-Za-z]+", ref)
    return m.group(0).upper() if m else ""


def _is_ic(ref: str) -> bool:
    return _IC_REF.fullmatch(ref) is not None


def _element(letter: str, ref: str) -> str:
    """A SPICE element name for a board part: its ref when that's already
    one ("R7"), else the ref made safe behind the letter."""
    if re.fullmatch(r"[A-Za-z0-9_]+", ref) and ref.upper().startswith(letter):
        return ref
    return f"{letter}_{re.sub(r'[^A-Za-z0-9_]', '_', ref)}"


def _pins_of(design: Design, ref: str) -> list[tuple[str, str]]:
    """A part's (pin number, net), in netlist order."""
    return [(n.pin, net) for net, nodes in design.nets.items() for n in nodes if n.ref == ref]


def _value(letter: str, value: str) -> float | None:
    if letter == "R":
        return parse_ohms(value)
    if letter == "C":
        return parse_farads(value)
    if letter == "L":
        return parse_henries(value)
    return None


def regulator_of(design: Design, net: str) -> str | None:
    """The regulator feeding ``net``: an IC with an input pin and either an
    output pin (by its symbol's pin name) on ``net`` (an LDO) or a switch
    pin that reaches ``net`` through an inductor (a buck). None for a rail
    from USB, a battery or a connector."""
    nodes = design.nets.get(net, [])
    outputs = [n for n in nodes if _is_ic(n.ref) and _OUT_PIN.fullmatch(_norm(n.function))]
    # A buck's output is the inductor's far end: LX/SW -> L -> the rail.
    for coil in (n for n in nodes if is_inductor(design, n.ref)):
        for _, sw_net in _pins_of(design, coil.ref):
            outputs += [
                n
                for n in design.nets.get(sw_net, [])
                if sw_net != net and _is_ic(n.ref) and _SW_PIN.fullmatch(_norm(n.function))
            ]
    for node in outputs:
        names = (
            _norm(design.pin_name(f"{node.ref}.{pin}")) for pin, _ in _pins_of(design, node.ref)
        )
        if any(_IN_PIN.fullmatch(n) for n in names):
            return node.ref
    return None


def _model_pin(board: dict[str, str], pin: str) -> str:
    """A model pin's normalized name as the board names it: vendor models
    number a function's repeated pins ("VIN_0", "VIN_1") where the symbol
    repeats "VIN", and may put a V before a supply pin the symbol calls
    "OUT" ("VOUT_0" on TI's TPS2121)."""
    name = _norm(pin)
    if name in board:
        return name
    m = re.fullmatch(r"(.+?)_\d+", pin)
    base = _norm(m.group(1)) if m else name
    for alias in (base, base[1:] if base in ("VIN", "VOUT") else ""):
        if alias in board:
            return alias
    return name


def _nets_of(board: dict[str, str], names: Sequence[str], pattern: re.Pattern[str]) -> set[str]:
    """The board nets of the model pins whose names match ``pattern``."""
    return {board[p] for p in names if pattern.fullmatch(p) and p in board}


def chain(tree: PowerTree, net: str) -> Chain | None:
    """The path from ``net`` (a regulator's input) up the power tree to its
    source, through the switches and pass parts that make it: the best
    source by ``_SOURCE_RANK`` (a battery first), then an upstream
    regulator's or charger's rail, the shortest path breaking ties. None
    when the tree doesn't have the net."""
    rails = {r.net: r for r in tree.rails}
    found: list[tuple[int, Chain]] = []

    def walk(nets: tuple[str, ...], parts: tuple[PowerPart, ...]) -> None:
        top = nets[0]
        rail = rails.get(top)
        if rail is None:
            return
        makers = [p for p in tree.parts if p.output == top]
        if (
            rail.source is not None
            or not makers
            or any(p.kind in ("regulator", "charger") for p in makers)
        ):
            kind = rail.source or "rail"
            mid = (
                (rail.min + rail.max) / 2 if rail.min is not None and rail.max is not None else None
            )
            found.append(
                (
                    _SOURCE_RANK.get(kind, len(_SOURCE_RANK)),
                    Chain(nets, parts, kind, mid, rail.min, rail.max),
                )
            )
            return
        for p in makers:
            for up in p.inputs:
                if up not in nets:
                    walk((up, *nets), (p, *parts))

    walk((net,), ())
    if not found:
        return None
    return min(found, key=lambda f: (f[0], len(f[1].nets)))[1]


def _is_wire(design: Design, part: PowerPart) -> bool:
    """Whether a chain's pass part goes in as an ideal wire: a fuse,
    ferrite, slide switch or 0 Ω part, anything but a diode or a resistor
    with a value the passives keep as it is."""
    letter = _head(part.ref)
    if letter == "D":
        return False
    if letter == "R":
        value = parse_ohms(part.value)
        return value is None or value <= 0
    return True


def _supply(corner: Corner) -> str:
    """What drives the chain's top net: "an ideal source", or the bench
    supply, said."""
    if corner.limit is None:
        return "an ideal source"
    return f"a {corner.limit:g} A current-limited supply (assumed)"


def _is_ceramic(design: Design, ref: str) -> bool:
    """Whether capacitor ``ref`` derates with DC bias: not polarized."""
    part = design.parts[ref]
    return not _POLARIZED.search(f"{part.lib_part} {part.footprint}")


def _source_said(tree: PowerTree, c: Chain, vin: float, corner: Corner = NOMINAL) -> str:
    """The chain's source, said: "the battery VBAT at 4.8 V (the review form's)"."""
    net = c.nets[0]
    rail = next(r for r in tree.rails if r.net == net)
    if corner.name in ("min", "max"):
        how = f" (its {corner.name})"
    elif c.kind == "battery" and tree.battery_override:
        how = " (the review form's)"
    elif rail.min is not None and rail.max is not None and rail.min != rail.max:
        how = f" (the middle of {_v(rail.min)}–{_v(rail.max)})"
    elif c.kind == "usb":
        # VBUS is taken as exactly 5 V (power.py's _USB), not its 4.75–5.25 V
        # tolerance, so say it's assumed and that no corner sweeps it.
        how = " (USB's nominal, assumed; no min or max run)"
    else:
        # A single voltage has no range for the min and max corners.
        how = " (one value; no min or max run)"
    what = {
        "battery": "the battery",
        "usb": "USB",
        "input": "the input",
    }.get(c.kind, f"{', '.join(rail.fed_by)}'s output")
    return f"{what} {net} at {_v(vin)}{how}, as {_supply(corner)}"


# What kind of source each of the power tree's voltage bases is.
_BASIS_SOURCE: dict[VoltageBasis, SimSource] = {
    "named": "schematic",
    "calculated": "calculated",
    "fixed": "schematic",
    "datasheet": "datasheet",
    "upstream": "calculated",
    "usb": "assumption",
    "charger": "assumption",
    "default": "assumption",
    "user": "assumption",
    "unknown": "unknown",
}


def _vin_from(rail: PowerRail, corner: Corner) -> Origin:
    """Where the voltage of the chain's source comes from. A voltage the
    power tree inferred is an assumption, whatever it was inferred from."""
    source = "assumption" if rail.inferred else _BASIS_SOURCE[rail.basis]
    where = f"{rail.net}: {rail.note}" if rail.note else rail.net
    if rail.min is not None and rail.max is not None and rail.min != rail.max:
        end = corner.name if corner.name in ("min", "max") else "middle"
        where += f"; the {end} of {_v(rail.min)}–{_v(rail.max)}"
    return source, where


def _load(net: str, budget: RailBudget) -> tuple[SimValue, ...]:
    """The rail's load, then each part's share of it."""
    total = SimValue(
        name=f"Load on {net}",
        value=f"{budget.load_ma:g} mA",
        source="calculated",
        where="the sum of the currents below",
    )
    each = [
        SimValue(
            name=f"{x.ref}'s current",
            value=f"{x.ma:g} mA",
            source="datasheet" if x.note.startswith("datasheet") else "calculated",
            where=f"{x.ref}'s {x.note}".replace("datasheet p.", "datasheet, p. ")
            if x.note.startswith("datasheet")
            else x.note,
        )
        for x in budget.loads
        if x.ma is not None
    ]
    return (total, *each)


def _new_node(nodes: dict[str, str]) -> str:
    """The next free ``n<k>`` deck node."""
    return f"n{sum(1 for v in nodes.values() if v.startswith('n')) + 1}"


def _safe(ref: str) -> str:
    return re.sub(r"[^A-Za-z0-9_]", "_", ref)


def _mux_pins(
    design: Design, ref: str, m: ModelFiles, nodes: dict[str, str]
) -> tuple[list[str], dict[str, str]] | str:
    """A mux model's pins as deck nodes, in the model's order, with
    ``nodes`` plus the mux's other nets; or why a pin can't be wired: a
    model pin the board doesn't have, or an enable another IC drives."""
    board: dict[str, str] = {}
    for pin, on in _pins_of(design, ref):
        board.setdefault(_norm(design.pin_name(f"{ref}.{pin}")), on)
    added = dict(nodes)
    used: list[str] = []
    for p in (_model_pin(board, raw) for raw in m.pins):
        net = board.get(p)
        if net is None:
            if _GROUND_PIN.fullmatch(p):
                used.append("0")
                continue
            return f"its model's pin {p} has no pin of that name on {ref}"
        if is_ground(net):
            added[net] = "0"
        if net not in added:
            others = sorted({n.ref for n in design.nets[net] if n.ref != ref and _is_ic(n.ref)})
            if _ENABLE_PIN.fullmatch(p) and others:
                return f"its {p} is driven by {', '.join(others)}"
            added[net] = _new_node(added)
        used.append(added[net])
    return used, added


def _mux_lines(
    design: Design, ref: str, mux: Mux, a: str, b: str, nodes: dict[str, str], m: ModelFiles
) -> list[str] | str:
    """The chain's mux ``ref`` as its model from node ``a`` to ``b``, its
    other nets added to ``nodes``; with ``mux.wrap``, its output through
    ``Vsense_<ref>`` and an F-source drawing that current from ``a``. Or
    why it stays an ideal switch: its files clash with the regulator's
    model ``m``, or it can't be wired from ``a`` to ``b``."""
    # One deck runs in one dialect: a .spiceinit on either side only must
    # match the other's (none is ngspice's own).
    if mux.m.files.get(".spiceinit") != m.files.get(".spiceinit"):
        return "its model's dialect differs from the regulator's"
    for name, data in mux.m.files.items():
        if name in m.files and m.files[name] != data:
            return f"its model's file {name} differs from the regulator's of that name"
    if mux.m.subckt.lower() == m.subckt.lower():
        return "its model is the regulator's"
    got = _mux_pins(design, ref, mux.m, nodes)
    if isinstance(got, str):
        return got
    pins, added = got
    if a not in pins or b not in pins:
        return "its model's pins don't reach both ends of the chain through it"
    nodes.update(added)
    name = _safe(ref)
    if not mux.wrap:
        return [f"X{name} {' '.join(pins)} {mux.m.subckt}"]
    # The model doesn't draw its output current from its input: its output
    # goes through a sense source, and an F-source draws that current from
    # the chain's input node, so the source above sees the load.
    mx = f"mx_{name.lower()}"
    return [
        f"X{name} {' '.join(mx if p == b else p for p in pins)} {mux.m.subckt}",
        f"Vsense_{name} {mx} {b} 0",
        f"F{name} {a} 0 Vsense_{name} 1",
    ]


def _between(
    design: Design, nodes: dict[str, str], skip: set[str]
) -> list[tuple[Part, list[tuple[str, str]], tuple[str, str]]]:
    """The R, C, L and D (not in ``skip``) with both ends on two of
    ``nodes``: each part, its (pin, net) ends and their deck nodes."""
    found = []
    for part in design.parts.values():
        if _head(part.ref) not in ("R", "C", "L", "D") or part.ref in skip:
            continue
        ends = _pins_of(design, part.ref)
        if len(ends) != 2 or not all(net in nodes for _, net in ends):
            continue
        a, b = (nodes[net] for _, net in ends)
        if a != b:
            found.append((part, ends, (a, b)))
    return found


def _passives(design: Design, nodes: dict[str, str], skip: set[str], derate: float) -> list[str]:
    """The R, C, L and D (not in ``skip``) with both ends on ``nodes``, as
    deck lines; a ceramic C or an L at ``derate`` of its value."""
    lines: list[str] = []
    for part, ends, (a, b) in _between(design, nodes, skip):
        letter = _head(part.ref)
        name = _element(letter, part.ref)
        if letter == "D":
            k, an = _diode_ends(design, part.ref, ends, nodes)
            lines.append(f"{name} {an} {k} hx_d")
            continue
        value = _value(letter, part.value)
        if value is None:
            logger.info(
                "spice circuits: %s's value %r doesn't parse; left out", part.ref, part.value
            )
            continue
        if letter == "L" or (letter == "C" and _is_ceramic(design, part.ref)):
            value *= derate
        lines.append(f"{name} {a} {b} {value:g}")
    if any(ln.startswith("D") for ln in lines):
        lines.append(".model hx_d D")
    return lines


def _cut(
    design: Design,
    ref: str,
    m: ModelFiles,
    status: SpiceModelStatus,
    rate: Ratings,
    tree: PowerTree | None = None,
    corner: Corner = NOMINAL,
    muxes: Mapping[str, Mux | str] | None = None,
) -> _Cut | str | None:
    """The regulator's circuit, or why it can't be simulated; None when the
    model isn't a single-rail regulator's: no input and output pin, or input
    or output pins on more than one net (a driver's IN1/IN2, OUT1/OUT2).
    ``corner`` sets the source's voltage and the C and L derating. A mux on
    the chain goes in as its model when ``muxes`` has its ``Mux``, else as
    an ideal switch, with the reason ``muxes`` or the wiring gives."""
    board: dict[str, str] = {}
    number: dict[str, str] = {}  # normalized pin name -> the board's pin number
    for pin, on in _pins_of(design, ref):
        board.setdefault(_norm(design.pin_name(f"{ref}.{pin}")), on)
        number.setdefault(_norm(design.pin_name(f"{ref}.{pin}")), pin)
    names = [_model_pin(board, p) for p in m.pins]
    pin_in = next((p for p in names if _IN_PIN.fullmatch(p)), None)
    pin_out = next((p for p in names if _OUT_PIN.fullmatch(p)), None)
    if pin_in is None or pin_out is None or pin_in not in board or pin_out not in board:
        logger.info("spice circuits: %s's model %s has no input and output pin", ref, m.subckt)
        return None
    if len(_nets_of(board, names, _IN_PIN)) > 1 or len(_nets_of(board, names, _OUT_PIN)) > 1:
        logger.info(
            "spice circuits: %s's model %s has inputs or outputs on several nets; not a regulator",
            ref,
            m.subckt,
        )
        return None
    net_in, net_out = board[pin_in], board[pin_out]
    vout = named_voltage(net_out)
    if vout is None:
        return f"its output net {net_out} doesn't name a voltage"
    up = chain(tree, net_in) if tree is not None else None
    vin = up.vin if up is not None and up.vin is not None else None
    if vin is not None and up is not None and tree is not None:
        vin_from = _vin_from(next(r for r in tree.rails if r.net == up.nets[0]), corner)
    else:
        up = None  # a source with no voltage: the regulator alone, as before
        named = named_voltage(net_in)
        vin = named or rate.vin
        vin_from = (
            ("schematic", f"the name of the net {net_in}")
            if named
            else ("datasheet", f"{pages(ref, *rate.vin_pages)}: the typical input")
        )
    if vin is None:
        return (
            f"its input net {net_in} doesn't name a voltage and the datasheet gives no "
            "typical input"
        )
    if corner.vin is not None:
        vin = corner.vin
    span = (
        (up.lo, up.hi)
        if up is not None and up.lo is not None and up.hi is not None and up.lo < up.hi
        else None
    )
    if "set by the schematic" in status.reason:
        return "its model needs parameters the schematic sets"
    budget = next((r.budget for r in tree.rails if r.net == net_out), None) if tree else None
    if budget is not None and budget.load_ma > 0:
        current = budget.load_ma / 1e3
        unknown = f", without {', '.join(budget.unknown)}" if budget.unknown else ""
        load_said = f"{net_out}'s budget, {current * 1e3:g} mA{unknown}"
        load = _load(net_out, budget)
        left_out = tuple(budget.unknown)
    elif rate.current is not None:
        current = rate.current
        load_said = f"the rated {current * 1e3:g} mA, no budget for {net_out}"
        left_out = ()  # the rated current is the whole load
        rated = pages(ref, rate.current_page)
        load = (
            SimValue(
                name=f"Load on {net_out}",
                value=f"{current * 1e3:g} mA",
                source="datasheet",
                where=f"{rated}: the rated output current, as the rail's own load isn't known",
            ),
        )
    else:
        return "the datasheet facts give no rated output current and its rail has no budget"
    nodes: dict[str, str] = {net_in: "vin", net_out: "out"}
    chain_lines: list[str] = []
    via: list[str] = []
    handled: set[str] = set()
    mux_files: dict[str, bytes] = {}
    includes: list[str] = []
    stepped = False
    if up is not None:
        for i, link in enumerate(up.nets[:-1]):
            nodes.setdefault(link, f"c{i}")
        for i, step in enumerate(up.parts):
            a, b = nodes[up.nets[i]], nodes[up.nets[i + 1]]
            said = f"{step.ref} ({step.value})" if step.value else step.ref
            why = (muxes or {}).get(step.ref) if step.kind == "switch" else None
            if isinstance(why, Mux) and why.stepped and corner.limit is not None:
                # Behind a current limit its input charges the caps as a ramp
                # again, and such a model stays off (plan 008 step 1).
                why = "its model starts only from a stepped input, and the supply's limit ramps it"
            if isinstance(why, Mux):
                got = _mux_lines(design, step.ref, why, a, b, nodes, m)
                if isinstance(got, list):
                    chain_lines += got
                    mux_files.update(why.m.files)
                    if why.m.name not in includes and why.m.name != m.name:
                        includes.append(why.m.name)
                    said += f" as its vendor model {why.m.subckt}"
                    if why.wrap:
                        said += (
                            ", its load current drawn from its input (the model draws "
                            f"{why.share * 100:.2g} % of it there)"
                        )
                    if why.stepped:
                        stepped = True
                        said += (
                            ", the source stepped on at 0 s (the model doesn't start from a ramp)"
                        )
                    via.append(said)
                    continue
                why = got
            if step.kind == "switch" or (step.kind == "pass" and _is_wire(design, step)):
                # Zero volts: the mux's or fuse's own drop isn't modelled,
                # and i(v_sw_<ref>) is the current through it.
                chain_lines.append(f"{_element('V', 'sw_' + step.ref)} {a} {b} 0")
                handled.add(step.ref)
                kind = "switch" if step.kind == "switch" else "wire"
                said += f" as an ideal {kind}" + (f" ({why})" if why else "")
            via.append(said)
    if up is not None and tree is not None:
        source_said = _source_said(tree, up, vin, corner)
    else:
        what = (
            f"an ideal {_v(vin)} source"
            if corner.limit is None
            else f"a {corner.limit:g} A current-limited {_v(vin)} supply (assumed)"
        )
        source_said = f"{what} on {net_in}" + (
            " (its name)" if named_voltage(net_in) else " (the datasheet's typical input)"
        )
    through = f" through {', '.join(via)}" if via else ""
    derated = f"; ceramic C and L −{(1 - corner.derate) * 100:g} %" if corner.derate != 1 else ""
    setup = f"From {source_said}{through}; load {load_said}{derated}."
    pins_used: list[str] = []
    ammeters: list[str] = []
    switches: list[Switch] = []
    pg = None
    for raw, p in zip(m.pins, names, strict=True):
        net = board.get(p)
        if net is None:
            if _GROUND_PIN.fullmatch(p):
                pins_used.append("0")
                continue
            return f"its model's pin {p} has no pin of that name on {ref}"
        if is_ground(net):
            nodes[net] = "0"
        if net not in nodes:
            nodes[net] = _new_node(nodes)
        on_chain = up is not None and net in up.nets
        if _ENABLE_PIN.fullmatch(p) and nodes[net] not in ("vin", "out", "0") and not on_chain:
            others = sorted({n.ref for n in design.nets[net] if n.ref != ref and _is_ic(n.ref)})
            if others:
                return f"its {p} is driven by {', '.join(others)}"
        node = nodes[net]
        if _SW_PIN.fullmatch(p) and node != "0":
            # The pin through a zero-volt source: i(vam_<x>) is the current
            # from the board's net into the pin.
            name = _norm(raw).lower()
            while any(s.name == name for s in switches):
                name += "x"
            ammeters.append(f"Vam_{name} {node} sw_{name} 0")
            switches.append(Switch(name, f"{ref}.{number[p]} ({p}) on {net}"))
            node = f"sw_{name}"
        elif _PG_PIN.fullmatch(p) and node.startswith("n") and pg is None:
            pg = (node, f"{ref}.{number[p]} ({p})")
        pins_used.append(node)
    for net in design.nets:
        if is_ground(net):
            nodes[net] = "0"
    lines = [
        f"X{_safe(ref)} {' '.join(pins_used)} {m.subckt}",
        *ammeters,
        *chain_lines,
        *_passives(design, nodes, {ref, *handled}, corner.derate),
    ]
    reset = None
    rc = _reset_rc(design, ref, net_out, nodes, corner.derate)
    if rc is not None:
        reset, extra = rc
        lines += extra
    return _Cut(
        vin,
        vout,
        current,
        nodes,
        lines,
        reset,
        tuple(switches),
        pg,
        src=nodes[up.nets[0]] if up is not None else "vin",
        setup=setup,
        source_net=up.nets[0] if up is not None else None,
        span=span,
        files=mux_files,
        includes=tuple(includes),
        stepped=stepped,
        vin_from=vin_from,
        load=load,
        via=tuple(via),
        unknown=left_out,
    )


def _diode_ends(
    design: Design, ref: str, ends: list[tuple[str, str]], nodes: dict[str, str]
) -> tuple[str, str]:
    """(cathode, anode) nodes: by pin name (K, A), else KiCad's pin 1 = K."""
    named = {_norm(design.pin_name(f"{ref}.{pin}")): nodes[net] for pin, net in ends}
    if "K" in named and "A" in named:
        return named["K"], named["A"]
    by_pin = dict(ends)
    k = by_pin.get("1", ends[0][1])
    an = by_pin.get("2", ends[1][1])
    return nodes[k], nodes[an]


def _reset_rc(
    design: Design, ref: str, net_out: str, nodes: dict[str, str], derate: float = 1.0
) -> tuple[str, list[str]] | None:
    """A resistor from the output to another IC's pin with a capacitor to
    ground: (that pin, the two deck lines, on node ``rst``); a ceramic
    capacitor at ``derate`` of its value."""
    for net, members in design.nets.items():
        if net in nodes:
            continue
        ic_pins = [n for n in members if n.ref != ref and _is_ic(n.ref)]
        if not ic_pins:
            continue
        r = c = None
        for n in members:
            other = [x for x in _pins_of(design, n.ref) if x[1] != net]
            if len(_pins_of(design, n.ref)) != 2 or len(other) != 1:
                continue
            letter = _head(n.ref)
            if letter == "R" and other[0][1] == net_out:
                r = (n.ref, parse_ohms(design.parts[n.ref].value))
            elif letter == "C" and is_ground(other[0][1]):
                c = (n.ref, parse_farads(design.parts[n.ref].value))
        if r and c and r[1] and c[1]:
            farads = c[1] * (derate if _is_ceramic(design, c[0]) else 1.0)
            pin = ic_pins[0]
            label = f"{pin.pin_ref}" + (f" ({pin.function})" if pin.function else "")
            return label, [
                f"{_element('R', r[0])} out rst {r[1]:g}",
                f"{_element('C', c[0])} rst 0 {farads:g}",
            ]
    return None
