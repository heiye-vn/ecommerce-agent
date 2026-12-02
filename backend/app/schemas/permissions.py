from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.models.org import Role


class MemberScopeItem(BaseModel):
    shop_id: int | None = None
    shop_name: str
    role: Role


class OrgMemberItem(BaseModel):
    user_id: int
    username: str
    name: str
    status: str
    primary_role: Role
    role_label: str
    scope_type: Literal["org", "shops"]
    scope_summary: str
    shop_ids: list[int]
    scopes: list[MemberScopeItem]
    capabilities: list[str]
    data_boundary: str
    forbidden_actions: list[str]
    last_audit_id: int | None = None
    last_change_before: str | None = None
    last_change_after: str | None = None


class OrgMemberListResponse(BaseModel):
    organization_id: int
    organization_name: str
    items: list[OrgMemberItem]


class OrgShopOverviewItem(BaseModel):
    id: int
    shop_code: str = ""
    name: str
    platform: str
    timezone: str
    status: str
    member_count: int
    sku_count: int


class OrgShopListResponse(BaseModel):
    organization_id: int
    organization_code: str = ""
    organization_name: str
    organization_status: str = "active"
    items: list[OrgShopOverviewItem]


class OrgMemberCreateRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    username: str = Field(min_length=3, max_length=64, pattern=r"^[A-Za-z0-9._-]+$")
    name: str = Field(min_length=1, max_length=120)
    password: str = Field(min_length=8, max_length=128, repr=False)
    role: Role
    scope_type: Literal["org", "shops"] = "shops"
    shop_ids: list[int] = Field(default_factory=list)


class OrgMemberUpdateRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    name: str | None = Field(default=None, min_length=1, max_length=120)
    status: Literal["active", "disabled"] | None = None
    role: Role | None = None
    scope_type: Literal["org", "shops"] | None = None
    shop_ids: list[int] | None = None
