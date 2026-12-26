"""The debug feature's contract: what the user sends, what the model must
return, what the backend returns after checking it, and the SSE events.

Two layers of output models:

- ``Analysis[Claim]`` is what the model returns. Its JSON schema is sent as a
  strict ``response_format``, so every model here forbids extra fields and has
  no defaults (strict mode requires every property to be present; optional
  values are ``X | None``).
- ``CheckedAnalysis`` is what the UI gets. ``evidence.check`` builds it: each
  claim keeps its evidence label only if every reference resolves against the
  parsed design, otherwise it drops to ``none`` with ``downgraded=True``.

The evidence label says what *kind* of evidence a claim rests on, not that its
conclusion was verified. The UI words it accordingly ("Based on your
schematic", not "Confirmed").
"""

from app.features.debug.schemas.checked import (
    CheckedAnalysis,
    CheckedClaim,
    Diagram,
    DiagramMember,
    DiagramNet,
    DiagramPin,
    Problem,
)
from app.features.debug.schemas.datasheet_facts import (
    AppPart,
    AppPartKind,
    BootLevel,
    DatasheetFacts,
    LimitFact,
    LimitKind,
    PinFact,
    PinRole,
    PinRuleFact,
    PinRuleKind,
    SequenceOrder,
    SequencingFact,
)
from app.features.debug.schemas.events import (
    DatasheetFactsEvent,
    ErrorEvent,
    ProgressEvent,
    ProgressStage,
)
from app.features.debug.schemas.model_output import (
    Analysis,
    BoardRework,
    Cite,
    Claim,
    ConfirmStep,
    Fix,
    GlossaryEntry,
    Hypothesis,
    OpenQuestion,
    Reading,
    ReworkStep,
    SetupChange,
)
from app.features.debug.schemas.power import (
    BackPower,
    OperatingState,
    PowerPart,
    PowerPartKind,
    PowerRail,
    PowerSourceKind,
    PowerTree,
    RailBudget,
    RailLoad,
    VoltageBasis,
)
from app.features.debug.schemas.requests import (
    AskAnswer,
    AskRequest,
    AskTurn,
    MeasurementInput,
    RerunRequest,
    ResultAskRequest,
    SymptomsInput,
)
from app.features.debug.schemas.review_file import (
    FindingKey,
    IssueMark,
    ReviewDiff,
    ReviewFile,
    ReviewFinding,
    Waiver,
    WaiverHit,
)
from app.features.debug.schemas.simulation import (
    SimAnalysis,
    SimCheck,
    SimCircuit,
    SimGrounds,
    SimLevel,
    SimPeak,
    SimRamp,
    SimSource,
    Simulation,
    SimValue,
    SimVerdict,
    TimeUnit,
)
from app.features.debug.schemas.summary import (
    BoardStatus,
    Calculation,
    DatasheetLine,
    DatasheetReadFailure,
    DatasheetStatus,
    DesignSummary,
    DrcEntry,
    ErcEntry,
    IcSummary,
    LayoutFact,
    Measurement,
    PinWarning,
    ReferenceNote,
    SpiceModelStatus,
    Symptom,
    WiringFinding,
    WiringFix,
)
from app.features.debug.schemas.vocabulary import (
    EVIDENCE_CITE_KINDS,
    CiteKind,
    Evidence,
    Language,
    Mode,
    Severity,
)
