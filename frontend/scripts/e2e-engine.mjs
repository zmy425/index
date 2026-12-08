/**
 * 真引擎链路验证：上传真 docx → 真解析 → 真检索 → 真引用
 *
 *   node scripts/e2e-engine.mjs [--file=path.docx]
 *
 * 与 e2e-real 的区别：这里**不假设引擎是 mock**，会盯着 parse_status 真的推进，
 * 并在最后打印引用里到底有没有 chunk 级信息（chunk_no / page_no / positions）。
 */
import { readFile } from 'node:fs/promises'
import path from 'node:path'
import process from 'node:process'

const args = Object.fromEntries(
  process.argv.slice(2).map((item) => {
    const [key, value] = item.replace(/^--/, '').split('=')
    return [key, value ?? true]
  }),
)

const BASE = String(args.base ?? 'http://127.0.0.1:8000/api/v1').replace(/\/$/, '')
const PASSWORD = String(args.password ?? 'Passw0rd!')
const FILE = String(
  args.file ?? 'E:\\大三pbl项目实战\\backend-2.0\\backend\\_e2e_doc.docx',
)
const TIMEOUT_MS = Number(args.timeout ?? 180000)

const C = process.stdout.isTTY
  ? { g: '\u001b[32m', r: '\u001b[31m', y: '\u001b[33m', d: '\u001b[2m', x: '\u001b[0m' }
  : { g: '', r: '', y: '', d: '', x: '' }

async function api(method, p, { token, body, raw } = {}) {
  const headers = {}
  if (token) headers.Authorization = `Bearer ${token}`
  let payload = body
  if (body !== undefined && !(body instanceof FormData)) {
    headers['Content-Type'] = 'application/json'
    payload = JSON.stringify(body)
  }
  const res = await fetch(`${BASE}${p}`, { method: method.toUpperCase(), headers, body: payload })
  const text = await res.text()
  let json = null
  try {
    json = JSON.parse(text)
  } catch {
    json = null
  }
  return raw ? { http: res.status, text } : { http: res.status, json }
}

function log(step, ok, detail) {
  const tag = ok ? `${C.g}OK  ${C.x}` : `${C.r}FAIL${C.x}`
  console.log(`${tag}  ${step}${detail ? `  ${C.d}${detail}${C.x}` : ''}`)
  if (!ok) process.exitCode = 1
}

async function main() {
  console.log(`\n真引擎链路  base=${BASE}\n  file=${FILE}\n`)

  const login = await api('post', '/auth/login', { body: { account: 'teacher', password: PASSWORD } })
  if (login.json?.code !== 0) throw new Error(`登录失败：${login.json?.code}`)
  const token = login.json.data.token

  const projects = await api('get', '/projects?page=1&page_size=10', { token })
  const project = projects.json.data.items[0]
  console.log(`${C.d}使用项目 #${project.id} ${project.name}${C.x}\n`)

  // ---------------------------------------------------------------- 上传
  const buffer2 = await readFile(FILE)
  const form = new FormData()
  form.append('file', new Blob([buffer2]), path.basename(FILE))
  form.append('type', 'requirement')
  form.append('title', `真引擎验证-${Date.now()}`)
  const uploaded = await api('post', `/projects/${project.id}/materials`, { token, body: form })
  if (uploaded.json?.code !== 0) {
    log('上传文档', false, `code=${uploaded.json?.code} ${uploaded.json?.message}`)
    return
  }
  const material = uploaded.json.data
  log('上传文档', true, `材料 #${material.id} 初始状态 ${material.parse_status}`)

  // ---------------------------------------------------------------- 轮询解析
  const started = Date.now()
  const seen = []
  let final = null
  while (Date.now() - started < TIMEOUT_MS) {
    const st = await api('get', `/materials/${material.id}/parse-status`, { token })
    const status = st.json?.data?.parse_status
    if (status && seen[seen.length - 1] !== status) seen.push(status)
    if (status === 'searchable' || status === 'failed') {
      final = st.json.data
      break
    }
    await new Promise((r) => setTimeout(r, 4000))
  }
  const elapsed = Math.round((Date.now() - started) / 1000)
  log(
    '解析推进',
    seen.length >= 1,
    `状态序列 ${seen.join(' → ') || '（无变化）'}，耗时 ${elapsed}s`,
  )
  if (!final || final.parse_status !== 'searchable') {
    log('解析完成', false, `最终状态 ${final?.parse_status ?? '超时'}${final?.error_message ? `：${final.error_message}` : ''}`)
    return
  }
  log('解析完成', true, `searchable，耗时 ${elapsed}s`)

  // ---------------------------------------------------------------- 真检索（问答）
  const session = await api('post', `/projects/${project.id}/chat/sessions`, { token, body: {} })
  const sessionId = session.json.data.id
  const res = await fetch(`${BASE}/chat/sessions/${sessionId}/messages`, {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json',
      Accept: 'text/event-stream',
      Authorization: `Bearer ${token}`,
    },
    body: JSON.stringify({ content: '一期预算是多少？验收标准有哪些？' }),
  })
  if (!res.ok || !res.body) {
    log('流式提问', false, `HTTP ${res.status}`)
    return
  }
  const reader = res.body.getReader()
  const decoder = new TextDecoder()
  let buffer = ''
  let answer = ''
  const citations = []
  const kinds = new Set()
  const deadline = Date.now() + TIMEOUT_MS
  outer: while (Date.now() < deadline) {
    const { value, done } = await reader.read()
    if (done) break
    buffer += decoder.decode(value, { stream: true })
    const frames = buffer.split(/\r?\n\r?\n/)
    buffer = frames.pop() ?? ''
    for (const frame of frames) {
      const ev = /^event:\s*(.+)$/m.exec(frame)
      const dl = /^data:\s*(.+)$/m.exec(frame)
      if (!dl) continue
      const type = ev ? ev[1].trim() : ''
      kinds.add(type || 'data')
      let payload
      try {
        payload = JSON.parse(dl[1])
      } catch {
        continue
      }
      if (payload?.text) answer += payload.text
      if (type === 'citation') citations.push(payload)
      if (Array.isArray(payload?.citations)) citations.push(...payload.citations)
      if (type === 'done' || payload === true) break outer
    }
  }
  try {
    await reader.cancel()
  } catch {
    /* 已结束 */
  }

  log('流式回答', answer.length > 0, `${answer.length} 字，帧类型 ${[...kinds].join(',')}`)
  console.log(`\n${C.d}回答节选：${C.x}${answer.slice(0, 120).replace(/\n/g, ' ')}`)

  if (!citations.length) {
    log('引用返回', false, '没有引用（引擎没给 reference 或后端没透传）')
    return
  }
  const first = citations[0]
  const keys = Object.keys(first).join(',')
  log('引用返回', true, `${citations.length} 条；字段 ${keys}`)

  const hasChunk = first.chunk_no !== undefined || first.chunk_id !== undefined
  const hasPage = typeof first.page_no === 'number' || Array.isArray(first.positions)
  console.log('')
  log('引用含 chunk 级信息', Boolean(hasChunk), hasChunk ? `chunk_no=${first.chunk_no}` : '缺少 chunk_no —— 说明引用不是从真实检索结果拼的')
  log(
    '引用含定位信息（page/positions）',
    Boolean(hasPage),
    hasPage ? `page_no=${first.page_no ?? '—'} positions=${Array.isArray(first.positions) ? first.positions.length : 0}` : '缺少 page_no/positions',
  )
  console.log('')
  console.log(`${C.d}第一条引用：${JSON.stringify(first).slice(0, 300)}${C.x}`)
}

main().catch((error) => {
  console.error(error)
  process.exit(1)
})
