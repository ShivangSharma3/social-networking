from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

Version = Annotated[int, Field(strict=True, ge=1, le=2147483647)]


class Removal(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version: Version
    reason: Annotated[
        str,
        StringConstraints(
            strip_whitespace=True, min_length=1, max_length=500, pattern=r"^[^\x00]+$"
        ),
    ]


class PictureStatus(BaseModel):
    model_config = ConfigDict(extra="forbid")
    has_picture: bool
    version: Version
