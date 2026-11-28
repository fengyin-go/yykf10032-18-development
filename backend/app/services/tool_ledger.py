"""工具盘点与回库台账：盘点文件解析、回库凭据、维修单领用资格。

回库凭据有两种状态：

- ``待核定``：借用人提交了「确认归还」，或盘点表已上传但尚未确认导入。
  此时借用单仍在``已借出``，只是多了一条待核材料，不能把工具发给下一张维修单。
- ``已核定``：盘点员在盘点表里确认该工具编号的实物在库，或设备主管核定人工归还。
  此时借用单才正式变为``已归还``，工具可以重新安排。

一条借用单最多一张已核定凭据。盘点回库和人工归还同时到达时，
后到的一方只能看到先到一方生成的凭据，不能重复收回。
"""
from __future__ import annotations

import csv
import hashlib
import io
import threading
import json
import unicodedata
from datetime import datetime
from typing import Any

from app.store import store

BORROW_MODULE = "tools_borrow"
RECEIPT_TABLE = "_tool_return_receipts"
BATCH_TABLE = "_stocktake_batches"
REQUEST_TABLE = "_tool_issue_requests"

LOCK = threading.RLock()

RETURNED_STATUS = "已归还"
BORROWED_STATUS = "已借出"
RECEIPT_PENDING = "待核定"
RECEIPT_CONFIRMED = "已核定"

RETURN_SOURCE_STOCKTAKE = "盘点回库"
RETURN_SOURCE_MANUAL = "人工归还"

RESULT_IN_STOCK = "实物在库"
RESULT_ON_LOAN = "账上借用"

_TOOL_HEADERS = {"工具编号", "工具编码", "工具号", "工具代码", "编号", "tool_no", "toolno"}
_RESULT_HEADERS = {"盘点结果", "盘点状态", "状态", "结果", "盘点结论", "stocktake_result", "result"}
_NAME_HEADERS = {"工具名称", "名称", "tool_name"}
_REMARK_HEADERS = {"备注", "备注说明", "remark"}

_IN_STOCK_ALIASES = {
    "实物在库", "在库", "实物库存", "库存", "库内", "在库实物", "已回库",
    "in_stock", "instock", "stock", "in stock",
}
_ON_LOAN_ALIASES = {
    "账上借用", "账上仍在借用", "仍借用", "借用中", "在借", "账上在借", "未回库",
    "on_loan", "onloan", "borrowed", "on loan",
}


class StocktakeError(ValueError):
    """盘点文件整体不可用的错误（例如空文件、无法解码）。"""


def _now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _today() -> str:
    return datetime.now().strftime("%Y-%m-%d")


def normalize_tool_no(value: Any) -> str:
    """工具编号只做全半角统一、去空白和大小写归一，不做模糊匹配。"""
    text = unicodedata.normalize("NFKC", str(value or ""))
    return " ".join(text.split()).casefold()


def _normalize_result(value: Any) -> str | None:
    text = unicodedata.normalize("NFKC", str(value or "")).strip().casefold()
    text = text.replace("_", " ")
    if text in {item.casefold() for item in _IN_STOCK_ALIASES}:
        return RESULT_IN_STOCK
    if text in {item.casefold() for item in _ON_LOAN_ALIASES}:
        return RESULT_ON_LOAN
    return None


def _decode(raw: bytes) -> str:
    for encoding in ("utf-8-sig", "utf-8", "gb18030"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    raise StocktakeError("盘点文件无法解码，请另存为 UTF-8 或 GBK 编码的 CSV")


def _reader_for(text: str) -> "csv._reader":
    try:
        dialect = csv.Sniffer().sniff(text[:4096], delimiters=",;\t")
        return csv.reader(io.StringIO(text), dialect)
    except csv.Error:
        return csv.reader(io.StringIO(text))


def _header_map(cells: list[str]) -> dict[str, int] | None:
    mapping: dict[str, int] = {}
    for index, cell in enumerate(cells):
        key = unicodedata.normalize("NFKC", cell).strip().casefold()
        if key in {item.casefold() for item in _TOOL_HEADERS}:
            mapping["tool"] = index
        elif key in {item.casefold() for item in _RESULT_HEADERS}:
            mapping["result"] = index
        elif key in {item.casefold() for item in _NAME_HEADERS}:
            mapping["name"] = index
        elif key in {item.casefold() for item in _REMARK_HEADERS}:
            mapping["remark"] = index
    if "tool" in mapping and "result" in mapping:
        return mapping
    return None


def _borrow_rows() -> list[dict[str, Any]]:
    return store.rows(BORROW_MODULE)


def _receipt_rows() -> list[dict[str, Any]]:
    return store.rows(RECEIPT_TABLE)


def _batch_rows() -> list[dict[str, Any]]:
    return store.rows(BATCH_TABLE)


def _request_rows() -> list[dict[str, Any]]:
    return store.rows(REQUEST_TABLE)


def _next_id(rows: list[dict[str, Any]]) -> int:
    return max((int(row.get("id", 0)) for row in rows), default=0) + 1


def borrows_for_tool(tool_no: Any) -> list[dict[str, Any]]:
    key = normalize_tool_no(tool_no)
    if not key:
        return []
    return [row for row in _borrow_rows() if normalize_tool_no(row.get("工具编号")) == key]


def receipt_for_borrow(borrow_id: int, *, include_pending: bool = False) -> dict[str, Any] | None:
    """取该借用单的回库凭据；默认只返回已核定且有效的那一张。"""
    for row in _receipt_rows():
        if int(row.get("借用单号", 0)) != borrow_id:
            continue
        if row.get("状态") == RECEIPT_CONFIRMED and row.get("有效"):
            return row
        if include_pending and row.get("状态") == RECEIPT_PENDING:
            return row
    return None


def receipts_for_tool(tool_no: Any, *, include_pending: bool = False) -> list[dict[str, Any]]:
    key = normalize_tool_no(tool_no)
    if not key:
        return []
    return [
        row for row in _receipt_rows()
        if normalize_tool_no(row.get("工具编号")) == key
        and (include_pending or (row.get("状态") == RECEIPT_CONFIRMED and row.get("有效")))
    ]


def allocations_for_tool(tool_no: Any) -> list[dict[str, Any]]:
    key = normalize_tool_no(tool_no)
    return [
        row for row in _request_rows()
        if normalize_tool_no(row.get("工具编号")) == key
        and bool(row.get("eligible"))
        and row.get("状态") == "已安排"
    ]


def _make_receipt(
    borrow: dict[str, Any],
    *,
    source: str,
    operator: str,
    status: str,
    batch_id: int | None = None,
    remark: str = "",
) -> dict[str, Any]:
    rows = _receipt_rows()
    receipt: dict[str, Any] = {
        "id": _next_id(rows),
        "借用单号": int(borrow.get("id", 0)),
        "工具编号": str(borrow.get("工具编号", "")),
        "工具名称": str(borrow.get("工具名称", "")),
        "原借用人员": str(borrow.get("借用人员", "")),
        "原借用日期": str(borrow.get("借用日期", "")),
        "回库方式": source,
        "状态": status,
        "有效": status == RECEIPT_CONFIRMED,
        "材料来源": source,
        "核定人": operator if status == RECEIPT_CONFIRMED else "",
        "提交人": operator,
        "提交时间": _now(),
        "核定时间": _now() if status == RECEIPT_CONFIRMED else "",
        "盘点批次": batch_id,
        "备注": remark,
    }
    rows.append(receipt)
    return receipt


def submit_manual_return(
    borrow: dict[str, Any], operator: str = "", remark: str = ""
) -> tuple[dict[str, Any] | None, str]:
    """借用人/班组提交「确认归还」：只登记待核定材料，不正式收回。"""
    with LOCK:
        borrow_id = int(borrow.get("id", 0))
        if borrow.get("status") == RETURNED_STATUS:
            existing = receipt_for_borrow(borrow_id, include_pending=True)
            receipt_text = f"回库凭据 #{existing['id']}" if existing else "归还记录"
            return None, f"借用单 {borrow_id} 已归还（{receipt_text}），同一借用只能确认一次"
        if borrow.get("status") != BORROWED_STATUS:
            return None, (
                f"借用单 {borrow_id} 当前为「{borrow.get('status')}」，尚未批准借出，不能提交归还"
            )
        confirmed = receipt_for_borrow(borrow_id)
        if confirmed is not None:
            return None, (
                f"借用单 {borrow_id} 已有已核定回库凭据 #{confirmed['id']}"
                f"（{confirmed.get('回库方式')}），同一借用只能确认一次"
            )
        pending = receipt_for_borrow(borrow_id, include_pending=True)
        if pending is not None:
            return None, (
                f"借用单 {borrow_id} 的归还确认已提交（凭据 #{pending['id']}），"
                "正在等待回库核定，不能重复提交"
            )
        receipt = _make_receipt(
            borrow,
            source=RETURN_SOURCE_MANUAL,
            operator=operator or str(borrow.get("借用人员", "")),
            status=RECEIPT_PENDING,
            remark=remark or "借用人提交确认归还，等待回库核定",
        )
        borrow["归还申请"] = RECEIPT_PENDING
        borrow["归还申请时间"] = receipt["提交时间"]
        return receipt, (
            f"借用单 {borrow_id} 已受理归还确认（待核定凭据 #{receipt['id']}）；"
            "回库核定前工具仍在账上借用，不能安排给维修单"
        )


def verify_return(
    borrow: dict[str, Any],
    *,
    source: str,
    operator: str,
    batch_id: int | None = None,
    remark: str = "",
) -> tuple[dict[str, Any] | None, str]:
    """正式核定回库：把待核材料（若有）转为唯一一张已核定凭据。"""
    with LOCK:
        borrow_id = int(borrow.get("id", 0))
        confirmed = receipt_for_borrow(borrow_id)
        if confirmed is not None:
            return None, (
                f"借用单 {borrow_id} 已有回库凭据 #{confirmed['id']}"
                f"（{confirmed.get('回库方式')}，{confirmed.get('核定时间')}），"
                "同一借用只正式收回一次"
            )
        if borrow.get("status") != BORROWED_STATUS:
            return None, (
                f"借用单 {borrow_id} 当前为「{borrow.get('status')}」，没有可核定的在借记录"
            )

        pending = receipt_for_borrow(borrow_id, include_pending=True)
        if pending is None:
            receipt = _make_receipt(
                borrow,
                source=source,
                operator=operator,
                status=RECEIPT_CONFIRMED,
                batch_id=batch_id,
                remark=remark,
            )
            materials = source
        else:
            # 盘点回库和人工归还是同一件归还的两份材料，合并成一张凭据。
            receipt = pending
            receipt["状态"] = RECEIPT_CONFIRMED
            receipt["有效"] = True
            receipt["回库方式"] = source
            previous = str(pending.get("材料来源") or "")
            receipt["材料来源"] = (
                previous if previous == source else f"{previous}+{source}"
            )
            receipt["核定人"] = operator
            receipt["核定时间"] = _now()
            receipt["盘点批次"] = batch_id
            if remark:
                receipt["备注"] = remark
            materials = receipt["材料来源"]

        borrow["status"] = RETURNED_STATUS
        borrow["pending"] = False
        borrow["实际归还"] = _today()
        borrow["工具状态"] = "在库"
        borrow["回库凭据"] = receipt["id"]
        borrow["回库方式"] = receipt["回库方式"]
        borrow["回库核定时间"] = receipt["核定时间"]
        borrow["归还申请"] = RECEIPT_CONFIRMED
        return receipt, (
            f"借用单 {borrow_id} 已正式收回，回库凭据 #{receipt['id']}"
            f"（{materials}，核定人 {operator or '系统'}）"
        )


# =============================================================================
# 盘点文件解析与预览（只读）
# =============================================================================

def parse_stocktake(raw: bytes, file_name: str = "") -> dict[str, Any]:
    """解析盘点文件并生成逐行核对结果，不写 store。

    每行带文件行号，预览阶段就能定位编号、结果或名称错误。
    """
    text = _decode(raw)
    reader = _reader_for(text)
    mapping: dict[str, int] | None = None
    rows: list[dict[str, Any]] = []
    header_line = 0
    data_count = 0
    seen_tool_keys: dict[str, int] = {}

    def add_issue(target: list[dict[str, Any]], line_no: int, message: str, tool_raw: str) -> None:
        target.append({"line": line_no, "message": message, "tool_no": tool_raw})

    for cells_raw in reader:
        line_no = reader.line_num
        cells = [unicodedata.normalize("NFKC", cell).strip() for cell in cells_raw]
        if not any(cells):
            continue

        if mapping is None and header_line == 0:
            candidate = _header_map(cells)
            if candidate is not None:
                mapping = candidate
                header_line = line_no
                continue
            # 没有表头时按模板顺序读：工具编号、盘点结果、备注
            mapping = {"tool": 0, "result": 1, "remark": 2}

        data_count += 1
        tool_idx = mapping.get("tool", 0)
        result_idx = mapping.get("result", 1)
        name_idx = mapping.get("name")
        remark_idx = mapping.get("remark")

        tool_raw = cells[tool_idx] if tool_idx < len(cells) else ""
        result_raw = cells[result_idx] if result_idx < len(cells) else ""
        name_raw = cells[name_idx] if name_idx is not None and name_idx < len(cells) else ""
        remark = cells[remark_idx] if remark_idx is not None and remark_idx < len(cells) else ""

        issues: list[dict[str, Any]] = []
        warnings: list[dict[str, Any]] = []

        row: dict[str, Any] = {
            "line": line_no,
            "tool_no": tool_raw,
            "tool_name": name_raw,
            "result": "",
            "remark": remark,
            "ledger_status": "",
            "borrow_id": None,
            "resolved_borrow_id": None,
            "borrower": "",
            "action": "错误",
            "message": "",
            "errors": issues,
            "warnings": warnings,
        }

        result = _normalize_result(result_raw)
        if not tool_raw.strip():
            add_issue(issues, line_no, "缺少工具编号，盘点员不能替未写编号的工具确认回库", tool_raw)
        if result is None:
            add_issue(
                issues,
                line_no,
                f"盘点结果「{result_raw}」无法识别，只能填写「{RESULT_IN_STOCK}」或「{RESULT_ON_LOAN}」",
                tool_raw,
            )
        row["result"] = result or result_raw
        if issues:
            row["message"] = "；".join(item["message"] for item in issues)
            rows.append(row)
            continue

        key = normalize_tool_no(tool_raw)
        if key in seen_tool_keys:
            add_issue(
                warnings, line_no,
                f"与第 {seen_tool_keys[key]} 行工具编号重复，本行不重复处理", tool_raw,
            )
            row["action"] = "跳过"
            row["message"] = warnings[-1]["message"]
            rows.append(row)
            continue
        seen_tool_keys[key] = line_no

        matches = [
            item for item in _borrow_rows()
            if normalize_tool_no(item.get("工具编号")) == key
        ]
        if not matches:
            add_issue(
                issues, line_no,
                f"工具编号「{tool_raw}」不在工具借用台账，不能替其他工具消账",
                tool_raw,
            )
            row["action"] = "错误"
            row["message"] = issues[-1]["message"]
            rows.append(row)
            continue

        active = [item for item in matches if item.get("status") == BORROWED_STATUS]
        latest = max(matches, key=lambda item: int(item.get("id", 0)))
        row["ledger_status"] = str(latest.get("status", ""))
        row["borrower"] = str(latest.get("借用人员", ""))
        row["resolved_borrow_id"] = int(latest.get("id", 0))

        target: dict[str, Any] | None = None
        if active:
            if len(active) > 1:
                add_issue(
                    issues, line_no,
                    "同一工具编号存在多条在借记录（借用单 "
                    + "、".join(str(item.get("id")) for item in active)
                    + "），无法确定回库对象",
                    tool_raw,
                )
                row["action"] = "错误"
                row["message"] = issues[-1]["message"]
                rows.append(row)
                continue
            target = active[0]
            row["borrow_id"] = int(target.get("id", 0))
            row["ledger_status"] = str(target.get("status", ""))
            row["borrower"] = str(target.get("借用人员", ""))

        ledger_name = str(target.get("工具名称", "")) if target else str(latest.get("工具名称", ""))
        if name_raw and ledger_name and unicodedata.normalize("NFKC", name_raw).strip() != ledger_name:
            add_issue(
                issues, line_no,
                f"工具名称「{name_raw}」与台账「{ledger_name}」不一致，编号与实物无法对应",
                tool_raw,
            )
            row["action"] = "错误"
            row["message"] = issues[-1]["message"]
            rows.append(row)
            continue

        if result == RESULT_ON_LOAN:
            if target is not None:
                row["action"] = "保持借用"
                row["message"] = (
                    f"账上仍由 {target.get('借用人员')} 借用（借用单 {target.get('id')}），"
                    "本次盘点不生成回库凭据"
                )
            else:
                add_issue(
                    warnings, line_no,
                    "账上无在借记录，该行只登记盘点结果，不改变借用", tool_raw,
                )
                row["action"] = "跳过"
                row["message"] = warnings[-1]["message"]
            rows.append(row)
            continue

        # result == 实物在库
        if target is None:
            if latest.get("status") == RETURNED_STATUS:
                add_issue(
                    warnings, line_no,
                    f"工具台账已由借用单 {latest.get('id')} 归还，无需重复回库", tool_raw,
                )
            else:
                add_issue(
                    warnings, line_no,
                    f"工具台账当前为「{latest.get('status')}」，没有在借记录，本次不回写借用",
                    tool_raw,
                )
            row["action"] = "跳过"
            row["message"] = warnings[-1]["message"]
            rows.append(row)
            continue

        confirmed = receipt_for_borrow(int(target.get("id", 0)))
        if confirmed is not None:
            add_issue(
                warnings, line_no,
                f"借用单 {target.get('id')} 已有回库凭据 #{confirmed['id']}"
                f"（{confirmed.get('回库方式')}），重复材料不再新增",
                tool_raw,
            )
            row["action"] = "跳过"
            row["message"] = warnings[-1]["message"]
            rows.append(row)
            continue

        pending = receipt_for_borrow(int(target.get("id", 0)), include_pending=True)
        if pending is not None:
            row["action"] = "回库"
            row["message"] = (
                f"借用单 {target.get('id')}（{target.get('借用人员')}）盘点实物在库，"
                f"将与前一步人工归还材料（凭据 #{pending['id']}）合并为一次核定"
            )
            row["warnings"].append({
                "line": line_no,
                "message": "该借用已有待核定的归还确认，本次盘点核定后只生成一张回库凭据",
                "tool_no": tool_raw,
            })
            rows.append(row)
            continue

        row["action"] = "回库"
        row["message"] = (
            f"借用单 {target.get('id')}（{target.get('借用人员')}）盘点实物在库，"
            "确认导入后生成回库凭据并正式收回"
        )
        rows.append(row)

    if not rows and data_count == 0:
        raise StocktakeError("盘点文件没有数据行")

    # 指纹覆盖「编号 + 盘点结果 + 该行实际对应的借用单」：
    # - 再次上传原表时（无论导入前后）对应借用单不变，指纹一致，直接判重；
    # - 同一工具下个借用周期的新表对应的是新的借用单，指纹不同，可以正常核定。
    # 即使指纹判重失效，按借用单核定回库本身也是幂等的，不会产生第二张有效凭据。
    content_hash = hashlib.sha256(
        json.dumps(
            sorted(
                (
                    normalize_tool_no(row["tool_no"]),
                    str(row["result"]),
                    int(row.get("resolved_borrow_id") or 0),
                )
                for row in rows
                if row.get("tool_no")
            ),
            ensure_ascii=False,
        ).encode("utf-8")
    ).hexdigest()

    errors = [issue for row in rows for issue in row["errors"]]
    warnings = [issue for row in rows for issue in row["warnings"]]
    counts = {
        "data_rows": len(rows),
        "in_stock": sum(1 for row in rows if row.get("result") == RESULT_IN_STOCK),
        "on_loan": sum(1 for row in rows if row.get("result") == RESULT_ON_LOAN),
        "to_return": sum(1 for row in rows if row.get("action") == "回库"),
        "kept_borrowed": sum(1 for row in rows if row.get("action") == "保持借用"),
        "skipped": sum(1 for row in rows if row.get("action") == "跳过"),
        "errors": len(errors),
        "warnings": len(warnings),
    }
    return {
        "ok": True,
        "file_name": file_name,
        "header_line": header_line,
        "content_hash": content_hash,
        "counts": counts,
        "rows": rows,
        "errors": errors,
        "warnings": warnings,
        "message": (
            f"已解析 {len(rows)} 行：可回库 {counts['to_return']} 行，"
            f"账上借用 {counts['kept_borrowed']} 行，错误 {counts['errors']} 行"
        ),
    }


def preview_stocktake(raw: bytes, file_name: str = "") -> dict[str, Any]:
    return parse_stocktake(raw, file_name)


# =============================================================================
# 盘点导入（确认后写入）
# =============================================================================

def import_stocktake(
    raw: bytes,
    file_name: str = "",
    *,
    operator: str = "盘点员",
    remark: str = "",
) -> dict[str, Any]:
    """确认导入盘点文件。

    - 只为``实物在库``且编号唯一命中的行核定回库，其他行只报行级结果；
    - 内容指纹相同的表重复上传时直接返回重复结果，不新增有效回库；
    - 同一借用即使人工归还和盘点回库同时到达，也只生成一张凭据。
    """
    with LOCK:
        preview = parse_stocktake(raw, file_name)
        content_hash = preview["content_hash"]

        existing_batch = next(
            (batch for batch in _batch_rows() if batch.get("内容指纹") == content_hash),
            None,
        )
        if existing_batch is not None:
            return {
                "ok": False,
                "duplicate": True,
                "message": (
                    f"盘点表「{file_name or '未命名'}」与批次 #{existing_batch['id']} 内容相同，"
                    "此前已导入，本次未新增任何回库凭据"
                ),
                "batch_id": existing_batch["id"],
                "new_receipts": [],
                "skipped": [],
                "errors": [],
                "new_receipt_count": 0,
                "applied": False,
                "preview": preview,
            }

        if preview["errors"]:
            return {
                "ok": False,
                "duplicate": False,
                "applied": False,
                "message": (
                    f"盘点表有 {len(preview['errors'])} 行错误（"
                    + "；".join(
                        f"第 {issue['line']} 行 {issue['message']}"
                        for issue in preview["errors"][:3]
                    )
                    + "），已整表拒绝导入，未修改任何借用记录"
                ),
                "batch_id": None,
                "new_receipts": [],
                "skipped": [],
                "errors": preview["errors"],
                "new_receipt_count": 0,
                "preview": preview,
            }

        new_receipts: list[dict[str, Any]] = []
        skipped: list[dict[str, Any]] = []
        batch_id = _next_id(_batch_rows())

        for row in preview["rows"]:
            if row.get("action") in ("跳过", "错误"):
                skipped.append({
                    "line": row.get("line"),
                    "tool_no": row.get("tool_no"),
                    "message": row.get("message", ""),
                    "reason": "跳过" if row.get("action") == "跳过" else "错误",
                })
                continue
            if row.get("action") != "回库":
                continue

            borrow = store.find(BORROW_MODULE, int(row["borrow_id"]))
            if borrow is None or borrow.get("status") != BORROWED_STATUS:
                skipped.append({
                    "line": row.get("line"),
                    "tool_no": row.get("tool_no"),
                    "message": "确认导入时借用单状态已变化，未生成回库凭据",
                    "reason": "状态变化",
                })
                continue

            receipt, message = verify_return(
                borrow,
                source=RETURN_SOURCE_STOCKTAKE,
                operator=operator or "盘点员",
                batch_id=batch_id,
                remark=remark or f"盘点表 {file_name or '未命名'} 第 {row.get('line')} 行",
            )
            if receipt is None:
                skipped.append({
                    "line": row.get("line"),
                    "tool_no": row.get("tool_no"),
                    "message": message,
                    "reason": "重复",
                })
                continue
            new_receipts.append(receipt)

        batches = _batch_rows()
        batches.append({
            "id": batch_id,
            "文件名": file_name or "未命名",
            "内容指纹": content_hash,
            "盘点人": operator or "盘点员",
            "导入时间": _now(),
            "数据行数": len(preview["rows"]),
            "新增回库数": len(new_receipts),
            "跳过行数": len(skipped),
            "错误行数": 0,
            "状态": "已导入",
            "备注": remark,
        })

        return {
            "ok": True,
            "duplicate": False,
            "applied": bool(new_receipts),
            "message": (
                f"盘点表导入完成：新增回库凭据 {len(new_receipts)} 张，"
                f"跳过 {len(skipped)} 行；账上仍借用的工具没有生成回库"
            ),
            "batch_id": batch_id,
            "new_receipts": new_receipts,
            "skipped": skipped,
            "errors": [],
            "new_receipt_count": len(new_receipts),
            "preview": preview,
        }


# =============================================================================
# 回库凭据查询
# =============================================================================

def list_receipts(
    *, tool_no: str | None = None, borrow_id: int | None = None
) -> dict[str, Any]:
    rows = list(_receipt_rows())
    if tool_no:
        key = normalize_tool_no(tool_no)
        rows = [row for row in rows if normalize_tool_no(row.get("工具编号")) == key]
    if borrow_id is not None:
        rows = [row for row in rows if int(row.get("借用单号", 0)) == borrow_id]
    rows = sorted(rows, key=lambda row: int(row.get("id", 0)), reverse=True)
    return {
        "items": rows,
        "total": len(rows),
        "summary": {
            "已核定凭据": sum(1 for row in rows if row.get("状态") == RECEIPT_CONFIRMED),
            "待核定材料": sum(1 for row in rows if row.get("状态") == RECEIPT_PENDING),
            "盘点回库": sum(1 for row in rows if row.get("回库方式") == RETURN_SOURCE_STOCKTAKE),
            "人工归还": sum(1 for row in rows if row.get("回库方式") == RETURN_SOURCE_MANUAL),
        },
    }


def list_batches() -> dict[str, Any]:
    rows = sorted(_batch_rows(), key=lambda row: int(row.get("id", 0)), reverse=True)
    return {"items": rows, "total": len(rows)}


# =============================================================================
# 维修单领用资格
# =============================================================================

def check_tool_eligibility(tool_no: Any, order_id: int | None = None) -> dict[str, Any]:
    """检查某工具当前能否安排给维修单：必须有已核定回库凭据，且无其他在借。"""
    key = normalize_tool_no(tool_no)
    result: dict[str, Any] = {
        "tool_no": str(tool_no or "").strip(),
        "eligible": False,
        "reason": "",
        "receipt_id": None,
        "borrow_id": None,
        "pending_receipt_id": None,
        "allocated_order_id": None,
        "checked_at": _now(),
    }
    if not key:
        result["reason"] = "缺少工具编号"
        return result

    borrows = borrows_for_tool(tool_no)
    if not borrows:
        result["reason"] = f"工具编号「{result['tool_no']}」不在工具借用台账"
        return result

    active = [row for row in borrows if row.get("status") == BORROWED_STATUS]
    if active:
        borrow = active[0]
        result["borrow_id"] = int(borrow.get("id", 0))
        pending = receipt_for_borrow(int(borrow.get("id", 0)), include_pending=True)
        if pending is not None and pending.get("状态") == RECEIPT_PENDING:
            result["pending_receipt_id"] = int(pending.get("id", 0))
            result["reason"] = (
                f"借用单 {borrow.get('id')} 的归还材料待核定（凭据 #{pending.get('id')}），"
                "回库未实际核定前不能发给维修单"
            )
        else:
            result["reason"] = (
                f"工具仍在借用（借用单 {borrow.get('id')}，借用人 {borrow.get('借用人员')}），"
                "尚未正式收回"
            )
        return result

    receipts = receipts_for_tool(tool_no)
    if not receipts:
        pending = receipts_for_tool(tool_no, include_pending=True)
        if pending:
            result["pending_receipt_id"] = int(pending[0].get("id", 0))
            result["reason"] = "归还材料已提交但尚未核定，不能安排给维修单"
        else:
            result["reason"] = "没有已核定的回库凭据，不能安排给维修单"
        return result

    latest_receipt = max(receipts, key=lambda row: int(row.get("id", 0)))
    result["receipt_id"] = int(latest_receipt.get("id", 0))
    result["borrow_id"] = int(latest_receipt.get("借用单号", 0))

    allocations = [
        row for row in allocations_for_tool(tool_no)
        if order_id is not None and int(row.get("维修单号", 0)) != order_id
    ]
    if allocations:
        other = allocations[0]
        result["allocated_order_id"] = int(other.get("维修单号", 0))
        result["reason"] = (
            f"工具已安排给维修单 {other.get('维修单号')}（领用请求 #{other.get('id')}），"
            "不能同时发给后一张维修单"
        )
        return result

    result["eligible"] = True
    result["reason"] = (
        f"已核对回库凭据 #{latest_receipt['id']}"
        f"（{latest_receipt.get('回库方式')}，核定于 {latest_receipt.get('核定时间')}），"
        "可以安排给本维修单"
    )
    return result


def submit_issue_request(
    order_id: int,
    tool_no: str,
    *,
    borrower: str = "",
    remark: str = "",
) -> tuple[dict[str, Any] | None, str]:
    """为维修单提交工具领用请求，并把提交当刻的资格判定固化下来。"""
    with LOCK:
        order = store.find("repair_order", order_id)
        if order is None:
            return None, f"维修单 {order_id} 不存在或已归档"
        if not str(tool_no or "").strip():
            return None, "缺少工具编号"

        eligibility = check_tool_eligibility(tool_no, order_id)
        requests = _request_rows()
        request: dict[str, Any] = {
            "id": _next_id(requests),
            "维修单号": order_id,
            "工具编号": str(tool_no).strip(),
            "借用人员": borrower or str(order.get("维修人员", "")),
            "提交时间": eligibility["checked_at"],
            "eligible": eligibility["eligible"],
            "reason": eligibility["reason"],
            "receipt_id": eligibility["receipt_id"],
            "borrow_id": eligibility["borrow_id"],
            "pending_receipt_id": eligibility["pending_receipt_id"],
            "状态": "已安排" if eligibility["eligible"] else "未通过",
            "备注": remark,
        }
        requests.append(request)
        if eligibility["eligible"]:
            return request, (
                f"维修单 {order_id} 已核对回库凭据 #{eligibility['receipt_id']}，"
                f"工具 {request['工具编号']} 已安排给本维修单"
            )
        return request, f"维修单 {order_id} 领用请求未通过：{eligibility['reason']}"


def repair_order_tool_context(order_id: int) -> dict[str, Any] | None:
    """维修单详情：领用请求 + 涉及工具的借用/回库记录 + 当前资格。"""
    order = store.find("repair_order", order_id)
    if order is None:
        return None

    requests = sorted(
        (row for row in _request_rows() if int(row.get("维修单号", 0)) == order_id),
        key=lambda row: int(row.get("id", 0)),
        reverse=True,
    )
    tool_numbers: list[str] = []
    for row in requests:
        tool_no = str(row.get("工具编号", ""))
        key = normalize_tool_no(tool_no)
        if key and key not in {normalize_tool_no(item) for item in tool_numbers}:
            tool_numbers.append(tool_no)

    histories: dict[str, Any] = {}
    for tool_no in tool_numbers:
        histories[tool_no] = {
            "tool_no": tool_no,
            "borrows": sorted(
                borrows_for_tool(tool_no), key=lambda row: int(row.get("id", 0))
            ),
            "receipts": sorted(
                receipts_for_tool(tool_no, include_pending=True),
                key=lambda row: int(row.get("id", 0)),
            ),
            "current_eligibility": check_tool_eligibility(tool_no, order_id),
        }

    return {
        "ok": True,
        "order": order,
        "requests": requests,
        "tool_histories": histories,
        "message": f"维修单 {order_id} 工具领用请求 {len(requests)} 条",
    }
