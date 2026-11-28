/** 出架过秤联单 API：料筐台账、批量过秤/补秤、杀青按筐接收、证据回查。 */
import { fetchJson, request } from './client'

export interface WeighReceipt {
  id: number
  slip_no: string
  round: number
  basket_code: string
  scale_no: string
  gross_weight: number
  tare_weight: number
  actual_weight: number
  net_weight: number
  status: string
  failure_reason: string
  ts: number
}

export interface BasketRow {
  id: number
  筐号: string
  筐组号: string
  withering_id: number
  withering_no: string
  withering_status: string
  批次号: string
  weighing_status: string
  accepted_fixing_id: number | null
  current_receipt_id: number | null
  latest_receipt: WeighReceipt | null
  reception: { fixing_entry_id: number; slip_no: string; net_weight: number } | null
}

export interface WeighLine {
  basket_code: string
  scale_no: string
  withering_id: number
  withering_no: string
  batch_no: string
  gross_weight: number
  tare_weight: number
  actual_weight: number
  net_weight: number
  receipt_id: number
  receipt_status: string
  failure_reason: string
  round: number
  accepted: boolean
  accepted_fixing_id: number | null
  receipt_history_count: number
}

export interface WeighSlip {
  slip_no: string
  group_no: string
  operator: string
  status: string
  latest_version: number
  submitted_at: number
  passed_count: number
  failed_count: number
  accepted_count: number
  versions: { version: number; status: string; submitted_at: number;
               passed_count: number; failed_count: number; items: WeighLine[] }[]
  items: WeighLine[]
}

export interface BasketEvidence {
  basket: BasketRow
  receipts: WeighReceipt[]
  reception: Record<string, unknown> | null
  fixing_entry: Record<string, unknown> | null
}

export interface WeighLineInput {
  basket_code: string
  scale_no: string
  gross_weight: number
  tare_weight: number
  actual_weight: number
}

async function postJson<T>(path: string, body: unknown): Promise<T> {
  const response = await request(path, {
    method: 'POST',
    body: JSON.stringify(body),
  })
  const data = await response.json()
  if (!response.ok) {
    throw new Error(data.detail ?? '请求失败')
  }
  return data as T
}

export async function fetchBaskets(groupNo = ''): Promise<{ items: BasketRow[] }> {
  const query = groupNo ? `?group_no=${encodeURIComponent(groupNo)}` : ''
  return fetchJson(`/api/baskets${query}`)
}

export async function fetchWaitingBaskets(groupNo = ''): Promise<{ items: BasketRow[] }> {
  const query = groupNo ? `?group_no=${encodeURIComponent(groupNo)}` : ''
  return fetchJson(`/api/weigh-waiting${query}`)
}

export async function registerBasket(payload: {
  basket_code: string
  group_no: string
  withering_id: number
  batch_no?: string
}): Promise<{ ok: boolean; message: string }> {
  return postJson('/api/baskets/register', payload)
}

export async function submitWeighSlip(payload: {
  group_no: string
  slip_no?: string
  operator?: string
  request_id?: string
  items: WeighLineInput[]
}): Promise<{ ok: boolean; message: string; entry: WeighSlip }> {
  return postJson('/api/weigh-slips', payload)
}

export async function resubmitWeighSlip(payload: {
  group_no: string
  slip_no: string
  operator?: string
  request_id?: string
  items: WeighLineInput[]
}): Promise<{ ok: boolean; message: string; entry: WeighSlip }> {
  return postJson('/api/weigh-slips/resubmit', payload)
}

export async function fetchWeighSlips(): Promise<{ items: WeighSlip[] }> {
  return fetchJson('/api/weigh-slips')
}

export async function fetchWeighSlip(slipNo: string): Promise<{ entry: WeighSlip }> {
  return fetchJson(`/api/weigh-slips/${encodeURIComponent(slipNo)}`)
}

export async function receiveFixing(payload: {
  basket_codes: string[]
  pot_temp: number
  fixing_duration: number
  loss_rate?: number
  operator?: string
  request_id?: string
}): Promise<{ ok: boolean; message: string; entry: Record<string, any> }> {
  return postJson('/api/fixing/receive', payload)
}

export async function fetchBasketEvidence(code: string): Promise<{ detail: BasketEvidence }> {
  return fetchJson(`/api/baskets/${encodeURIComponent(code)}/evidence`)
}

export async function fetchFixingBaskets(entryId: number): Promise<{ items: unknown[] }> {
  return fetchJson(`/api/fixing/${entryId}/baskets`)
}
