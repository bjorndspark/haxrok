"""What the user sends (symptoms, measurements, questions, what-if re-runs), and
the answer to a question."""

from pydantic import BaseModel, Field

from app.features.debug.schemas.checked import CheckedAnalysis
from app.features.debug.schemas.simulation import Simulation
from app.features.debug.schemas.summary import DesignSummary
from app.features.debug.schemas.vocabulary import Language


class SymptomsInput(BaseModel):
    """The bench symptoms as one free-text box. The backend numbers each
    non-empty line as a symptom (s1, s2, …) so hypotheses can cite them, so
    each line should stand on its own ("Fails on battery", not "battery")."""

    text: str = Field(..., min_length=1, max_length=8000)


class MeasurementInput(BaseModel):
    """A value the user entered under a confirm step, sent on re-runs."""

    step_id: str | None = Field(None, max_length=50)
    context: str | None = Field(None, max_length=1000, description="The step's instruction.")
    value: str = Field(..., min_length=1, max_length=500)


class AskTurn(BaseModel):
    """An earlier question about the same simulation and its answer."""

    question: str = Field(max_length=1000)
    answer: str = Field(max_length=8000)


class AskRequest(BaseModel):
    """A question about one simulation. Runs live in the browser, so the
    simulation, its latest what-if re-run if any, and the conversation so
    far come with every question."""

    simulation: Simulation
    what_if: Simulation | None = None
    question: str = Field(min_length=1, max_length=1000)
    history: list[AskTurn] = Field(default_factory=list, max_length=10)
    language: Language = "en"


class RerunRequest(BaseModel):
    """A what-if: an RC simulation re-run with another R and C. Stateless
    like ``AskRequest``: the browser sends the original simulation back,
    and its ``circuit`` rebuilds the deck."""

    simulation: Simulation
    r_ohm: float
    c_farad: float


class ResultAskRequest(BaseModel):
    """A follow-up question about a finished run: the design summary and the
    checked result it produced. Both and the conversation so far come with
    every question, as with ``AskRequest``; ``run_id`` only names the record
    the turn is appended to, so a deleted record never fails a follow-up."""

    summary: DesignSummary
    result: CheckedAnalysis
    question: str = Field(min_length=1, max_length=1000)
    history: list[AskTurn] = Field(default_factory=list, max_length=10)
    language: Language = "en"
    run_id: str = Field(
        default="",
        max_length=40,
        description="The run's id from its summary: the question and answer are appended "
        "to its record. Empty, unknown or deleted: nothing is recorded.",
    )


class AskAnswer(BaseModel):
    answer: str
