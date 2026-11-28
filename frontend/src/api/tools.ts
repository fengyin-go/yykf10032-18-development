/** 工具盘点、回库凭据与维修单领用资格的接口封装。 */
import { request } from './client'

export type StocktakeRow = {
  line: number
  tool_no: string
  tool_name: string
  result: string
  remark: string
  ledger_status: string
  borrow_id: number | null
  borrower: string
  action: string
  message: string
  errors: { line: number; message: string; tool_no: string }[]
  warnings: { line: number; message: string; tool_no: string }[]
}

export type StocktakePreview = {
  ok: boolean
  file_name: string
  header_line: number
  content_hash: string
  counts: {
    data_rows?: number
    in_stock?: number
    on_loan?: number
    to_return?: number
    kept_borrowed?: number
    skipped?: number
    errors?: number
    warnings?: number
  }
  rows: StocktakeRow[]
  errors: { line: number; message: string; tool_no: string }[]
  warnings: { line: number; message: string; tool_no: string }[]
  message: string
  stage?: string
}

export type ReturnReceipt = {
  id: number
  借用单号: number
  工具编号: string
  工具名称: string
  原借用人员: string
  原借用日期: string
  回库方式: string
  材料来源: string
  状态: string
  有效: boolean
  核定人: string
  提交时间: string
  核定时间: string
  盘点批次: number | null
  备注: string
}

export type StocktakeImportResult = {
  ok: boolean
  duplicate: boolean
  applied: boolean
  message: string
  batch_id: number | null
  new_receipts: ReturnReceipt[]
  skipped: { line: number; tool_no: string; message: string; reason: string }[]
  errors: { line: number; message: string; tool_no: string }[]
  new_receipt_count: number
  preview: StocktakePreview | null
  stage?: string
}

export type Eligibility = {
  tool_no: string
  eligible: boolean
  reason: string
  receipt_id: number | null
  borrow_id: number | null
  pending_receipt_id: number | null
  allocated_order_id: number | null
  checked_at: string
}

export type IssueRequest = {
  id: number
  维修单号: number
  工具编号: string
  借用人员: string
  提交时间: string
  eligible: boolean
  reason: string
  receipt_id: number | null
  borrow_id: number | null
  pending_receipt_id: number | null
  状态: string
  备注: string
}

export type OrderToolContext = {
  ok: boolean
  order: Record<string, unknown>
  requests: IssueRequest[]
  tool_histories: Record<
    string,
    {
      tool_no: string
      borrows: Record<string, unknown>[]
      receipts: ReturnReceipt[]
      current_eligibility: Eligibility
    }
  >
  message: string
}

async function postForm(path: string, file: File, fields: Record<string, string>) {
  const form = new FormData()
  form.append('file', file)
  for (const [key, value] of Object.entries(fields)) {
    form.append(key, value)
  }
  // multipart 请求必须由浏览器自己带 boundary，不能沿用 JSON 头。
  return await request(path, { method: 'POST', body: form, headers: {} })
}

export async function previewStocktake(file: File, operator = ''): Promise<StocktakePreview> {
  const response = await postForm('/api/tools_borrow/stocktake/preview', file, { operator })
  return await response.json()
}

export async function importStocktake(
  file: File,
  operator = '盘点员',
  remark = '',
): Promise<StocktakeImportResult> {
  const response = await postForm('/api/tools_borrow/stocktake/import', file, { operator, remark })
  return await response.json()
}

export async function listReturnReceipts(
  params: { tool_no?: string; borrow_id?: number } = {},
): Promise<{ items: ReturnReceipt[]; total: number; summary: Record<string, number> }> {
  const query = new URLSearchParams(
    Object.entries(params).reduce<Record<string, string>>((acc, [key, value]) => {
      if (value !== undefined && value !== '') acc[key] = String(value)
      return acc
    }, {}),
  ).toString()
  const response = await request(`/api/tools_borrow/return-receipts?${query}`)
  return await response.json()
}

export async function listStocktakeBatches(): Promise<{
  items: Record<string, unknown>[]
  total: number
}> {
  const response = await request('/api/tools_borrow/stocktake/batches')
  return await response.json()
}

export async function checkEligibility(toolNo: string, orderId?: number): Promise<Eligibility> {
  const query = new URLSearchParams({ tool_no: toolNo })
  if (orderId !== undefined) query.set('order_id', String(orderId))
  const response = await request(`/api/tools_borrow/eligibility?${query.toString()}`)
  return await response.json()
}

export async function submitIssueRequest(payload: {
  order_id: number
  tool_no: string
  borrower?: string
  remark?: string
}): Promise<{ ok: boolean; message: string; entry: IssueRequest | null }> {
  const response = await request('/api/tools_borrow/issue-requests', {
    method: 'POST',
    body: JSON.stringify(payload),
  })
  return await response.json()
}

export async function loadOrderToolContext(orderId: number): Promise<OrderToolContext> {
  const response = await request(`/api/tools_borrow/orders/${orderId}/tool-context`)
  if (!response.ok) throw new Error('维修单工具详情读取失败')
  return await response.json()
}
