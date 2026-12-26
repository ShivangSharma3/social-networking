from uuid import UUID

from pydantic import BaseModel


class AccountView(BaseModel):
    """Only these fields may leave the API."""

    id: UUID
    status: str
