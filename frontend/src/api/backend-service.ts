import { request, fetchJson } from './client'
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
  values: Record<string, string> = {},
): Promise<ActionResult> {
  const response = await request(`/api/${key}/${id}/actions`, {
    method: 'POST',
    body: JSON.stringify({ action, values }),
  })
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

export type CandidateInfo = {
  lineage_id: number
  登记编号: string
  师承关系: string
  师傅: string
  工坊_id: number | null
  工坊名称: string
  角色: '首选' | '备选' | '同名校验'
  可承接: boolean
  可认领: boolean | null
  剩余名额: number | null
  不可承接原因: string[]
  冲突提示: string[]
  凭据摘要: string
}

export type CandidateView = {
  application_id: number
  found: boolean
  candidates: CandidateInfo[]
  selected_candidates: CandidateInfo[]
  same_master_candidates: CandidateInfo[]
  sole_admission_available: boolean
  trial_receipt_state: string
  message: string
}

export type TrialReview = {
  application_id: number
  found: boolean
  trial_receipt_state: string
  trial_receipt_round: string | null
  trial_lineage_id: number | null
  trial_lineage_no: string
  fulfilled: boolean
  backup_lineage_id: number | null
  backup_can_enroll: boolean
  backup_reasons: string[]
  sole_admission_available: boolean
}

/** 按需重新核对某笔入门申请的接收候选，不依赖列表里缓存的旧检索结果。 */
export async function loadCandidates(applicationId: number): Promise<CandidateView> {
  return await fetchJson<CandidateView>(`/api/admission/applications/${applicationId}/candidates`)
}

/** 两班复核：试学签单是否已兑现，以及备选谱系何时允许入册。 */
export async function loadTrialReview(applicationId: number): Promise<TrialReview> {
  return await fetchJson<TrialReview>(`/api/admission/applications/${applicationId}/trial-review`)
}
