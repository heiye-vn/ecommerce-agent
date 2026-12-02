from typing import Literal

from pydantic import BaseModel, Field

SearchItemKind = Literal["sku", "order", "promotion", "approval", "job"]


class WorkspaceSearchItem(BaseModel):
    kind: SearchItemKind
    id: int
    code: str
    title: str
    subtitle: str
    status: str
    path: str


class WorkspaceSearchResponse(BaseModel):
    query: str
    items: list[WorkspaceSearchItem] = Field(default_factory=list)