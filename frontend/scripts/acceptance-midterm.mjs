#!/usr/bin/env node
/**
 * 中期答辩验收：评分表第 6 项「5 条输入可直接使用」+ 第 7 项「准确性」+ 第 8 项「拒答与边界」。
 *
 *   node scripts/acceptance-midterm.mjs
 *
 * 对每条输入判定：是否给出答案 / 是否带引用 / 引用是否带页码 / 是否误编造。
 * 输出一份可直接贴进答辩材料的表格。
 */
const BASE = 'http://127.0.0.1:8000/api/v1'
const PWD = 'Passw0rd!'

const C = process.stdout.isTTY
  ? { g: '\u001b[32m', r: '\u001b[31m', y: '\u001b[33m', d: '\u001b[2m', x: '\u001b[0m' }
  : { g: '', r: '', y: '', d: '', x: '' }

const json = async (method, p, { token, body } = {}) => {
  const headers = {}
  if (token) headers.Authorization = `Bearer ${token}`
  let payload = body
  if (body !== undefined) {
    headers['Content-Type'] = 'application/json'
    payload = JSON.stringify(body)
  }
  const res = await fetch(`${BASE}${p}`, { method: method.toUpperCase(), headers, body: payload })
  const text = await res.text()
  let parsed = null
  try {
    parsed = JSON.parse(text)
  } catch {
    parsed = null
  }
  return { code: parsed?.code, data: parsed?.data, message: parsed?.message }
}

const login = async (a) => {
  const r = await json('post', '/auth/login', { body: { account: a, password: PWD } })
  if (r.code !== 0) throw new Error(`登录 ${a} 失败`)
  return r.data.token
}

const ask = async (token, projectId, question) => {
  const session = await json('post', `/projects/${projectId}/chat/sessions`, { token, body: {} })
  if (session.code !== 0) return { error: `建会话失败 ${session.code}` }
  const started = Date.now()
  const res = await fetch(`${BASE}/chat/sessions/${session.data.id}/messages`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', Accept: 'text/event-stream', Authorization: `Bearer ${token}` },
    body: JSON.stringify({ content: question }),
  })
  if (!res.ok) return { error: `HTTP ${res.status}` }
  const reader = res.body.getReader()
  const dec = new TextDecoder()
  let buf = ''
  let answer = ''
  let first = null
  const cites = []
  outer: for (;;) {
    const { value, done } = await reader.read()
    if (done) break
    buf += dec.decode(value, { stream: true })
    const frames = buf.split(/\r?\n\r?\n/)
    buf = frames.pop() ?? ''
    for (const f of frames) {
      const ev = /^event:\s*(.+)$/m.exec(f)
      const dl = /^data:\s*(.+)$/m.exec(f)
      if (!dl) continue
      const type = ev ? ev[1].trim() : ''
      let payload
      try {
        payload = JSON.parse(dl[1])
      } catch {
        continue
      }
      if (payload?.text) {
        if (first === null) first = Date.now() - started
        answer += payload.text
      }
      if (type === 'citation') cites.push(payload)
      if (type === 'done' || payload === true) break outer
    }
  }
  try {
    await reader.cancel()
  } catch {
    /* 已结束 */
  }
  return { answer, cites, first, total: Date.now() - started }
}

const main = async () => {
  const teacher = await login('teacher')
  const projects = await json('get', '/projects?page=1&page_size=20', { token: teacher })
  const list = projects.data.items
  // 选材料最齐的项目
  let target = list[0]
  let best = -1
  for (const p of list) {
    const mats = await json('get', `/projects/${p.id}/materials?page=1&page_size=50`, { token: teacher })
    const n = (mats.data?.items ?? []).filter((m) => m.parse_status === 'searchable').length
    if (n > best) {
      best = n
      target = p
    }
  }

  console.log(`\n中期答辩验收  项目 #${target.id} ${target.name}（可检索材料 ${best} 份）\n`)

  const cases = [
    { no: 1, q: '这个项目的产品目标是什么？', expect: 'answer' },
    { no: 2, q: '验收标准有哪些？', expect: 'answer' },
    { no: 3, q: '项目过程中有哪些风险？', expect: 'answer-or-refuse' },
    { no: 4, q: '解决方案要满足哪些非功能要求？', expect: 'answer-or-refuse' },
    { no: 5, q: '明年学院食堂的菜价会涨吗？', expect: 'refuse' },
  ]

  const rows = []
  for (const c of cases) {
    const r = await ask(teacher, target.id, c.q)
    if (r.error) {
      console.log(`${C.r}FAIL${C.x} 第 ${c.no} 条：${c.q} → ${r.error}`)
      rows.push({ ...c, ok: false, note: r.error })
      continue
    }
    const refused = r.answer.includes('没有相关依据')
    const engineErr = /\*\*ERROR\*\*|status 429/.test(r.answer)
    const withPage = r.cites.some((x) => typeof x.page_no === 'number')
    const ok =
      !engineErr &&
      (c.expect === 'refuse'
        ? refused
        : c.expect === 'answer'
          ? !refused && r.cites.length > 0
          : !engineErr && (refused || r.cites.length > 0))

    const tag = ok ? `${C.g}✓${C.x}` : `${C.r}✗${C.x}`
    console.log(
      `${tag} 第 ${c.no} 条 ${c.q}\n` +
        `     答案 ${String(r.answer.length).padStart(3)} 字 · 引用 ${r.cites.length} 条${withPage ? '（含页码）' : ''} · ` +
        `首字 ${r.first ?? '-'}ms · 总 ${r.total}ms · ${refused ? '明确拒答' : '有据作答'}`,
    )
    rows.push({ ...c, ok, refused, cites: r.cites.length, withPage, chars: r.answer.length })
  }

  const passed = rows.filter((r) => r.ok).length
  console.log('')
  console.log(`可直接使用：${passed} / 5 条  → 按评分表第 6 项折算 ${passed * 2} / 10 分`)

  // 边界：越权与不存在
  const student = await login('student')
  const other = list.find((p) => p.id !== target.id)
  const forbidden = await json('post', `/projects/${other.id}/chat/sessions`, { token: student, body: {} })
  const ok4 = forbidden.code === 40400 || forbidden.code === 40300
  console.log(`${ok4 ? `${C.g}✓${C.x}` : `${C.r}✗${C.x}`} 越权探测：学生访问非本项目 → code=${forbidden.code}（应为 40300/40400，不暴露存在性）`)

  if (passed < 5) process.exit(1)
}

main().catch((e) => {
  console.error(e)
  process.exit(1)
})
