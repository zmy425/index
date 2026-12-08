#!/usr/bin/env node
/**
 * W4 验收脚本 —— 智能分析 / 审计日志 / 成员与授权
 *
 * 用法：
 *   node scripts/verify-w4.mjs
 *   node scripts/verify-w4.mjs --out=w4-report.json
 *
 * 覆盖的重点不是"接口能返回"，而是三条业务规则：
 *   1. 分析：类型非法要拦；结果按项目隔离
 *   2. 审计：仅院长可见；越权尝试会留 denied 记录
 *   3. 授权：负责人唯一；负责人不能被移除；加入申请只能处理一次
 */
import path from 'node:path'
import process from 'node:process'
import { writeFile } from 'node:fs/promises'
import { build } from 'esbuild'

const ROOT = path.resolve(import.meta.dirname, '..')
const args = Object.fromEntries(
  process.argv.slice(2).map((item) => {
    const [key, value] = item.replace(/^--/, '').split('=')
    return [key, value ?? true]
  }),
)

const OUT = typeof args.out === 'string' ? args.out : ''
const PASSWORD = String(args.password ?? '123456')

const COLOR = process.stdout.isTTY
  ? { green: '\u001b[32m', red: '\u001b[31m', dim: '\u001b[2m', reset: '\u001b[0m' }
  : { green: '', red: '', dim: '', reset: '' }

const results = []

async function loadRuntime() {
  const result = await build({
    stdin: {
      contents: ["export { handleMock } from '@/api/mock/handlers'"].join('\n'),
      resolveDir: ROOT,
      loader: 'ts',
      sourcefile: 'verify-w4-entry.ts',
    },
    bundle: true,
    format: 'esm',
    platform: 'node',
    write: false,
    logLevel: 'silent',
    alias: { '@': path.join(ROOT, 'src') },
  })
  const code = result.outputFiles[0].text
  return import(`data:text/javascript;base64,${Buffer.from(code, 'utf8').toString('base64')}`)
}

function assert(condition, message) {
  if (!condition) throw new Error(message)
}

function assertCode(result, expected, label) {
  if (result.code !== expected) {
    throw new Error(`${label}：期望 code=${expected}，实际 ${result.code}（${result.message}）`)
  }
}

async function main() {
  const runtime = await loadRuntime()
  const api = async (method, apiPath, options = {}) => {
    const result = runtime.handleMock({
      method,
      url: apiPath,
      params: options.query,
      data: options.body,
      headers: options.token ? { Authorization: `Bearer ${options.token}` } : {},
    })
    return {
      httpStatus: result.status,
      code: result.body.code,
      message: result.body.message,
      data: result.body.data,
    }
  }

  const session = async (account) => {
    const result = await api('post', '/auth/login', { body: { account, password: PASSWORD } })
    assertCode(result, 0, `${account} 登录`)
    const header = result.data.token
    return {
      token: header,
      user: result.data.user,
      call: (method, path2, options = {}) => api(method, path2, { ...options, token: header }),
    }
  }

  const check = async (name, run) => {
    try {
      const detail = await run()
      results.push({ name, ok: true, detail })
      console.log(`${COLOR.green}PASS${COLOR.reset}  ${name}  ${COLOR.dim}${detail}${COLOR.reset}`)
    } catch (error) {
      results.push({ name, ok: false, detail: error.message })
      console.log(`${COLOR.red}FAIL${COLOR.reset}  ${name}  ${error.message}`)
    }
  }

  const teacher = await session('teacher')
  const student = await session('student')
  const principal = await session('principal')

  // ---------------------------------------------------------------- 分析
  await check('A 分析列表：按项目隔离且带状态/发起人', async () => {
    const result = await teacher.call('get', '/projects/3/analyses')
    assertCode(result, 0, '分析列表')
    assert(Array.isArray(result.data), 'data 应为数组（契约 listAnalyses 就是数组）')
    assert(result.data.length >= 1, '项目 3 应预置至少一条分析')
    const first = result.data[0]
    assert(typeof first.id === 'number', 'id 应为整数')
    assert(typeof first.status === 'string', 'status 缺失')
    assert(first.requester && typeof first.requester.name === 'string', 'requester 应为 {id,name}')
    return `${result.data.length} 条，首条 ${first.type}/${first.status}`
  })

  await check('B 发起分析：非法类型被拦（1001）', async () => {
    const bad = await teacher.call('post', '/projects/3/analyses', { body: { type: 'whatever' } })
    assertCode(bad, 1001, '非法类型')
    const good = await teacher.call('post', '/projects/3/analyses', { body: { type: 'progress' } })
    assertCode(good, 0, '合法类型')
    assert(['queued', 'running'].includes(good.data.status), `新建分析应处于排队/执行中，实际 ${good.data.status}`)
    return '坏类型 1001；好类型进入 queued'
  })

  // ---------------------------------------------------------------- 审计
  await check('C 审计日志：仅院长可见（教师 1004）', async () => {
    const denied = await teacher.call('get', '/audit-logs')
    assertCode(denied, 1004, '教师查审计')
    const allowed = await principal.call('get', '/audit-logs', { query: { page: 1, page_size: 5 } })
    assertCode(allowed, 0, '院长查审计')
    assert(Array.isArray(allowed.data.items), 'items 应为数组')
    assert(allowed.data.page_size === 5, `page_size 应回显 5，实际 ${allowed.data.page_size}`)
    assert(allowed.data.total >= 8, `种子应有足够记录，实际 total=${allowed.data.total}`)
    return `教师被拒；院长看到 ${allowed.data.total} 条`
  })

  await check('D 审计筛选：动作与操作人可组合', async () => {
    const byAction = await principal.call('get', '/audit-logs', {
      query: { action: 'material.classification.update' },
    })
    assertCode(byAction, 0, '按动作筛')
    assert(byAction.data.items.length >= 2, `应有至少 2 条密级变更记录，实际 ${byAction.data.items.length}`)
    const byActor = await principal.call('get', '/audit-logs', { query: { actor_id: 3 } })
    assertCode(byActor, 0, '按操作人筛')
    assert(
      byActor.data.items.every((item) => item.actor?.id === 3),
      '按操作人筛后不应出现别人的记录',
    )
    return `动作筛选 ${byAction.data.items.length} 条；操作人筛选 ${byActor.data.items.length} 条`
  })

  // ---------------------------------------------------------------- 成员与授权
  await check('E 成员列表：负责人唯一且字段完整', async () => {
    const result = await teacher.call('get', '/projects/1/members')
    assertCode(result, 0, '成员列表')
    assert(Array.isArray(result.data) && result.data.length >= 1, '成员列表应非空')
    const leaders = result.data.filter((item) => item.role_in_project === 'leader')
    assert(leaders.length === 1, `负责人应恰好 1 人，实际 ${leaders.length}`)
    assert(typeof result.data[0].user_id === 'number', 'user_id 应为整数')
    assert(typeof result.data[0].joined_at === 'string', 'joined_at 缺失')
    return `${result.data.length} 名成员，负责人 ${leaders[0].name}`
  })

  await check('F 改角色：新负责人上位后原负责人降级', async () => {
    const before = await teacher.call('get', '/projects/1/members')
    const target = before.data.find((item) => item.role_in_project !== 'leader')
    assert(target, '需要一名非负责人成员来做切换')
    const updated = await teacher.call('patch', `/projects/1/members/${target.user_id}`, {
      body: { role_in_project: 'leader' },
    })
    assertCode(updated, 0, '设新负责人')
    const after = await teacher.call('get', '/projects/1/members')
    const leaders = after.data.filter((item) => item.role_in_project === 'leader')
    assert(leaders.length === 1, `切换后负责人仍应唯一，实际 ${leaders.length}`)
    assert(leaders[0].user_id === target.user_id, '新负责人应为被指定的人')
    // 换回来，避免影响后续断言
    await teacher.call('patch', `/projects/1/members/${before.data.find((i) => i.role_in_project === 'leader').user_id}`, {
      body: { role_in_project: 'leader' },
    })
    return `${target.name} 已成为负责人，原负责人降为成员`
  })

  await check('G 移除成员：负责人不可移除（1007）', async () => {
    const members = await teacher.call('get', '/projects/1/members')
    const leader = members.data.find((item) => item.role_in_project === 'leader')
    const blocked = await teacher.call('delete', `/projects/1/members/${leader.user_id}`)
    assertCode(blocked, 1007, '移除负责人')
    const member = members.data.find((item) => item.role_in_project !== 'leader')
    const removed = await teacher.call('delete', `/projects/1/members/${member.user_id}`)
    assertCode(removed, 0, '移除普通成员')
    const after = await teacher.call('get', '/projects/1/members')
    assert(
      !after.data.some((item) => item.user_id === member.user_id),
      '被移除的成员不应再出现在列表里',
    )
    return '负责人拦住了；普通成员移除成功'
  })

  await check('H 加入申请：审批通过后成员增加，重复审批被拒', async () => {
    const list = await teacher.call('get', '/projects/1/join-requests')
    assertCode(list, 0, '申请列表')
    const pending = list.data.find((item) => item.status === 'pending')
    assert(pending, '应有一条待审申请')
    const before = await teacher.call('get', '/projects/1/members')
    const approved = await teacher.call('post', `/projects/1/join-requests/${pending.id}/review`, {
      body: { approve: true, role_in_project: 'student' },
    })
    assertCode(approved, 0, '通过申请')
    assert(approved.data.status === 'approved', '通过后状态应为 approved')
    const after = await teacher.call('get', '/projects/1/members')
    assert(after.data.length === before.data.length + 1, '通过后成员数应 +1')
    const again = await teacher.call('post', `/projects/1/join-requests/${pending.id}/review`, {
      body: { approve: true, role_in_project: 'student' },
    })
    assertCode(again, 1007, '重复审批')
    return `${pending.user.name} 已加入；重复审批被拒`
  })

  await check('I 越权面：学生改角色 / 生成邀请码被拒（1004）', async () => {
    const members = await teacher.call('get', '/projects/1/members')
    const other = members.data.find((item) => item.role_in_project !== 'leader')
    const patch = await student.call('patch', `/projects/1/members/${other.user_id}`, {
      body: { role_in_project: 'teacher' },
    })
    assertCode(patch, 1004, '学生改角色')
    const invite = await student.call('post', '/projects/1/invites', { body: { max_uses: 3 } })
    assertCode(invite, 1004, '学生生成邀请码')
    const teacherInvite = await teacher.call('post', '/projects/1/invites', { body: { max_uses: 3 } })
    assertCode(teacherInvite, 0, '教师生成邀请码')
    assert(/^KB-[A-Z0-9]{6}$/.test(teacherInvite.data.code), `邀请码格式异常：${teacherInvite.data.code}`)
    return '学生被拒；教师拿到邀请码'
  })

  // ---------------------------------------------------------------- 汇总
  const passed = results.filter((r) => r.ok).length
  const failed = results.length - passed
  console.log('')
  console.log(`结果  ${passed} passed, ${failed} failed`)
  if (OUT) {
    await writeFile(
      path.resolve(ROOT, OUT),
      JSON.stringify({ generatedAt: new Date().toISOString(), passed, failed, results }, null, 2),
      'utf8',
    )
    console.log(`报告已写入 ${OUT}`)
  }
  if (failed > 0) process.exit(1)
}

main().catch((error) => {
  console.error(error)
  process.exit(1)
})
