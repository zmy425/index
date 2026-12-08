#!/usr/bin/env node
/**
 * W3 验收脚本 —— 任务清单（FR-03）/ 解析状态与重试 / 问答与引用（W4 的前置）
 *
 * 用法：
 *   node scripts/verify-w3.mjs                       # inproc：进程内加载同源 mock handlers
 *   node scripts/verify-w3.mjs --out=w3-report.json  # 落 JSON 报告当验收证据
 *   node scripts/verify-w3.mjs --target=http --base=http://127.0.0.1:8000/api
 *
 * 与 w1/w2 同构：一套断言、两种传输。这里开始覆盖"数据流"而不只是单接口：
 *   - 任务：列表 → 新建 → 切状态 → 参数校验
 *   - 解析：状态字段 → 已可检索时重试被拒 → 越权不可见
 *   - 问答：建会话 → 空历史 → 提问带引用 → 消息落库 → 引用按角色裁剪
 */
import path from 'node:path'
import process from 'node:process'
import { writeFile } from 'node:fs/promises'
import { build } from 'esbuild'

const ROOT = path.resolve(import.meta.dirname, '..')

const rawArgs = process.argv.slice(2)
const args = Object.fromEntries(
  rawArgs.map((item) => {
    const [key, value] = item.replace(/^--/, '').split('=')
    return [key, value ?? true]
  }),
)

const TARGET = String(args.target ?? 'inproc')
const BASE = String(args.base ?? 'http://127.0.0.1:8000/api')
const OUT = typeof args.out === 'string' ? args.out : ''
const PASSWORD = String(args.password ?? '123456')

const COLOR = process.stdout.isTTY
  ? { green: '\u001b[32m', red: '\u001b[31m', dim: '\u001b[2m', bold: '\u001b[1m', reset: '\u001b[0m' }
  : { green: '', red: '', dim: '', bold: '', reset: '' }

const pad = (text, width) => text + ' '.repeat(Math.max(1, width - [...text].length))

async function loadRuntime() {
  const result = await build({
    stdin: {
      contents: ["export { handleMock } from '@/api/mock/handlers'"].join('\n'),
      resolveDir: ROOT,
      loader: 'ts',
      sourcefile: 'verify-w3-entry.ts',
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

  return async (method, apiPath, options = {}) => {
    const result = runtime.handleMock({
      method,
      url: apiPath,
      params: options.query,
      data: options.body,
      headers: options.token ? { Authorization: `Bearer ${options.token}` } : {},
    })
    return { httpStatus: result.status, code: result.body.code, message: result.body.message, data: result.body.data }
  }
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
  const api = createClient(runtime)

  const session = async (account) => {
    const result = await api('post', '/auth/login', { body: { account, password: PASSWORD } })
    assertCode(result, 0, `${account} 登录`)
    return { token: result.data.token, user: result.data.user }
  }

  const teacher = await session('teacher')
  const student = await session('student')

  const checks = []

  // ---------------------------------------------------------------- C1
  checks.push([
    'C1 任务清单：里程碑 → 任务列表 → 新建 → 切状态 → 参数校验',
    async () => {
      // 契约把任务挂在里程碑下：先取里程碑，再按里程碑取任务（页面走的就是这两步）
      const milestones = await api('get', '/projects/1/milestones', { token: teacher.token })
      assertCode(milestones, 0, '取里程碑列表')
      assert(
        Array.isArray(milestones.data) && milestones.data.length >= 1,
        `里程碑应有 ≥1 个，实际 ${milestones.data?.length}`,
      )
      const milestone = milestones.data[0]
      assert(typeof milestone.id === 'number', '里程碑 id 应为整数')
      assert(typeof milestone.due_date === 'string', '里程碑应有 due_date')

      const list = await api('get', `/milestones/${milestone.id}/tasks`, { token: teacher.token })
      assertCode(list, 0, '取任务清单')
      assert(
        Array.isArray(list.data) && list.data.length >= 1,
        `首个里程碑下应有 ≥1 条任务，实际 ${list.data?.length}`,
      )

      const missing = await api('post', `/milestones/${milestone.id}/tasks`, {
        token: teacher.token,
        body: { title: '  ' },
      })
      assertCode(missing, 1001, '没有标题应被 1001 拦住')

      const created = await api('post', `/milestones/${milestone.id}/tasks`, {
        token: teacher.token,
        body: { title: 'W3验收-新增任务', due_date: '2026-12-20' },
      })
      assertCode(created, 0, '新建任务')
      assert(created.data.status === 'todo', '新任务状态应为 todo')
      assert(created.data.milestone_id === milestone.id, '新建任务应挂在指定里程碑下')

      const patched = await api('patch', `/tasks/${created.data.id}`, {
        token: teacher.token,
        body: { status: 'doing' },
      })
      assertCode(patched, 0, '切换任务状态')
      assert(patched.data.status === 'doing', `状态应为 doing，实际 ${patched.data.status}`)

      const reload = await api('get', `/milestones/${milestone.id}/tasks`, { token: teacher.token })
      assert(
        reload.data.some((t) => t.id === created.data.id && t.status === 'doing'),
        '重新拉取后新任务应存在且状态为 doing',
      )

      const ghost = await api('patch', '/tasks/999999', {
        token: teacher.token,
        body: { status: 'done' },
      })
      assertCode(ghost, 1005, '不存在的任务应 1005')

      return `${milestones.data.length} 个里程碑；首个下 ${list.data.length} 条任务 → 新建 → doing`
    },
  ])

  // ---------------------------------------------------------------- C2
  checks.push([
    'C2 解析状态与重试：字段齐全 / 已完成不可重试 / 越权 1005',
    async () => {
      const list = await api('get', '/materials', { token: teacher.token })
      assertCode(list, 0, '取材料列表')
      const ready = list.data.list.find((m) => m.parseStatus === 'searchable')
      assert(ready, '需要一条已可检索的材料才能验"不可重试"')

      const status = await api('get', `/materials/${ready.id}/parse-status`, { token: teacher.token })
      assertCode(status, 0, '取解析状态')
      assert(status.data.materialId === ready.id, 'materialId 应回显')
      assert(typeof status.data.progress === 'number', 'progress 必须是数字')
      assert(status.data.ragflowDocId, '已可检索的材料应有 ragflowDocId')

      const retryReady = await api('post', `/materials/${ready.id}/parse`, { token: teacher.token })
      assertCode(retryReady, 1001, '已可检索的材料不该允许重试')

      const ghost = await api('get', '/materials/mat-nope/parse-status', { token: teacher.token })
      assertCode(ghost, 1005, '不存在的材料应 1005')

      return `字段齐全；searchable 重试被 1001 拒；幽灵 id → 1005`
    },
  ])

  // ---------------------------------------------------------------- C3
  checks.push([
    'C3 问答：建会话 → 空历史 → 提问带引用 → 消息落库',
    async () => {
      const created = await api('post', '/qa/sessions', { token: teacher.token, body: { projectId: 'p1' } })
      assertCode(created, 0, '新建会话')
      const sessionId = created.data.id
      assert(sessionId, '会话应返回 id')

      const empty = await api('get', `/qa/sessions/${sessionId}/messages`, { token: teacher.token })
      assertCode(empty, 0, '取历史消息')
      assert(empty.data.length === 0, '新会话不应有消息')

      const blank = await api('post', '/qa/ask', {
        token: teacher.token,
        body: { projectId: 'p1', sessionId, question: '   ' },
      })
      assertCode(blank, 1001, '空问题应被 1001 拦住')

      const asked = await api('post', '/qa/ask', {
        token: teacher.token,
        body: { projectId: 'p1', sessionId, question: '这个项目的验收标准是什么？' },
      })
      assertCode(asked, 0, '提问')
      assert(typeof asked.data.answer === 'string' && asked.data.answer.length > 0, '应有答案文本')
      assert(Array.isArray(asked.data.citations), 'citations 必须是数组')
      assert(asked.data.citations.length > 0, '知识库里有材料时应返回引用')
      assert(asked.data.degraded === false, '正常情况不应是降级响应')

      const first = asked.data.citations[0]
      for (const key of ['materialId', 'docName', 'pageNo', 'snippet', 'classification']) {
        assert(first[key] !== undefined, `引用缺少字段 ${key}`)
      }

      const history = await api('get', `/qa/sessions/${sessionId}/messages`, { token: teacher.token })
      assert(history.data.length === 2, `历史应有 2 条（问+答），实际 ${history.data.length}`)
      assert(history.data[0].role === 'user' && history.data[1].role === 'assistant', '消息顺序应为 user → assistant')

      return `会话 → 2 条消息；答案带 ${asked.data.citations.length} 条引用`
    },
  ])

  // ---------------------------------------------------------------- C4
  checks.push([
    'C4 引用的角色裁剪（AC-01 雏形）：学生拿不到「别人上传的」受限材料引用',
    async () => {
      const teacherAsk = await api('post', '/qa/ask', {
        token: teacher.token,
        body: { projectId: 'p1', question: '经费预算多少？' },
      })
      assertCode(teacherAsk, 0, '教师提问')
      const teacherRestricted = teacherAsk.data.citations.filter((c) => c.classification === 'restricted')
      assert(teacherRestricted.length > 0, '教师应能看到受限材料的引用（否则这条断言没意义）')

      const studentAsk = await api('post', '/qa/ask', {
        token: student.token,
        body: { projectId: 'p1', question: '经费预算多少？' },
      })
      assertCode(studentAsk, 0, '学生提问')

      // 注意：PRD 允许学生看"自己上传的"受限材料，所以不能简单断言"受限=0"。
      // 真正要守的是两条：
      //   1. 学生引用里的每一条，学生都必须有权访问材料本体；
      //   2. 教师的引用里必须存在"学生访问不到"的受限材料 —— 这才是"引用集不同"。
      let studentRestricted = 0
      for (const citation of studentAsk.data.citations) {
        const detail = await api('get', `/materials/${citation.materialId}`, { token: student.token })
        assertCode(detail, 0, `学生引用里出现了自己无权访问的材料 ${citation.materialId}`)
        if (citation.classification === 'restricted') {
          assert(
            detail.data.uploaderId === student.user.id,
            `受限材料的引用只允许是学生自己上传的，实际来自 ${detail.data.uploaderName}`,
          )
          studentRestricted += 1
        }
      }

      let invisibleToStudent = 0
      for (const citation of teacherRestricted) {
        const probe = await api('get', `/materials/${citation.materialId}`, { token: student.token })
        if (probe.code === 1005) invisibleToStudent += 1
      }
      assert(
        invisibleToStudent > 0,
        '教师的受限引用里应至少有一条是学生访问不到的（否则两个角色的引用集没有差异）',
      )

      return `教师 ${teacherAsk.data.citations.length} 条 / 学生 ${studentAsk.data.citations.length} 条；学生受限 ${studentRestricted}（均本人上传）；教师有 ${invisibleToStudent} 条学生不可见`
    },
  ])

  // ---------------------------------------------------------------- C5
  checks.push([
    'C5 问答的越权面：不可见项目 / 会话不存在',
    async () => {
      const otherProject = await api('post', '/qa/sessions', {
        token: student.token,
        body: { projectId: 'p2' },
      })
      assertCode(otherProject, 1005, '学生给不可见项目建会话应 1005')

      const ghostSession = await api('get', '/qa/sessions/qs-nope/messages', { token: teacher.token })
      assertCode(ghostSession, 1005, '不存在的会话应 1005')

      const ghostAsk = await api('post', '/qa/ask', {
        token: teacher.token,
        body: { projectId: 'p-nope', question: '随便问问' },
      })
      assertCode(ghostAsk, 1005, '给不存在的项目提问应 1005')

      return '不可见项目 1005 / 会话不存在 1005 / 幽灵项目 1005'
    },
  ])

  // ---------------------------------------------------------------- 执行
  const results = []
  for (const [name, run] of checks) {
    try {
      const detail = await run()
      results.push({ name, ok: true, detail })
      console.log(`${COLOR.green}PASS${COLOR.reset}  ${pad(name, 46)} ${COLOR.dim}${detail}${COLOR.reset}`)
    } catch (error) {
      results.push({ name, ok: false, detail: error.message })
      console.log(`${COLOR.red}FAIL${COLOR.reset}  ${pad(name, 46)} ${error.message}`)
    }
  }

  const passed = results.filter((r) => r.ok).length
  const failed = results.length - passed
  console.log('')
  console.log(`结果  ${passed} passed, ${failed} failed  (${TARGET})`)

  if (OUT) {
    await writeFile(
      path.join(ROOT, OUT),
      JSON.stringify({ target: TARGET, at: new Date().toISOString(), passed, failed, results }, null, 2),
      'utf8',
    )
    console.log(`${COLOR.dim}报告已写入 ${OUT}${COLOR.reset}`)
  }

  if (failed > 0) process.exit(1)
}

main().catch((error) => {
  console.error(error)
  process.exit(1)
})
