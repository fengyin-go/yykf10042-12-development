<template>
  <section class="page" :data-module="meta.key">
    <header class="page-head">
      <div>
        <h2>{{ meta.name }}</h2>
        <p class="page-desc">{{ meta.desc }}</p>
      </div>
      <div class="page-actions">
        <button class="btn primary" data-testid="open-create" type="button" @click="openCreate">
          登记{{ meta.entity }}
        </button>
        <button class="btn" data-testid="export" type="button" @click="exportRows">
          导出{{ meta.name }}清单
        </button>
      </div>
    </header>

    <div class="stat-row">
      <article v-for="item in stats" :key="item.label" class="stat-card">
        <span class="stat-label">{{ item.label }}</span>
        <strong class="stat-value">{{ item.value }}</strong>
      </article>
    </div>

    <p class="status-legend">
      <span v-for="item in statusSummary" :key="item.status" class="legend-item">
        {{ item.status }}：{{ item.count }}
      </span>
    </p>

    <form class="filter-bar" @submit.prevent="reload">
      <label v-for="field in filterFields" :key="field" class="filter-item">
        <span>{{ field }}</span>
        <input v-model="filters[field]" :data-testid="`filter-${field}`" :placeholder="`按${field}检索`" />
      </label>
      <button class="btn" data-testid="query" type="submit">查询</button>
      <button class="btn ghost" data-testid="reset" type="button" @click="resetFilters">重置条件</button>
    </form>

    <!-- 备件库存待办：展示预留、可领与回写的待办来源 -->
    <div v-if="meta.key === 'sparepart'" class="table-scroll">
      <table class="data-table">
        <thead>
          <tr>
            <th v-for="column in spareColumns" :key="column">{{ column }}</th>
            <th>备件待办（领用结果回写）</th>
            <th>当前状态</th>
            <th>核查班组</th>
            <th>库存核查</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="row in rows" :key="String(row.id)" :data-testid="`row-${row.id}`" :data-status="String(row.status)">
            <td v-for="column in spareColumns" :key="column">{{ row[column] ?? '—' }}</td>
            <td>
              <ul v-if="todoList(row).length" class="todo-list">
                <li v-for="(todo, idx) in todoList(row)" :key="idx">
                  {{ todo.来源 }} {{ todo.单号 }}｜{{ todo.班组 }}｜{{ todo.状态 }}｜可发料：{{ todo.可发料班组 || '—' }}
                </li>
              </ul>
              <span v-else class="muted">无在途待办</span>
            </td>
            <td>{{ row.status }}</td>
            <td>
              <select v-model="teamByRow[row.id]" :data-testid="`team-${row.id}`" class="team-select">
                <option value="">请选择班组</option>
                <option v-for="t in teams" :key="t" :value="t">{{ t }}</option>
              </select>
            </td>
            <td>
              <button class="link" type="button" :data-testid="`check-${row.id}`" @click="openAvailability(row)">
                核查留给谁
              </button>
            </td>
          </tr>
        </tbody>
      </table>
    </div>

    <!-- 跨班组调拨凭据：动作带班组选择，并可查看裁决轨迹 -->
    <div v-else-if="meta.key === 'transfer'" class="table-scroll">
      <table class="data-table">
        <thead>
          <tr>
            <th v-for="column in meta.fields" :key="column">{{ column }}</th>
            <th>当前状态</th>
            <th>执行班组</th>
            <th>可执行动作</th>
            <th>裁决轨迹</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="row in rows" :key="String(row.id)" :data-testid="`row-${row.id}`" :data-status="String(row.status)">
            <td v-for="column in meta.fields" :key="column">{{ row[column] ?? '—' }}</td>
            <td>{{ row.status }}</td>
            <td>
              <select v-model="teamByRow[row.id]" :data-testid="`team-${row.id}`" class="team-select">
                <option value="">请选择班组</option>
                <option v-for="t in teams" :key="t" :value="t">{{ t }}</option>
              </select>
            </td>
            <td class="row-actions">
              <button
                v-for="action in meta.actions"
                :key="action"
                class="link"
                type="button"
                :data-testid="`action-${row.id}-${action}`"
                @click="runAction(action, row)"
              >
                {{ action }}
              </button>
            </td>
            <td>
              <button class="link" type="button" :data-testid="`trace-${row.id}`" @click="openTrace(row)">
                查看轨迹
              </button>
            </td>
          </tr>
        </tbody>
      </table>
    </div>

    <!-- 通用表格 -->
    <div v-else class="table-scroll"><table class="data-table">
      <thead>
        <tr>
          <th v-for="column in meta.fields" :key="column">{{ column }}</th>
          <th>当前状态</th>
          <th>执行班组</th>
          <th>可执行动作</th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="row in rows" :key="String(row.id)" :data-testid="`row-${row.id}`" :data-status="String(row.status)">
          <td v-for="column in meta.fields" :key="column">{{ row[column] ?? '—' }}</td>
          <td>{{ row.status }}</td>
          <td>
            <select
              v-if="meta.teamActions && meta.teamActions.length"
              v-model="teamByRow[row.id]"
              :data-testid="`team-${row.id}`"
              class="team-select"
            >
              <option value="">请选择班组</option>
              <option v-for="t in teams" :key="t" :value="t">{{ t }}</option>
            </select>
            <span v-else class="muted">—</span>
          </td>
          <td class="row-actions">
            <button
              v-for="action in meta.actions"
              :key="action"
              class="link"
              type="button"
              :data-testid="`action-${row.id}-${action}`"
              @click="runAction(action, row)"
            >
              {{ action }}
            </button>
          </td>
        </tr>
        <tr v-if="!rows.length">
          <td :colspan="meta.fields.length + 3" class="empty-state">
            暂无{{ meta.name }}数据，可先登记{{ meta.entity }}
          </td>
        </tr>
      </tbody>
    </table></div>

    <div v-if="showCreate" class="modal-backdrop" data-testid="create-modal">
      <form class="modal" @submit.prevent="submitCreate">
        <h3>登记{{ meta.entity }}</h3>
        <label v-for="field in createFieldList" :key="field" class="create-field">
          <span>{{ field }}</span>
          <input v-model="createValues[field]" :data-testid="`create-${field}`" :required="meta.fields.slice(0, 3).includes(field)" />
        </label>
        <div class="page-actions">
          <button class="btn" type="button" @click="showCreate = false">取消</button>
          <button class="btn primary" data-testid="submit-create" type="submit" :disabled="creating">
            {{ creating ? '提交中…' : '确认登记' }}
          </button>
        </div>
      </form>
    </div>

    <!-- 库存归属核查弹窗 -->
    <div v-if="availability" class="modal-backdrop" data-testid="availability-modal">
      <div class="modal">
        <h3>库存归属核查：{{ availability.备件名称 }}（{{ availability.规格型号 }}）</h3>
        <ul class="detail-list">
          <li>库存归属：{{ availability.所属班组 }}｜现有 {{ availability.现有数量 }}｜预留 {{ availability.预留数量 }}｜可领 {{ availability.可领数量 }}</li>
          <li>查询班组：{{ availability.查询班组 }}｜是否仍允许为该班待办预留：
            <strong :class="availability.允许为该班待办预留 ? 'ok-text' : 'warn-text'">
              {{ availability.允许为该班待办预留 ? '允许' : '不允许' }}
            </strong>
          </li>
          <li>当前实际留给：
            <span v-if="availability.当前实际留给.length">
              {{ availability.当前实际留给.map((x) => `${x.班组}（${x.凭据编号}/${x.状态}）`).join('；') }}
            </span>
            <span v-else>无在途锁定</span>
          </li>
        </ul>
        <table v-if="availability.在途凭据.length" class="data-table inner-table">
          <thead><tr><th>凭据</th><th>状态</th><th>甲班</th><th>乙班</th><th>丙班</th></tr></thead>
          <tbody>
            <tr v-for="v in availability.在途凭据" :key="v.凭据编号">
              <td>{{ v.凭据编号 }}</td><td>{{ v.状态 }}</td>
              <td>{{ v.发料权['甲班'] }}</td><td>{{ v.发料权['乙班'] }}</td><td>{{ v.发料权['丙班'] }}</td>
            </tr>
          </tbody>
        </table>
        <div class="page-actions"><button class="btn primary" type="button" @click="availability = null">关闭</button></div>
      </div>
    </div>

    <!-- 凭据裁决轨迹弹窗 -->
    <div v-if="trace" class="modal-backdrop" data-testid="trace-modal">
      <div class="modal">
        <h3>凭据轨迹：{{ trace.凭据编号 }}</h3>
        <ul class="detail-list">
          <li>状态：{{ trace.状态 }}｜保管方：{{ trace.保管班组 }}｜借领方：{{ trace.借领班组 }}｜规格：{{ trace.规格 }}</li>
          <li>收回申请事实：{{ trace.收回申请事实 || '—' }}</li>
          <li>收回裁决：<strong :class="trace.收回裁决 === '立即生效' ? 'warn-text' : 'ok-text'">{{ trace.收回裁决 || '—' }}</strong></li>
          <li>裁决理由：{{ trace.收回理由 || '—' }}</li>
          <li>当前可发料班组：{{ trace.当前可发料班组 || '—' }}</li>
          <li>两班发料权：甲班【{{ trace.两班发料权['甲班'] }}】乙班【{{ trace.两班发料权['乙班'] }}】丙班【{{ trace.两班发料权['丙班'] }}】</li>
          <li>正式核销去向：{{ trace.去向 || '尚未核销' }}</li>
        </ul>
        <table class="data-table inner-table">
          <thead><tr><th>序号</th><th>动作</th><th>班组</th><th>说明</th></tr></thead>
          <tbody>
            <tr v-for="e in trace.事件轨迹" :key="e.序号">
              <td>{{ e.序号 }}</td><td>{{ e.动作 }}</td><td>{{ e.班组 }}</td><td>{{ e.说明 }}</td>
            </tr>
          </tbody>
        </table>
        <div class="page-actions"><button class="btn primary" type="button" @click="trace = null">关闭</button></div>
      </div>
    </div>

    <footer class="page-foot">
      <span>共 {{ total }} 条{{ meta.name }}记录</span>
      <span v-if="errorMessage" class="error-text">{{ errorMessage }}</span>
    </footer>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'

import {
  createEntry,
  downloadEntries,
  fetchSpareAvailability,
  fetchVoucherTrace,
  listEntries,
  moduleMeta,
  runAction as applyAction,
} from '@/api/backend-service'
import type { EntryRow } from '@/data/types'
import type { SpareAvailability, VoucherTrace } from '@/api/backend-service'

const props = defineProps<{ moduleKey: string }>()
const meta = moduleMeta(props.moduleKey)
const rows = ref<EntryRow[]>([])
const total = ref(0)
const errorMessage = ref('')
const filters = ref<Record<string, string>>({})
const filterFields = meta.fields.slice(0, 3)
const showCreate = ref(false)
const creating = ref(false)
const createValues = ref<Record<string, string>>({})
const teamByRow = ref<Record<number, string>>({})
const availability = ref<SpareAvailability | null>(null)
const trace = ref<VoucherTrace | null>(null)
const teams = ['甲班', '乙班', '丙班']
const spareColumns = ['备件名称', '规格型号', '所属班组', '现有数量', '预留数量', '可领数量', '安全存量', '登记编号', '负责人']
const createFieldList = computed(() => meta.createFields ?? meta.fields)

const stats = computed(() => {
  const inFlight = rows.value.filter((row) =>
    ['已签发', '核验中', '收回暂缓'].includes(String(row.status))).length
  const closed = rows.value.filter((row) =>
    ['已核销', '已收回'].includes(String(row.status))).length
  if (meta.key === 'transfer') {
    return [
      { label: meta.metrics[0], value: total.value },
      { label: meta.metrics[1], value: inFlight },
      { label: meta.metrics[2], value: closed },
    ]
  }
  return [
    { label: meta.metrics[0], value: total.value },
    { label: meta.metrics[1], value: rows.value.filter((row) => row.status === meta.statuses[1]).length },
    {
      label: meta.metrics[2],
      value: rows.value.filter((row) => String(row.status) === (meta.statuses.includes('已确认') ? '已确认' : meta.statuses[meta.statuses.length - 1])).length,
    },
  ]
})
const statusSummary = computed(() =>
  meta.statuses.map((status) => ({
    status,
    count: rows.value.filter((row) => String(row.status) === status).length,
  })),
)

function todoList(row: EntryRow): Record<string, string>[] {
  return Array.isArray(row['备件待办']) ? (row['备件待办'] as Record<string, string>[]) : []
}

function resetFilters() {
  filters.value = {}
  void reload()
}

async function exportRows() {
  errorMessage.value = ''
  try {
    await downloadEntries(meta.key, filters.value)
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '导出失败'
  }
}

function openCreate() {
  createValues.value = Object.fromEntries(createFieldList.value.map((field) => [field, '']))
  errorMessage.value = ''
  showCreate.value = true
}

async function submitCreate() {
  creating.value = true
  errorMessage.value = ''
  try {
    const result = await createEntry(meta.key, createValues.value)
    if (!result.ok) throw new Error(result.message)
    showCreate.value = false
    await reload()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '登记失败'
  } finally {
    creating.value = false
  }
}

async function runAction(action: string, row: EntryRow) {
  errorMessage.value = ''
  const needsTeam = Boolean(meta.teamActions && meta.teamActions.includes(action))
  const team = teamByRow.value[Number(row.id)] ?? ''
  if (needsTeam && !team) {
    errorMessage.value = `动作「${action}」必须先选择执行班组`
    return
  }
  try {
    const result = await applyAction(meta.key, Number(row.id), action, team)
    if (!result.ok) throw new Error(result.message)
    await reload()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '操作失败'
  }
}

async function openAvailability(row: EntryRow) {
  errorMessage.value = ''
  const team = teamByRow.value[Number(row.id)] ?? ''
  if (!team) {
    errorMessage.value = '请先在执行班组列选择要核查的班组'
    return
  }
  try {
    availability.value = await fetchSpareAvailability(Number(row.id), team)
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '核查失败'
  }
}

async function openTrace(row: EntryRow) {
  errorMessage.value = ''
  try {
    trace.value = await fetchVoucherTrace(Number(row.id))
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '轨迹读取失败'
  }
}

let requestNumber = 0
async function reload() {
  const current = ++requestNumber
  errorMessage.value = ''
  try {
    const payload = await listEntries(meta.key, filters.value)
    if (current !== requestNumber) return
    rows.value = payload.items
    total.value = payload.total
  } catch (error) {
    if (current === requestNumber) errorMessage.value = error instanceof Error ? error.message : '业务列表读取失败'
  }
}

onMounted(reload)
</script>
