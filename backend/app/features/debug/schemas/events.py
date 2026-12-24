"""The SSE events after the design summary.

Order: design_summary, then any number of progress and simulation events
(simulations run in parallel with the model) and, when a datasheet was found,
one datasheet_facts once they're read; then exactly one terminal event,
result or error, sent once those simulations are done; then the vendor-model
simulation events, each as it finishes. Parsing and ERC run before the
stream opens, so their failures come back as an ordinary error response
instead.
"""

from typing import Literal

from pydantic import BaseModel, Field

from app.features.debug.schemas.power import PowerTree
from app.features.debug.schemas.summary import (
    Calculation,
    DatasheetLine,
    DatasheetReadFailure,
    LayoutFact,
    WiringFinding,
)

ProgressStage = Literal["pin_lookup", "reasoning", "structuring", "checking"]


class ProgressEvent(BaseModel):
    stage: ProgressStage
    message: str


class ErrorEvent(BaseModel):
    message: str


class DatasheetFactsEvent(BaseModel):
    """What the found datasheets said, sent before the review: the facts and
    deviations claims cite, and the ICs whose read failed."""

    datasheet_facts: list[DatasheetLine]
    deviations: list[DatasheetLine]
    datasheet_failures: list[DatasheetReadFailure]
    power: PowerTree | None = Field(
        default=None, description="The power tree again, with the datasheets' voltages."
    )
    wiring: list[WiringFinding] = Field(
        description="The verified wiring findings again, rechecked with the datasheets' "
        "pin roles and typical-application parts; they replace the summary's."
    )
    calculations: list[Calculation] = Field(
        description="The calculations again, with each IC pin's rail checked against its "
        "datasheet limits (kind pin_voltage), microcontroller pins against their "
        "datasheet's pin rules (kind mcu_pin), capacitors and resistors against their "
        "ratings (kind part_rating), supplies' power-up order against the datasheet's "
        "(kind rail_order) and connector lines with no ESD part (kind connector_esd); they "
        "replace the summary's."
    )
    layout: list[LayoutFact] = Field(
        default_factory=list,
        description="The layout facts again, with track widths judged against the rails' "
        "current budgets; they replace the summary's.",
    )
