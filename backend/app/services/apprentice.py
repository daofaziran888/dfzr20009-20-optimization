"""授徒记录领域服务：一笔入门申请从草稿到入门回执的全过程。

申请保留学员姓名、所学技艺和申请人选择的接收谱系（首选 + 备选）。
受理时按工坊区分同名师傅，只有申请人实际选择的谱系能继续办理；
同一轮里不论从哪条谱系发起，最终只允许办成一笔入门登记。
"""
from __future__ import annotations

from typing import Any

from app.services.admission import (
    evaluate_lineage,
    lineage_master,
    round_of,
    rround_matches,
    workshops_by_id,
)
from app.services.base import BaseModuleService
from app.store import store

STAGE_ADMISSION = "入门申请"
STAGE_TRIAL = "试学接收"
STAGE_RECEIPT = "入门回执"

SELECTION_FIELDS = ("lineage_id", "backup_lineage_id")


class ApprenticeService(BaseModuleService):
    MODULE = "apprentice"
    ENTITY = "授徒档案"
    OPERATION_TERM = "登记学徒"
    ACTION_HOLD = None
    LIST_FIELDS = ["学员姓名", "入门时间", "所学技艺", "指导师傅", "登记编号", "负责人", "生效版本", "备注说明"]
    REQUIRED_FIELDS = ["学员姓名", "入门时间", "所学技艺"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已撤回"]
    ACTION_RULES = {"登记学徒": "已确认", "提交确认": "待确认", "撤回记录": "已撤回"}
    EXTRA_FILTERS = [
        "lineage_id", "backup_lineage_id", "accepted_lineage_id", "trial_lineage_id",
        "申请轮次", "办理阶段", "试学接收单状态", "撤回请求",
    ]
    EXACT_FIELDS = {
        "登记编号", "lineage_id", "backup_lineage_id", "accepted_lineage_id",
        "trial_lineage_id", "申请轮次",
    }
    LINK_FIELDS = ["lineage_id", "backup_lineage_id", "technique_id", "申请轮次"]
    NEGATIVE_ACTIONS = ["撤回记录"]

    # 受理方额外动作：不套用状态表，各自推进接收流程。
    EXTRA_ACTIONS = {
        "提交草稿": "保存原申请、暂不发入门回执",
        "受理备选": "由学员原备选谱系完成正式接收",
        "登记入门": "由申请人当前选择的谱系完成入门登记",
        "请求撤回试学": "学员请求撤回本轮试学接收",
        "撤回试学接收": "撤回本轮试学接收单",
        "兑现试学接收": "试学期满转为正式入门",
        "签发试学接收": "签发限本轮的试学接收单",
    }

    # ---------- 登记：先落草稿 ----------

    def _create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        primary_id = values.get("lineage_id")
        if primary_id not in (None, ""):
            lineage = store.find("lineage", self._as_int(primary_id) or 0)
            if lineage is None:
                return None, [f"关联谱系ID {primary_id} 不存在"]
            if lineage.get("status") == "已撤回":
                return None, [f"关联谱系 {lineage.get('登记编号', '')} 已撤回，不能承接新的入门登记"]
            if lineage.get("status") != "已确认":
                return None, [f"关联谱系 {lineage.get('师承关系', '')} 尚未确认，学徒须在已确认谱系下登记"]
            problem = self._selection_problem(lineage)
            if problem:
                return None, [f"首选谱系无法承接入门：{problem}"]

        backup_id = values.get("backup_lineage_id")
        if backup_id not in (None, ""):
            backup = store.find("lineage", self._as_int(backup_id) or 0)
            if backup is None:
                return None, [f"备选谱系ID {backup_id} 不存在"]
            if backup.get("status") == "已撤回":
                return None, [f"备选谱系 {backup.get('登记编号', '')} 已撤回，不能承接新的入门登记"]
            if backup.get("status") != "已确认":
                return None, [f"备选谱系ID {backup_id} 尚未确认"]
            if primary_id not in (None, "") and int(backup_id) == int(primary_id):
                return None, ["备选谱系不能与首选谱系相同"]
            problem = self._selection_problem(backup)
            if problem:
                return None, [f"备选谱系无法承接入门：{problem}"]

        technique_id = values.get("technique_id")
        if technique_id not in (None, ""):
            technique = store.find("technique", self._as_int(technique_id) or 0)
            if technique is None:
                return None, [f"关联技艺ID {technique_id} 不存在"]
            if technique.get("status") != "已确认":
                return None, [f"关联技艺 {technique.get('工序名称', '')} 尚未确认，学徒须学习已确认技艺"]

        entry, missing = super()._create_entry(values)
        if entry is None:
            return entry, missing
        entry["申请轮次"] = entry.get("申请轮次") or f"R{int(entry['id']):04d}"
        entry.setdefault("办理阶段", STAGE_ADMISSION)
        entry.setdefault("试学接收单状态", "未签")
        entry.setdefault("撤回请求", None)
        entry["已选谱系"] = self._selection_label(entry)
        # 登记时带上了完整登记编号：沿用调用方给的编号，或在缺省时生成一个。
        entry["登记编号"] = entry.get("登记编号") or f"APPR-{int(entry['id']):04d}"
        return entry, missing

    # ---------- 编辑：候选失效时回原申请重选，姓名和技艺保留 ----------

    def _validate_update(self, entry: dict[str, Any], values: dict[str, Any]) -> list[str]:
        if entry.get("试学接收单状态") == "已签" and any(f in values for f in SELECTION_FIELDS):
            return ["本轮试学接收单已签发，不能直接改选谱系，请先处理撤回请求"]
        if entry.get("status") == "已确认" and any(f in values for f in SELECTION_FIELDS):
            return ["入门已经登记，不能再改选接收谱系"]
        for field in SELECTION_FIELDS:
            value = values.get(field)
            if value in (None, ""):
                continue
            lineage = self._confirmed_lineage(value)
            if lineage is None:
                return [f"{field} 指向的谱系不存在或尚未确认"]
            problem = self._selection_problem(lineage)
            if problem:
                return [f"{field} 指向的谱系无法承接入门：{problem}"]
        return []

    def _apply_update(self, entry: dict[str, Any], values: dict[str, Any]) -> None:
        # 只覆盖调用方传入的字段：姓名、技艺随原草稿保留，用于下一次确认。
        for field, value in values.items():
            if field in self.RESERVED_FIELDS or field.startswith("_") or field == "申请轮次":
                continue
            if field in SELECTION_FIELDS and value in (None, ""):
                entry[field] = None
            else:
                entry[field] = value
        if entry.get("status") == "已撤回":
            # 回到原入门申请重选：重新进入草稿，姓名与技艺沿用原值。
            entry["status"] = "草稿"
            entry["abnormal"] = False
            entry["pending"] = True
        entry["办理阶段"] = entry.get("办理阶段") or STAGE_ADMISSION
        entry["已选谱系"] = self._selection_label(entry)

    # ---------- 动作 ----------

    def run_action(self, entry_id: int, action: str) -> tuple[dict[str, Any] | None, str]:
        return self.run_action_with(entry_id, action)

    def run_action_with(self, entry_id: int, action: str,
                        values: dict[str, Any] | None = None) -> tuple[dict[str, Any] | None, str]:
        values = values or {}
        with store.edit(self.MODULE):
            entry = store.find(self.MODULE, entry_id)
            if entry is None:
                return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
            if action not in self.ACTION_RULES and action not in self.EXTRA_ACTIONS:
                return None, f"动作「{action}」不属于{self.MODULE}可执行范围"
            ok, message, trial_sync = self._dispatch(entry, action, values)
            if not ok:
                return None, message
            if action in self.ACTION_RULES:
                entry["status"] = self.ACTION_RULES[action]
                entry["pending"] = entry["status"] not in ("已确认", "已撤回")
                entry["abnormal"] = action in self.NEGATIVE_ACTIONS
            entry["pending"] = entry.get("status") not in ("已确认", "已撤回")

        if trial_sync:
            self._sync_trial_lineage(trial_sync[0], trial_sync[1], entry)
        if action == "撤回记录":
            self._cascade_withdraw(entry_id)
        return entry, message or f"{self.ENTITY}已{action}"

    def _dispatch(self, entry: dict[str, Any], action: str, values: dict[str, Any]):
        """返回 (成功与否, 提示, 需要同步的谱系试学状态)。"""
        handler = {
            "提交确认": self._submit,
            "提交草稿": self._submit,
            "登记学徒": self._register_selected,
            "登记入门": self._register_selected,
            "受理备选": self._accept_backup,
            "请求撤回试学": self._request_withdraw_trial,
            "撤回试学接收": self._withdraw_trial,
            "兑现试学接收": self._redeem_trial,
            "签发试学接收": self._issue_trial,
            "撤回记录": self._withdraw_record,
        }.get(action)
        if handler is None:
            return False, f"动作「{action}」暂不可用", None
        return handler(entry, values)

    def _withdraw_record(self, entry: dict[str, Any], values: dict[str, Any]):
        entry["status"] = "已撤回"
        entry["pending"] = False
        entry["abnormal"] = True
        return True, "授徒档案已撤回，可回到原入门申请重选", None

    def _submit(self, entry: dict[str, Any], values: dict[str, Any]):
        """老师选定谱系后进入待确认，此时不开登记回执。"""
        if entry.get("status") == "已确认":
            return False, "入门已登记，无需重复提交", None
        if entry.get("试学接收单状态") == "已签":
            return False, "本轮试学接收单已签发，须先处理撤回请求再发入门确认", None
        if entry.get("撤回请求") == "待处理":
            return False, "撤回试学接收的请求尚未处理，请先交回撤回请求", None
        lineage_id = self._as_int(entry.get("lineage_id"))
        if not lineage_id:
            return False, "尚未选择接收谱系，无法提交确认", None
        lineage = store.find("lineage", lineage_id)
        if lineage is None:
            return False, f"谱系 {lineage_id} 已不存在", None
        problem = self._admission_problem(entry, lineage)
        if problem:
            return False, problem, None
        entry["status"] = "待确认"
        entry["办理阶段"] = STAGE_ADMISSION
        return True, "已提交待确认，暂未开具入门回执", None

    def _register_selected(self, entry: dict[str, Any], values: dict[str, Any]):
        target = self._as_int(values.get("lineage_id")) or self._as_int(entry.get("lineage_id"))
        if not target:
            return False, "没有可用的接收谱系", None
        if not self._is_selected(entry, target):
            return False, "只有申请人实际选择的谱系能继续办理，其他同名师傅无权认领", None
        return self._admit(entry, target, source="primary")

    def _accept_backup(self, entry: dict[str, Any], values: dict[str, Any]):
        backup_id = self._as_int(entry.get("backup_lineage_id"))
        if not backup_id:
            return False, "申请没有备选谱系，无法由备选接收", None
        return self._admit(entry, backup_id, source="backup")

    def _admit(self, entry: dict[str, Any], lineage_id: int, *, source: str):
        if entry.get("status") == "已确认" and self._as_int(entry.get("accepted_lineage_id")):
            return False, "本轮入门已办成，只允许一笔入门登记", None
        lineage = store.find("lineage", lineage_id)
        if lineage is None:
            return False, f"谱系 {lineage_id} 已不存在", None
        problem = self._admission_problem(entry, lineage)
        if problem:
            return False, problem, None
        entry["accepted_lineage_id"] = lineage_id
        entry["receipt_lineage_id"] = lineage_id
        entry["已选谱系"] = f"{lineage.get('登记编号', '')} {lineage.get('师承关系', '')}".strip()
        entry["指导师傅"] = lineage_master(lineage, workshops_by_id())
        entry["办理阶段"] = STAGE_RECEIPT
        entry["登记编号"] = entry.get("登记编号") or f"APPR-{int(entry['id']):04d}"
        entry["status"] = "已确认"
        entry["pending"] = False
        entry["abnormal"] = False
        # 已选的备选谱系作为原申请信息保留，便于追溯，不再作为第二处入口。
        message = "已由备选谱系完成正式接收" if source == "backup" else "已完成入门登记"
        if entry.get("试学接收单状态") == "已签":
            entry["试学接收单状态"] = "已兑现"
            trial = self._as_int(entry.get("trial_lineage_id"))
            return True, message, (trial, "已兑现") if trial else None
        return True, message, None
    # ---------- 试学接收单 ----------

    def _issue_trial(self, entry: dict[str, Any], values: dict[str, Any]):
        if entry.get("status") == "已确认":
            return False, "入门已登记，不能再签试学接收单", None
        lineage_id = self._as_int(values.get("lineage_id")) or self._as_int(entry.get("lineage_id"))
        if not lineage_id:
            return False, "尚未选择试学接收谱系", None
        lineage = store.find("lineage", lineage_id)
        if lineage is None:
            return False, f"谱系 {lineage_id} 已不存在", None
        if not self._is_selected(entry, lineage_id):
            return False, "试学接收谱系不是申请人选择的谱系", None
        if entry.get("试学接收单状态") == "已签":
            return False, "本轮已签有试学接收单", None
        problem = self._selection_problem(lineage)
        if problem:
            return False, f"谱系 {lineage.get('登记编号', '')} 无法签发试学接收单：{problem}", None
        round_name = round_of(entry)
        entry["试学接收单状态"] = "已签"
        entry["试学接收单轮次"] = round_name
        entry["trial_lineage_id"] = lineage_id
        entry["办理阶段"] = STAGE_TRIAL
        entry["status"] = "待确认"
        entry["pending"] = True
        entry["撤回请求"] = None
        return True, "已签发限本轮的试学接收单", (lineage_id, "已签")

    def _request_withdraw_trial(self, entry: dict[str, Any], values: dict[str, Any]):
        if entry.get("试学接收单状态") != "已签":
            return False, "本轮没有已签发的试学接收单", None
        entry["撤回请求"] = "待处理"
        entry["撤回请求时间"] = values.get("时间")
        # 请求只标记待处理，不直接作废试学单：须由受理方交回后再执行。
        return True, "已交回撤回试学接收的请求，等待受理方处理", None

    def _withdraw_trial(self, entry: dict[str, Any], values: dict[str, Any]):
        if entry.get("试学接收单状态") != "已签":
            return False, "本轮没有可撤回的试学接收单", None
        trial_lineage = self._as_int(entry.get("trial_lineage_id"))
        entry["试学接收单状态"] = "已撤回"
        entry["撤回请求"] = "已处理"
        entry["trial_lineage_id"] = None
        if entry.get("办理阶段") == STAGE_TRIAL:
            entry["办理阶段"] = STAGE_ADMISSION
            if entry.get("status") == "待确认":
                entry["status"] = "草稿"
                entry["pending"] = True
        return True, "本轮试学接收单已撤回", (trial_lineage, "已撤回")

    def _redeem_trial(self, entry: dict[str, Any], values: dict[str, Any]):
        if entry.get("试学接收单状态") != "已签":
            return False, "本轮没有已签发的试学接收单", None
        trial_lineage = self._as_int(entry.get("trial_lineage_id"))
        if not trial_lineage or not self._is_selected(entry, trial_lineage):
            return False, "试学接收谱系不是申请人选择的谱系，无法兑现", None
        ok, message, _ = self._admit(entry, trial_lineage, source="primary")
        if ok:
            message = "试学期满，已兑现并转为正式入门"
        return ok, message, (trial_lineage, "已兑现")

    # ---------- 受理判定 ----------

    def _admission_problem(self, entry: dict[str, Any], lineage: dict[str, Any]) -> str | None:
        if not str(entry.get("学员姓名") or "").strip() or not str(entry.get("所学技艺") or "").strip():
            return "学员姓名和所学技艺须随原草稿保留，缺一不能登记"
        if entry.get("撤回请求") == "待处理":
            return "撤回试学接收的请求尚未处理，请先交回撤回请求"
        verdict = evaluate_lineage(lineage, entry)
        if not verdict["claimable"]:
            return "只有申请人实际选择的谱系能继续办理，其他同名师傅无权认领"
        if verdict["hard_reasons"]:
            return f"谱系 {lineage.get('登记编号', '')} 无法承接：{'；'.join(verdict['hard_reasons'])}"
        return None

    def _selection_problem(self, lineage: dict[str, Any]) -> str | None:
        """选谱系时只看硬性资格，不引入同名师傅冲突（那要到受理阶段才判定）。"""
        verdict = evaluate_lineage(lineage, {"学员姓名": ""})
        reasons = [r for r in verdict["hard_reasons"] if "非申请人选择" not in r]
        if reasons:
            return "；".join(reasons)
        return None

    def _is_selected(self, entry: dict[str, Any], lineage_id: int) -> bool:
        chosen = {self._as_int(entry.get(f)) for f in SELECTION_FIELDS}
        return lineage_id in {value for value in chosen if value}

    # ---------- 跨模块同步 ----------

    def _sync_trial_lineage(self, lineage_id: int | None, state: str, entry: dict[str, Any]) -> None:
        if not lineage_id:
            return
        round_name = str(entry.get("试学接收单轮次") or round_of(entry))
        with store.edit("lineage"):
            lineage = store.find("lineage", lineage_id)
            if lineage is None:
                return
            if state == "已签":
                # 签发时把本轮试学单登记到谱系上。
                lineage["试学接收单状态"] = "已签"
                lineage["试学接收单轮次"] = round_name
                lineage["试学接收单申请"] = int(entry["id"])
                return
            if lineage.get("试学接收单状态") != "已签":
                return
            if not rround_matches(lineage.get("试学接收单轮次"), round_name):
                # 限本轮的试学单不能跨轮次作废别的申请。
                return
            lineage["试学接收单状态"] = state
            lineage["试学接收单申请"] = None

    def _cascade_withdraw(self, entry_id: int) -> None:
        with store.edit("assessment"):
            for assess in store.cross_ref("assessment", "apprentice_id", entry_id):
                if assess.get("status") == "已确认":
                    assess["status"] = "已撤回"
                    assess["pending"] = False
                    assess["abnormal"] = True
        with store.edit("review"):
            for rev in store.cross_ref("review", "apprentice_id", entry_id):
                if rev.get("status") == "已确认":
                    rev["status"] = "已撤回"
                    rev["pending"] = False
                    rev["abnormal"] = True

    # ---------- 小工具 ----------

    def _confirmed_lineage(self, lineage_id: Any) -> dict[str, Any] | None:
        value = self._as_int(lineage_id)
        if value is None:
            return None
        lineage = store.find("lineage", value)
        return lineage if lineage and lineage.get("status") == "已确认" else None

    @staticmethod
    def _as_int(value: Any) -> int | None:
        if value in (None, ""):
            return None
        try:
            return int(value)
        except (TypeError, ValueError):
            return None

    def _selection_label(self, entry: dict[str, Any]) -> str:
        labels = []
        for field in SELECTION_FIELDS:
            value = self._as_int(entry.get(field))
            if value is None:
                continue
            lineage = store.find("lineage", value)
            label = str(lineage.get("登记编号") or lineage.get("师承关系") or value) if lineage else str(value)
            if lineage and lineage.get("status") != "已确认":
                label += f"（{lineage.get('status')}）"
            labels.append(label)
        return " / ".join(labels)

    def get_assessment_records(self, entry_id: int) -> list[dict[str, Any]]:
        """获取学徒的所有考核记录，供评级申报使用。"""
        return store.cross_ref("assessment", "apprentice_id", entry_id)

    def domain_snapshot(self) -> dict[str, Any]:
        base = super().domain_snapshot()
        rows = store.rows(self.MODULE)
        base["has_lineage"] = sum(1 for r in rows if r.get("lineage_id"))
        base["has_technique"] = sum(1 for r in rows if r.get("technique_id"))
        base["trial_signed"] = sum(1 for r in rows if r.get("试学接收单状态") == "已签")
        return base
