"""Common constraints for the issue document."""

import re
from datetime import date
from typing import Annotated

from pydantic import (
    AwareDatetime,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    StrictFloat,
    StrictInt,
)

type Key = Annotated[str, Field(pattern=r"^[a-z0-9]+(?:[-_][a-z0-9]+)*$")]
type Text = Annotated[str, Field(pattern=r"\S")]
type Number = StrictInt | StrictFloat


def _calendar_value(value: object) -> object:
    # Pydantic also accepts Unix timestamps, which lose the supplied local offset.
    if isinstance(value, date) or isinstance(value, str) and re.match(r"^\d{4}-\d\d-\d\d", value):
        return value
    raise ValueError("expected an ISO calendar date or datetime")


type Day = Annotated[date, BeforeValidator(_calendar_value)]
type Instant = Annotated[AwareDatetime, BeforeValidator(_calendar_value)]


class Content(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, hide_input_in_errors=True)
