from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator

from procurement.domain.types import Policy
from procurement.service.ports import ApprovalCommand, Calculation

Key = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=96, pattern=r"^[\w.:-]+$")
]
Note = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)]


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, str_strip_whitespace=True)


class Version(Input):
    request_id: Key
    revision: int = Field(gt=0, strict=True)


class CalculateInput(Version):
    policy: Policy
    key: Key

    @field_validator("policy", mode="before")
    @classmethod
    def policy_types(cls, value):
        if isinstance(value, dict) and (
            ("tolerance" in value and type(value["tolerance"]) is not int)
            or ("split" in value and type(value["split"]) is not bool)
            or ("seconds" in value and type(value["seconds"]) not in (int, float))
        ):
            raise ValueError("Проверьте типы допуска, дробления и времени")
        return value

    def command(self) -> Calculation:
        return Calculation(self.request_id, self.revision, self.policy, self.key)


class ApprovalInput(Version):
    scenario: Key
    comment: Note
    approve: bool = Field(strict=True)

    def command(self) -> ApprovalCommand:
        return ApprovalCommand(
            self.request_id, self.revision, self.scenario, self.comment, self.approve
        )
