<template>
  <section class="panel" data-testid="repair-order-tools-panel">
    <header class="panel-head">
      <div>
        <h3>维修单工具领用核对</h3>
        <p class="panel-desc">
          领用前先核对回库凭据；回库未实际核定的工具不能发给维修单。
          提交后在本面板可查原借用记录和回库凭据。
        </p>
      </div>
    </header>

    <div class="panel-body">
      <div class="form-row">
        <label class="form-field">
          <span>维修单</span>
          <select v-model.number="orderId" data-testid="issue-order" @change="loadContext">
            <option v-for="row in orders" :key="row.id" :value="Number(row.id)">
              #{{ row.id }} {{ row['关联故障'] }} · {{ row.status }}
            </option>
          </select>
        </label>
        <label class="form-field">
          <span>工具编号</span>
          <input v-model="toolNo" data-testid="issue-tool-no" placeholder="如 T-08" @keyup.enter="check" />
        </label>
        <label class="form-field">
          <span>领用人</span>
          <input v-model="borrower" data-testid="issue-borrower" placeholder="默认取维修人员" />
        </label>
        <button class="btn" type="button" :disabled="!toolNo || busy" @click="check">
          核对资格
        </button>
        <button
          class="btn primary"
          data-testid="submit-issue"
          type="button"
          :disabled="!toolNo || busy"
          @click="submit"
        >
          提交领用请求
        </button>
      </div>

      <p v-if="errorMessage" class="error-text" data-testid="issue-error">{{ errorMessage }}</p>
      <p v-if="statusMessage" class="ok-text" data-testid="issue-status">{{ statusMessage }}</p>

      <div v-if="eligibility" class="eligibility-card" :class="`elig-${eligibility.eligible}`" data-testid="eligibility-card">
        <strong>{{ eligibility.eligible ? '可以领用' : '暂不能领用' }}</strong>
        <span>{{ eligibility.reason }}</span>
        <span v-if="eligibility.receipt_id" class="meta">回库凭据 #{{ eligibility.receipt_id }}</span>
        <span v-if="eligibility.pending_receipt_id" class="meta">
          待核材料 #{{ eligibility.pending_receipt_id }}
        </span>
      </div>

      <div v-if="context" class="context-block" data-testid="order-tool-context">
        <h4>维修单 #{{ context.order.id }} 领用记录</h4>
        <table class="data-table">
          <thead>
            <tr>
              <th>请求号</th>
              <th>工具编号</th>
              <th>提交时间</th>
              <th>当时资格</th>
              <th>回库凭据</th>
              <th>结果</th>
              <th>说明</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="request in context.requests" :key="request.id">
              <td>{{ request.id }}</td>
              <td>{{ request.工具编号 }}</td>
              <td>{{ request.提交时间 }}</td>
              <td>{{ request.eligible ? '有资格' : '无资格' }}</td>
              <td>{{ request.receipt_id ?? '—' }}</td>
              <td>{{ request.状态 }}</td>
              <td>{{ request.reason }}</td>
            </tr>
            <tr v-if="!context.requests.length">
              <td colspan="7" class="empty-state">该维修单还没有工具领用请求</td>
            </tr>
          </tbody>
        </table>

        <h4>原借用与回库凭据</h4>
        <div
          v-for="(history, toolKey) in context.tool_histories"
          :key="toolKey"
          class="history-block"
          :data-testid="`history-${toolKey}`"
        >
          <p class="history-title">
            工具 {{ history.tool_no }}：
            {{ history.current_eligibility.eligible ? '当前可安排' : '当前不可安排' }}
            <span class="meta">{{ history.current_eligibility.reason }}</span>
          </p>
          <table class="data-table">
            <thead>
              <tr>
                <th>借用单</th>
                <th>借用人</th>
                <th>借用日期</th>
                <th>状态</th>
                <th>实际归还</th>
                <th>回库凭据</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="borrow in history.borrows" :key="String(borrow.id)">
                <td>{{ borrow.id }}</td>
                <td>{{ borrow['借用人员'] }}</td>
                <td>{{ borrow['借用日期'] }}</td>
                <td>{{ borrow.status }}</td>
                <td>{{ borrow['实际归还'] || '—' }}</td>
                <td>{{ borrow['回库凭据'] ?? '—' }}</td>
              </tr>
            </tbody>
          </table>
          <table class="data-table">
            <thead>
              <tr>
                <th>凭据号</th>
                <th>回库方式</th>
                <th>材料来源</th>
                <th>状态</th>
                <th>核定人</th>
                <th>核定时间</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="receipt in history.receipts" :key="receipt.id">
                <td>{{ receipt.id }}</td>
                <td>{{ receipt.回库方式 }}</td>
                <td>{{ receipt.材料来源 }}</td>
                <td>{{ receipt.状态 }}{{ receipt.有效 ? '（有效）' : '' }}</td>
                <td>{{ receipt.核定人 || '—' }}</td>
                <td>{{ receipt.核定时间 || '—' }}</td>
              </tr>
              <tr v-if="!history.receipts.length">
                <td colspan="6" class="empty-state">该工具暂无回库凭据</td>
              </tr>
            </tbody>
          </table>
        </div>
      </div>
    </div>
  </section>
</template>

<script setup lang="ts">
import { onMounted, ref, watch } from 'vue'

import {
  checkEligibility,
  loadOrderToolContext,
  submitIssueRequest,
  type Eligibility,
  type OrderToolContext,
} from '@/api/tools'
import type { EntryRow } from '@/data/types'

const props = defineProps<{ rows: EntryRow[] }>()
const emit = defineEmits<{ (e: 'changed'): void }>()

const orders = ref<EntryRow[]>([])
const orderId = ref<number | null>(null)
const toolNo = ref('T-08')
const borrower = ref('')
const busy = ref(false)
const errorMessage = ref('')
const statusMessage = ref('')
const eligibility = ref<Eligibility | null>(null)
const context = ref<OrderToolContext | null>(null)

watch(
  () => props.rows,
  (rows) => {
    orders.value = rows
    if (orderId.value === null && rows.length) {
      orderId.value = Number(rows[0].id)
      void loadContext()
    }
  },
  { immediate: true },
)

async function check() {
  if (!toolNo.value.trim()) return
  busy.value = true
  errorMessage.value = ''
  statusMessage.value = ''
  try {
    eligibility.value = await checkEligibility(
      toolNo.value.trim(),
      orderId.value ?? undefined,
    )
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '资格核对失败'
  } finally {
    busy.value = false
  }
}

async function submit() {
  if (!toolNo.value.trim() || orderId.value === null) {
    errorMessage.value = '请选择维修单并填写工具编号'
    return
  }
  busy.value = true
  errorMessage.value = ''
  statusMessage.value = ''
  try {
    const result = await submitIssueRequest({
      order_id: orderId.value,
      tool_no: toolNo.value.trim(),
      borrower: borrower.value,
    })
    if (result.entry) {
      eligibility.value = {
        tool_no: result.entry.工具编号,
        eligible: result.entry.eligible,
        reason: result.entry.reason,
        receipt_id: result.entry.receipt_id,
        borrow_id: result.entry.borrow_id,
        pending_receipt_id: result.entry.pending_receipt_id,
        allocated_order_id: null,
        checked_at: result.entry.提交时间,
      }
    }
    if (!result.ok) errorMessage.value = result.message
    else statusMessage.value = result.message
    await loadContext()
    emit('changed')
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '领用请求提交失败'
  } finally {
    busy.value = false
  }
}

async function loadContext() {
  if (orderId.value === null) return
  try {
    context.value = await loadOrderToolContext(orderId.value)
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '维修单工具详情读取失败'
  }
}

onMounted(() => {
  void loadContext()
})
</script>

<style scoped>
.panel { margin: 12px 0; padding: 14px 16px; background: #fff; border: 1px solid var(--border); border-radius: 8px; }
.panel-head h3 { margin: 0; font-size: 15px; }
.panel-desc { margin: 4px 0 0; color: var(--muted); font-size: 12px; }
.form-row { display: flex; flex-wrap: wrap; gap: 10px; align-items: flex-end; margin-top: 12px; }
.form-field { display: flex; flex-direction: column; gap: 4px; font-size: 12px; color: var(--muted); }
.form-field select, .form-field input { padding: 6px 8px; border: 1px solid var(--border); border-radius: 6px; font-size: 13px; }
.ok-text { color: #1a7f37; font-size: 13px; }
.eligibility-card { margin-top: 10px; padding: 10px 12px; border-radius: 6px; display: flex; flex-direction: column; gap: 4px; font-size: 13px; }
.elig-true { background: #ecfdf3; border: 1px solid #abefc6; }
.elig-false { background: #fff4f2; border: 1px solid #fecdca; }
.eligibility-card .meta, .history-title .meta { color: var(--muted); font-size: 12px; }
.context-block { margin-top: 14px; }
.context-block h4 { margin: 12px 0 6px; font-size: 13px; }
.history-block { margin-top: 10px; }
.history-title { font-size: 13px; margin: 0 0 6px; }
</style>
