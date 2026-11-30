"""入门接收接口：谱系搜索、候选筛选与试学状态复核。

这些接口都是只读的，按需计算“此刻”能否承接，不依赖前端缓存的旧检索结果。
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Query

from app.schemas import CandidateView, LineageSearchResult, TrialReview
from app.services.admission import (
    enrich_lineage,
    evaluate_lineage,
    lineage_master,
    round_of,
    workshops_by_id,
)
from app.services.lineage import LineageService
from app.store import store

router = APIRouter(prefix="/api/admission", tags=["入门接收"])
_lineage_service = LineageService()


def _lineage_table() -> dict[int, dict[str, Any]]:
    return {int(row["id"]): row for row in store.rows("lineage")}


def _application(application_id: int) -> dict[str, Any] | None:
    return store.find("apprentice", application_id)


@router.get("/lineage-search", response_model=LineageSearchResult)
def search_lineages(
    workshop: str | None = Query(default=None, description="按工坊名称模糊查找"),
    workshop_id: int | None = Query(default=None),
    registration_no: str | None = Query(default=None, description="完整登记编号，整值匹配"),
    application_id: int | None = Query(default=None, description="结合某笔入门申请判断可认领性"),
    page: int = Query(default=1, ge=1),
    size: int = Query(default=200, ge=1, le=500),
) -> LineageSearchResult:
    application = _application(application_id) if application_id else None
    # 用服务层的检索保证“工坊 + 完整登记编号”口径与资源列表一致。
    filters: dict[str, str] = {}
    if workshop_id is not None:
        filters["workshop_id"] = str(workshop_id)
    if workshop:
        filters["工坊名称"] = workshop
    if registration_no:
        filters["登记编号"] = registration_no
    rows, _ = _lineage_service.list_entries(
        filters=filters, keyword=None, status=None, page=1, size=1_000_000)
    total = len(rows)
    start = (page - 1) * size
    page_rows = rows[start:start + size]
    lineages = _lineage_table()
    workshops = workshops_by_id()
    applications = store.rows("apprentice")
    items = [
        enrich_lineage(
            row, application,
            lineages=lineages, workshops=workshops, applications=applications,
        )
        for row in page_rows
    ]
    return LineageSearchResult(items=items, total=total, page=page, size=size)


def _candidate(row: dict[str, Any], application: dict[str, Any],
               lineages: dict[int, dict[str, Any]],
               workshops: dict[int, dict[str, Any]]) -> dict[str, Any]:
    verdict = evaluate_lineage(
        row, application, lineages=lineages, workshops=workshops,
        applications=store.rows("apprentice"),
    )
    role = "首选" if int(row["id"]) == int(application.get("lineage_id") or 0) else (
        "备选" if int(row["id"]) == int(application.get("backup_lineage_id") or 0) else "同名校验"
    )
    return {
        "lineage_id": int(row["id"]),
        "登记编号": row.get("登记编号", ""),
        "师承关系": row.get("师承关系", ""),
        "师傅": verdict["master"],
        "工坊_id": verdict["workshop_id"],
        "工坊名称": verdict["workshop_name"],
        "角色": role,
        "可承接": verdict["eligible"],
        "可认领": verdict["claimable"],
        "剩余名额": verdict["remaining_capacity"],
        "不可承接原因": verdict["hard_reasons"],
        "冲突提示": verdict["conflicts"],
        "凭据摘要": verdict["credential_digest"],
    }


@router.get("/applications/{application_id}/candidates", response_model=CandidateView)
def application_candidates(application_id: int) -> CandidateView:
    application = _application(application_id)
    if application is None:
        return CandidateView(application_id=application_id, found=False, candidates=[])

    lineages = _lineage_table()
    workshops = workshops_by_id()
    chosen: set[int] = set()
    for field in ("lineage_id", "backup_lineage_id", "accepted_lineage_id"):
        value = application.get(field)
        if value not in (None, ""):
            chosen.add(int(value))
    # 候选 = 申请人选择的谱系 + 其它工坊的同名师傅谱系（用于识别同名、但不可认领）。
    members = set(chosen)
    masters = set()
    for lineage_id in chosen:
        lineage = lineages.get(lineage_id)
        if lineage:
            masters.add(lineage_master(lineage, workshops))
    for lineage in lineages.values():
        if lineage.get("status") == "已确认" and lineage_master(lineage, workshops) in masters - {""}:
            members.add(int(lineage["id"]))

    candidates = [
        _candidate(lineages[lineage_id], application, lineages, workshops)
        for lineage_id in sorted(members) if lineage_id in lineages
    ]
    selected = [c for c in candidates if c["角色"] in ("首选", "备选")]
    others = [c for c in candidates if c["角色"] == "同名校验"]
    # 同名候选同时纳入“申请人选中的备选”（它可能恰是别的工坊的同名谱系），
    # 便于一眼看清两处同名师傅的分属与谁可认领。
    same_master_all = [c for c in candidates if c["角色"] in ("备选", "同名校验")]
    sole = not any(
        row.get("status") == "已确认"
        and str(row.get("学员姓名") or "") == str(application.get("学员姓名") or "")
        and round_of(row) == round_of(application)
        for row in store.rows("apprentice")
    )
    return CandidateView(
        application_id=application_id,
        found=True,
        application=application,
        candidates=candidates,
        selected_candidates=selected,
        same_master_candidates=same_master_all,
        sole_admission_available=sole,
        trial_receipt_state=str(application.get("试学接收单状态") or "未签"),
        message=_candidate_message(application, selected, same_master_all, sole),
    )


def _candidate_message(application: dict[str, Any], selected: list[dict[str, Any]],
                       others: list[dict[str, Any]], sole: bool) -> str:
    if not sole:
        return "本轮入门已经办成一笔，其余同名师傅不能再登记"
    available = [c for c in selected if c["可承接"]]
    if available:
        return f"当前可继续办理的谱系：{'、'.join(c['登记编号'] for c in available)}"
    claimed = [c for c in others if c["可认领"]]
    if claimed:
        return "只有申请人实际选择的谱系能继续办理"
    return "申请当前没有可承接的谱系，请回到原入门申请重选"


@router.get("/applications/{application_id}/trial-review", response_model=TrialReview)
def trial_review(application_id: int) -> TrialReview:
    application = _application(application_id)
    if application is None:
        return TrialReview(application_id=application_id, found=False)
    lineages = _lineage_table()
    workshops = workshops_by_id()
    trial_state = str(application.get("试学接收单状态") or "未签")
    trial_lineage_id = application.get("trial_lineage_id")
    trial_lineage = lineages.get(int(trial_lineage_id)) if trial_lineage_id not in (None, "") else None

    backup_id = application.get("backup_lineage_id")
    backup = lineages.get(int(backup_id)) if backup_id not in (None, "") else None
    already_enrolled = application.get("status") == "已确认" and application.get("accepted_lineage_id") not in (None, "")
    backup_verdict = evaluate_lineage(
        backup, application, lineages=lineages, workshops=workshops,
        applications=store.rows("apprentice"),
    ) if backup else None

    allowed = trial_state in ("未签", "已撤回", "已兑现") and not already_enrolled
    reasons: list[str] = []
    if already_enrolled:
        reasons.append("本轮入门已经登记，不能重复入册")
    elif trial_state == "已签":
        reasons.append("本轮试学接收单尚未撤回或兑现，备选谱系暂不能入册")
    if application.get("撤回请求") == "待处理":
        reasons.append("撤回试学接收的请求尚待受理")
    if backup_verdict and backup_verdict["hard_reasons"]:
        reasons.extend(backup_verdict["hard_reasons"])
    return TrialReview(
        application_id=application_id,
        found=True,
        trial_receipt_state=trial_state,
        trial_receipt_round=application.get("试学接收单轮次"),
        trial_lineage_id=int(trial_lineage_id) if trial_lineage_id not in (None, "") else None,
        trial_lineage_no=(trial_lineage or {}).get("登记编号", ""),
        fulfilled=trial_state == "已兑现",
        backup_lineage_id=int(backup_id) if backup_id not in (None, "") else None,
        backup_can_enroll=allowed and not reasons,
        backup_reasons=reasons,
        sole_admission_available=not any(
            row.get("status") == "已确认"
            and str(row.get("学员姓名") or "") == str(application.get("学员姓名") or "")
            and round_of(row) == round_of(application)
            for row in store.rows("apprentice")
        ),
    )
