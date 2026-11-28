"""工具借用领域服务：借用流转之外接入回库台账，归还只认一次核定。"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.services.tool_ledger import (
    LOCK,
    RETURN_SOURCE_MANUAL,
    list_receipts,
    receipt_for_borrow,
    submit_manual_return,
    verify_return,
)


class ToolsBorrowService(BaseModuleService):
    MODULE = "tools_borrow"
    ENTITY = "借用单"
    OPERATION_TERM = "批准借用"
    LIST_FIELDS = ["工具名称", "工具编号", "借用人员", "借用日期", "计划归还", "实际归还", "工具状态", "备注说明"]
    REQUIRED_FIELDS = ["工具名称", "工具编号", "借用人员"]
    STATUS_ORDER = ["草稿", "待批准", "已借出", "已归还"]
    ACTION_RULES = {"批准借用": "已借出", "申请延期": "草稿", "确认归还": "已归还"}
    ACTION_RULES = {"批准借用": "已借出", "申请延期": "草稿", "确认归还": "已归还", "核定回库": "已归还"}
    NEGATIVE_ACTIONS = []

    def run_action(self, entry_id: int, action: str) -> tuple[dict[str, Any] | None, str]:
        if action == "确认归还":
            # 借用人提交的归还只是一份待核材料：登记凭据，但不改借用状态。
            with LOCK:
                entry = self.get_entry(entry_id)
                if entry is None:
                    return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
                receipt, message = submit_manual_return(entry)
                if receipt is None:
                    return None, message
                return entry, message
        if action == "核定回库":
            # 设备主管核定回库：把待核材料转为唯一一张有效凭据并正式收回。
            with LOCK:
                entry = self.get_entry(entry_id)
                if entry is None:
                    return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
                receipt, message = verify_return(
                    entry,
                    source=RETURN_SOURCE_MANUAL,
                    operator="设备主管",
                    remark="设备主管核定人工归还",
                )
                if receipt is None:
                    return None, message
                return entry, message
        if action == "批准借用":
            # 借出前同一工具只能有一条在借记录，避免一份盘点材料对多条借用消账。
            with LOCK:
                entry = self.get_entry(entry_id)
                if entry is None:
                    return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
                tool_no = str(entry.get("工具编号", "")).strip()
                others = [
                    row for row in self.list_entries(page=1, size=1_000_000)[0]
                    if row.get("id") != entry_id
                    and str(row.get("工具编号", "")).strip().casefold() == tool_no.casefold()
                    and row.get("status") == "已借出"
                ]
                if others:
                    return None, (
                        f"工具 {tool_no} 仍在借用单 {others[0].get('id')} 的借用期内，"
                        "同一工具不能重复借出"
                    )
                if tool_no and entry.get("status") == "待批准":
                    if receipt_for_borrow(entry_id) is None:
                        receipt = receipt_for_borrow(entry_id, include_pending=True)
                        if receipt is not None and receipt.get("状态") == "待核定":
                            return None, (
                                f"借用单 {entry_id} 还有待核定的归还材料 #{receipt['id']}，"
                                "请先完成回库核定"
                            )
                return super().run_action(entry_id, action)
        return super().run_action(entry_id, action)

    def domain_snapshot(self) -> dict[str, Any]:
        snapshot = super().domain_snapshot()
        snapshot["return_receipts"] = list_receipts()["summary"]
        return snapshot

    def return_receipt(self, entry_id: int) -> dict[str, Any] | None:
        return receipt_for_borrow(entry_id, include_pending=True)

