#!/usr/bin/env node
/**
 * 问答健康检查：用真实问题打真后端，打印「答案长度 / 引用数 / 首字与总耗时」。
 *
 *   node scripts/qa-check.mjs                 # 默认三条问题
 *   node scripts/qa-check.mjs --project=1     # 指定项目
 *
 * 演示前跑一遍：全绿说明问答链路正常；出现"没有相关依据"通常是该项目没有真入库材料。
 */
const BASE = 'http://127.0.0.1:8000/api/v1'
const PASSWORD = process.env.QA_PASSWORD || 'Passw0rd!'

const args = Object.fromEntries(
  process.argv.slice(2).map((i) => {
    const [k, v] = i.replace(/^--/, '').split('=')
    return [k, v ?? true]
  }),
)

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
  let firstToken = null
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
        if (firstToken === null) firstToken = Date.now() - started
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
  return { answer, cites, firstToken, total: Date.now() - started }
}

const login = async (account) => {
  const res = await json('post', '/auth/login', { body: { account, password: PASSWORD } })
  if (res.code !== 0) throw new Error(`登录 ${account} 失败`)
  return res.data.token
}

const main = async () => {
  const teacher = await login('teacher')
  const student = await login('student')
  const projects = await json('get', '/projects?page=1&page_size=20', { token: teacher })
  const list = projects.data.items
  const picked = args.project
    ? list.filter((p) => String(p.id) === String(args.project))
    : list.filter((p) => p.status === 'active').slice(0, 2)

  // 学生只能在自己参与的项目里提问（否则建会话会 40400，这是正确的权限语义）
  const studentProjects = await json('get', '/projects?page=1&page_size=20', { token: student })
  const studentList = studentProjects.data.items ?? []
  const studentProject =
    studentList.find((p) => picked.some((q) => q.id === p.id)) ?? studentList[0] ?? null

  console.log(`\n问答健康检查  ${BASE}\n`)

  const cases = [
    { role: 'teacher', token: teacher, project: picked[0], question: '产品目标是什么？' },
    { role: 'teacher', token: teacher, project: picked[1] ?? picked[0], question: '这个项目要解决什么问题？' },
    { role: 'student', token: student, project: studentProject, question: '产品目标是什么？' },
  ].filter((c) => c.project)

  let bad = 0
  // 先摸清每个项目"可检索材料"数量：0 份时拒答是正确行为，不该算失败
  const searchableOf = async (projectId) => {
    const res = await json('get', `/projects/${projectId}/materials?page=1&page_size=50`, {
      token: teacher,
    })
    const items = res.data?.items ?? []
    return items.filter((m) => m.parse_status === 'searchable').length
  }

  for (const c of cases) {
    const searchable = await searchableOf(c.project.id)
    if (searchable === 0) {
      console.log(
        `${C.y}SKIP${C.x}  ${c.role.padEnd(7)} #${c.project.id} ${c.project.name.slice(0, 12).padEnd(14)} 该项目没有可检索材料（拒答是正确行为）`,
      )
      continue
    }
    const r = await ask(c.token, c.project.id, c.question)
    if (r.error) {
      console.log(`${C.r}FAIL${C.x} ${c.role} #${c.project.id} ${c.question} → ${r.error}`)
      bad += 1
      continue
    }
    const refused = r.answer.includes('没有相关依据')
    const tag = refused ? `${C.y}REFUSE${C.x}` : `${C.g}OK${C.x}`
    if (refused) bad += 1
    console.log(
      `${tag} ${c.role.padEnd(7)} #${c.project.id} ${c.project.name.slice(0, 12).padEnd(14)} ` +
        `答案 ${String(r.answer.length).padStart(3)} 字 · 引用 ${String(r.cites.length).padStart(2)} 条 · ` +
        `首字 ${String(r.firstToken ?? '-').padStart(4)}ms · 总 ${r.total}ms`,
    )
    console.log(`${C.d}     ${r.answer.slice(0, 80).replace(/\n/g, ' ')}${C.x}`)
    if (r.cites.length) {
      const f = r.cites[0]
      console.log(
        `${C.d}     首条引用：${f.material_title?.slice(0, 24)} 第 ${f.page_no ?? '—'} 页 · positions ${Array.isArray(f.positions) ? f.positions.length : 0} 个${C.x}`,
      )
    }
  }

  console.log('')
  if (bad) {
    console.log(`${C.y}${bad} 条需要关注${C.x}：一般是该项目没有真入库材料（去材料库看解析状态，或重新上传）`)
    process.exit(1)
  }
  console.log(`${C.g}问答链路正常${C.x}`)
}

main().catch((e) => {
  console.error(e)
  process.exit(1)
})
