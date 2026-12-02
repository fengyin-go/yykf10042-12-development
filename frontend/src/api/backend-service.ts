import { request } from './client'
import { moduleMeta } from '@/data/modules'
import type { ActionResult, EntryRow, OverviewResult, PageResult } from '@/data/types'

export { moduleMeta }

export async function listEntries(
  key: string,
  filters: Record<string, string> = {},
): Promise<PageResult> {
  const query = new URLSearchParams(filters)
  query.set('size', '200')
  const items: EntryRow[] = []
  for (let page = 1; ; page++) {
    query.set('page', String(page))
    const response = await request(`/api/${key}?${query}`)
    if (!response.ok) throw new Error('业务数据读取失败')
    const result: PageResult = await response.json()
    items.push(...result.items)
    if (!result.items.length || items.length >= result.total) {
      return { ...result, items, total: items.length }
    }
  }
}

export async function createEntry(
  key: string,
  values: Record<string, string>,
): Promise<ActionResult> {
  const response = await request(`/api/${key}`, {
    method: 'POST',
    body: JSON.stringify({ values }),
  })
  return await response.json()
}

export async function runAction(
  key: string,
  id: number,
  action: string,
  team = '',
): Promise<ActionResult> {
  const response = await request(`/api/${key}/${id}/actions`, {
    method: 'POST',
    body: JSON.stringify(team ? { action, team } : { action }),
  })
  return await response.json()
}

export type SpareAvailability = {
  ok: boolean
  备件标识: number
  备件名称: string
  规格型号: string
  所属班组: string
  现有数量: number
  预留数量: number
  可领数量: number
  查询班组: string
  允许为该班待办预留: boolean
  当前实际留给: { 凭据编号: string; 班组: string; 状态: string }[]
  占用来源: string[]
  在途凭据: { 凭据编号: string; 状态: string; 发料权: Record<string, string> }[]
}

export async function fetchSpareAvailability(
  spareId: number,
  team: string,
): Promise<SpareAvailability> {
  const query = new URLSearchParams({ team })
  const response = await request(`/api/transfer/spares/${spareId}/availability?${query}`)
  if (!response.ok) throw new Error('库存归属核查失败')
  return await response.json()
}

export type VoucherTrace = {
  ok: boolean
  凭据编号: string
  状态: string
  保管班组: string
  借领班组: string
  规格: string
  收回申请事实: string
  收回裁决: string
  收回理由: string
  当前可发料班组: string
  两班发料权: Record<string, string>
  去向: string
  事件轨迹: { 序号: number; 动作: string; 班组: string; 说明: string }[]
}

export async function fetchVoucherTrace(id: number): Promise<VoucherTrace> {
  const response = await request(`/api/transfer/vouchers/${id}/trace`)
  if (!response.ok) throw new Error('凭据轨迹读取失败')
  return await response.json()
}

export async function downloadEntries(
  key: string,
  filters: Record<string, string> = {},
): Promise<void> {
  const query = new URLSearchParams(filters).toString()
  const response = await request(`/api/${key}/export?${query}`)
  if (!response.ok) throw new Error('业务数据导出失败')
  const url = URL.createObjectURL(await response.blob())
  const anchor = document.createElement('a')
  anchor.href = url
  anchor.download = `${key}.csv`
  document.body.appendChild(anchor)
  anchor.click()
  document.body.removeChild(anchor)
  URL.revokeObjectURL(url)
}

export async function loadOverview(): Promise<OverviewResult> {
  const response = await request('/api/overview')
  if (!response.ok) throw new Error('运营概览读取失败')
  return await response.json()
}
