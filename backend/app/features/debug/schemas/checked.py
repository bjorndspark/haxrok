"""The analysis after ``evidence.check``, with its problems and wiring diagrams."""

from pydantic import BaseModel, Field

from app.features.debug.schemas.model_output import Analysis, Claim
from app.features.debug.schemas.vocabulary import Evidence


class CheckedClaim(Claim):
    """A claim after ``evidence.check``. When ``downgraded`` is true,
    ``evidence`` is ``none`` and ``claimed_evidence`` holds the model's label."""

    downgraded: bool = False
    claimed_evidence: Evidence | None = None
    reason: str | None = Field(None, description="Why it was downgraded, for the UI.")


class Problem(BaseModel):
    """A reference the checker removed or couldn't resolve outside a claim,
    e.g. an unknown symptom id in ``explains``. ``where`` is a hypothesis or
    confirm-step id, so the UI can show it in place. ``rework`` is the index
    of a rework step in the hypothesis's fix whose board link was removed."""

    where: str
    message: str
    rework: int | None = None


class DiagramPin(BaseModel):
    pin: str = Field(description="REF.PIN of the diagram's IC.")
    name: str = Field(description="The pin's name in the netlist, e.g. L2.")
    net: str
    flagged: bool = Field(
        description="A check proved this pin wired against its datasheet function."
    )


class DiagramMember(BaseModel):
    """Another part's pin on a net: an IC pin or an inductor."""

    pin: str
    name: str
    inductor: bool


class DiagramNet(BaseModel):
    name: str
    members: list[DiagramMember]
    more: int = Field(description="Other pins on the net that aren't listed.")


class Diagram(BaseModel):
    """A hypothesis's IC, its cited pins and the nets they are on, from the
    netlist (``diagram.build``). The UI draws it."""

    ic: str
    value: str
    pins: list[DiagramPin]
    nets: list[DiagramNet]


class CheckedAnalysis(Analysis[CheckedClaim]):
    problems: list[Problem] = []
    diagrams: dict[str, Diagram] = Field(
        {}, description="Hypothesis id -> its wiring diagram, for those citing an IC pin."
    )
