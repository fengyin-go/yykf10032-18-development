"""工具盘点与回库接口：上传预览、确认导入、回库凭据查询、维修单领用资格。"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, File, Form, HTTPException, Query, UploadFile
from pydantic import BaseModel

from app.schemas import ActionResult
from app.services.tool_ledger import (
    StocktakeError,
    check_tool_eligibility,
    import_stocktake,
    list_batches,
    list_receipts,
    preview_stocktake,
    repair_order_tool_context,
    submit_issue_request,
)

router = APIRouter(prefix="/api/tools_borrow", tags=["工具盘点与回库"])

MAX_UPLOAD_BYTES = 2 * 1024 * 1024


class IssueRequestPayload(BaseModel):
    order_id: int
    tool_no: str
    borrower: str | None = None
    remark: str | None = None


class StocktakeTextPayload(BaseModel):
    """便于接口调试和脚本调用：直接提交 CSV 文本而不是 multipart 文件。"""

    content: str
    file_name: str | None = None
    operator: str | None = None
    remark: str | None = None


async def _read_upload(file: UploadFile) -> bytes:
    raw = await file.read()
    if not raw:
        raise HTTPException(status_code=400, detail="盘点文件为空，请上传 CSV 文件")
    if len(raw) > MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail="盘点文件超过 2MB，请拆分后上传")
    return raw


@router.post("/stocktake/preview", response_model=dict)
async def preview_stocktake_file(
    file: UploadFile = File(...),
    operator: str = Form(default=""),
) -> dict[str, Any]:
    """上传盘点文件并逐行预览：只解析不改借用，报错带文件行号。"""
    raw = await _read_upload(file)
    try:
        preview = preview_stocktake(raw, file.filename or "")
    except StocktakeError as error:
        return {
            "ok": False,
            "file_name": file.filename or "",
            "counts": {},
            "rows": [],
            "errors": [{"line": 0, "message": str(error), "tool_no": ""}],
            "warnings": [],
            "content_hash": "",
            "message": str(error),
            "operator": operator,
        }
    preview["operator"] = operator
    preview["stage"] = "preview"
    return preview


@router.post("/stocktake/import", response_model=dict)
async def import_stocktake_file(
    file: UploadFile = File(...),
    operator: str = Form(default="盘点员"),
    remark: str = Form(default=""),
) -> dict[str, Any]:
    """确认导入盘点文件：逐行核定回库，重复表或错误表都不写借用。"""
    raw = await _read_upload(file)
    try:
        result = import_stocktake(
            raw, file.filename or "", operator=operator or "盘点员", remark=remark
        )
    except StocktakeError as error:
        return {
            "ok": False,
            "duplicate": False,
            "message": str(error),
            "batch_id": None,
            "new_receipts": [],
            "skipped": [],
            "errors": [{"line": 0, "message": str(error), "tool_no": ""}],
            "new_receipt_count": 0,
            "preview": None,
        }
    result["stage"] = "import"
    return result


@router.get("/stocktake/batches", response_model=dict)
def stocktake_batches() -> dict[str, Any]:
    return list_batches()


@router.post("/stocktake/preview-text", response_model=dict)
def preview_stocktake_text(payload: StocktakeTextPayload) -> dict[str, Any]:
    """CSV 文本预览（脚本/调试用），与上传文件走同一套解析。"""
    try:
        preview = preview_stocktake(
            payload.content.encode("utf-8"), payload.file_name or "文本盘点表"
        )
    except StocktakeError as error:
        return {
            "ok": False, "file_name": payload.file_name or "", "counts": {},
            "rows": [], "errors": [{"line": 0, "message": str(error), "tool_no": ""}],
            "warnings": [], "content_hash": "", "message": str(error),
        }
    preview["operator"] = payload.operator or ""
    preview["stage"] = "preview"
    return preview


@router.post("/stocktake/import-text", response_model=dict)
def import_stocktake_text(payload: StocktakeTextPayload) -> dict[str, Any]:
    """CSV 文本确认导入（脚本/调试用），与上传文件走同一套核定逻辑。"""
    try:
        result = import_stocktake(
            payload.content.encode("utf-8"),
            payload.file_name or "文本盘点表",
            operator=payload.operator or "盘点员",
            remark=payload.remark or "",
        )
    except StocktakeError as error:
        return {
            "ok": False, "duplicate": False, "message": str(error), "batch_id": None,
            "new_receipts": [], "skipped": [],
            "errors": [{"line": 0, "message": str(error), "tool_no": ""}],
            "new_receipt_count": 0, "preview": None,
        }
    result["stage"] = "import"
    return result


@router.get("/return-receipts", response_model=dict)
def return_receipts(
    tool_no: str | None = Query(default=None),
    borrow_id: int | None = Query(default=None),
) -> dict[str, Any]:
    return list_receipts(tool_no=tool_no, borrow_id=borrow_id)


@router.get("/eligibility", response_model=dict)
def tool_eligibility(
    tool_no: str = Query(...),
    order_id: int | None = Query(default=None),
) -> dict[str, Any]:
    return check_tool_eligibility(tool_no, order_id)


@router.post("/issue-requests", response_model=ActionResult)
def create_issue_request(payload: IssueRequestPayload) -> ActionResult:
    """维修单提交领用请求：先核对回库凭据，再决定能否安排。"""
    request, message = submit_issue_request(
        payload.order_id,
        payload.tool_no,
        borrower=payload.borrower or "",
        remark=payload.remark or "",
    )
    return ActionResult(ok=bool(request and request.get("eligible")), message=message, entry=request)


@router.get("/orders/{order_id}/tool-context", response_model=dict)
def order_tool_context(order_id: int) -> dict[str, Any]:
    """维修单工具详情：领用请求、原借用与回库凭据、当前资格。"""
    context = repair_order_tool_context(order_id)
    if context is None:
        raise HTTPException(status_code=404, detail=f"维修单 {order_id} 不存在或已归档")
    return context
