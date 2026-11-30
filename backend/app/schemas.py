"""通用接口契约；模块字段由领域服务持有，不再为每个模块复制一份模型类。"""
from __future__ import annotations

from typing import Any, Generic, TypeVar

from pydantic import BaseModel, Field

T = TypeVar("T")


class PageResult(BaseModel, Generic[T]):
    items: list[T]
    total: int
    page: int = 1
    size: int = 20


class ActionResult(BaseModel):
    ok: bool
    message: str
    entry: dict[str, Any] | None = None


class EntryPayload(BaseModel):
    values: dict[str, Any] = Field(default_factory=dict)
    remark: str | None = None


class ActionPayload(BaseModel):
    action: str
    remark: str | None = None
    values: dict[str, Any] = Field(default_factory=dict)


class LineageSearchResult(PageResult[dict]):
    """谱系搜索：带上按工坊区分的师傅与承接资格。"""


class CandidateView(BaseModel):
    application_id: int
    found: bool = True
    application: dict[str, Any] | None = None
    candidates: list[dict[str, Any]] = Field(default_factory=list)
    selected_candidates: list[dict[str, Any]] = Field(default_factory=list)
    same_master_candidates: list[dict[str, Any]] = Field(default_factory=list)
    sole_admission_available: bool = True
    trial_receipt_state: str = "未签"
    message: str = ""


class TrialReview(BaseModel):
    application_id: int
    found: bool = True
    trial_receipt_state: str = "未签"
    trial_receipt_round: str | None = None
    trial_lineage_id: int | None = None
    trial_lineage_no: str = ""
    fulfilled: bool = False
    backup_lineage_id: int | None = None
    backup_can_enroll: bool = False
    backup_reasons: list[str] = Field(default_factory=list)
    sole_admission_available: bool = True


class UpdatePayload(BaseModel):
    values: dict[str, Any] = Field(default_factory=dict)
