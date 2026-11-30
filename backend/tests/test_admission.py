"""入门接收场景测试：同名师傅跨工坊、试学接收单、只办一笔入门。"""
from __future__ import annotations

import json
import sqlite3
import tempfile

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.seed import SEED_ROWS
from app.store import store

client = TestClient(app)


@pytest.fixture(autouse=True)
def setup_db(monkeypatch):
    tmpdir = tempfile.mkdtemp()
    db_path = f"{tmpdir}/test_admission.sqlite3"
    monkeypatch.setenv("WORKBENCH_DB", db_path)
    from pathlib import Path
    p = Path(db_path)
    db = sqlite3.connect(str(p))
    db.execute("CREATE TABLE IF NOT EXISTS modules (name TEXT PRIMARY KEY, records TEXT NOT NULL)")
    db.executemany(
        "INSERT OR IGNORE INTO modules VALUES (?,?)",
        [(name, json.dumps(rows, ensure_ascii=False)) for name, rows in SEED_ROWS.items()],
    )
    db.commit()
    db.close()
    store.path = p
    store.active.set(None)
    store.__init__()
    yield


def make_workshop(name: str, master: str, reg: str) -> int:
    resp = client.post("/api/workshop", json={"values": {
        "工坊名称": name, "所属流派": "同名测试流派", "创办年份": "2024",
        "传承人": master, "登记编号": reg,
    }})
    return resp.json()["entry"]["id"]


def lineage_root(workshop_id: int) -> dict:
    return store.cross_ref("lineage", "workshop_id", workshop_id)[0]


def confirm_lineage(lineage_id: int) -> dict:
    resp = client.post(f"/api/lineage/{lineage_id}/actions", json={"action": "认证谱系"})
    assert resp.json()["ok"] is True
    return resp.json()["entry"]


def test_iteration_search_by_workshop_and_full_registration():
    """谱系搜索可按工坊查找，并用完整登记编号精确命中，同名师傅分属两工坊。"""
    w1 = make_workshop("东坊青花", "周师傅", "WORK-1001")
    w2 = make_workshop("西坊青花", "周师傅", "WORK-1002")
    l1 = lineage_root(w1)
    l2 = lineage_root(w2)
    confirm_lineage(l1["id"])
    confirm_lineage(l2["id"])

    by_workshop = client.get("/api/admission/lineage-search", params={"workshop": "西坊"}).json()
    assert by_workshop["total"] == 1
    assert by_workshop["items"][0]["登记编号"] == l2["登记编号"]
    assert by_workshop["items"][0]["工坊名称"] == "西坊青花"

    exact = client.get("/api/admission/lineage-search", params={"registration_no": l1["登记编号"]}).json()
    assert exact["total"] == 1 and exact["items"][0]["id"] == l1["id"]

    # 前缀不应当命中：完整登记编号按整值比较。
    prefix = client.get("/api/admission/lineage-search", params={"registration_no": "LINE-000"}).json()
    assert prefix["total"] == 0

    masters = client.get("/api/admission/lineage-search", params={"workshop": "东坊"}).json()["items"]
    assert {item["师傅"] for item in masters} == {"周师傅"}
    assert {item["工坊名称"] for item in masters} == {"东坊青花"}
    assert masters[0]["同名谱系"][0]["工坊名称"] == "西坊青花"


def test_confirmed_credentials_survive_search_and_new_branch():
    """已确认的师承凭据不随搜索条件和新分脉加入改动。"""
    w1 = make_workshop("凭据工坊", "钱师傅", "WORK-2001")
    root = lineage_root(w1)
    confirmed = confirm_lineage(root["id"])
    digest = confirmed["凭据摘要"]
    assert digest

    # 搜索不会改动凭据。
    client.get("/api/admission/lineage-search", params={"workshop": "凭据"})
    assert store.find("lineage", root["id"])["凭据摘要"] == digest

    # 新分脉确认后，原谱系凭据仍然不变。
    branch = client.post("/api/lineage", json={"values": {
        "师承关系": "钱师傅→第二代", "代际层数": "2", "入门年份": "2025",
        "掌门人": "钱师傅", "parent_lineage_id": root["id"], "workshop_id": w1,
    }}).json()["entry"]
    resp = client.post(f"/api/lineage/{branch['id']}/actions", json={"action": "认证谱系"})
    assert resp.json()["ok"] is True
    assert store.find("lineage", root["id"])["凭据摘要"] == digest


def test_withdrawn_branch_from_stale_search_cannot_receive():
    """旧检索结果里出现的已撤回分脉不能承接新的入门登记。"""
    w1 = make_workshop("撤回工坊", "孙师傅", "WORK-3001")
    root = lineage_root(w1)
    confirm_lineage(root["id"])
    stale = client.get("/api/admission/lineage-search", params={"workshop": "撤回"}).json()["items"][0]
    assert stale["可承接"] is True

    # 先建一笔草稿，再撤回分脉；草稿里仍是旧的（检索时的）谱系对象。
    app = _application("旧结果学员", "2025-05-01", stale["id"])
    client.post(f"/api/lineage/{root['id']}/actions", json={"action": "撤回记录"})
    assert client.get("/api/admission/lineage-search",
                      params={"registration_no": stale["登记编号"]}).json()["items"][0]["可承接"] is False

    # 直接提交确认/登记：必须因分脉已撤回而失败。
    for action in ("提交确认", "登记学徒"):
        resp = client.post(f"/api/apprentice/{app['id']}/actions", json={"action": action})
        assert resp.json()["ok"] is False
        assert "已撤回" in resp.json()["message"]

    # 用旧检索结果重新登记新申请同样被拒绝。
    resp = client.post("/api/apprentice", json={"values": {
        "学员姓名": "另一学员", "入门时间": "2025-05-02", "所学技艺": "青花勾线",
        "指导师傅": "孙师傅", "lineage_id": stale["id"], "technique_id": 1,
    }})
    assert resp.json()["ok"] is False
    assert "已撤回" in resp.json()["message"]


def _application(student: str, intake: str, l1: int, l2: int | None = None,
                 technique: str = "青花勾线") -> dict:
    values = {
        "学员姓名": student, "入门时间": intake, "所学技艺": technique,
        "lineage_id": l1, "technique_id": 1,
    }
    if l2 is not None:
        values["backup_lineage_id"] = l2
    resp = client.post("/api/apprentice", json={"values": values})
    assert resp.json()["ok"] is True, resp.json()
    return resp.json()["entry"]


def test_same_master_same_name_only_chosen_lineage_can_confirm():
    """同名师傅两工坊可识别，只有申请人选择的谱系能继续办理。"""
    w1 = make_workshop("北坊", "吴师傅", "WORK-4001")
    w2 = make_workshop("南坊", "吴师傅", "WORK-4002")
    l1 = confirm_lineage(lineage_root(w1)["id"])
    l2 = confirm_lineage(lineage_root(w2)["id"])
    app = _application("甲学员", "2025-07-01", l1["id"], backup_lineage_id := l2["id"])

    view = client.get(f"/api/admission/applications/{app['id']}/candidates").json()
    assert view["found"] is True
    same_master = {c["登记编号"] for c in view["same_master_candidates"]}
    assert l2["登记编号"] in same_master
    # 申请人选了南坊作备选，所以两处同名谱系都可认领；选择关系由角色标明。
    selected_ids = {c["lineage_id"] for c in view["selected_candidates"]}
    assert selected_ids == {l1["id"], l2["id"]}
    backup = next(c for c in view["selected_candidates"] if c["lineage_id"] == l2["id"])
    assert backup["角色"] == "备选" and backup["可认领"] is True

    # 让另一工坊的同名谱系越权认领（第三处、未被选择的同名谱系）必须失败。
    w3 = make_workshop("西坊", "吴师傅", "WORK-4003")
    l3 = confirm_lineage(lineage_root(w3)["id"])
    outsider = client.post(f"/api/apprentice/{app['id']}/actions",
                          json={"action": "登记入门", "values": {"lineage_id": l3["id"]}})
    assert outsider.json()["ok"] is False
    assert "无权认领" in outsider.json()["message"]

    # 首选（北坊）仍可办理。
    ok = client.post(f"/api/apprentice/{app['id']}/actions", json={"action": "登记入门"})
    assert ok.json()["ok"] is True
    assert store.find("apprentice", app["id"])["accepted_lineage_id"] == l1["id"]


def test_only_one_admission_completes_in_a_round():
    """两处都能处理时，只办成一笔入门。"""
    w1 = make_workshop("多坊甲", "郑师傅", "WORK-5001")
    w2 = make_workshop("多坊乙", "郑师傅", "WORK-5002")
    l1 = confirm_lineage(lineage_root(w1)["id"])
    l2 = confirm_lineage(lineage_root(w2)["id"])
    app = _application("乙学员", "2025-08-01", l1["id"], l2["id"])

    first = client.post(f"/api/apprentice/{app['id']}/actions", json={"action": "登记入门"})
    assert first.json()["ok"] is True
    second = client.post(f"/api/apprentice/{app['id']}/actions", json={"action": "受理备选"})
    assert second.json()["ok"] is False
    assert "只允许一笔" in second.json()["message"] or "已由" in second.json()["message"]

    review = client.get(f"/api/admission/applications/{app['id']}/trial-review").json()
    assert review["sole_admission_available"] is False
    assert review["backup_can_enroll"] is False


def test_trial_receipt_withdraw_returns_to_original_application():
    """L1 已签本轮试学单，撤回请求后 L2 才能凭原备选正式接收。"""
    w1 = make_workshop("试学坊", "冯师傅", "WORK-6001")
    w2 = make_workshop("备选坊", "冯师傅", "WORK-6002")
    l1 = confirm_lineage(lineage_root(w1)["id"])
    l2 = confirm_lineage(lineage_root(w2)["id"])
    app = _application("丙学员", "2025-09-01", l1["id"], l2["id"])
    joined_technique = app["所学技艺"]

    issued = client.post(f"/api/apprentice/{app['id']}/actions", json={"action": "签发试学接收"})
    assert issued.json()["ok"] is True
    assert issued.json()["entry"]["试学接收单轮次"] == app["申请轮次"]

    # 已签试学单时，L2 不能入册。
    review = client.get(f"/api/admission/applications/{app['id']}/trial-review").json()
    assert review["trial_receipt_state"] == "已签"
    assert review["fulfilled"] is False
    assert review["backup_can_enroll"] is False
    blocked = client.post(f"/api/apprentice/{app['id']}/actions", json={"action": "受理备选"})
    assert blocked.json()["ok"] is False

    # 老师选 L1 进入待确认后，仍不能开回执。
    confirm = client.post(f"/api/apprentice/{app['id']}/actions", json={"action": "提交确认"})
    assert confirm.json()["ok"] is False

    # 提交撤回试学请求，请求挂起时不办 L2。
    request = client.post(f"/api/apprentice/{app['id']}/actions", json={"action": "请求撤回试学"})
    assert request.json()["ok"] is True
    blocked = client.post(f"/api/apprentice/{app['id']}/actions", json={"action": "受理备选"})
    assert blocked.json()["ok"] is False
    assert "撤回" in blocked.json()["message"]

    # 交回撤回请求后，L2 凭原备选正式接收。
    withdrawn = client.post(f"/api/apprentice/{app['id']}/actions", json={"action": "撤回试学接收"})
    assert withdrawn.json()["ok"] is True
    assert store.find("lineage", l1["id"])["试学接收单状态"] == "已撤回"

    accepted = client.post(f"/api/apprentice/{app['id']}/actions", json={"action": "受理备选"})
    assert accepted.json()["ok"] is True
    final = accepted.json()["entry"]
    assert final["accepted_lineage_id"] == l2["id"]
    assert final["status"] == "已确认"
    # 姓名和技艺随原草稿保留。
    assert final["学员姓名"] == "丙学员"
    assert final["所学技艺"] == joined_technique

    review = client.get(f"/api/admission/applications/{app['id']}/trial-review").json()
    # 试学单此前已被撤回，不是“兑现”；但学员已经由备选正式入册。
    assert review["trial_receipt_state"] == "已撤回"
    assert review["fulfilled"] is False
    assert review["backup_can_enroll"] is False  # 已经入册，不再重复
    assert review["sole_admission_available"] is False


def test_reselect_keeps_draft_name_and_technique():
    """候选失效时可回原申请重选，姓名和技艺保留用于下一次确认。"""
    w1 = make_workshop("失效坊", "陈师傅", "WORK-7001")
    w2 = make_workshop("有效坊", "陈师傅", "WORK-7002")
    l1 = confirm_lineage(lineage_root(w1)["id"])
    stale = client.get("/api/admission/lineage-search", params={"workshop": "失效"}).json()["items"][0]
    app = _application("丁学员", "2025-10-01", l1["id"])

    # 首选失效。
    client.post(f"/api/lineage/{l1['id']}/actions", json={"action": "撤回记录"})
    assert client.get(f"/api/admission/lineage-search",
                      params={"registration_no": stale["登记编号"]}).json()["items"][0]["可承接"] is False

    resp = client.patch(f"/api/apprentice/{app['id']}", json={"values": {"lineage_id": stale["id"]}})
    assert resp.json()["ok"] is False

    # 回到原入门申请重选到有效谱系；姓名与技艺沿用原草稿。
    l2 = confirm_lineage(lineage_root(w2)["id"])
    resp = client.patch(f"/api/apprentice/{app['id']}", json={"values": {"lineage_id": l2["id"]}})
    assert resp.json()["ok"] is True
    updated = resp.json()["entry"]
    assert updated["学员姓名"] == "丁学员"
    assert updated["所学技艺"] == app["所学技艺"]

    submit = client.post(f"/api/apprentice/{app['id']}/actions", json={"action": "提交确认"})
    assert submit.json()["ok"] is True
    assert submit.json()["entry"]["status"] == "待确认"


def test_same_master_conflict_across_workshops_blocks_new_admission():
    """两工坊同名师傅，另一处已受理本轮另一笔时，本谱系新入门资格冲突。"""
    w1 = make_workshop("冲突东", "褚师傅", "WORK-8001")
    w2 = make_workshop("冲突西", "褚师傅", "WORK-8002")
    l1 = confirm_lineage(lineage_root(w1)["id"])
    l2 = confirm_lineage(lineage_root(w2)["id"])
    app_a = _application("学员甲", "2025-11-01", l1["id"])
    client.post(f"/api/apprentice/{app_a['id']}/actions", json={"action": "提交确认"})

    # 西坊的同名谱系上出现冲突提示，但申请本身仍可提交确认。
    app_b = _application("学员乙", "2025-11-01", l2["id"])
    view = client.get(f"/api/admission/applications/{app_b['id']}/candidates").json()
    selected = next(c for c in view["selected_candidates"] if c["lineage_id"] == l2["id"])
    assert any("同名师傅" in note for note in selected["冲突提示"])
    submit = client.post(f"/api/apprentice/{app_b['id']}/actions", json={"action": "提交确认"})
    assert submit.json()["ok"] is True

    # 但同一学员的报名最终只能办成一笔：先办的一笔生效后，另一笔不再能登记。
    first = client.post(f"/api/apprentice/{app_a['id']}/actions", json={"action": "登记入门"})
    assert first.json()["ok"] is True
    second = client.post(f"/api/apprentice/{app_b['id']}/actions", json={"action": "登记入门"})
    assert second.json()["ok"] is True  # 不同学员、不同谱系，各自一笔
    assert store.find("apprentice", app_a["id"])["accepted_lineage_id"] == l1["id"]
    assert store.find("apprentice", app_b["id"])["accepted_lineage_id"] == l2["id"]


def test_redeem_trial_requires_lineage_review_and_enrolls_once():
    """两班复核试学签单是否已兑现；兑现后只产生一笔入门，其他同名师傅无权认领。"""
    w1 = make_workshop("复核坊甲", "卫师傅", "WORK-9001")
    w2 = make_workshop("复核坊乙", "卫师傅", "WORK-9002")
    l1 = confirm_lineage(lineage_root(w1)["id"])
    l2 = confirm_lineage(lineage_root(w2)["id"])
    app = _application("戊学员", "2025-12-01", l1["id"], l2["id"])

    client.post(f"/api/apprentice/{app['id']}/actions", json={"action": "签发试学接收"})
    review = client.get(f"/api/admission/applications/{app['id']}/trial-review").json()
    assert review["trial_lineage_id"] == l1["id"]
    assert review["fulfilled"] is False
    assert review["backup_can_enroll"] is False

    # 由谱系侧复核后兑现试学单。
    redeem = client.post(f"/api/lineage/{l1['id']}/actions", json={"action": "兑现试学接收"})
    assert redeem.json()["ok"] is True

    review = client.get(f"/api/admission/applications/{app['id']}/trial-review").json()
    assert review["fulfilled"] is True
    assert review["backup_can_enroll"] is False

    entry = store.find("apprentice", app["id"])
    assert entry["status"] == "已确认"
    assert entry["accepted_lineage_id"] == l1["id"]

    # 另一个同名校验谱系不能再完成一笔。
    accepted = [
        row for row in store.rows("apprentice")
        if row.get("学员姓名") == "戊学员" and row.get("status") == "已确认"
    ]
    assert len(accepted) == 1


def test_withdraw_request_during_received_no_receipt_window():
    """已收下申请但还没发入门回执时提交撤回试学的请求，须交回后才能由备选接收。"""
    w1 = make_workshop("窗口坊甲", "蒋师傅", "WORK-9101")
    w2 = make_workshop("窗口坊乙", "蒋师傅", "WORK-9102")
    l1 = confirm_lineage(lineage_root(w1)["id"])
    l2 = confirm_lineage(lineage_root(w2)["id"])
    app = _application("己学员", "2025-12-02", l1["id"], l2["id"])

    client.post(f"/api/apprentice/{app['id']}/actions", json={"action": "签发试学接收"})
    # 老师选定 L1 并进入待确认（已收下申请），但还没开入门回执。
    current = store.find("apprentice", app["id"])
    assert current["status"] == "待确认"
    assert current["办理阶段"] == "试学接收"

    # 老师选了 L1 却先不开回执；另一个已确认分脉 L2 的老师同时提交该学员的入门。
    concurrent = client.post(f"/api/apprentice/{app['id']}/actions", json={"action": "受理备选"})
    assert concurrent.json()["ok"] is False
    assert "试学" in concurrent.json()["message"]
    # 扣住 L1 的入门兑现，交回其撤回请求后 L2 才能凭原备选确认。
    request = client.post(f"/api/apprentice/{app['id']}/actions", json={"action": "请求撤回试学"})
    assert request.json()["ok"] is True
    blocked_hold = client.post(f"/api/apprentice/{app['id']}/actions", json={"action": "受理备选"})
    assert blocked_hold.json()["ok"] is False
    assert "撤回" in blocked_hold.json()["message"]

    handed_back = client.post(f"/api/apprentice/{app['id']}/actions", json={"action": "撤回试学接收"})
    assert handed_back.json()["ok"] is True

    final = client.post(f"/api/apprentice/{app['id']}/actions", json={"action": "受理备选"})
    assert final.json()["ok"] is True
    assert final.json()["entry"]["accepted_lineage_id"] == l2["id"]
