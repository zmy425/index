#!/usr/bin/env node
/**
 * 接口矩阵扫描：把前端会调用的接口按三个角色各打一遍，列出所有非 0 返回。
 *
 *   node scripts/audit-apis.mjs [--base=http://127.0.0.1:8000/api/v1]
 *
 * 目的不是"验证断言"，而是**找 bug**：哪些接口契约里有、后端没实现；
 * 哪些是权限问题；哪些返回了但形状不对（缺 items / 缺字段）。
 * 退出码：发现 FAIL 才非 0；40400/40300 记成 MISSING（已知缺口，不算新 bug）。
 */
import process from 'node:process'

const args = Object.fromEntries(
  process.argv.slice(2).map((i) => {
    const [k, v] = i.replace(/^--/, '').split('=')
    return [k, v ?? true]
  }),
)

const BASE = String(args.base ?? 'http://127.0.0.1:8000/api/v1').replace(/\/$/, '')
const PASSWORD = String(args.password ?? 'Passw0rd!')

const C = process.stdout.isTTY
  ? { g: '\u001b[32m', r: '\u001b[31m', y: '\u001b[33m', b: '\u001b[36m', d: '\u001b[2m', x: '\u001b[0m' }
  : { g: '', r: '', y: '', b: '', d: '', x: '' }

async function call(method, path, { token, body } = {}) {
  const headers = {}
  if (token) headers.Authorization = `Bearer ${token}`
  let payload = body
  if (body !== undefined && !(body instanceof FormData)) {
    headers['Content-Type'] = 'application/json'
    payload = JSON.stringify(body)
  }
  const res = await fetch(`${BASE}${path}`, { method: method.toUpperCase(), headers, body: payload })
  const text = await res.text()
  let json = null
  try {
    json = JSON.parse(text)
  } catch {
    json = null
  }
  return { http: res.status, code: json?.code ?? null, message: json?.message ?? text.slice(0, 80), data: json?.data }
}

const rows = []
function record(role, method, path, res, note = '') {
  const ok = res.code === 0
  const missing = res.code === 40400
  const denied = res.code === 40300
  rows.push({ role, method, path, http: res.http, code: res.code, ok, missing, denied, note, message: res.message })
  const tag = ok ? `${C.g}OK   ` : missing ? `${C.y}MISS ` : denied ? `${C.d}DENY ` : `${C.r}FAIL `
  console.log(`${tag}${C.x} ${role.padEnd(7)} ${method.toUpperCase().padEnd(6)} ${path.padEnd(46)} code=${res.code} ${note}`)
}

async function login(account) {
  const res = await call('post', '/auth/login', { body: { account, password: PASSWORD } })
  if (res.code !== 0) throw new Error(`登录 ${account} 失败：${res.code} ${res.message}`)
  return res.data.token
}

async function main() {
  console.log(`\n接口矩阵扫描  base=${BASE}\n`)

  const tokens = {
    dean: await login('dean'),
    teacher: await login('teacher'),
    student: await login('student'),
  }

  // 找一个教师可见的项目，作为后续接口的上下文
  const list = await call('get', '/projects?page=1&page_size=10', { token: tokens.teacher })
  const project = list.data.items[0]
  const pid = project.id

  // ---------------------------------------------------------------- 无状态接口
  record('dean', 'get', '/auth/me', await call('get', '/auth/me', { token: tokens.dean }))
  record('teacher', 'get', '/admin/permissions', await call('get', '/admin/permissions', { token: tokens.teacher }), '（教师无 admin 权限，期望 DENY）')
  record('dean', 'get', '/admin/permissions', await call('get', '/admin/permissions', { token: tokens.dean }))
  record('dean', 'get', '/admin/users', await call('get', '/admin/users?page=1&page_size=5', { token: tokens.dean }))
  record('dean', 'get', '/health', await call('get', '/health'))

  // ---------------------------------------------------------------- 项目域
  record('teacher', 'get', '/projects', await call('get', '/projects?page=1&page_size=10', { token: tokens.teacher }))
  record('teacher', 'get', `/projects/${pid}`, await call('get', `/projects/${pid}`, { token: tokens.teacher }))
  record('teacher', 'get', `/projects/${pid}/milestones`, await call('get', `/projects/${pid}/milestones`, { token: tokens.teacher }))
  record('teacher', 'get', `/projects/${pid}/readiness`, await call('get', `/projects/${pid}/readiness`, { token: tokens.teacher }))
  record('deaN', 'get', `/projects/${pid}/analyses`, await call('get', `/projects/${pid}/analyses`, { token: tokens.dean }))

  // ---------------------------------------------------------------- 里程碑/任务
  const ms = await call('get', `/projects/${pid}/milestones`, { token: tokens.teacher })
  const milestone = ms.data?.[0]
  if (milestone) {
    record('teacher', 'get', `/milestones/${milestone.id}/tasks`, await call('get', `/milestones/${milestone.id}/tasks`, { token: tokens.teacher }))
  } else {
    rows.push({ role: 'teacher', method: 'get', path: '/milestones/{id}/tasks', ok: true, missing: true, note: '跳过：该项目无里程碑' })
    console.log(`${C.y}SKIP ${C.x} teacher GET    /milestones/{id}/tasks                       该项目没有里程碑`)
  }

  // ---------------------------------------------------------------- 材料域
  record('teacher', 'get', '/materials', await call('get', '/materials?page=1&page_size=10', { token: tokens.teacher }))
  record('teacher', 'get', `/projects/${pid}/materials`, await call('get', `/projects/${pid}/materials?page=1&page_size=10`, { token: tokens.teacher }))
  const mats = await call('get', '/materials?page=1&page_size=10', { token: tokens.teacher })
  const mat = mats.data?.items?.[0]
  if (mat) {
    record('teacher', 'get', `/materials/${mat.id}`, await call('get', `/materials/${mat.id}`, { token: tokens.teacher }))
    record('teacher', 'get', `/materials/${mat.id}/versions`, await call('get', `/materials/${mat.id}/versions`, { token: tokens.teacher }))
    record('teacher', 'get', `/materials/${mat.id}/parse-status`, await call('get', `/materials/${mat.id}/parse-status`, { token: tokens.teacher }))
    record('teacher', 'get', `/materials/${mat.id}/download`, await call('get', `/materials/${mat.id}/download`, { token: tokens.teacher }), '（返回 302/文件流，code 可能为 null）')
  }

  // ---------------------------------------------------------------- 成员/授权（重点：可能缺接口）
  record('teacher', 'get', `/projects/${pid}/members`, await call('get', `/projects/${pid}/members`, { token: tokens.teacher }))
  record('teacher', 'get', `/projects/${pid}/join-requests`, await call('get', `/projects/${pid}/join-requests`, { token: tokens.teacher }))
  record('teacher', 'post', `/projects/${pid}/invites`, await call('post', `/projects/${pid}/invites`, { token: tokens.teacher, body: { max_uses: 3 } }))
  record('teacher', 'patch', `/projects/${pid}/members/999999`, await call('patch', `/projects/${pid}/members/999999`, { token: tokens.teacher, body: { role_in_project: 'student' } }), '（不存在的成员，期望 40400）')
  record('teacher', 'delete', `/projects/${pid}/members/999999`, await call('delete', `/projects/${pid}/members/999999`, { token: tokens.teacher }), '（不存在，期望 40400）')

  // ---------------------------------------------------------------- 审计（仅院长）
  record('dean', 'get', '/audit-logs', await call('get', '/audit-logs?page=1&page_size=5', { token: tokens.dean }))
  record('teacher', 'get', '/audit-logs', await call('get', '/audit-logs?page=1&page_size=5', { token: tokens.teacher }), '（教师，期望 DENY）')

  // ---------------------------------------------------------------- 问答
  const session = await call('post', `/projects/${pid}/chat/sessions`, { token: tokens.teacher, body: {} })
  record('teacher', 'post', `/projects/${pid}/chat/sessions`, session)
  if (session.code === 0) {
    const sid = session.data.id
    record('teacher', 'get', `/chat/sessions/${sid}/messages`, await call('get', `/chat/sessions/${sid}/messages`, { token: tokens.teacher }))
  }

  // ---------------------------------------------------------------- 汇总
  const fails = rows.filter((r) => !r.ok && !r.missing && !r.denied)
  const missing = rows.filter((r) => r.missing)
  const denied = rows.filter((r) => r.denied)

  console.log('')
  console.log(`${C.b}汇总${C.x}  共 ${rows.length} 次调用`)
  console.log(`  OK      ${rows.filter((r) => r.ok).length}`)
  console.log(`  MISSING ${missing.length}  ← 契约有、后端没实现`)
  console.log(`  DENY    ${denied.length}  ← 权限拒绝（预期内）`)
  console.log(`  FAIL    ${fails.length}  ← 需要修的 bug`)

  if (missing.length) {
    console.log(`\n${C.y}缺失接口：${C.x}`)
    for (const m of missing) console.log(`  - ${m.method.toUpperCase()} ${m.path}`)
  }
  if (fails.length) {
    console.log(`\n${C.r}异常返回：${C.x}`)
    for (const f of fails) console.log(`  - ${f.role} ${f.method.toUpperCase()} ${f.path} → code=${f.code} ${f.message}`)
  }
  if (fails.length) process.exit(1)
}

main().catch((e) => {
  console.error(e)
  process.exit(1)
})
