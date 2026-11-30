"""入门接收资格判定：谱系搜索、候选筛选与同名师傅消歧的共享规则。

这里只做只读计算，不改动任何记录。所有判断都基于当前持久化的谱系/学徒状态，
因此旧检索结果里已经被撤回的分脉不会重新获得接收资格。
"""
from __future__ import annotations

import hashlib
import json
from typing import Any, Iterable

from app.store import store

# 谱系一经确认即固定的师承凭据；搜索条件和新增分脉都不得改变它们。
CREDENTIAL_FIELDS = [
    "师承关系", "代际层数", "入门年份", "掌门人", "登记编号", "workshop_id", "parent_lineage_id",
]
TRIAL_STATUSES = ("未签", "已签", "已撤回", "已兑现")


def round_of(application: dict[str, Any]) -> str:
    """申请轮次；历史数据没有轮次时按单条申请自成一轮，避免互相误伤。"""
    return str(application.get("申请轮次") or f"#{application.get('id')}")


def rround_matches(stamp: Any, round_name: str) -> bool:
    """试学接收单是否属于本轮（限本轮的单据不能跨轮次生效）。"""
    return str(stamp or "") == str(round_name or "")


def credential_digest(lineage: dict[str, Any]) -> str:
    payload = json.dumps(
        {field: lineage.get(field) for field in CREDENTIAL_FIELDS},
        ensure_ascii=False, sort_keys=True, default=str,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:24]


def workshops_by_id() -> dict[int, dict[str, Any]]:
    return {int(row["id"]): row for row in store.rows("workshop")}


def workshop_of(lineage: dict[str, Any] | None, workshops: dict[int, dict[str, Any]] | None = None) -> dict[str, Any] | None:
    if not lineage or lineage.get("workshop_id") in (None, ""):
        return None
    table = workshops if workshops is not None else workshops_by_id()
    return table.get(int(lineage["workshop_id"]))


def lineage_master(lineage: dict[str, Any], workshops: dict[int, dict[str, Any]] | None = None) -> str:
    """谱系对外承接入门时的师傅姓名：优先掌门人，其次工坊传承人。"""
    if str(lineage.get("掌门人") or "").strip():
        return str(lineage["掌门人"]).strip()
    workshop = workshop_of(lineage, workshops)
    return str((workshop or {}).get("传承人") or "").strip()


def receiving_closed(lineage: dict[str, Any]) -> bool:
    return str(lineage.get("接收状态") or "").strip() in ("关闭", "暂停", "停止接收")


def capacity_of(lineage: dict[str, Any]) -> int | None:
    raw = lineage.get("接收名额")
    if raw is None or str(raw).strip() == "":
        return None
    try:
        return int(raw)
    except (TypeError, ValueError):
        return None


def accepted_count(lineage_id: int, *, exclude_entry: int | None = None,
                   rows: Iterable[dict[str, Any]] | None = None) -> int:
    applications = rows if rows is not None else store.rows("apprentice")
    return sum(
        1 for row in applications
        if row.get("lineage_id") == lineage_id
        and row.get("accepted_lineage_id") == lineage_id
        and row.get("status") == "已确认"
        and row.get("id") != exclude_entry
    )


def remaining_capacity(lineage: dict[str, Any], *, exclude_entry: int | None = None,
                       rows: Iterable[dict[str, Any]] | None = None) -> int | None:
    capacity = capacity_of(lineage)
    if capacity is None:
        return None
    return capacity - accepted_count(int(lineage["id"]), exclude_entry=exclude_entry, rows=rows)


def active_attempts(round_name: str, *, exclude_entry: int | None = None,
                    rows: Iterable[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    """同一轮里已经收下申请、但仍未撤回的入门申请。"""
    applications = rows if rows is not None else store.rows("apprentice")
    return [
        row for row in applications
        if row.get("id") != exclude_entry
        and round_of(row) == round_name
        and row.get("status") in ("待确认", "已确认")
    ]


def _attempt_workshop(attempt: dict[str, Any], lineages: dict[int, dict[str, Any]],
                      workshops: dict[int, dict[str, Any]]) -> dict[str, Any] | None:
    lineage = lineages.get(int(attempt.get("lineage_id") or 0))
    return workshop_of(lineage, workshops) if lineage else None


def same_master_lineages(lineage: dict[str, Any], master: str,
                         lineages: dict[int, dict[str, Any]],
                         workshops: dict[int, dict[str, Any]]) -> list[dict[str, Any]]:
    """其它工坊里与本谱系同名的师傅所对应的谱系（用于消歧展示）。"""
    own_workshop = lineage.get("workshop_id")
    others = []
    for other in lineages.values():
        if int(other["id"]) == int(lineage["id"]):
            continue
        if other.get("status") != "已确认":
            continue
        if other.get("workshop_id") in (None, "") or other.get("workshop_id") == own_workshop:
            continue
        if lineage_master(other, workshops) != master:
            continue
        workshop = workshop_of(other, workshops)
        others.append({
            "id": other["id"],
            "登记编号": other.get("登记编号", ""),
            "师承关系": other.get("师承关系", ""),
            "工坊名称": (workshop or {}).get("工坊名称", ""),
        })
    return others


def chosen_lineage_ids(application: dict[str, Any]) -> set[int]:
    values = {
        application.get("lineage_id"),
        application.get("backup_lineage_id"),
        application.get("accepted_lineage_id"),
    }
    return {int(value) for value in values if value not in (None, "")}


def sole_admission_conflict(application: dict[str, Any],
                            applications: Iterable[dict[str, Any]] | None = None) -> str | None:
    """同一轮、同一名学员只允许办成一笔入门；返回冲突说明。"""
    rows = applications if applications is not None else store.rows("apprentice")
    name = str(application.get("学员姓名") or "").strip()
    if not name:
        return None
    for row in rows:
        if row.get("id") == application.get("id") or row.get("status") != "已确认":
            continue
        if str(row.get("学员姓名") or "").strip() != name:
            continue
        same_round = round_of(row) == round_of(application)
        same_intake = bool(application.get("入门时间")) and row.get("入门时间") == application.get("入门时间")
        if same_round or same_intake:
            return (
                f"本轮入门已由 {row.get('登记编号', '')}（{row.get('已选谱系', '')}）办成，"
                "只允许一笔入门登记"
            )
    return None


def evaluate_lineage(
    lineage: dict[str, Any],
    application: dict[str, Any] | None = None,
    *,
    lineages: dict[int, dict[str, Any]] | None = None,
    workshops: dict[int, dict[str, Any]] | None = None,
    applications: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """判断一条谱系此刻能否承接一笔新的入门登记。

    返回 ``eligible``（可承接）、``hard_reasons``（阻塞项）、``conflicts``（同名
    师傅冲突提示）和 ``claimable``。``claimable`` 只有传入申请时才有意义：只有
    申请人实际选择的谱系（首选/备选/已接收）能继续办理，其他同名师傅无权认领。
    """
    lineage_table = lineages if lineages is not None else {int(r["id"]): r for r in store.rows("lineage")}
    workshop_table = workshops if workshops is not None else workshops_by_id()
    application_rows = applications if applications is not None else store.rows("apprentice")
    hard: list[str] = []
    conflicts: list[str] = []

    status = str(lineage.get("status") or "")
    if status == "已撤回":
        hard.append("谱系已撤回，不能承接新的入门登记")
    elif status != "已确认":
        hard.append(f"谱系当前为{status or '未确认'}，尚未取得接收资格")
    if receiving_closed(lineage):
        hard.append("谱系已关闭接收")
    remaining = remaining_capacity(lineage, exclude_entry=(application or {}).get("id"), rows=application_rows)
    if remaining is not None and remaining <= 0:
        hard.append("谱系接收名额已满")

    master = lineage_master(lineage, workshop_table)
    workshop = workshop_of(lineage, workshop_table)
    others = same_master_lineages(lineage, master, lineage_table, workshop_table) if master else []
    if others:
        names = "、".join(f"{item['工坊名称']}（{item['登记编号']}）" for item in others)
        conflicts.append(f"同名师傅还出现在{names}，须按申请人选择的谱系区分")

    claimable: bool | None = None
    if application is not None:
        chosen = chosen_lineage_ids(application)
        claimable = int(lineage["id"]) in chosen
        if chosen and not claimable:
            # 有接收能力，但申请人没选它：其它工坊的同名师傅无权认领。
            conflicts.append("非申请人选择的谱系，其他同名师傅无权认领")
        # 同轮里同名师傅已在另一工坊受理别的学员：只作冲突提示，不否定本谱系资格；
        # 真正能否办成由“同一学员只办一笔”与申请人选择共同决定。
        round_name = round_of(application)
        for attempt in active_attempts(round_name, exclude_entry=application.get("id"), rows=application_rows):
            if not master or str(attempt.get("指导师傅") or "").strip() != master:
                continue
            other_workshop = _attempt_workshop(attempt, lineage_table, workshop_table)
            if other_workshop is None or workshop is None:
                continue
            if int(other_workshop["id"]) == int(workshop["id"]):
                continue
            if str(attempt.get("学员姓名") or "") == str(application.get("学员姓名") or ""):
                conflicts.append("同一学员的同名师傅申请已在本轮出现，最终只能办成一笔入门")
            else:
                conflicts.append(
                    f"同名师傅已在工坊「{other_workshop.get('工坊名称', '')}」受理本轮入门，"
                    "本谱系的新入门资格发生冲突，需按工坊区分"
                )
            break

        if str(application.get("试学接收单状态") or "") == "已签":
            trial_lineage = application.get("trial_lineage_id")
            if trial_lineage not in (None, "") and int(trial_lineage) != int(lineage["id"]):
                hard.append("本轮试学接收单尚未撤回或兑现，其它谱系暂不能入册")

        conflict = sole_admission_conflict(application, application_rows)
        if conflict:
            hard.append(conflict)

    return {
        "eligible": not hard,
        "claimable": claimable,
        "hard_reasons": hard,
        "conflicts": conflicts,
        "reasons": hard + conflicts,
        "master": master,
        "workshop_id": workshop.get("id") if workshop else None,
        "workshop_name": workshop.get("工坊名称") if workshop else "",
        "same_master": others,
        "remaining_capacity": remaining,
        "credential_digest": credential_digest(lineage),
    }


def enrich_lineage(
    lineage: dict[str, Any],
    application: dict[str, Any] | None = None,
    *,
    lineages: dict[int, dict[str, Any]] | None = None,
    workshops: dict[int, dict[str, Any]] | None = None,
    applications: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """谱系 + 工坊 + 资格标记，供搜索和候选接口直接返回。"""
    workshop_table = workshops if workshops is not None else workshops_by_id()
    workshop = workshop_of(lineage, workshop_table)
    verdict = evaluate_lineage(
        lineage, application,
        lineages=lineages, workshops=workshop_table, applications=applications,
    )
    item = dict(lineage)
    item["工坊名称"] = (workshop or {}).get("工坊名称", "")
    item["工坊登记编号"] = (workshop or {}).get("登记编号", "")
    item["师傅"] = verdict["master"]
    item["剩余名额"] = verdict["remaining_capacity"]
    item["凭据摘要"] = verdict["credential_digest"]
    item["可承接"] = verdict["eligible"]
    item["可认领"] = verdict["claimable"]
    item["同名谱系"] = verdict["same_master"]
    item["不可承接原因"] = verdict["hard_reasons"]
    item["冲突提示"] = verdict["conflicts"]
    return item
