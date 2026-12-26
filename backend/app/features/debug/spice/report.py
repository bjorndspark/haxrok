"""One simulation's report, as Markdown: what it checks, what it stands on,
what it measured and what it doesn't show, so a person can judge the result.

Every report has the same headings, in the same order. The numbers and their
sources come from ``Simulation.grounds``; a value whose source isn't known
says so. Text from the project, such as a net's name, goes in through
``_plain`` or ``_cell``, so it can't add a line or a table column.
"""

from collections.abc import Sequence

from app.features.debug.schemas import SimAnalysis, SimGrounds, Simulation, SimValue, SimVerdict
from app.features.debug.spice.rc import one_line

HEADINGS = (
    "Question",
    "Circuit and values",
    "Conditions",
    "Waveform",
    "Verdict",
    "What this doesn't show",
)

_QUESTIONS: dict[SimAnalysis, str] = {
    "startup": "When the power comes on, does {ref}'s output settle in its band, without rising "
    "above what the ICs on it can take, and without a current peak above the switch limit?",
    "load_step": "When the load jumps, does {ref}'s output stay above what the ICs on it need, "
    "and come back into its band?",
    "dropout": "How far can {ref}'s input fall before its output leaves its band?",
}
_SOURCES = {
    "schematic": "Schematic",
    "datasheet": "Datasheet",
    "calculated": "Calculated",
    "assumption": "Assumption",
    "unknown": "Not known",
}
_WITHIN = {True: "yes", False: "**no**", None: "not checked"}
_VERDICTS: dict[SimVerdict, str] = {
    "passed": "Passed: every checked value is within its limit.",
    "flagged": "Flagged: at least one value is outside its limit.",
}


def report(sim: Simulation) -> str:
    """The Markdown report of ``sim``. Its waveform, when it has samples, is
    ``<sim id>.svg`` beside the report."""
    grounds = sim.grounds
    no_run = f"Not available: {_plain(sim.text)}"
    if grounds is None:
        nothing = "Nothing was set up, because the simulation wasn't run."
        bodies = [_question(sim), nothing, nothing, no_run, _verdict(sim), nothing]
    else:
        bodies = [
            f"{_question(sim)}\n\nWhy this circuit: {_plain(grounds.why)}",
            _values(grounds),
            _conditions(sim, grounds),
            f"![{_plain(grounds.plotted)}]({sim.id}.svg)\n\nThe voltage of "
            f"{_plain(grounds.plotted)}, with each limit as a line."
            if sim.t
            else no_run,
            _verdict(sim),
            _unmodelled(grounds),
        ]
    sections = [f"## {name}\n\n{body}" for name, body in zip(HEADINGS, bodies, strict=True)]
    return "\n\n".join([f"# {sim.id}: {_plain(sim.title)}", *sections]) + "\n"


def _plain(text: str) -> str:
    """``text`` on one line, with nothing in it that Markdown reads as HTML."""
    return one_line(text).replace("&", "&amp;").replace("<", "&lt;")


def _cell(text: str) -> str:
    return _plain(text).replace("\\", "\\\\").replace("|", "\\|")


def _table(head: tuple[str, ...], rows: Sequence[tuple[str, ...]]) -> str:
    lines = [head, ("---",) * len(head), *(tuple(_cell(c) for c in row) for row in rows)]
    return "\n".join(f"| {' | '.join(line)} |" for line in lines)


def _question(sim: Simulation) -> str:
    if sim.analysis is not None:
        return _QUESTIONS[sim.analysis].format(ref=_plain(sim.ref or "the regulator"))
    if sim.ref is not None:
        return f"Does {_plain(sim.ref)}'s output come up and stay within its limits?"
    if sim.circuit is not None and sim.circuit.kind == "i2c":
        return "How does the I²C line rise through its pull-up, and how high does it go?"
    if sim.circuit is not None and sim.circuit.ramp is not None and sim.circuit.ramp.t_s:
        return "Does the enable or reset pin release only after its rail is in band?"
    return "How does the pin's voltage rise through its resistor and capacitor?"


def _values(grounds: SimGrounds) -> str:
    def source(v: SimValue) -> str:
        return f"{_SOURCES[v.source]}: {v.where}" if v.where else _SOURCES[v.source]

    return _table(
        ("Value", "Used", "Source"), [(v.name, v.value, source(v)) for v in grounds.values]
    )


def _conditions(sim: Simulation, grounds: SimGrounds) -> str:
    tran = next((ln for ln in grounds.deck.splitlines() if ln.startswith("tran ")), "")
    what = {"startup": "start-up", "load_step": "load step", "dropout": "dropout"}
    analysis = what[sim.analysis] if sim.analysis is not None else "rise from 0 V"
    # Deck lines come from ``one_line`` text, and none starts with a fence.
    return "\n".join(
        [
            f"- Analysis: {analysis}, a transient (`{tran}`)",
            f"- Corner: {_plain(grounds.corner)}",
            f"- Model: {_plain(grounds.model)}",
            "",
            "The deck:",
            "",
            "```spice",
            grounds.deck.rstrip("\n"),
            "```",
        ]
    )


def _verdict(sim: Simulation) -> str:
    checks = sim.grounds.checks if sim.grounds is not None else []
    if not sim.t:
        name = (sim.verdict or "failed").replace("_", " ")
        return f"{name.capitalize()}, so nothing was measured: {_plain(sim.text)}"
    if sim.verdict is not None:
        head = _VERDICTS[sim.verdict]
    elif any(c.within is False for c in checks):
        head = "No verdict is given for this kind of simulation, but a value is outside its limit."
    else:
        head = "No verdict: this simulation shows how the circuit behaves, and judges nothing."
    rows = [(c.name, c.measured, c.limit or "none", _WITHIN[c.within]) for c in checks]
    table = _table(("Measured", "Value", "Limit", "Within"), rows)
    return f"{head}\n\n{table}\n\n{_plain(sim.text)}"


def _unmodelled(grounds: SimGrounds) -> str:
    guessed = [
        f"{v.name}, {v.value}: {'its source is not known' if v.source == 'unknown' else v.where}."
        for v in grounds.values
        if v.source in ("assumption", "unknown")
    ]
    lines = [f"- {_plain(x)}" for x in grounds.unmodelled]
    if guessed:
        lines += ["", "The result rests on these assumptions:", ""]
        lines += [f"- {_plain(x)}" for x in guessed]
    return "\n".join(lines)
