"""Versioned documents, identifiers and bounds for the local API."""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator

from few_chat2agent.shared.contracts.manifest import MAX_STATE

Identifier = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{32}$")]
LIMIT = MAX_STATE + 1024
ROUTE = "/v1/submissions"
RESULT_ROUTE = "/v1/batches/{batch_id}/executions/{execution_id}/result"
ExecutionId = Annotated[int, Field(gt=0, lt=2**63)]
RESULT_LIMIT = 65536
AttemptId = Annotated[
    str, StringConstraints(pattern=r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")
]


class StrictDocument(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")

    @field_validator("version", mode="before", check_fields=False)
    @classmethod
    def strict_version(cls, value):
        if type(value) is not int:
            raise ValueError("Expected integer version")
        return value


class WireDocument(StrictDocument):
    version: Literal[1] = 1


CATALOG_LIMIT = 4 * 1024 * 1024
CatalogName = Annotated[
    str, StringConstraints(pattern=r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}$")
]


class BannerModel(StrictDocument):
    efforts: list[CatalogName]
    default_effort: CatalogName | None


class BannerDiff(StrictDocument):
    added: list[CatalogName]
    removed: list[CatalogName]
    changed: list[CatalogName]


class BannerCatalog(StrictDocument):
    type: Literal["few-chat2agent.banner-catalog"]
    version: Literal[1]
    backend: str
    client: Annotated[str, StringConstraints(pattern=r"^[ -~]{0,256}$")]
    models: dict[CatalogName, BannerModel] | None
    stale: bool
    diff: BannerDiff | None
    diagnostic: Literal[
        "", "Model catalog refresh unavailable: check the local native cache.\n"
    ]


class Submission(WireDocument):
    id: Identifier
    type: Literal["few-chat2agent.submission"] = "few-chat2agent.submission"
    conversation: Identifier | None
    manifest: dict
    direct: bool = False
    requested_session: str | None = None


class Quiescence(WireDocument):
    version: Literal[1]
    type: Literal["few-chat2agent.quiescence"]
    idle: bool


class SetupStatus(Quiescence):
    revision: str
    fingerprint: Annotated[str, StringConstraints(pattern=r"^[a-f0-9]{64}$")]


class Receipt(WireDocument):
    id: Identifier
    type: Literal["few-chat2agent.submission-receipt"] = (
        "few-chat2agent.submission-receipt"
    )
    state: str
    max_parallel: int


class ReviewReceipt(StrictDocument):
    type: Literal["few-chat2agent.batch-review"]
    version: Literal[1]
    batch_id: Identifier
    reviewed_at: float


class ResultReceipt(StrictDocument):
    type: Literal["few-chat2agent.result-receipt"]
    version: Literal[2]
    batch_id: Identifier
    execution_id: ExecutionId


class Failure(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    type: Literal["few-chat2agent.api-error"]
    version: Literal[1]
    message: str
    exit_code: Literal[2, 3, 75, 76]


class Control(WireDocument):
    state: str
    execution_id: ExecutionId | None = None


class Abort(WireDocument):
    conversation: Identifier
    projects: list[str]


class Recovery(WireDocument):
    conversation: Identifier | None
    retry_failed: bool
    projects: list[str]
    accept_partial: list[str]
    resolved_blocked: list[str]


class Notice(WireDocument):
    manual: bool
    project: str
    label: str
    pid: int | None = None
    session: str | None = None


class Completion(WireDocument):
    manual: bool
    exit_code: Annotated[int, Field(ge=0, le=255)]
    warning: bool = False
    metadata: str | None = None


class Document(BaseModel):
    model_config = ConfigDict(extra="allow", strict=True)
    type: str
    version: int
