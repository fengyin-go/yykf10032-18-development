<template>
  <section class="panel" data-testid="tools-borrow-panel">
    <header class="panel-head">
      <div>
        <h3>工具盘点回库</h3>
        <p class="panel-desc">
          上传盘点表先预览，确认后再核定回库；账上仍在借用的工具保持原借用，不生成回库凭据。
        </p>
      </div>
      <span class="panel-badge">回库凭据 {{ receiptSummary.已核定凭据 ?? 0 }} 张</span>
    </header>

    <div class="panel-body">
      <div class="upload-row">
        <label class="upload-field">
          <span>盘点文件（CSV，列：工具编号 / 工具名称 / 盘点结果）</span>
          <input
            ref="fileInput"
            type="file"
            accept=".csv,text/csv"
            data-testid="stocktake-file"
            @change="onFileChange"
          />
        </label>
        <label class="upload-field">
          <span>盘点员</span>
          <input v-model="operator" data-testid="stocktake-operator" placeholder="盘点员姓名" />
        </label>
        <label class="upload-field">
          <span>导入备注</span>
          <input v-model="remark" data-testid="stocktake-remark" placeholder="本次盘点说明" />
        </label>
      </div>

      <div class="panel-actions">
        <button
          class="btn"
          data-testid="stocktake-preview"
          type="button"
          :disabled="!file || busy"
          @click="preview"
        >
          预览盘点表
        </button>
        <button
          class="btn primary"
          data-testid="stocktake-import"
          type="button"
          :disabled="!previewResult || previewResult.errors.length > 0 || busy"
          @click="confirmImport"
        >
          确认导入并核定回库
        </button>
        <button class="btn ghost" type="button" :disabled="busy" @click="loadReceipts">
          刷新回库凭据
        </button>
      </div>

      <p v-if="errorMessage" class="error-text" data-testid="stocktake-error">{{ errorMessage }}</p>
      <p v-if="statusMessage" class="ok-text" data-testid="stocktake-status">{{ statusMessage }}</p>

      <div v-if="previewResult" class="result-block" data-testid="stocktake-result">
        <p class="result-summary">
          {{ previewResult.message }}
          <span v-if="importResult?.duplicate" class="dup-tag">
            重复上传，未新增回库
          </span>
        </p>

        <div class="metric-row">
          <span>数据行 <strong>{{ counts.data_rows ?? 0 }}</strong></span>
          <span>实物在库 <strong>{{ counts.in_stock ?? 0 }}</strong></span>
          <span>账上借用 <strong>{{ counts.on_loan ?? 0 }}</strong></span>
          <span>可回库 <strong>{{ counts.to_return ?? 0 }}</strong></span>
          <span>跳过 <strong>{{ counts.skipped ?? 0 }}</strong></span>
          <span :class="counts.errors ? 'metric-bad' : ''">
            错误 <strong>{{ counts.errors ?? 0 }}</strong>
          </span>
        </div>

        <table class="data-table" data-testid="stocktake-rows">
          <thead>
            <tr>
              <th>文件行号</th>
              <th>工具编号</th>
              <th>工具名称</th>
              <th>盘点结果</th>
              <th>台账状态</th>
              <th>借用单</th>
              <th>处理</th>
              <th>说明</th>
            </tr>
          </thead>
          <tbody>
            <tr
              v-for="row in previewResult.rows"
              :key="`${row.line}-${row.tool_no}`"
              :data-testid="`stocktake-row-${row.line}`"
              :class="{ 'row-error': row.errors.length }"
            >
              <td>{{ row.line }}</td>
              <td>{{ row.tool_no || '—' }}</td>
              <td>{{ row.tool_name || '—' }}</td>
              <td>{{ row.result || '—' }}</td>
              <td>{{ row.ledger_status || '—' }}</td>
              <td>{{ row.borrow_id ?? '—' }}</td>
              <td>
                <span :class="`action-tag action-${row.action}`">{{ row.action }}</span>
              </td>
              <td>
                <span>{{ row.message || '—' }}</span>
                <ul v-if="row.errors.length" class="issue-list">
                  <li v-for="issue in row.errors" :key="issue.message" class="error-text">
                    第 {{ issue.line }} 行：{{ issue.message }}
                  </li>
                </ul>
                <ul v-if="row.warnings.length" class="issue-list">
                  <li v-for="issue in row.warnings" :key="issue.message">
                    第 {{ issue.line }} 行：{{ issue.message }}
                  </li>
                </ul>
              </td>
            </tr>
            <tr v-if="!previewResult.rows.length">
              <td colspan="8" class="empty-state">盘点文件没有可显示的行</td>
            </tr>
          </tbody>
        </table>

        <div v-if="importResult" class="import-block" data-testid="stocktake-import-result">
          <p>
            {{ importResult.message }}
            <template v-if="importResult.duplicate">（本表此前已导入，未新增有效回库）</template>
          </p>
          <ol v-if="importResult.new_receipts.length" class="receipt-lines">
            <li v-for="receipt in importResult.new_receipts" :key="receipt.id">
              回库凭据 #{{ receipt.id }}：{{ receipt.工具编号 }} {{ receipt.工具名称 }}，
              借用单 {{ receipt.借用单号 }}（{{ receipt.原借用人员 }}），
              方式 {{ receipt.材料来源 }}
            </li>
          </ol>
          <ul v-if="importResult.skipped.length" class="issue-list">
            <li v-for="item in importResult.skipped" :key="`${item.line}-${item.reason}`">
              第 {{ item.line }} 行 {{ item.tool_no }}：{{ item.message }}
            </li>
          </ul>
        </div>
      </div>

      <details class="receipt-panel" open>
        <summary>回库凭据与借用记录</summary>
        <table class="data-table" data-testid="return-receipts">
          <thead>
            <tr>
              <th>凭据号</th>
              <th>工具编号</th>
              <th>工具名称</th>
              <th>借用单</th>
              <th>原借用人</th>
              <th>回库方式</th>
              <th>材料来源</th>
              <th>状态</th>
              <th>核定时间</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="receipt in receipts" :key="receipt.id" :data-testid="`receipt-${receipt.id}`">
              <td>{{ receipt.id }}</td>
              <td>{{ receipt.工具编号 }}</td>
              <td>{{ receipt.工具名称 }}</td>
              <td>{{ receipt.借用单号 }}</td>
              <td>{{ receipt.原借用人员 }}</td>
              <td>{{ receipt.回库方式 }}</td>
              <td>{{ receipt.材料来源 }}</td>
              <td>{{ receipt.状态 }}{{ receipt.有效 ? '（有效）' : '' }}</td>
              <td>{{ receipt.核定时间 || '—' }}</td>
            </tr>
            <tr v-if="!receipts.length">
              <td colspan="9" class="empty-state">暂无回库凭据</td>
            </tr>
          </tbody>
        </table>
      </details>
    </div>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'

import {
  importStocktake,
  listReturnReceipts,
  previewStocktake,
  type ReturnReceipt,
  type StocktakeImportResult,
  type StocktakePreview,
} from '@/api/tools'
import type { ModuleMeta } from '@/data/types'

defineProps<{ meta: ModuleMeta }>()
const emit = defineEmits<{ (e: 'changed'): void }>()

const fileInput = ref<HTMLInputElement | null>(null)
const file = ref<File | null>(null)
const operator = ref('盘点员')
const remark = ref('')
const busy = ref(false)
const errorMessage = ref('')
const statusMessage = ref('')
const previewResult = ref<StocktakePreview | null>(null)
const importResult = ref<StocktakeImportResult | null>(null)
const receipts = ref<ReturnReceipt[]>([])
const receiptSummary = ref<Record<string, number>>({})

const counts = computed(() => previewResult.value?.counts ?? {})

function onFileChange(event: Event) {
  const target = event.target as HTMLInputElement
  file.value = target.files?.[0] ?? null
  previewResult.value = null
  importResult.value = null
  statusMessage.value = ''
  errorMessage.value = ''
}

async function preview() {
  if (!file.value) return
  busy.value = true
  errorMessage.value = ''
  statusMessage.value = ''
  importResult.value = null
  try {
    const result = await previewStocktake(file.value, operator.value)
    previewResult.value = result
    if (!result.ok) {
      errorMessage.value = result.message || '盘点表预览失败'
    } else if (result.errors.length) {
      errorMessage.value = `预览发现 ${result.errors.length} 行错误，请按文件行号修正后重新上传`
    } else {
      statusMessage.value = result.message
    }
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '盘点表预览失败'
  } finally {
    busy.value = false
  }
}

async function confirmImport() {
  if (!file.value || !previewResult.value) return
  if (previewResult.value.errors.length) {
    errorMessage.value = '盘点表存在错误行，不能导入；请修正后重新上传'
    return
  }
  busy.value = true
  errorMessage.value = ''
  statusMessage.value = ''
  try {
    const result = await importStocktake(file.value, operator.value, remark.value)
    importResult.value = result
    statusMessage.value = result.message
    if (!result.ok && !result.duplicate) {
      errorMessage.value = result.message
    }
    await loadReceipts()
    emit('changed')
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '盘点表导入失败'
  } finally {
    busy.value = false
  }
}

async function loadReceipts() {
  try {
    const payload = await listReturnReceipts()
    receipts.value = payload.items
    receiptSummary.value = payload.summary
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '回库凭据读取失败'
  }
}

onMounted(() => {
  void loadReceipts()
})
</script>

<style scoped>
.panel {
  margin: 12px 0;
  padding: 14px 16px;
  background: #fff;
  border: 1px solid var(--border);
  border-radius: 8px;
}
.panel-head { display: flex; justify-content: space-between; align-items: flex-start; gap: 12px; }
.panel-head h3 { margin: 0; font-size: 15px; }
.panel-desc { margin: 4px 0 0; color: var(--muted); font-size: 12px; }
.panel-badge { background: #eef4ff; color: var(--brand); border-radius: 10px; padding: 2px 10px; font-size: 12px; }
.upload-row { display: flex; flex-wrap: wrap; gap: 12px; margin-top: 12px; }
.upload-field { display: flex; flex-direction: column; gap: 4px; font-size: 12px; color: var(--muted); }
.upload-field input { padding: 6px 8px; border: 1px solid var(--border); border-radius: 6px; font-size: 13px; }
.panel-actions { display: flex; gap: 8px; margin-top: 12px; }
.ok-text { color: #1a7f37; font-size: 13px; }
.dup-tag { color: #b42318; font-weight: 600; margin-left: 8px; }
.result-block { margin-top: 12px; }
.result-summary { font-size: 13px; color: #1f2937; }
.metric-row { display: flex; flex-wrap: wrap; gap: 14px; font-size: 12px; color: var(--muted); margin: 8px 0; }
.metric-row strong { color: #1f2937; font-size: 14px; }
.metric-bad strong { color: #b42318; }
.action-tag { font-size: 12px; padding: 1px 6px; border-radius: 4px; background: #f1f5f9; }
.action-回库 { background: #dcfce7; color: #166534; }
.action-保持借用 { background: #fef3c7; color: #92400e; }
.action-错误 { background: #fee2e2; color: #b42318; }
.row-error { background: #fff7f7; }
.issue-list { margin: 4px 0 0; padding-left: 16px; font-size: 12px; }
.receipt-lines { margin: 6px 0; padding-left: 18px; font-size: 12px; }
.import-block { margin-top: 10px; padding: 10px; background: #f8fafc; border-radius: 6px; font-size: 13px; }
.receipt-panel { margin-top: 12px; }
.receipt-panel summary { cursor: pointer; font-size: 13px; font-weight: 600; margin-bottom: 6px; }
</style>
