"""谱系脉络领域服务：认证谱系时校验关联工坊存在，子节点需关联父节点。

谱系同时承担“入门接收”的资格登记：接收名额、接收状态、试学接收单都在这里维护。
已确认谱系的师承凭据一经登记即固定，后续搜索条件和新增分脉都不会改写它。
"""
from __future__ import annotations

from typing import Any

from app.services.admission import (
    CREDENTIAL_FIELDS,
    TRIAL_STATUSES,
    credential_digest,
    evaluate_lineage,
)
from app.services.base import BaseModuleService
from app.store import store

# 确认后即固化的凭据字段；任何编辑都不能覆盖，除非显式“重建凭据”。
LOCKED_CREDENTIAL_FIELDS = set(CREDENTIAL_FIELDS) | {"凭据摘要", "凭据字段"}

# 谱系上的试学接收单操作：只允许“兑现”，撤回统一由授徒申请发起。
ADMISSION_ACTIONS = {"兑现试学接收"}


class LineageService(BaseModuleService):
    MODULE = "lineage"
    ENTITY = "谱系节点"
    OPERATION_TERM = "认证谱系"
    ACTION_HOLD = None
    LIST_FIELDS = ["师承关系", "代际层数", "入门年份", "掌门人", "登记编号", "负责人", "生效版本", "备注说明"]
    REQUIRED_FIELDS = ["师承关系", "代际层数", "入门年份"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已撤回"]
    ACTION_RULES = {"认证谱系": "已确认", "提交确认": "待确认", "撤回记录": "已撤回"}
    EXTRA_FILTERS = ["workshop_id", "接收状态"]
    EXACT_FIELDS = {"登记编号", "workshop_id"}
    NEGATIVE_ACTIONS = ["撤回记录"]

    # 谱系接收类字段，可由登记/编辑接口写入。
    ADMISSION_FIELDS = [
        "控制谱系", "接收名额", "接收状态", "试学接收单状态",
        "试学接收单轮次", "试学接收单编号", "试学接收单学员", "试学接收单申请",
    ]

    # ---------- 登记 ----------

    def _create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        # 校验关联工坊是否存在
        workshop_id = values.get("workshop_id")
        if workshop_id is not None:
            w_id = int(workshop_id) if not isinstance(workshop_id, int) else workshop_id
            w = store.find("workshop", w_id)
            if w is None:
                return None, [f"关联工坊ID {workshop_id} 不存在"]
            if w.get("status") == "已撤回":
                return None, [f"关联工坊 {w.get('工坊名称', '')} 已被撤回，无法创建谱系"]
        # 校验父节点
        parent_id = values.get("parent_lineage_id")
        if parent_id is not None:
            p_id = int(parent_id) if not isinstance(parent_id, int) else parent_id
            parent = store.find("lineage", p_id)
            if parent is None:
                return None, [f"父谱系节点ID {parent_id} 不存在"]
            if parent.get("status") != "已确认":
                return None, [f"父谱系节点 {parent.get('师承关系', '')} 尚未确认"]
        trial = values.get("试学接收单状态")
        if trial is not None and str(trial) not in TRIAL_STATUSES:
            return None, [f"试学接收单状态「{trial}」不在允许范围：{'、'.join(TRIAL_STATUSES)}"]

        entry, missing = super()._create_entry(values)
        if entry is None:
            return entry, missing
        # 新分脉只固化自己的凭据，不影响任何既有谱系。
        entry.setdefault("接收状态", "开放")
        entry.setdefault("试学接收单状态", "未签")
        return entry, missing

    # ---------- 查询：按工坊 / 完整登记编号 ----------

    def list_entries(self, *, filters=None, keyword=None, status=None, page=1, size=20):
        """按工坊和完整登记编号检索。工坊名称先经工坊表转换再过滤。"""
        filters = dict(filters or {})
        workshop_name = (filters.pop("工坊名称", "") or "").strip()
        rows, _ = super().list_entries(
            filters=filters, keyword=keyword, status=status, page=1, size=1_000_000)
        if workshop_name:
            workshop_ids = {
                int(row["id"]) for row in store.rows("workshop")
                if workshop_name.casefold() in str(row.get("工坊名称", "")).casefold()
            }
            rows = [row for row in rows if int(row.get("workshop_id") or 0) in workshop_ids]
        total = len(rows)
        start = (page - 1) * size
        return rows[start:start + size], total

    def _validate_update(self, entry: dict[str, Any], values: dict[str, Any]) -> list[str]:
        # 已确认谱系的凭据不随编辑改变：登记编号、师承关系等只能沿用原值。
        if entry.get("status") == "已确认":
            changed = [
                field for field in LOCKED_CREDENTIAL_FIELDS
                if field in values and values[field] != entry.get(field)
            ]
            if changed:
                return [f"已确认谱系的师承凭据不可改写：{'、'.join(sorted(changed))}"]
        return []

    def _apply_update(self, entry: dict[str, Any], values: dict[str, Any]) -> None:
        super()._apply_update(entry, values)

    # ---------- 动作 ----------

    def run_action(self, entry_id: int, action: str) -> tuple[dict[str, Any] | None, str]:
        # 试学兑现会写入授徒模块，必须在本谱系事务之外委派，避免同库嵌套写锁。
        if action in ADMISSION_ACTIONS:
            entry = store.find(self.MODULE, entry_id)
            if entry is None:
                return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
            return self._run_admission_action(entry, action)
        with store.edit(self.MODULE):
            return self._run_action(entry_id, action)

    def _run_action(self, entry_id: int, action: str) -> tuple[dict[str, Any] | None, str]:
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
        target = self.ACTION_RULES.get(action)
        if target is None:
            return None, f"动作「{action}」不属于{self.MODULE}可执行范围"

        # 撤回谱系时检查是否有学徒关联
        if action == "撤回记录":
            ref_apprentices = store.cross_ref("apprentice", "lineage_id", entry_id)
            if ref_apprentices:
                confirmed_apprentices = [a for a in ref_apprentices if a.get("status") == "已确认"]
                if confirmed_apprentices:
                    return None, f"谱系节点 {entry_id} 下有已确认学徒 {confirmed_apprentices[0].get('学员姓名', '')} 等{len(confirmed_apprentices)}人，无法撤回"
            if entry.get("试学接收单状态") == "已签":
                return None, "本谱系仍签有未兑现的试学接收单，须先撤回或兑现后才能撤回"

        entry["status"] = target
        entry["pending"] = target not in ("已确认", self.STATUS_ORDER[-1])
        entry["abnormal"] = action in self.NEGATIVE_ACTIONS
        if target == "已确认" and not entry.get("凭据摘要"):
            # 首次确认时固化凭据；重复确认沿用原来的摘要，新增分脉不会改动它。
            entry["凭据摘要"] = credential_digest(entry)
            entry["凭据字段"] = {field: entry.get(field) for field in CREDENTIAL_FIELDS}
        if target == "已撤回":
            entry["接收状态"] = "关闭"
        return entry, f"{self.ENTITY}已{action}"

    def _run_admission_action(self, entry: dict[str, Any], action: str) -> tuple[dict[str, Any] | None, str]:
        """复核并兑现限本轮的试学接收单；只处理挂在本谱系上的那一张。"""
        if action == "兑现试学接收":
            if entry.get("试学接收单状态") != "已签":
                return None, "本谱系没有已签发的试学接收单"
            application_id = entry.get("试学接收单申请")
            application = store.find("apprentice", int(application_id)) if application_id else None
            if application is None:
                return None, "试学接收单没有对应的入门申请"
            from app.services.apprentice import ApprenticeService
            result = ApprenticeService().run_action(int(application_id), "兑现试学接收")
            if result[0] is None:
                return None, result[1]
            # 学徒确认时已同步过谱系状态，这里重新读取最新值再返回。
            latest = store.find("lineage", int(entry["id"])) or entry
            return latest, result[1]
        return None, f"动作「{action}」不属于{self.MODULE}可执行范围"

    def domain_snapshot(self) -> dict[str, Any]:
        base = super().domain_snapshot()
        rows = store.rows(self.MODULE)
        base["workshop_linked"] = sum(1 for r in rows if r.get("workshop_id"))
        base["root_nodes"] = sum(1 for r in rows if r.get("root_node"))
        base["receiving"] = sum(
            1 for r in rows if r.get("status") == "已确认" and not evaluate_lineage(r)["reasons"]
        )
        return base
