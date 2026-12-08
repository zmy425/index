#!/usr/bin/env node
/**
 * W1 验收脚本 —— 一条命令跑完 README 里的 6 条验收清单
 *
 * 用法：
 *   node scripts/verify-w1.mjs                      # 默认 inproc：直接在进程内加载同源的 mock handlers
 *   node scripts/verify-w1.mjs --out=w1-report.json # 额外落一份 JSON 报告（当验收证据）
 *   node scripts/verify-w1.mjs --target=http --base=http://127.0.0.1:8000/api
 *                                                   # 黑盒打真实后端（W7 复用 AC-01/AC-03 时用这个）
 *
 * 为什么值得现在写：
 *   * 断言层不关心传输层，所以今天验证 mock、明天验证乙的后端，用的是同一套用例；
 *   * W7 的 AC-01（三角色差异化）/ AC-03（撤权 5 分钟失效）只需要在这上面加两组断言；
 *   * inproc 模式会真的把 src/api/mock/handlers.ts 打包进来跑，不是复制一份逻辑，
 *     所以它验证的就是浏览器里那颗 mock 内核，而不是另一个"脚本专用假服务"。
 *
 * 退出码：全通过 0，有失败 1（可直接挂进 CI 或 pre-push）。
 */
import path from 'node:path'
import process from 'node:process'
import { writeFile } from 'node:fs/promises'
import { build } from 'esbuild'

const ROOT = path.resolve(import.meta.dirname, '..')

// ---------------------------------------------------------------- 参数
const rawArgs = process.argv.slice(2)
const args = Object.fromEntries(
  rawArgs.map((item) => {
    const [key, value] = item.replace(/^--/, '').split('=')
    return [key, value ?? true]
  }),
)

const TARGET = String(args.target ?? 'inproc') // inproc | http
const BASE = String(args.base ?? 'http://127.0.0.1:8000/api')
const OUT = typeof args.out === 'string' ? args.out : ''
const ACCOUNT_PASSWORD = String(args.password ?? '123456')

// ---------------------------------------------------------------- 输出
const COLOR = process.stdout.isTTY
  ? { green: '\u001b[32m', red: '\u001b[31m', dim: '\u001b[2m', bold: '\u001b[1m', reset: '\u001b[0m' }
  : { green: '', red: '', dim: '', bold: '', reset: '' }

const pad = (text, width) => text + ' '.repeat(Math.max(1, width - [...text].length))

// ---------------------------------------------------------------- 运行时加载
/**
 * 把 src 里的 TS（mock handlers + 权限策略）打包成一段 ESM，直接 import 进来。
 * 这样脚本不需要 ts-node / tsx，也不用手写一份假服务。
 */
async function loadRuntime() {
  const result = await build({
    stdin: {
      contents: [
        "export { handleMock } from '@/api/mock/handlers'",
        "export { can, menusOf, grantOf } from '@/policy/can'",
        "export { resolveAccess } from '@/policy/guard'",
      ].join('\n'),
      resolveDir: ROOT,
      loader: 'ts',
      sourcefile: 'verify-w1-entry.ts',
    },
    bundle: true,
    format: 'esm',
    platform: 'node',
    write: false,
    logLevel: 'silent',
    alias: { '@': path.join(ROOT, 'src') },
  })
  const code = result.outputFiles[0].text
  const dataUrl = `data:text/javascript;base64,${Buffer.from(code, 'utf8').toString('base64')}`
  return import(dataUrl)
}

// ---------------------------------------------------------------- 传输层
function createClient(runtime) {
  if (TARGET === 'http') {
    return async (method, apiPath, options = {}) => {
      const url = new URL(BASE.replace(/\/$/, '') + apiPath)
      for (const [key, value] of Object.entries(options.query ?? {})) {
        if (value !== undefined && value !== null && value !== '') url.searchParams.set(key, String(value))
      }
      const response = await fetch(url, {
        method: method.toUpperCase(),
        headers: {
          'Content-Type': 'application/json',
          ...(options.token ? { Authorization: `Bearer ${options.token}` } : {}),
        },
        body: options.body === undefined ? undefined : JSON.stringify(options.body),
      })
      const json = await response.json().catch(() => null)
      if (!json || typeof json.code !== 'number') {
        throw new Error(`响应不是统一信封：HTTP ${response.status} ${url}`)
      }
      return { httpStatus: response.status, code: json.code, message: json.message, data: json.data }
    }
  }

  // inproc：直接喂给 mock 的 adapter handler
  return async (method, apiPath, options = {}) => {
    const result = runtime.handleMock({
      method,
      url: apiPath,
      params: options.query,
      data: options.body === undefined ? undefined : JSON.stringify(options.body),
      headers: options.token ? { Authorization: `Bearer ${options.token}` } : {},
    })
    return {
      httpStatus: result.status,
      code: result.body.code,
      message: result.body.message,
      data: result.body.data,
    }
  }
}

// ---------------------------------------------------------------- 断言
function assert(condition, message) {
  if (!condition) throw new Error(message)
}

function assertCode(response, expected, context) {
  if (response.code !== expected) {
    throw new Error(`${context}：期望 code=${expected}，实际 ${response.code}（${response.message}）`)
  }
}

// ---------------------------------------------------------------- 主流程
async function main() {
  const runtime = await loadRuntime()
  const api = createClient(runtime)
  const { can, menusOf, resolveAccess } = runtime

  async function login(account) {
    const res = await api('post', '/auth/login', { body: { account, password: ACCOUNT_PASSWORD } })
    assertCode(res, 0, `登录 ${account}`)
    assert(res.data?.token, `登录 ${account} 没拿到 token`)
    return { token: res.data.token, user: res.data.user }
  }

  const loginCache = new Map()
  async function session(account) {
    if (!loginCache.has(account)) loginCache.set(account, await login(account))
    return loginCache.get(account)
  }

  // 测试数据：每次运行都用唯一名字，避免和种子数据重名
  const stamp = Date.now().toString(36).slice(-5)
  const milestone = [{ title: '需求评审', dueDate: '2026-12-20' }]

  const checks = []

  // ---------------------------------------------------------------- C1
  checks.push([
    'C1 三角色登录 + 菜单/权限矩阵差异',
    async () => {
      const principal = await session('principal')
      const teacher = await session('teacher')
      const student = await session('student')

      assert(principal.user.roles.includes('principal'), '院长的 roles 不对')
      assert(teacher.user.roles.includes('teacher'), '教师的 roles 不对')
      assert(student.user.roles.includes('student'), '学生的 roles 不对')

      const menuPrincipal = menusOf(principal.user).map((m) => m.key)
      const menuTeacher = menusOf(teacher.user).map((m) => m.key)
      const menuStudent = menusOf(student.user).map((m) => m.key)

      assert(menuPrincipal.includes('approvals'), '院长菜单应包含「立项审批」')
      assert(!menuTeacher.includes('approvals'), '教师菜单不应包含「立项审批」')
      assert(!menuStudent.includes('approvals'), '学生菜单不应包含「立项审批」')
      assert(menuPrincipal.includes('audit'), '院长菜单应包含「审计日志」')
      assert(!menuTeacher.includes('audit'), '教师菜单不应包含「审计日志」')

      const signature = new Set([menuPrincipal.join(','), menuTeacher.join(','), menuStudent.join(',')])
      assert(signature.size === 3, '三种角色的菜单应互不相同')

      // 数字要和 README 里"手点验收"的口径一致：院长 8 / 教师 6 / 学生 5
      // 加菜单或改权限时，这里和 README 一起改 —— 这是有意的"测试会红"设计
      assert(menuPrincipal.length === 8, `院长菜单应为 8 项，实际 ${menuPrincipal.length}`)
      assert(menuTeacher.length === 6, `教师菜单应为 6 项，实际 ${menuTeacher.length}`)
      assert(menuStudent.length === 5, `学生菜单应为 5 项，实际 ${menuStudent.length}`)

      assert(can(student.user, 'project:approve') === false, '学生不应有审批权')
      assert(can(teacher.user, 'project:approve') === false, '教师不应有审批权')
      assert(can(teacher.user, 'project:create') === true, '教师应有发起立项权')
      assert(can(student.user, 'project:submit') === false, '学生不应有提交审批权（ADR-003）')

      return `菜单集合 3 种互不相同（院 ${menuPrincipal.length} / 师 ${menuTeacher.length} / 生 ${menuStudent.length} 项）`
    },
  ])

  // ---------------------------------------------------------------- C2
  let teacherProjectId = ''
  checks.push([
    'C2 教师建立项 → 保存草稿 → 提交审批',
    async () => {
      const teacher = await session('teacher')
      const created = await api('post', '/projects', {
        token: teacher.token,
        body: {
          name: `W1验收-教师立项-${stamp}`,
          background: '验收脚本自动创建',
          goal: '验证 draft → pending 的状态流转',
          milestones: milestone,
        },
      })
      assertCode(created, 0, '教师创建立项')
      assert(created.data.status === 'draft', `创建后应为 draft，实际 ${created.data.status}`)
      assert(/^XY-\d{4}-\d{3}$/.test(created.data.code), `项目编号格式不对：${created.data.code}`)
      teacherProjectId = created.data.id

      const submitted = await api('post', `/projects/${teacherProjectId}/submit`, { token: teacher.token })
      assertCode(submitted, 0, '教师提交审批')
      assert(submitted.data.status === 'pending', `提交后应为 pending，实际 ${submitted.data.status}`)
      assert(
        submitted.data.history.filter((h) => h.action).length >= 2,
        '流转记录至少应有「创建」与「提交」两条',
      )
      assert(submitted.data.submittedAt, '提交后 submittedAt 不应为空')

      return `项目 ${created.data.code} draft → pending，流转记录 ${submitted.data.history.length} 条`
    },
  ])

  // ---------------------------------------------------------------- C3
  checks.push([
    'C3 院长待审批列表 + 驳回必须填意见',
    async () => {
      const principal = await session('principal')

      const pending = await api('get', '/projects/pending', { token: principal.token })
      assertCode(pending, 0, '院长取待审批列表')
      assert(
        pending.data.some((p) => p.id === teacherProjectId),
        '待审批列表里没有刚提交的项目',
      )

      const emptyReject = await api('post', `/projects/${teacherProjectId}/approve`, {
        token: principal.token,
        body: { decision: 'reject', comment: '   ' },
      })
      assertCode(emptyReject, 1001, '驳回但不填意见应被拒')

      const rejected = await api('post', `/projects/${teacherProjectId}/approve`, {
        token: principal.token,
        body: { decision: 'reject', comment: '目标不够具体，请补充验收口径' },
      })
      assertCode(rejected, 0, '院长驳回')
      assert(rejected.data.status === 'rejected', `驳回后应为 rejected，实际 ${rejected.data.status}`)
      assert(rejected.data.approval.reviewerName === '张明远', '驳回人应记录为院长')

      // 通过时意见是"可选"的：留空必须能成功（拿另一条待审项目验，别动 C4 要用的这条）
      const otherPending = pending.data.find((p) => p.id !== teacherProjectId)
      if (otherPending) {
        const approvedWithoutComment = await api('post', `/projects/${otherPending.id}/approve`, {
          token: principal.token,
          body: { decision: 'approve', comment: '' },
        })
        assertCode(approvedWithoutComment, 0, '通过时不填意见应被允许')
        assert(
          approvedWithoutComment.data.status === 'approved',
          `通过后应为 approved，实际 ${approvedWithoutComment.data.status}`,
        )
      }

      return `待审批 ${pending.data.length} 条；空意见驳回被 1001 拦下；通过可留空（已验）`
    },
  ])

  // ---------------------------------------------------------------- C4
  checks.push([
    'C4 驳回后教师可编辑并再次提交 → 院长通过',
    async () => {
      const teacher = await session('teacher')
      const principal = await session('principal')

      const updated = await api('put', `/projects/${teacherProjectId}`, {
        token: teacher.token,
        body: {
          name: `W1验收-教师立项-${stamp}-已修订`,
          background: '补充了现状问题与影响范围',
          goal: '验收口径：三个校门全部支持二维码核验，误识率 < 0.5%',
          milestones: milestone,
        },
      })
      assertCode(updated, 0, '驳回后编辑')
      assert(updated.data.name.endsWith('已修订'), '编辑未生效')

      const resubmitted = await api('post', `/projects/${teacherProjectId}/submit`, { token: teacher.token })
      assertCode(resubmitted, 0, '再次提交')
      assert(resubmitted.data.status === 'pending', '再次提交后应为 pending')

      const approved = await api('post', `/projects/${teacherProjectId}/approve`, {
        token: principal.token,
        body: { decision: 'approve', comment: '同意立项' },
      })
      assertCode(approved, 0, '院长通过')
      assert(approved.data.status === 'approved', `通过后应为 approved，实际 ${approved.data.status}`)
      assert(approved.data.approvedAt || approved.data.approval.reviewedAt, '通过时间未记录')

      const duplicate = await api('post', `/projects/${teacherProjectId}/submit`, { token: teacher.token })
      assertCode(duplicate, 1007, '已立项的项目再次提交应被状态机拒绝')

      return 'rejected → 编辑 → pending → approved；重复提交被 1007 拦住'
    },
  ])

  // ---------------------------------------------------------------- C5
  checks.push([
    'C5 越权探测：403/404 分流 + 不暴露存在性',
    async () => {
      const student = await session('student')
      const teacher2 = await session('teacher2')

      const anon = await api('get', '/projects')
      assertCode(anon, 1003, '未登录访问项目列表')

      const studentPending = await api('get', '/projects/pending', { token: student.token })
      assertCode(studentPending, 1004, '学生取待审批列表')

      const studentApprove = await api('post', `/projects/${teacherProjectId}/approve`, {
        token: student.token,
        body: { decision: 'approve' },
      })
      assertCode(studentApprove, 1004, '学生尝试审批')

      // 越权读：必须是 1005（404 口径），不能是 1004，否则暴露了"这个项目存在"
      const studentRead = await api('get', `/projects/${teacherProjectId}`, { token: student.token })
      assertCode(studentRead, 1005, '学生读他人项目')

      const otherTeacherRead = await api('get', `/projects/${teacherProjectId}`, { token: teacher2.token })
      assertCode(otherTeacherRead, 1005, '另一位教师读不属于自己的项目')

      // 列表也不应包含：按项目隔离
      const teacher2List = await api('get', '/projects', { token: teacher2.token })
      assertCode(teacher2List, 0, '教师2取项目列表')
      assert(
        !teacher2List.data.list.some((p) => p.id === teacherProjectId),
        '教师2的列表里不该出现别人的项目',
      )

      const principalRead = await api('get', `/projects/${teacherProjectId}`, {
        token: (await session('principal')).token,
      })
      assertCode(principalRead, 0, '院长应能看全院项目')

      return '未登录 1003 / 无角色权限 1004 / 不可见 1005；院长全院可见'
    },
  ])

  // ---------------------------------------------------------------- C6
  checks.push([
    'C6 学生发起立项的卡点（ADR-003）',
    async () => {
      const student = await session('student')
      const mentor = await session('teacher2') // 陈静，作为指导教师
      const otherTeacher = await session('teacher') // 李文博，不是指导教师
      const principal = await session('principal')

      const missingMentor = await api('post', '/projects', {
        token: student.token,
        body: {
          name: `W1验收-学生立项-${stamp}`,
          background: '验收脚本自动创建',
          goal: '验证学生必须指定指导教师',
          milestones: milestone,
        },
      })
      assertCode(missingMentor, 1001, '学生不填指导教师就创建')

      const created = await api('post', '/projects', {
        token: student.token,
        body: {
          name: `W1验收-学生立项-${stamp}`,
          background: '验收脚本自动创建',
          goal: '验证学生只能存草稿、由指导教师提交',
          milestones: milestone,
          mentorId: mentor.user.id,
        },
      })
      assertCode(created, 0, '学生带指导教师创建')
      assert(created.data.status === 'draft', '学生创建后应为 draft')
      assert(created.data.mentorId === mentor.user.id, 'mentorId 未落库')
      assert(created.data.memberIds.includes(mentor.user.id), '指导教师应自动成为项目成员')

      const studentSubmit = await api('post', `/projects/${created.data.id}/submit`, {
        token: student.token,
      })
      assertCode(studentSubmit, 1004, '学生自己提交审批（应被拦）')

      // 李文博既不是项目成员也不是指导教师 → 连"项目存在"都不该知道，按不可见处理（1005，不暴露存在性）
      const strangerSubmit = await api('post', `/projects/${created.data.id}/submit`, {
        token: otherTeacher.token,
      })
      assertCode(strangerSubmit, 1005, '非项目成员的教师提交（应不可见）')

      // 院长看得见全院项目，但没有提交权 → 这条才是纯粹的"无权限"（1004）
      const principalSubmit = await api('post', `/projects/${created.data.id}/submit`, {
        token: principal.token,
      })
      assertCode(principalSubmit, 1004, '院长提交学生项目（可见但无权）')

      const mentorSubmit = await api('post', `/projects/${created.data.id}/submit`, {
        token: mentor.token,
      })
      assertCode(mentorSubmit, 0, '指导教师提交')
      assert(mentorSubmit.data.status === 'pending', '指导教师提交后应为 pending')

      const approved = await api('post', `/projects/${created.data.id}/approve`, {
        token: principal.token,
        body: { decision: 'approve', comment: '同意，学生项目由指导教师确认' },
      })
      assertCode(approved, 0, '院长审批学生项目')
      assert(approved.data.status === 'approved', '审批后应为 approved')

      return '无导师 1001 → 学生提交 1004 → 非成员 1005 → 院长 1004 → 导师提交 pending → 院长 approved'
    },
  ])

  // ---------------------------------------------------------------- C7
  checks.push([
    'C7 路由守卫：403 / 登录跳转（纯函数可测）',
    async () => {
      const student = await session('student')
      const teacher = await session('teacher')
      const principal = await session('principal')

      const cases = [
        ['公开页 /login（未登录）', { meta: { public: true }, token: '', user: null }, 'allow'],
        ['未登录访问 /projects', { meta: { action: 'project:view' }, token: '', user: null }, 'redirect-login'],
        [
          '令牌过期（restoreFailed）',
          { meta: { action: 'project:view' }, token: 'stale', user: null, restoreFailed: true },
          'redirect-login',
        ],
        ['学生访问 /approvals', { meta: { action: 'project:approve' }, token: 't', user: student.user }, 'forbidden'],
        ['教师访问 /approvals', { meta: { action: 'project:approve' }, token: 't', user: teacher.user }, 'forbidden'],
        ['院长访问 /approvals', { meta: { action: 'project:approve' }, token: 't', user: principal.user }, 'allow'],
        ['教师访问 /audit', { meta: { action: 'audit:view' }, token: 't', user: teacher.user }, 'forbidden'],
        ['院长访问 /audit', { meta: { action: 'audit:view' }, token: 't', user: principal.user }, 'allow'],
        ['学生访问 /materials', { meta: { action: 'material:view' }, token: 't', user: student.user }, 'allow'],
        ['学生访问 /projects/new', { meta: { action: 'project:create' }, token: 't', user: student.user }, 'allow'],
        ['院长访问 /projects/new', { meta: { action: 'project:create' }, token: 't', user: principal.user }, 'forbidden'],
      ]

      for (const [label, input, expected] of cases) {
        const actual = resolveAccess(input)
        assert(actual.type === expected, `${label}：期望 ${expected}，实际 ${actual.type}`)
      }

      return `${cases.length} 条准入断言全过（公开页 / 登录跳转 / 403）`
    },
  ])

  // ---------------------------------------------------------------- 执行
  const startedAt = Date.now()
  const results = []

  console.log(`${COLOR.bold}W1 验收（${TARGET}${TARGET === 'http' ? ' ' + BASE : ''}）${COLOR.reset}\n`)

  for (const [name, run] of checks) {
    try {
      const detail = await run()
      results.push({ name, status: 'PASS', detail })
      console.log(`${COLOR.green}PASS${COLOR.reset}  ${pad(name, 40)} ${COLOR.dim}${detail}${COLOR.reset}`)
    } catch (error) {
      const message = error instanceof Error ? error.message : String(error)
      results.push({ name, status: 'FAIL', detail: message })
      console.log(`${COLOR.red}FAIL${COLOR.reset}  ${pad(name, 40)} ${message}`)
    }
  }

  const passed = results.filter((r) => r.status === 'PASS').length
  const failed = results.length - passed
  const elapsed = Date.now() - startedAt

  console.log('')
  console.log(`${COLOR.bold}结果${COLOR.reset}  ${passed} passed, ${failed} failed  ${COLOR.dim}(${elapsed}ms)${COLOR.reset}`)

  const report = {
    suite: 'W1 验收',
    target: TARGET,
    base: TARGET === 'http' ? BASE : 'inproc(mock)',
    startedAt: new Date(startedAt).toISOString(),
    elapsedMs: elapsed,
    passed,
    failed,
    checks: results,
  }

  if (OUT) {
    await writeFile(path.resolve(ROOT, OUT), JSON.stringify(report, null, 2), 'utf8')
    console.log(`${COLOR.dim}报告已写入 ${OUT}${COLOR.reset}`)
  }

  process.exit(failed === 0 ? 0 : 1)
}

main().catch((error) => {
  console.error(`${COLOR.red}验收脚本自身出错：${COLOR.reset}`, error)
  process.exit(2)
})
