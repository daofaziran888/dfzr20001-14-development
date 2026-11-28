<template>
  <section class="page weigh-page">
    <header class="page-head">
      <div>
        <h2>出架过秤联单</h2>
        <p class="page-desc">
          萎凋工位多选料筐批量提交实称重量；杀青班按实际料筐与萎凋来源接收茶料。
          每行对应一个实际料筐与一张秤回执，相同秤号不代表同一料筐。
        </p>
      </div>
    </header>

    <div class="tab-bar">
      <button
        v-for="tab in tabs"
        :key="tab.key"
        class="btn"
        :class="{ primary: activeTab === tab.key }"
        type="button"
        @click="switchTab(tab.key)"
      >
        {{ tab.label }}
      </button>
    </div>

    <p v-if="errorMessage" class="error-text">{{ errorMessage }}</p>
    <p v-if="successMessage" class="ok-text">{{ successMessage }}</p>

    <!-- ── 联单工作台 ── -->
    <div v-if="activeTab === 'slip'">
      <div class="stat-row">
        <article class="stat-card">
          <span class="stat-label">料筐总数</span>
          <strong class="stat-value">{{ baskets.length }}</strong>
        </article>
        <article class="stat-card">
          <span class="stat-label">待过秤</span>
          <strong class="stat-value">{{ countByStatus('待过秤') }}</strong>
        </article>
        <article class="stat-card">
          <span class="stat-label">已合格过秤</span>
          <strong class="stat-value">{{ countByStatus('已合格过秤') }}</strong>
        </article>
        <article class="stat-card">
          <span class="stat-label">校验失败待补秤</span>
          <strong class="stat-value">{{ countByStatus('校验失败') }}</strong>
        </article>
        <article class="stat-card">
          <span class="stat-label">已接收入锅</span>
          <strong class="stat-value">{{ countByStatus('已接收') }}</strong>
        </article>
      </div>

      <form class="filter-bar" @submit.prevent="reloadBaskets">
        <label class="filter-item">
          <span>筐组号</span>
          <input v-model="groupFilter" data-testid="group-filter" placeholder="按筐组筛选" />
        </label>
        <button class="btn" type="submit">查询</button>
        <button class="btn ghost" type="button" @click="groupFilter = ''">重置</button>
        <button class="btn" type="button" data-testid="open-register" @click="openRegister">
          登记料筐（绑定萎凋来源）
        </button>
      </form>

      <div class="table-toolbar">
        <span>勾选料筐后批量录入秤回执（毛重 / 皮重 / 实称）：</span>
        <button
          class="btn primary"
          data-testid="open-batch-weigh"
          type="button"
          :disabled="!selectedCodes.length"
          @click="openBatchWeigh(false)"
        >
          提交过秤联单（已选 {{ selectedCodes.length }} 筐）
        </button>
        <button
          class="btn"
          type="button"
          :disabled="!failedSelectedCodes.length"
          @click="openBatchWeigh(true)"
        >
          补秤（仅失败筐 {{ failedSelectedCodes.length }}）
        </button>
      </div>

      <table class="data-table">
        <thead>
          <tr>
            <th>选择</th>
            <th>筐号</th>
            <th>筐组</th>
            <th>萎凋来源</th>
            <th>批次号</th>
            <th>过秤状态</th>
            <th>最新回执</th>
            <th>杀青接收</th>
            <th>证据</th>
          </tr>
        </thead>
        <tbody>
          <tr
            v-for="basket in baskets"
            :key="basket.筐号"
            :data-status="basket.weighing_status"
            :class="{ selected: selected.has(basket.筐号) }"
          >
            <td>
              <input
                v-model="selected"
                type="checkbox"
                :value="basket.筐号"
                :data-testid="`select-${basket.筐号}`"
              />
            </td>
            <td>{{ basket.筐号 }}</td>
            <td>{{ basket.筐组号 }}</td>
            <td>
              {{ basket.withering_no || `萎凋#${basket.withering_id}` }}
              <span class="muted">（{{ basket.withering_status }}）</span>
            </td>
            <td>{{ basket.批次号 || '—' }}</td>
            <td><span class="status-tag" :class="statusClass(basket.weighing_status)">{{ basket.weighing_status }}</span></td>
            <td>
              <template v-if="basket.latest_receipt">
                秤{{ basket.latest_receipt.scale_no }} /
                <span :class="{ 'error-text': basket.latest_receipt.status === '不合格' }">
                  {{ basket.latest_receipt.status }}
                </span>
                <div class="muted small">
                  毛{{ basket.latest_receipt.gross_weight }} 皮{{ basket.latest_receipt.tare_weight }}
                  净{{ basket.latest_receipt.net_weight }}
                </div>
              </template>
              <span v-else class="muted">暂无</span>
            </td>
            <td>
              <span v-if="basket.reception">杀青#{{ basket.reception.fixing_entry_id }}（{{ basket.reception.net_weight }}kg）</span>
              <span v-else class="muted">未入锅</span>
            </td>
            <td>
              <button class="link" type="button" @click="openEvidence(basket.筐号)">回查证据</button>
            </td>
          </tr>
          <tr v-if="!baskets.length">
            <td colspan="9" class="empty-state">暂无料筐，先登记料筐并确认萎凋来源</td>
          </tr>
        </tbody>
      </table>
    </div>

    <!-- ── 杀青按筐接收 ── -->
    <div v-if="activeTab === 'fixing'">
      <div class="table-toolbar">
        <span>杀青班等待队列（尚未入锅）：只允许合格过秤的料筐投叶。</span>
      </div>
      <table class="data-table">
        <thead>
          <tr>
            <th>选择</th>
            <th>筐号</th>
            <th>筐组</th>
            <th>萎凋来源</th>
            <th>过秤状态</th>
            <th>合格净重(kg)</th>
            <th>回执编号</th>
            <th>证据</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="basket in waitingBaskets" :key="basket.筐号">
            <td>
              <input
                v-model="fixingSelected"
                type="checkbox"
                :value="basket.筐号"
                :disabled="basket.weighing_status !== '已合格过秤'"
                :data-testid="`fix-select-${basket.筐号}`"
              />
            </td>
            <td>{{ basket.筐号 }}</td>
            <td>{{ basket.筐组号 }}</td>
            <td>{{ basket.withering_no || `萎凋#${basket.withering_id}` }}</td>
            <td><span class="status-tag" :class="statusClass(basket.weighing_status)">{{ basket.weighing_status }}</span></td>
            <td>{{ basket.weighing_status === '已合格过秤' && basket.latest_receipt ? basket.latest_receipt.net_weight : '—' }}</td>
            <td>{{ basket.current_receipt_id ?? '—' }}</td>
            <td><button class="link" type="button" @click="openEvidence(basket.筐号)">回查证据</button></td>
          </tr>
          <tr v-if="!waitingBaskets.length">
            <td colspan="8" class="empty-state">等待队列为空，料筐均已入锅或尚未登记</td>
          </tr>
        </tbody>
      </table>

      <form class="receive-form" @submit.prevent="submitReceive">
        <label class="create-field">
          <span>锅温设定(℃，180-350)</span>
          <input v-model.number="fixingForm.pot_temp" type="number" required />
        </label>
        <label class="create-field">
          <span>杀青时长</span>
          <input v-model.number="fixingForm.fixing_duration" type="number" required />
        </label>
        <label class="create-field">
          <span>失重率(%)</span>
          <input v-model.number="fixingForm.loss_rate" type="number" value="0" />
        </label>
        <label class="create-field">
          <span>负责人</span>
          <input v-model="fixingForm.operator" placeholder="杀青师" />
        </label>
        <button class="btn primary" data-testid="submit-receive" type="button" @click="submitReceive">
          持选中 {{ fixingSelected.size }} 筐记录杀青
        </button>
        <span class="muted">投叶量由合格回执净重自动合计，失败/未核实筐无法勾选。</span>
      </form>
    </div>

    <!-- ── 联单列表 ── -->
    <div v-if="activeTab === 'slips'">
      <table class="data-table">
        <thead>
          <tr>
            <th>联单编号</th>
            <th>筐组</th>
            <th>最新版本</th>
            <th>总体结论</th>
            <th>合格/失败/已入锅</th>
            <th>操作员</th>
            <th>操作</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="slip in slips" :key="slip.slip_no">
            <td>{{ slip.slip_no }}</td>
            <td>{{ slip.group_no }}</td>
            <td>第 {{ slip.latest_version }} 次提交</td>
            <td><span class="status-tag" :class="slipStatusClass(slip.status)">{{ slip.status }}</span></td>
            <td>{{ slip.passed_count }} / {{ slip.failed_count }} / {{ slip.accepted_count }}</td>
            <td>{{ slip.operator || '—' }}</td>
            <td><button class="link" type="button" @click="openSlipDetail(slip.slip_no)">查看联单/补秤</button></td>
          </tr>
          <tr v-if="!slips.length">
            <td colspan="7" class="empty-state">暂无过秤联单</td>
          </tr>
        </tbody>
      </table>
    </div>

    <!-- ── 批量过秤弹窗 ── -->
    <div v-if="showBatchModal" class="modal-backdrop" data-testid="batch-modal">
      <form class="modal wide-modal" @submit.prevent="submitBatchWeigh">
        <h3>{{ batchForm.isResubmit ? '补秤（从原联单继续）' : '提交出架过秤联单' }}</h3>
        <div class="modal-hint">
          每个料筐一条秤回执；皮重大于等于毛重将判定校验失败，只能补秤，不能进锅。
        </div>
        <label class="create-field" v-if="!batchForm.isResubmit">
          <span>联单编号（留空自动生成）</span>
          <input v-model="batchForm.slip_no" placeholder="WS-xxxxxx" />
        </label>
        <label class="create-field" v-else>
          <span>原联单编号</span>
          <input v-model="batchForm.slip_no" required />
        </label>
        <label class="create-field">
          <span>筐组号</span>
          <input v-model="batchForm.group_no" required />
        </label>
        <label class="create-field">
          <span>操作员</span>
          <input v-model="batchForm.operator" />
        </label>

        <table class="data-table inner-table">
          <thead>
            <tr><th>筐号</th><th>秤号</th><th>毛重</th><th>皮重</th><th>实称净重</th><th>即时校验</th></tr>
          </thead>
          <tbody>
            <tr v-for="(line, idx) in batchForm.items" :key="line.basket_code">
              <td>{{ line.basket_code }}</td>
              <td><input v-model="line.scale_no" required /></td>
              <td><input v-model.number="line.gross_weight" type="number" step="0.01" required /></td>
              <td><input v-model.number="line.tare_weight" type="number" step="0.01" required /></td>
              <td><input v-model.number="line.actual_weight" type="number" step="0.01" required /></td>
              <td>
                <span :class="lineCheck(line).ok ? 'ok-text' : 'error-text'">
                  {{ lineCheck(line).message }}
                </span>
              </td>
            </tr>
          </tbody>
        </table>

        <div class="page-actions">
          <button class="btn" type="button" @click="showBatchModal = false">取消</button>
          <button class="btn primary" data-testid="submit-batch" type="submit">
            {{ batchForm.isResubmit ? '确认补秤' : '批量提交实称' }}
          </button>
        </div>
      </form>
    </div>

    <!-- ── 料筐登记弹窗 ── -->
    <div v-if="showRegisterModal" class="modal-backdrop" data-testid="register-modal">
      <form class="modal" @submit.prevent="submitRegister">
        <h3>登记料筐并确认萎凋来源</h3>
        <label class="create-field">
          <span>筐号（料筐唯一身份）</span>
          <input v-model="registerForm.basket_code" required />
        </label>
        <label class="create-field">
          <span>筐组号</span>
          <input v-model="registerForm.group_no" required />
        </label>
        <label class="create-field">
          <span>萎凋记录 ID（须已确认）</span>
          <input v-model.number="registerForm.withering_id" type="number" required />
        </label>
        <label class="create-field">
          <span>批次号（可选）</span>
          <input v-model="registerForm.batch_no" />
        </label>
        <div class="page-actions">
          <button class="btn" type="button" @click="showRegisterModal = false">取消</button>
          <button class="btn primary" type="submit">确认登记</button>
        </div>
      </form>
    </div>

    <!-- ── 联单详情弹窗 ── -->
    <div v-if="detailSlip" class="modal-backdrop" data-testid="slip-detail-modal">
      <div class="modal wide-modal">
        <h3>联单 {{ detailSlip.slip_no }}（第 {{ detailSlip.latest_version }} 次提交）</h3>
        <p class="muted">
          总体结论：<span :class="slipStatusClass(detailSlip.status)">{{ detailSlip.status }}</span>
          ，合格 {{ detailSlip.passed_count }} / 失败 {{ detailSlip.failed_count }}
          / 已入锅 {{ detailSlip.accepted_count }}
        </p>
        <table class="data-table inner-table">
          <thead>
            <tr>
              <th>筐号</th><th>秤号</th><th>萎凋来源</th><th>毛重</th><th>皮重</th>
              <th>净重</th><th>回执</th><th>失败原因</th><th>入锅</th><th>证据</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="line in detailSlip.items" :key="line.basket_code">
              <td>{{ line.basket_code }}</td>
              <td>{{ line.scale_no }}</td>
              <td>{{ line.withering_no }}</td>
              <td>{{ line.gross_weight }}</td>
              <td>{{ line.tare_weight }}</td>
              <td>{{ line.net_weight }}</td>
              <td><span :class="line.receipt_status === '合格' ? 'ok-text' : 'error-text'">{{ line.receipt_status }}</span></td>
              <td>{{ line.failure_reason || '—' }}</td>
              <td>{{ line.accepted ? `杀青#${line.accepted_fixing_id}` : '未入锅' }}</td>
              <td><button class="link" type="button" @click="openEvidence(line.basket_code)">回查（{{ line.receipt_history_count }} 条回执）</button></td>
            </tr>
          </tbody>
        </table>
        <h4>提交版本</h4>
        <ul class="version-list">
          <li v-for="ver in detailSlip.versions" :key="ver.version">
            第 {{ ver.version }} 次：{{ ver.status }}（合格 {{ ver.passed_count }} / 失败 {{ ver.failed_count }}）
          </li>
        </ul>
        <div class="page-actions">
          <button class="btn" type="button" @click="detailSlip = null">关闭</button>
          <button
            v-if="detailSlip.failed_count > 0"
            class="btn primary"
            type="button"
            @click="openResubmitFromDetail(detailSlip)"
          >
            对失败筐补秤
          </button>
        </div>
      </div>
    </div>

    <!-- ── 证据回查弹窗 ── -->
    <div v-if="evidence" class="modal-backdrop" data-testid="evidence-modal">
      <div class="modal wide-modal">
        <h3>料筐 {{ evidence.basket.筐号 }} 称重证据</h3>
        <p class="muted">
          筐组 {{ evidence.basket.筐组号 }} ｜ 萎凋来源
          {{ evidence.basket.withering_no || '#' + evidence.basket.withering_id }}
          ｜ 当前状态 {{ evidence.basket.weighing_status }}
        </p>
        <table class="data-table inner-table">
          <thead>
            <tr><th>回执#</th><th>联单/轮次</th><th>秤号</th><th>毛重</th><th>皮重</th><th>实称</th><th>净重</th><th>结论</th><th>失败原因</th></tr>
          </thead>
          <tbody>
            <tr v-for="receipt in evidence.receipts" :key="receipt.id">
              <td>{{ receipt.id }}</td>
              <td>{{ receipt.slip_no }} / 第{{ receipt.round }}次</td>
              <td>{{ receipt.scale_no }}</td>
              <td>{{ receipt.gross_weight }}</td>
              <td>{{ receipt.tare_weight }}</td>
              <td>{{ receipt.actual_weight }}</td>
              <td>{{ receipt.net_weight }}</td>
              <td><span :class="receipt.status === '合格' ? 'ok-text' : 'error-text'">{{ receipt.status }}</span></td>
              <td>{{ receipt.failure_reason || '—' }}</td>
            </tr>
          </tbody>
        </table>
        <p v-if="evidence.reception" class="ok-text">
          有效接收：杀青记录 #{{ evidence.reception.fixing_entry_id }}
          （联单 {{ evidence.reception.slip_no }}，投叶 {{ evidence.reception.net_weight }}kg），
          该筐不可再次录入投叶量。
        </p>
        <p v-else class="muted">尚无有效杀青接收。</p>
        <div class="page-actions">
          <button class="btn" type="button" @click="evidence = null">关闭</button>
        </div>
      </div>
    </div>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'

import {
  fetchBaskets,
  fetchBasketEvidence,
  fetchWaitingBaskets,
  fetchWeighSlip,
  fetchWeighSlips,
  receiveFixing,
  registerBasket,
  resubmitWeighSlip,
  submitWeighSlip,
  type BasketEvidence,
  type BasketRow,
  type WeighLineInput,
  type WeighSlip,
} from '@/api/weigh-slip-client'

const tabs = [
  { key: 'slip', label: '过秤联单工作台' },
  { key: 'fixing', label: '杀青按筐接收' },
  { key: 'slips', label: '联单列表与证据' },
] as const
type TabKey = (typeof tabs)[number]['key']

const activeTab = ref<TabKey>('slip')
const errorMessage = ref('')
const successMessage = ref('')
const groupFilter = ref('')

const baskets = ref<BasketRow[]>([])
const waitingBaskets = ref<BasketRow[]>([])
const slips = ref<WeighSlip[]>([])
const selected = ref<Set<string>>(new Set())
const fixingSelected = ref<Set<string>>(new Set())

const showBatchModal = ref(false)
const showRegisterModal = ref(false)
const detailSlip = ref<WeighSlip | null>(null)
const evidence = ref<BasketEvidence | null>(null)

const registerForm = ref({ basket_code: '', group_no: '', withering_id: 0, batch_no: '' })

const batchForm = ref<{
  slip_no: string
  group_no: string
  operator: string
  isResubmit: boolean
  items: WeighLineInput[]
}>({ slip_no: '', group_no: '', operator: '', isResubmit: false, items: [] })

const fixingForm = ref({ pot_temp: 260, fixing_duration: 8, loss_rate: 0, operator: '' })

const selectedCodes = computed(() => Array.from(selected.value))
const failedSelectedCodes = computed(() =>
  selectedCodes.value.filter((code) => {
    const basket = baskets.value.find((b) => b.筐号 === code)
    return basket?.weighing_status === '校验失败'
  }),
)

function flash(message: string, ok = true) {
  if (ok) {
    successMessage.value = message
    errorMessage.value = ''
  } else {
    errorMessage.value = message
    successMessage.value = ''
  }
}

function statusClass(status: string): string {
  if (status === '已合格过秤' || status === '已接收') return 'st-ok'
  if (status === '校验失败') return 'st-fail'
  return 'st-wait'
}

function slipStatusClass(status: string): string {
  if (status === '全部合格') return 'st-ok'
  if (status === '全部不合格') return 'st-fail'
  return 'st-partial'
}

function countByStatus(status: string): number {
  return baskets.value.filter((b) => b.weighing_status === status).length
}

function lineCheck(line: WeighLineInput): { ok: boolean; message: string } {
  if (!(line.gross_weight > 0)) return { ok: false, message: '毛重须大于0' }
  if (line.tare_weight >= line.gross_weight) {
    return { ok: false, message: '皮重≥毛重，将判失败' }
  }
  if (!(line.actual_weight > 0)) return { ok: false, message: '实称须大于0' }
  return { ok: true, message: `净重 ${(line.gross_weight - line.tare_weight).toFixed(2)}` }
}

async function reloadBaskets() {
  try {
    const data = await fetchBaskets(groupFilter.value)
    baskets.value = data.items
  } catch (err) {
    flash(err instanceof Error ? err.message : '料筐读取失败', false)
  }
}

async function reloadWaiting() {
  try {
    const data = await fetchWaitingBaskets(groupFilter.value)
    waitingBaskets.value = data.items
  } catch (err) {
    flash(err instanceof Error ? err.message : '等待队列读取失败', false)
  }
}

async function reloadSlips() {
  try {
    const data = await fetchWeighSlips()
    slips.value = data.items
  } catch (err) {
    flash(err instanceof Error ? err.message : '联单读取失败', false)
  }
}

function switchTab(key: TabKey) {
  activeTab.value = key
  if (key === 'fixing') void reloadWaiting()
  if (key === 'slips') void reloadSlips()
}

function openRegister() {
  registerForm.value = { basket_code: '', group_no: groupFilter.value, withering_id: 0, batch_no: '' }
  showRegisterModal.value = true
}

async function submitRegister() {
  try {
    const result = await registerBasket({ ...registerForm.value })
    flash(result.message)
    showRegisterModal.value = false
    await reloadBaskets()
  } catch (err) {
    flash(err instanceof Error ? err.message : '登记失败', false)
  }
}

function buildLines(codes: string[]): WeighLineInput[] {
  return codes.map((code) => {
    const basket = baskets.value.find((b) => b.筐号 === code)
    const prior = basket?.latest_receipt
    return {
      basket_code: code,
      scale_no: prior?.scale_no ?? '',
      gross_weight: prior?.gross_weight ?? 0,
      tare_weight: prior?.tare_weight ?? 0,
      actual_weight: prior?.actual_weight ?? 0,
    }
  })
}

function openBatchWeigh(isResubmit: boolean) {
  const codes = isResubmit ? failedSelectedCodes.value : selectedCodes.value
  if (!codes.length) return
  const groupNos = new Set(codes.map((code) => baskets.value.find((b) => b.筐号 === code)?.筐组号))
  batchForm.value = {
    slip_no: '',
    group_no: groupNos.size === 1 ? (groupNos.values().next().value ?? '') : groupFilter.value,
    operator: '',
    isResubmit,
    items: buildLines(codes),
  }
  showBatchModal.value = true
}

async function submitBatchWeigh() {
  try {
    const payload = {
      group_no: batchForm.value.group_no,
      slip_no: batchForm.value.slip_no || undefined,
      operator: batchForm.value.operator || undefined,
      request_id: `ui-${Date.now()}`,
      items: batchForm.value.items,
    }
    const result = batchForm.value.isResubmit
      ? await resubmitWeighSlip({ ...payload, slip_no: batchForm.value.slip_no })
      : await submitWeighSlip(payload)
    flash(result.message)
    showBatchModal.value = false
    selected.value = new Set()
    await reloadBaskets()
    await reloadSlips()
  } catch (err) {
    flash(err instanceof Error ? err.message : '联单提交失败', false)
  }
}

async function submitReceive() {
  const codes = Array.from(fixingSelected.value)
  if (!codes.length) {
    flash('请先勾选已合格过秤的料筐', false)
    return
  }
  try {
    const result = await receiveFixing({
      basket_codes: codes,
      pot_temp: fixingForm.value.pot_temp,
      fixing_duration: fixingForm.value.fixing_duration,
      loss_rate: fixingForm.value.loss_rate,
      operator: fixingForm.value.operator || undefined,
      request_id: `ui-fix-${Date.now()}`,
    })
    flash(`${result.message}；投叶量 ${result.entry['投叶量']}kg`)
    fixingSelected.value = new Set()
    await reloadWaiting()
    await reloadBaskets()
  } catch (err) {
    flash(err instanceof Error ? err.message : '杀青接收被拒绝', false)
  }
}

async function openSlipDetail(slipNo: string) {
  try {
    detailSlip.value = (await fetchWeighSlip(slipNo)).entry
  } catch (err) {
    flash(err instanceof Error ? err.message : '联单详情读取失败', false)
  }
}

function openResubmitFromDetail(slip: WeighSlip) {
  const failedCodes = slip.items.filter((line) => line.receipt_status === '不合格').map((l) => l.basket_code)
  detailSlip.value = null
  selected.value = new Set(failedCodes)
  batchForm.value = {
    slip_no: slip.slip_no,
    group_no: slip.group_no,
    operator: '',
    isResubmit: true,
    items: buildLines(failedCodes),
  }
  showBatchModal.value = true
}

async function openEvidence(code: string) {
  try {
    evidence.value = (await fetchBasketEvidence(code)).detail
  } catch (err) {
    flash(err instanceof Error ? err.message : '证据读取失败', false)
  }
}

onMounted(() => {
  void reloadBaskets()
})
</script>

<style scoped>
.tab-bar {
  display: flex;
  gap: 8px;
  margin-bottom: 12px;
}
.table-toolbar {
  display: flex;
  gap: 12px;
  align-items: center;
  margin: 12px 0;
  flex-wrap: wrap;
}
.status-tag {
  padding: 2px 8px;
  border-radius: 10px;
  font-size: 12px;
  white-space: nowrap;
}
.st-ok { background: #d4edda; color: #155724; }
.st-fail { background: #f8d7da; color: #721c24; }
.st-wait { background: #fff3cd; color: #856404; }
.st-partial { background: #ffe5b4; color: #8a4b00; }
.ok-text { color: #155724; }
.muted { color: #7f8c8d; }
.small { font-size: 11px; }
.wide-modal {
  width: min(960px, 92vw);
  max-height: 86vh;
  overflow: auto;
}
.inner-table input {
  width: 90px;
}
.modal-hint {
  background: #f3f8ff;
  border-left: 3px solid #3498db;
  padding: 8px 12px;
  margin-bottom: 12px;
  font-size: 13px;
}
.receive-form {
  display: flex;
  gap: 12px;
  align-items: flex-end;
  margin-top: 16px;
  flex-wrap: wrap;
}
.version-list {
  padding-left: 18px;
  font-size: 13px;
}
tr.selected {
  background: #eef6ff;
}
</style>
