#!/usr/bin/env node
/**
 * 真后端端到端走查（M2 主链路）
 *
 *   node scripts/e2e-real.mjs [--base=http://127.0.0.1:8000/api/v1]
 *
 * 每一步都打真接口，并把"前端实际依赖的字段"逐条断言：
 *   登录 → 项目列表 → 项目详情 → 里程碑/任务 → 材料列表 → 上传 → 解析状态
 *   → 问答会话 → 流式消息（含引用格式）→ 审计/分析（院长视角）
 *
 * 与 verify-p0 的分工：verify-p0 只验 P0 六个接口的契约形状；
 * 这里验的是"页面真的能用"——包括 SSE 帧格式、引用是否带页码、上传后状态流转。
 */
import process from 'node:process'

const args = Object.fromEntries(
  process.argv.slice(2).map((item) => {
    const [key, value] = item.replace(/^--/, '').split('=')
    return [key, value ?? true]
  }),
)

const BASE = String(args.base ?? 'http://127.0.0.1:8000/api/v1').replace(/\/$/, '')
const PASSWORD = String(args.password ?? 'Passw0rd!')

const COLOR = process.stdout.isTTY
  ? { green: '\u001b[32m', red: '\u001b[31m', yellow: '\u001b[33m', dim: '\u001b[2m', reset: '\u001b[0m' }
  : { green: '', red: '', yellow: '', dim: '', reset: '' }

const results = []
const pass = (name, detail = '') => {
  results.push({ name, ok: true })
  console.log(`${COLOR.green}PASS${COLOR.reset}  ${name}${detail ? `  ${COLOR.dim}${detail}${COLOR.reset}` : ''}`)
}
const fail = (name, detail) => {
  results.push({ name, ok: false, detail })
  console.log(`${COLOR.red}FAIL${COLOR.reset}  ${name}  ${detail}`)
}
const warn = (name, detail) => {
  results.push({ name, ok: true, warn: true })
  console.log(`${COLOR.yellow}WARN${COLOR.reset}  ${name}  ${COLOR.dim}${detail}${COLOR.reset}`)
}

async function json(method, path, { token, body } = {}) {
  const headers = {}
  if (token) headers.Authorization = `Bearer ${token}`
  let payload
  if (body !== undefined && !(body instanceof FormData)) {
    headers['Content-Type'] = 'application/json'
    payload = JSON.stringify(body)
  } else {
    payload = body
  }
  const response = await fetch(`${BASE}${path}`, { method: method.toUpperCase(), headers, body: payload })
  const text = await response.text()
  let parsed = null
  try {
    parsed = JSON.parse(text)
  } catch {
    parsed = null
  }
  return { http: response.status, json: parsed, text }
}

async function login(account) {
  const res = await json('post', '/auth/login', { body: { account, password: PASSWORD } })
  if (res.json?.code !== 0) throw new Error(`登录 ${account} 失败：${res.json?.code} ${res.json?.message}`)
  return { token: res.json.data.token, user: res.json.data.user }
}

async function main() {
  console.log(`\n端到端走查  base=${BASE}\n`)

  // ---------------------------------------------------------------- 1 登录三角色
  let teacher
  try {
    teacher = await login('teacher')
    const dean = await login('dean')
    const student = await login('student')
    const rolesOk = dean.user.roles.includes('principal') && teacher.user.roles.includes('teacher')
    if (!rolesOk) throw new Error(`角色不符：dean=${dean.user.roles} teacher=${teacher.user.roles}`)
    pass('1 三角色登录（dean / teacher / student）', `teacher.id=${teacher.user.id}`)
  } catch (error) {
    fail('1 三角色登录', error.message)
    finish()
    return
  }

  // ---------------------------------------------------------------- 2 项目列表 + 详情
  let projectId = null
  try {
    const list = await json('get', '/projects?page=1&page_size=10', { token: teacher.token })
    const page = list.json?.data
    if (!Array.isArray(page?.items)) throw new Error('data.items 不是数组')
    if (!page.items.length) throw new Error('列表为空（种子数据没进去？）')
    projectId = page.items[0].id
    const item = page.items[0]
    const fields = ['id', 'name', 'stage', 'status', 'owner']
    for (const field of fields) if (!(field in item)) throw new Error(`列表项缺字段 ${field}`)
    pass('2 项目列表', `${page.items.length} 条，total=${page.total}，首条 #${projectId}`)

    const detail = await json('get', `/projects/${projectId}`, { token: teacher.token })
    if (detail.json?.code !== 0) throw new Error(`详情失败 code=${detail.json?.code}`)
    const d = detail.json.data
    if (typeof d.description !== 'string') throw new Error('详情缺 description')
    pass('3 项目详情', `${d.name} · ${d.stage}/${d.status} · material_count=${d.material_count}`)
  } catch (error) {
    fail('2/3 项目列表与详情', error.message)
    finish()
    return
  }

  // ---------------------------------------------------------------- 4 里程碑与任务
  try {
    const ms = await json('get', `/projects/${projectId}/milestones`, { token: teacher.token })
    const milestones = ms.json?.data
    if (!Array.isArray(milestones)) throw new Error('milestones 不是数组')
    if (!milestones.length) warn('4 里程碑', '这个项目没有里程碑（种子数据分布不同）')
    else {
      const first = milestones[0]
      const tasks = await json('get', `/milestones/${first.id}/tasks`, { token: teacher.token })
      if (!Array.isArray(tasks.json?.data)) throw new Error('任务列表不是数组')
      pass('4 里程碑 → 任务', `${milestones.length} 个里程碑；首个下 ${tasks.json.data.length} 条任务`)
    }
  } catch (error) {
    fail('4 里程碑 → 任务', error.message)
  }

  // ---------------------------------------------------------------- 5 材料列表（项目内 + 全局）
  try {
    const scoped = await json('get', `/projects/${projectId}/materials?page=1&page_size=20`, {
      token: teacher.token,
    })
    const items = scoped.json?.data?.items
    if (!Array.isArray(items)) throw new Error('项目材料 items 不是数组')
    const global = await json('get', '/materials?page=1&page_size=20', { token: teacher.token })
    if (global.json?.code !== 0) throw new Error(`全局材料列表 code=${global.json?.code}`)
    const globalItems = global.json.data.items
    if (!Array.isArray(globalItems)) throw new Error('全局材料 items 不是数组')
    const restricted = items.filter((m) => m.classification === 'restricted').length
    pass('5 材料列表（项目内 + 跨项目）', `项目内 ${items.length}（受限 ${restricted}）· 全局 ${globalItems.length}`)
  } catch (error) {
    fail('5 材料列表', error.message)
  }

  // ---------------------------------------------------------------- 6 上传 → 解析状态
  try {
    const form = new FormData()
    form.append('file', new Blob([`端到端走查材料 ${new Date().toISOString()}`], { type: 'text/plain' }), 'e2e.txt')
    form.append('type', 'requirement')
    form.append('title', `走查材料-${Date.now()}`)
    const uploaded = await json('post', `/projects/${projectId}/materials`, { token: teacher.token, body: form })
    if (uploaded.json?.code !== 0) throw new Error(`上传失败 code=${uploaded.json?.code} ${uploaded.json?.message}`)
    const material = uploaded.json.data
    const status = await json('get', `/materials/${material.id}/parse-status`, { token: teacher.token })
    if (status.json?.code !== 0) throw new Error(`解析状态 code=${status.json?.code}`)
    const parseStatus = status.json.data.parse_status
    pass('6 上传 → 解析状态', `材料 #${material.id}（${material.parse_status}）→ 查询 ${parseStatus}`)
  } catch (error) {
    fail('6 上传 → 解析状态', error.message)
  }

  // ---------------------------------------------------------------- 7 问答：建会话 + 历史
  let sessionId = null
  try {
    const created = await json('post', `/projects/${projectId}/chat/sessions`, { token: teacher.token, body: {} })
    if (created.json?.code !== 0) throw new Error(`建会话 code=${created.json?.code} ${created.json?.message}`)
    sessionId = created.json.data.id
    const history = await json('get', `/chat/sessions/${sessionId}/messages`, { token: teacher.token })
    if (history.json?.code !== 0) throw new Error(`历史消息 code=${history.json?.code}`)
    pass('7 问答会话', `session #${sessionId}，历史 ${history.json.data.items?.length ?? 0} 条`)
  } catch (error) {
    fail('7 问答会话', error.message)
  }

  // ---------------------------------------------------------------- 8 流式问答（SSE 帧格式）
  if (sessionId) {
    try {
      const response = await fetch(`${BASE}/chat/sessions/${sessionId}/messages`, {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          Accept: 'text/event-stream',
          Authorization: `Bearer ${teacher.token}`,
        },
        body: JSON.stringify({ content: '这个项目的验收标准是什么？' }),
      })
      if (!response.ok || !response.body) throw new Error(`HTTP ${response.status}`)
      const reader = response.body.getReader()
      const decoder = new TextDecoder()
      let buffer = ''
      const events = []
      let citations = []
      let deltaChars = 0
      let degraded = null
      const deadline = Date.now() + 45000
      outer: while (Date.now() < deadline) {
        const { value, done } = await reader.read()
        if (done) break
        buffer += decoder.decode(value, { stream: true })
        const frames = buffer.split(/\r?\n\r?\n/)
        buffer = frames.pop() ?? ''
        for (const frame of frames) {
          const eventLine = /^event:\s*(.+)$/m.exec(frame)
          const dataLine = /^data:\s*(.+)$/m.exec(frame)
          if (!dataLine) continue
          const type = eventLine ? eventLine[1].trim() : ''
          events.push(type || 'data')
          let payload = null
          try {
            payload = JSON.parse(dataLine[1])
          } catch {
            continue
          }
          if ((type === 'delta' || payload?.type === 'delta') && payload?.text) deltaChars += String(payload.text).length
          if (type === 'citation') citations.push(payload)
          if (Array.isArray(payload?.citations)) citations = citations.concat(payload.citations)
          if (type === 'done' || payload?.type === 'done') {
            degraded = Boolean(payload?.degraded)
            break outer
          }
          if (payload === true) break outer
        }
      }
      try {
        await reader.cancel()
      } catch {
        /* 已经结束 */
      }
      const kinds = [...new Set(events)].join(',')
      if (!events.length) throw new Error('没有收到任何 SSE 帧')
      pass('8 流式问答（SSE）', `帧类型 ${kinds}；正文 ${deltaChars} 字；引用 ${citations.length} 条；degraded=${degraded}`)

      if (citations.length) {
        const first = citations[0]
        const hasPage = typeof first.page_no === 'number' || typeof first.page === 'number'
        const positions = Array.isArray(first.positions) ? first.positions : []
        if (hasPage && positions.length) {
          pass('9 引用定位字段', `page_no=${first.page_no ?? first.page} positions=${positions.length}`)
        } else if (hasPage || positions.length) {
          warn('9 引用定位字段', `只拿到一半：page_no=${first.page_no ?? '—'} positions=${positions.length}`)
        } else {
          warn(
            '9 引用定位字段',
            '引用只有 snippet/offset，没有 page_no/positions —— AC-04「点开定位原文」会降级成"定位到文档"',
          )
        }
      }
    } catch (error) {
      fail('8 流式问答（SSE）', error.message)
    }
  }

  // ---------------------------------------------------------------- 10 院长视角：审批 + 分析 + 审计
  try {
    const dean = await login('dean')
    const pending = await json('get', '/projects?status=pending&page=1&page_size=5', { token: dean.token })
    const pendingItem = pending.json?.data?.items?.[0]
    if (pendingItem) {
      const approved = await json('post', `/projects/${pendingItem.id}/approval`, {
        token: dean.token,
        body: { decision: 'approve', comment: '' },
      })
      if (approved.json?.code !== 0) throw new Error(`通过审批 code=${approved.json?.code} ${approved.json?.message}`)
      pass('10 院长审批（意见留空）', `#${pendingItem.id} → ${approved.json.data.status}`)
    } else {
      warn('10 院长审批', '没有待审项目可试')
    }

    const analyses = await json('get', `/projects/${projectId}/analyses`, { token: dean.token })
    if (analyses.json?.code !== 0) throw new Error(`分析列表 code=${analyses.json?.code}`)
    pass('11 分析列表', `code=0，${Array.isArray(analyses.json.data) ? analyses.json.data.length : '?'} 条`)

    const audit = await json('get', '/audit-logs?page=1&page_size=5', { token: dean.token })
    if (audit.json?.code !== 0) throw new Error(`审计日志 code=${audit.json?.code}`)
    pass('12 审计日志（仅院长）', `total=${audit.json.data.total}`)
  } catch (error) {
    fail('10-12 院长视角（审批/分析/审计）', error.message)
  }

  finish()
}

function finish() {
  const passed = results.filter((r) => r.ok && !r.warn).length
  const warned = results.filter((r) => r.warn).length
  const failed = results.filter((r) => !r.ok).length
  console.log('')
  console.log(`结果  ${passed} passed, ${failed} failed, ${warned} warned`)
  if (failed > 0) process.exit(1)
}

main().catch((error) => {
  console.error(error)
  process.exit(1)
})
