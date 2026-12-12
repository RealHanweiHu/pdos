"""Versioned evidence of model certification in a market."""

from typing import Annotated, Literal
from uuid import UUID

from pydantic import AwareDatetime, Field, model_validator

from pdos_next.domain.projects.work.schemas import DTO, VersionRef
from pdos_next.schemas.verification.contracts import SourceRef

OPERATION = "certificate.record"
STATES = ("applied", "granted", "suspended", "expired")
Label = Annotated[str, Field(min_length=1, max_length=200)]


class CertificatePayload(DTO):
    certificate: VersionRef | None = None
    project_id: UUID
    market: Label
    scheme: Label
    certificate_number: Label | None = None
    issuing_body: Label
    valid_from: AwareDatetime | None = None
    valid_until: AwareDatetime | None = None
    configurations: list[VersionRef] = Field(min_length=1, max_length=100)
    reports: list[SourceRef] = Field(max_length=100)
    state: Literal["applied", "granted", "suspended", "expired"]
    confirmation_token: str | None = Field(default=None, min_length=16, max_length=128)

    @model_validator(mode="after")
    def scope_and_dates(self):
        if self.state != "applied" and not (
            self.certificate_number and self.valid_from and self.valid_until and self.reports
        ):
            raise ValueError("已签发的证书须有证书号、有效期和检测报告原件")
        if (self.valid_from is None) != (self.valid_until is None) or (
            self.valid_until and self.valid_until <= self.valid_from
        ):
            raise ValueError("有效期须给出起止时间，结束时间须晚于开始时间")
        if len({ref.id for ref in self.configurations}) != len(self.configurations):
            raise ValueError("覆盖的配置版本不能重复")
        if any(ref.kind != "artifact" for ref in self.reports) or len(
            {ref.id for ref in self.reports}
        ) != len(self.reports):
            raise ValueError("每份检测报告须固定一个原件引用")
        return self
