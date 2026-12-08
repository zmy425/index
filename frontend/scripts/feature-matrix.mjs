#!/usr/bin/env node
/**
 * 功能矩阵：不只是打接口，而是**执行动作并检查结果**。
 *
 *   node scripts/feature-matrix.mjs
 *
 * 每个功能给出 通过 / 部分 / 不可用，并附一句"为什么"。
 */
const BASE = 'http://127.0.0.1:8000/api/v1'
const PWD = 'Passw0rd!'

const C = process.stdout.isTTY
  ? { g: '\u001b[32m', r: '\u001b[31m', y: '\u001b[33m', d: '\u001b[2m', x: '\u001b[0m' }
  : { g: '', r: '', y: '', d: '', x: '' }

const call = async (method, p, { token, body } = {}) => {
  const headers = {}
  if (token) headers.Authorization = `Bearer ${token}`
  let payload = body
  if (body !== undefined && !(body instanceof FormData)) {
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
  return { http: res.status, code: parsed?.code ?? null, data: parsed?.data, message: parsed?.message }
}

const login = async (a) => {
  const r = await call('post', '/auth/login', { body: { account: a, password: PWD } })
  if (r.code !== 0) throw new Error(`登录 ${a} 失败`)
  return r.data.token
}

const rows = []
const add = (name, state, note) => {
  rows.push({ name, state, note })
  const tag =
    state === 'ok' ? `${C.g}可用  ${C.x}` : state === 'partial' ? `${C.y}部分  ${C.x}` : `${C.r}不可用${C.x}`
  console.log(`${tag} ${name.padEnd(22)} ${C.d}${note}${C.x}`)
}

const main = async () => {
  console.log(`\n功能矩阵  ${BASE}\n`)
  const dean = await login('dean')
  const teacher = await login('teacher')
  const student = await login('student')

  // ------------------------------------------------ 账号与权限
  const me = await call('get', '/auth/me', { token: teacher })
  add('登录 / 当前用户', me.code === 0 ? 'ok' : 'bad', `code=${me.code} user=${me.data?.account}`)

  const patchUser = await call('put', '/admin/users/2/roles', { token: teacher, body: { roles: ['teacher'] } })
  add(
    '管理员改角色权限收口',
    patchUser.code === 40300 ? 'ok' : 'partial',
    patchUser.code === 40300 ? '教师被正确拒绝' : `教师也能改角色（code=${patchUser.code}），权限偏宽`,
  )

  // ------------------------------------------------ 项目
  const list = await call('get', '/projects?page=1&page_size=20', { token: teacher })
  const active = (list.data?.items ?? []).filter((p) => p.status === 'active')
  add('项目列表', list.code === 0 ? 'ok' : 'bad', `${list.data?.items?.length ?? 0} 条`)

  const target = active[0]
  const detail = await call('get', `/projects/${target.id}`, { token: teacher })
  add('项目详情', detail.code === 0 ? 'ok' : 'bad', `${detail.data?.name ?? ''} · ${detail.data?.status ?? ''}`)

  const created = await call('post', '/projects', {
    token: teacher,
    body: { name: `功能验证-${Date.now()}`, description: '功能矩阵自动创建', goals: '验证创建与审批' },
  })
  add('新建立项', created.code === 0 ? 'ok' : 'bad', created.code === 0 ? `#${created.data.id} status=${created.data.status}` : `code=${created.code}`)

  if (created.code === 0) {
    const approve = await call('post', `/projects/${created.data.id}/approval`, {
      token: dean,
      body: { decision: 'approve', comment: '' },
    })
    add(
      '院长审批（意见可留空）',
      approve.code === 0 || approve.code === 40901 ? 'ok' : 'bad',
      approve.code === 0 ? `→ ${approve.data.status}` : `code=${approve.code}（项目可能不是待审状态）`,
    )
  }

  // ------------------------------------------------ 里程碑 / 任务
  const ms = await call('get', `/projects/${target.id}/milestones`, { token: teacher })
  add('里程碑读取', ms.code === 0 ? 'ok' : 'bad', `${ms.data?.length ?? 0} 个`)

  const milestone = ms.data?.[0]
  if (milestone) {
    const task = await call('post', `/milestones/${milestone.id}/tasks`, {
      token: teacher,
      body: { title: `功能验证任务-${Date.now()}`, due_date: '2026-12-20' },
    })
    add('任务创建', task.code === 0 ? 'ok' : 'bad', task.code === 0 ? `#${task.data.id}` : `code=${task.code}`)
    if (task.code === 0) {
      const patched = await call('patch', `/tasks/${task.data.id}`, { token: teacher, body: { status: 'doing' } })
      add('任务状态变更', patched.code === 0 && patched.data.status === 'doing' ? 'ok' : 'bad', `→ ${patched.data?.status ?? patched.code}`)
    }
  } else {
    add('任务创建', 'partial', '该项目没有里程碑，跳过')
  }

  // ------------------------------------------------ 材料
  const mats = await call('get', `/projects/${target.id}/materials?page=1&page_size=50`, { token: teacher })
  const items = mats.data?.items ?? []
  const searchable = items.filter((m) => m.parse_status === 'searchable')
  add('材料列表', mats.code === 0 ? 'ok' : 'bad', `${items.length} 份，其中可检索 ${searchable.length}`)

  if (items.length) {
    const one = items[0]
    const detail2 = await call('get', `/materials/${one.id}`, { token: teacher })
    add('材料详情', detail2.code === 0 ? 'ok' : 'bad', one.title.slice(0, 20))
    const versions = await call('get', `/materials/${one.id}/versions`, { token: teacher })
    add('版本历史', versions.code === 0 ? 'ok' : 'bad', `${Array.isArray(versions.data) ? versions.data.length : 0} 个版本`)

    const classify = await call('patch', `/materials/${one.id}/classification`, {
      token: teacher,
      body: { classification: 'project', reason: '功能矩阵验证' },
    })
    add('调整密级', classify.code === 0 ? 'ok' : 'partial', classify.code === 0 ? '教师可调整' : `code=${classify.code}`)

    const reparse = await call('post', `/materials/${one.id}/reparse`, { token: teacher })
    add(
      '重新解析',
      reparse.code === 0 || reparse.code === 40901 || reparse.code === 202 ? 'partial' : 'bad',
      reparse.code === 202 || reparse.code === 0 ? '已入队' : `code=${reparse.code}（仅 failed 可重试，属业务规则）`,
    )

    const readiness = await call('get', `/projects/${target.id}/readiness`, { token: teacher })
    add('材料齐备度', readiness.code === 0 ? 'ok' : 'partial', readiness.code === 0 ? '有返回' : `code=${readiness.code}`)
  } else {
    add('材料详情/版本/密级', 'partial', '该项目没有材料，跳过')
  }

  // ------------------------------------------------ 分析
  const analyses = await call('get', `/projects/${target.id}/analyses`, { token: teacher })
  add('分析列表', analyses.code === 0 ? 'ok' : 'bad', `${Array.isArray(analyses.data) ? analyses.data.length : 0} 条`)
  const createdAnalysis = await call('post', `/projects/${target.id}/analyses`, { token: teacher, body: { type: 'progress' } })
  add(
    '发起分析',
    createdAnalysis.code === 0 ? 'ok' : 'bad',
    createdAnalysis.code === 0 ? `#${createdAnalysis.data.id} status=${createdAnalysis.data.status}` : `code=${createdAnalysis.code}`,
  )

  // ------------------------------------------------ 问答
  const session = await call('post', `/projects/${target.id}/chat/sessions`, { token: teacher, body: {} })
  add('问答会话', session.code === 0 ? 'ok' : 'bad', session.code === 0 ? `#${session.data.id}` : `code=${session.code}`)

  // ------------------------------------------------ 授权 / 审计
  const members = await call('get', `/projects/${target.id}/members`, { token: teacher })
  add('成员列表', members.code === 0 ? 'ok' : 'bad', `${members.data?.length ?? 0} 人`)

  const joinReq = await call('get', `/projects/${target.id}/join-requests`, { token: teacher })
  add('加入申请', joinReq.code === 0 ? 'ok' : 'bad', joinReq.code === 40400 ? '后端未实现' : `code=${joinReq.code}`)

  const invites = await call('post', `/projects/${target.id}/invites`, { token: teacher, body: { max_uses: 3 } })
  add('生成邀请码', invites.code === 0 ? 'ok' : 'bad', invites.code === 40400 ? '后端未实现' : `code=${invites.code}`)

  const roleChange = await call('patch', `/projects/${target.id}/members/999999`, {
    token: teacher,
    body: { role_in_project: 'student' },
  })
  add(
    '调整成员角色',
    roleChange.code === 40400 ? 'bad' : 'ok',
    roleChange.code === 40400 ? '后端未实现（40400）' : `code=${roleChange.code}`,
  )

  const audit = await call('get', '/audit-logs?page=1&page_size=5', { token: dean })
  add('审计日志', audit.code === 0 ? 'ok' : 'bad', audit.code === 40400 ? '后端未实现' : `code=${audit.code}`)

  // ------------------------------------------------ 汇总
  const ok = rows.filter((r) => r.state === 'ok').length
  const partial = rows.filter((r) => r.state === 'partial').length
  const bad = rows.filter((r) => r.state === 'bad').length
  console.log('')
  console.log(`${C.g}可用 ${ok}${C.x} · ${C.y}部分可用 ${partial}${C.x} · ${C.r}不可用 ${bad}${C.x}  / 共 ${rows.length} 项`)
  if (bad) {
    console.log(`\n${C.r}不可用清单：${C.x}`)
    for (const r of rows.filter((x) => x.state === 'bad')) console.log(`  - ${r.name}：${r.note}`)
  }
}

main().catch((e) => {
  console.error(e)
  process.exit(1)
})
