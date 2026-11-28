"""工具盘点回库与维修单领用资格：端到端场景测试。

用 FastAPI TestClient 走真实路由，覆盖：
- 预览只读、报错带文件行号；
- 盘点在库 + 人工归还两份材料只核定一次；
- 回库核定前维修单领用不通过，核定后通过并留痕；
- 重复上传原表、编号误写成 T-80 都不新增有效回库。
"""
from __future__ import annotations

import sys
import os

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.main import app  # noqa: E402
from app.seed import SEED_ROWS as _ORIGINAL_SEED  # noqa: E402
from app.store import store  # noqa: E402
from app.services import service_for  # noqa: E402


def _reset() -> None:
    store._tables = {
        name: [dict(row) for row in rows] for name, rows in _ORIGINAL_SEED.items()
    }


@pytest.fixture()
def client():
    _reset()
    with TestClient(app) as test_client:
        yield test_client
    _reset()


def _borrow_t08(client) -> int:
    """登记并批准 T-08 扭矩扳手的借出，返回借用单号。"""
    created = client.post(
        "/api/tools_borrow",
        json={"values": {
            "工具名称": "扭矩扳手",
            "工具编号": "T-08",
            "借用人员": "李四",
            "借用日期": "2026-11-20",
            "计划归还": "2026-11-27",
            "备注说明": "维修单 9 使用",
        }},
    ).json()
    borrow_id = created["entry"]["id"]
    borrowed = client.post(
        f"/api/tools_borrow/{borrow_id}/actions", json={"action": "批准借用"}
    ).json()
    assert borrowed["ok"], borrowed["message"]
    assert borrowed["entry"]["status"] == "已借出"
    return borrow_id


def _upload(client, path: str, file_name: str, content: str, **fields):
    files = {"file": (file_name, content.encode("utf-8"), "text/csv")}
    return client.post(path, files=files, data=fields).json()


def _receipts(client, tool_no: str = "T-08") -> list[dict]:
    return client.get(
        "/api/tools_borrow/return-receipts", params={"tool_no": tool_no}
    ).json()["items"]


# =============================================================
# 预览
# =============================================================

class TestStocktakePreview:
    def test_preview_reports_line_numbers_and_does_not_mutate(self, client):
        borrow_id = _borrow_t08(client)
        before = client.get("/api/tools_borrow").json()["total"]

        content = (
            "工具编号,工具名称,盘点结果,备注\n"
            "T-08,扭矩扳手,实物在库,\n"
            "T-99,液压扳手,实物在库,台账里没有这件\n"
            "T-08,扭矩扳手,账上借用,重复行\n"
        )
        preview = _upload(client, "/api/tools_borrow/stocktake/preview", "盘点.csv", content)

        assert preview["ok"] is True
        assert preview["stage"] == "preview"
        assert preview["header_line"] == 1
        assert [row["line"] for row in preview["rows"]] == [2, 3, 4]
        # 第 3 行编号不在台账，必须报行号错误，不能让盘点员替别的工具消账
        assert preview["errors"] and preview["errors"][0]["line"] == 3
        assert "不在工具借用台账" in preview["errors"][0]["message"]
        # 第 4 行重复编号只跳过，不重复处理
        assert preview["rows"][2]["action"] == "跳过"
        # 预览不能改变借用
        borrow = client.get(f"/api/tools_borrow/{borrow_id}").json()
        assert borrow["status"] == "已借出"
        assert client.get("/api/tools_borrow").json()["total"] == before
        assert _receipts(client) == []

    def test_missing_tool_number_is_an_error_with_line(self, client):
        _borrow_t08(client)
        content = "工具编号,工具名称,盘点结果\n,扭矩扳手,实物在库\n"
        preview = _upload(client, "/api/tools_borrow/stocktake/preview", "缺编号.csv", content)
        assert preview["ok"] is True
        row = preview["rows"][0]
        assert row["line"] == 2
        assert row["action"] == "错误"
        assert "缺少工具编号" in row["message"]

    def test_name_mismatch_blocks_other_tool_writeoff(self, client):
        _borrow_t08(client)
        content = "工具编号,工具名称,盘点结果\nT-08,液压扳手,实物在库\n"
        preview = _upload(client, "/api/tools_borrow/stocktake/preview", "错名.csv", content)
        assert preview["errors"][0]["line"] == 2
        assert "与台账" in preview["errors"][0]["message"]


# =============================================================
# 两份材料只核定一次
# =============================================================

class TestReturnOnceOnly:
    def test_manual_return_is_pending_until_stocktake_verifies(self, client):
        borrow_id = _borrow_t08(client)
        submitted = client.post(
            f"/api/tools_borrow/{borrow_id}/actions", json={"action": "确认归还"}
        ).json()
        assert submitted["ok"] is True
        assert "待核定" in submitted["message"]
        # 只有待核定材料，借用关系没有消失，工具仍在账上
        borrow = client.get(f"/api/tools_borrow/{borrow_id}").json()
        assert borrow["status"] == "已借出"
        receipts = _receipts(client)
        assert len(receipts) == 1 and receipts[0]["状态"] == "待核定"

        eligibility = client.get(
            "/api/tools_borrow/eligibility", params={"tool_no": "T-08"}
        ).json()
        assert eligibility["eligible"] is False
        assert eligibility["pending_receipt_id"] == receipts[0]["id"]

    def test_stocktake_and_manual_material_merge_into_one_receipt(self, client):
        borrow_id = _borrow_t08(client)
        # 先到的是旧借用人的确认归还，只登记待核定
        client.post(f"/api/tools_borrow/{borrow_id}/actions", json={"action": "确认归还"})
        # 后到的是盘点表：实物在库
        content = "工具编号,工具名称,盘点结果\nT-08,扭矩扳手,实物在库\n"
        imported = _upload(
            client, "/api/tools_borrow/stocktake/import", "盘点.csv", content,
            operator="盘点员", remark="11月工具盘点",
        )

        assert imported["ok"] is True
        assert imported["new_receipt_count"] == 1
        receipt = imported["new_receipts"][0]
        assert receipt["状态"] == "已核定"
        assert receipt["有效"] is True
        assert receipt["材料来源"] == "人工归还+盘点回库"
        assert receipt["借用单号"] == borrow_id

        borrow = client.get(f"/api/tools_borrow/{borrow_id}").json()
        assert borrow["status"] == "已归还"
        assert borrow["实际归还"]
        assert borrow["回库凭据"] == receipt["id"]

        # 已归还之后再点确认归还：同一借用只能确认一次
        again = client.post(
            f"/api/tools_borrow/{borrow_id}/actions", json={"action": "确认归还"}
        ).json()
        assert again["ok"] is False
        assert "只能确认一次" in again["message"]
        assert len(_receipts(client)) == 1

    def test_stocktake_first_then_manual_does_not_create_second_receipt(self, client):
        borrow_id = _borrow_t08(client)
        content = "工具编号,工具名称,盘点结果\nT-08,扭矩扳手,实物在库\n"
        first = _upload(client, "/api/tools_borrow/stocktake/import", "盘点.csv", content)
        assert first["new_receipt_count"] == 1

        manual = client.post(
            f"/api/tools_borrow/{borrow_id}/actions", json={"action": "确认归还"}
        ).json()
        assert manual["ok"] is False
        assert "已归还" in manual["message"]
        assert len(_receipts(client)) == 1
        assert borrow_id == _receipts(client)[0]["借用单号"]


# =============================================================
# 维修单领用资格与留痕
# =============================================================

class TestRepairOrderEligibility:
    def test_not_issued_before_verification(self, client):
        borrow_id = _borrow_t08(client)
        client.post(f"/api/tools_borrow/{borrow_id}/actions", json={"action": "确认归还"})

        blocked = client.post(
            "/api/tools_borrow/issue-requests",
            json={"order_id": 5, "tool_no": "T-08", "borrower": "吴九"},
        ).json()
        assert blocked["ok"] is False
        assert "回库未实际核定" in blocked["message"] or "尚未正式收回" in blocked["message"]
        assert blocked["entry"]["eligible"] is False

        # 回库未核定前不能把工具发给任何维修单
        eligibility = client.get(
            "/api/tools_borrow/eligibility", params={"tool_no": "T-08", "order_id": 5}
        ).json()
        assert eligibility["eligible"] is False

    def test_issue_request_after_verification_leaves_full_trace(self, client):
        borrow_id = _borrow_t08(client)
        client.post(f"/api/tools_borrow/{borrow_id}/actions", json={"action": "确认归还"})
        imported = _upload(
            client, "/api/tools_borrow/stocktake/import", "盘点.csv",
            "工具编号,工具名称,盘点结果\nT-08,扭矩扳手,实物在库\n",
        )
        receipt = imported["new_receipts"][0]

        # 下一张维修工单提交领用请求
        issued = client.post(
            "/api/tools_borrow/issue-requests",
            json={"order_id": 5, "tool_no": "T-08", "borrower": "吴九"},
        ).json()
        assert issued["ok"] is True
        assert issued["entry"]["receipt_id"] == receipt["id"]
        assert issued["entry"]["状态"] == "已安排"

        # 维修单详情页：能看到当时的资格判定、原借用记录、回库凭据
        context = client.get("/api/tools_borrow/orders/5/tool-context").json()
        assert context["requests"][0]["eligible"] is True
        assert context["requests"][0]["receipt_id"] == receipt["id"]
        history = context["tool_histories"]["T-08"]
        assert history["borrows"][0]["id"] == borrow_id
        assert history["borrows"][0]["status"] == "已归还"
        assert history["receipts"][0]["id"] == receipt["id"]
        # 对本维修单来说工具仍按已核定的回库凭据安排着；对后一张单才算冲突
        assert history["current_eligibility"]["receipt_id"] == receipt["id"]
        later_eligibility = client.get(
            "/api/tools_borrow/eligibility", params={"tool_no": "T-08", "order_id": 6}
        ).json()
        assert later_eligibility["eligible"] is False
        assert "已安排给维修单 5" in later_eligibility["reason"]

        # 后一张维修单不能同时领同一件工具
        later = client.post(
            "/api/tools_borrow/issue-requests",
            json={"order_id": 6, "tool_no": "T-08", "borrower": "郑十"},
        ).json()
        assert later["ok"] is False
        assert "维修单 5" in later["message"]


# =============================================================
# 重复上传与编号误写
# =============================================================

class TestDuplicateAndTypo:
    def test_reupload_same_table_adds_no_valid_return(self, client):
        borrow_id = _borrow_t08(client)
        content = (
            "工具编号,工具名称,盘点结果\n"
            "T-08,扭矩扳手,实物在库\n"
            "TOOL-0003,激光对中仪,账上借用\n"
        )
        first = _upload(client, "/api/tools_borrow/stocktake/import", "盘点.csv", content)
        assert first["new_receipt_count"] == 1

        second = _upload(client, "/api/tools_borrow/stocktake/import", "盘点-副本.csv", content)
        assert second["ok"] is False
        assert second["duplicate"] is True
        assert second["new_receipt_count"] == 0
        assert len(_receipts(client)) == 1

        # 账上借用的另一件工具保持原状
        tool3 = client.get("/api/tools_borrow/3").json()
        assert tool3["status"] == "已借出"

    def test_typo_t80_is_rejected_and_adds_no_receipt(self, client):
        borrow_id = _borrow_t08(client)
        typo = "工具编号,工具名称,盘点结果\nT-80,扭矩扳手,实物在库\n"
        result = _upload(client, "/api/tools_borrow/stocktake/import", "盘点-T80.csv", typo)
        assert result["ok"] is False
        assert result["new_receipt_count"] == 0
        assert result["errors"][0]["line"] == 2
        assert "不在工具借用台账" in result["errors"][0]["message"]

        borrow = client.get(f"/api/tools_borrow/{borrow_id}").json()
        assert borrow["status"] == "已借出"
        assert _receipts(client) == []

    def test_error_table_cannot_partially_return(self, client):
        """一张表里既有正确行又有错误行时，整表拒绝，不部分回写。"""
        borrow_id = _borrow_t08(client)
        content = (
            "工具编号,工具名称,盘点结果\n"
            "T-08,扭矩扳手,实物在库\n"
            "TOOL-9999,不存在的工具,实物在库\n"
        )
        result = _upload(client, "/api/tools_borrow/stocktake/import", "混合表.csv", content)
        assert result["ok"] is False
        assert result["new_receipt_count"] == 0
        assert client.get(f"/api/tools_borrow/{borrow_id}").json()["status"] == "已借出"
        assert _receipts(client) == []


# =============================================================
# 盘点结果的两种口径
# =============================================================

class TestStocktakeResultKinds:
    def test_on_loan_row_keeps_borrow_untouched(self, client):
        content = (
            "工具编号,工具名称,盘点结果\n"
            "TOOL-0003,激光对中仪,账上借用\n"
        )
        result = _upload(client, "/api/tools_borrow/stocktake/import", "在借.csv", content)
        assert result["ok"] is True
        assert result["new_receipt_count"] == 0
        tool3 = client.get("/api/tools_borrow/3").json()
        assert tool3["status"] == "已借出"
        assert _receipts(client, "TOOL-0003") == []

    def test_unrecognized_result_reports_line(self, client):
        content = "工具编号,工具名称,盘点结果\nTOOL-0003,激光对中仪,不清楚\n"
        preview = _upload(client, "/api/tools_borrow/stocktake/preview", "异常结果.csv", content)
        assert preview["errors"][0]["line"] == 2
        assert "无法识别" in preview["errors"][0]["message"]


# =============================================================
# 重复表与周期
# =============================================================

class TestDuplicateAcrossBorrowCycles:
    def test_same_table_in_new_cycle_returns_new_borrow(self, client):
        """同一工具下个借用周期上传相同的盘点表，应核定新的借用，而不是被判重。"""
        first_borrow = _borrow_t08(client)
        content = "工具编号,工具名称,盘点结果\nT-08,扭矩扳手,实物在库\n"
        first = _upload(client, "/api/tools_borrow/stocktake/import", "周期1.csv", content)
        assert first["new_receipt_count"] == 1

        second_borrow = _borrow_t08(client)
        second = _upload(client, "/api/tools_borrow/stocktake/import", "周期2.csv", content)
        assert second["duplicate"] is False
        assert second["new_receipt_count"] == 1
        assert second["new_receipts"][0]["借用单号"] == second_borrow
        assert client.get(f"/api/tools_borrow/{second_borrow}").json()["status"] == "已归还"

        # 原表再次上传仍然判重
        again = _upload(client, "/api/tools_borrow/stocktake/import", "周期2-副本.csv", content)
        assert again["duplicate"] is True


class TestSupervisorVerify:
    def test_supervisor_can_verify_pending_return(self, client):
        """不依赖盘点表时，设备主管可以核定借用人提交的归还材料。"""
        borrow_id = _borrow_t08(client)
        client.post(f"/api/tools_borrow/{borrow_id}/actions", json={"action": "确认归还"})
        verified = client.post(
            f"/api/tools_borrow/{borrow_id}/actions", json={"action": "核定回库"}
        ).json()
        assert verified["ok"] is True
        assert verified["entry"]["status"] == "已归还"
        receipt = _receipts(client)[0]
        assert receipt["状态"] == "已核定"
        assert receipt["材料来源"] == "人工归还"

        # 核定之后再提交盘点：同一借用不再新增凭据
        result = _upload(
            client, "/api/tools_borrow/stocktake/import", "盘点.csv",
            "工具编号,工具名称,盘点结果\nT-08,扭矩扳手,实物在库\n",
        )
        assert result["ok"] is True
        assert result["new_receipt_count"] == 0
        assert len(_receipts(client)) == 1
