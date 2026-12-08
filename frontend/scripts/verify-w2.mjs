#!/usr/bin/env node
/**
 * W2 验收脚本 —— 材料库（FR-04 上传归档 / FR-05 密级校验 / FR-08 版本）
 *
 * 用法：
 *   node scripts/verify-w2.mjs                       # inproc：进程内加载同源 mock handlers
 *   node scripts/verify-w2.mjs --out=w2-report.json  # 落 JSON 报告当验收证据
 *   node scripts/verify-w2.mjs --target=http --base=http://127.0.0.1:8000/api
 *
 * 与 verify-w1 同构：一套断言、两种传输。W4 的 AC-02（受限材料不出现在学生提问里）
 * 会在这个基础上继续加断言 —— 现在这条脚本已经把"学生的可见材料集合"钉住了。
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
/** mock 里解析模拟耗时 4s，这里多等 500ms 再断言 */
const PARSE_WAIT_MS = 4500

const COLOR = process.stdout.isTTY
  ? { green: '\u001b[32m', red: '\u001b[31m', dim: '\u001b[2m', bold: '\u001b[1m', reset: '\u001b[0m' }
  : { green: '', red: '', dim: '', bold: '', reset: '' }

const pad = (text, width) => text + ' '.repeat(Math.max(1, width - [...text].length))

async function loadRuntime() {
  const result = await build({
    stdin: {
      contents: [
        "export { handleMock } from '@/api/mock/handlers'",
        "export { MATERIAL_TYPE_META, CLASSIFICATION_META, defaultClassificationOf } from '@/types/material'",
      ].join('\n'),
      resolveDir: ROOT,
      loader: 'ts',
      sourcefile: 'verify-w2-entry.ts',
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
      const isForm = options.body instanceof FormData
      const response = await fetch(url, {
        method: method.toUpperCase(),
        headers: {
          ...(isForm ? {} : { 'Content-Type': 'application/json' }),
          ...(options.token ? { Authorization: `Bearer ${options.token}` } : {}),
        },
        // FormData 交给 fetch 自己带 boundary，千万不要手动设 Content-Type
        body: options.body === undefined ? undefined : isForm ? options.body : JSON.stringify(options.body),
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
    return {
      httpStatus: result.status,
      code: result.body.code,
      message: result.body.message,
      data: result.body.data,
    }
  }
}

function assert(condition, message) {
  if (!condition) throw new Error(message)
}

function assertCode(response, expected, context) {
  if (response.code !== expected) {
    throw new Error(`${context}：期望 code=${expected}，实际 ${response.code}（${response.message}）`)
  }
}

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms))

function makeFile(name, sizeBytes = 2048, type = 'application/octet-stream') {
  const parts = sizeBytes > 0 ? [new Uint8Array(sizeBytes)] : []
  return new File(parts, name, { type })
}

function materialForm({ projectId, type, classification, title, reason, file }) {
  const form = new FormData()
  form.append('projectId', projectId)
  if (type) form.append('type', type)
  if (classification) form.append('classification', classification)
  if (title) form.append('title', title)
  if (reason) form.append('reason', reason)
  if (file) form.append('file', file)
  return form
}

async function main() {
  const runtime = await loadRuntime()
  const api = createClient(runtime)
  const { defaultClassificationOf } = runtime

  const sessions = new Map()
  async function session(account) {
    if (!sessions.has(account)) {
      const res = await api('post', '/auth/login', { body: { account, password: PASSWORD } })
      assertCode(res, 0, `登录 ${account}`)
      sessions.set(account, { token: res.data.token, user: res.data.user })
    }
    return sessions.get(account)
  }

  const stamp = Date.now().toString(36).slice(-5)
  const checks = []
  let studentMaterialId = ''
  let studentMaterialTitle = ''
  let teacherRestrictedId = ''

  // ---------------------------------------------------------------- C1
  checks.push([
    'C1 上传 → 类型定默认密级 → 解析状态机',
    async () => {
      const student = await session('student')
      studentMaterialTitle = `W2验收-学生周报-${stamp}`

      const created = await api('post', '/materials', {
        token: student.token,
        body: materialForm({
          projectId: 'p1',
          type: 'process',
          // process 的默认密级就是 restricted，这里显式传一致的值
          classification: 'restricted',
          title: studentMaterialTitle,
          file: makeFile('周报-第7周.docx', 4096),
        }),
      })
      assertCode(created, 0, '学生上传过程产物')
      assert(created.data.type === 'process', '类型未落库')
      assert(created.data.classification === 'restricted', '密级应保持 restricted')
      assert(created.data.parseStatus === 'parsing', `入库后应为 parsing，实际 ${created.data.parseStatus}`)
      assert(created.data.currentVersion === 1, '新入库材料版本应为 1')
      assert(created.data.uploaderName === '王雨菲', '上传人记录不正确')
      studentMaterialId = created.data.id

      // 解析完成前不应有引擎文档 id
      assert(!created.data.ragflowDocId, '解析未完成时不应有 ragflowDocId')

      const parsing = await api('get', '/materials', {
        token: student.token,
        query: { projectId: 'p1', parseStatus: 'parsing' },
      })
      assertCode(parsing, 0, '按解析状态过滤')
      assert(
        parsing.data.list.some((m) => m.id === studentMaterialId),
        '解析中的材料应出现在列表里（但还不能被检索）',
      )

      await sleep(PARSE_WAIT_MS)

      const detail = await api('get', `/materials/${studentMaterialId}`, { token: student.token })
      assertCode(detail, 0, '解析后取详情')
      assert(detail.data.parseStatus === 'searchable', `解析完成后应为 searchable，实际 ${detail.data.parseStatus}`)
      assert(detail.data.ragflowDocId, '解析成功后应写入引擎文档 id')

      return `process → 默认 restricted；parsing → searchable（${PARSE_WAIT_MS}ms 后）并写入 docId`
    },
  ])

  // ---------------------------------------------------------------- C2
  checks.push([
    'C2 未定级不得入库（PRD 2.2）',
    async () => {
      const student = await session('student')
      const res = await api('post', '/materials', {
        token: student.token,
        body: materialForm({
          projectId: 'p1',
          type: 'requirement',
          // 故意不传 classification
          title: `W2验收-未定级-${stamp}`,
          file: makeFile('需求说明.docx'),
        }),
      })
      assertCode(res, 1001, '未选密级上传')
      assert(/密级/.test(res.message), `错误信息应点明密级问题，实际：${res.message}`)

      return '缺少密级 → 1001，且提示指向密级'
    },
  ])

  // ---------------------------------------------------------------- C3
  checks.push([
    'C3 放宽密级的双闸门（教师 + 理由）',
    async () => {
      const student = await session('student')
      const teacher = await session('teacher')

      // 学生把 process 的默认 restricted 放宽成 public
      const byStudent = await api('post', '/materials', {
        token: student.token,
        body: materialForm({
          projectId: 'p1',
          type: 'process',
          classification: 'public',
          title: `W2验收-学生想放宽-${stamp}`,
          reason: '想让大家都能看',
          file: makeFile('周报公开版.docx'),
        }),
      })
      assertCode(byStudent, 1004, '学生放宽密级')

      // 教师放宽但不写理由
      const noReason = await api('post', '/materials', {
        token: teacher.token,
        body: materialForm({
          projectId: 'p1',
          type: 'process',
          classification: 'public',
          title: `W2验收-教师无理由-${stamp}`,
          file: makeFile('周报公开版.docx'),
        }),
      })
      assertCode(noReason, 1001, '教师放宽密级但没写理由')

      // 教师放宽并写理由
      const ok = await api('post', '/materials', {
        token: teacher.token,
        body: materialForm({
          projectId: 'p1',
          type: 'process',
          classification: 'public',
          title: `W2验收-教师放宽-${stamp}`,
          reason: '结项复盘需要全院参考，已获院办口头同意',
          file: makeFile('周报公开版.docx'),
        }),
      })
      assertCode(ok, 0, '教师放宽密级并写理由')
      assert(ok.data.classification === 'public', '放宽后密级应为 public')
      assert(ok.data.classificationReason?.includes('院办'), '调整理由未留痕')

      // 收紧（比默认更严）不需要理由：requirement 默认 project，可设为 restricted
      const stricter = await api('post', '/materials', {
        token: student.token,
        body: materialForm({
          projectId: 'p1',
          type: 'requirement',
          classification: 'restricted',
          title: `W2验收-收紧-${stamp}`,
          file: makeFile('需求说明-受限.docx'),
        }),
      })
      assertCode(stricter, 0, '学生把材料改为更严格（restricted）')
      assert(
        defaultClassificationOf('requirement') === 'project',
        'requirement 的默认密级应为 project（契约/元数据不一致）',
      )

      return '学生放宽 1004 / 教师无理由 1001 / 教师带理由通过并留痕 / 收紧无需理由'
    },
  ])

  // ---------------------------------------------------------------- C4
  checks.push([
    'C4 受限材料的可见性（AC-02 的雏形）',
    async () => {
      const teacher = await session('teacher')
      const student = await session('student')
      const otherTeacher = await session('teacher2')

      // 教师上传一份受限材料（学生不是上传人）
      const created = await api('post', '/materials', {
        token: teacher.token,
        body: materialForm({
          projectId: 'p1',
          type: 'meeting',
          classification: 'restricted',
          title: `W2验收-教师受限纪要-${stamp}`,
          reason: '涉及经费讨论',
          file: makeFile('纪要-涉密部分.docx'),
        }),
      })
      assertCode(created, 0, '教师上传受限材料')
      teacherRestrictedId = created.data.id

      // 教师能看
      const teacherView = await api('get', `/materials/${teacherRestrictedId}`, { token: teacher.token })
      assertCode(teacherView, 0, '教师查看自己项目的受限材料')

      // 同项目学生看不到（1005，不暴露存在性）
      const studentView = await api('get', `/materials/${teacherRestrictedId}`, { token: student.token })
      assertCode(studentView, 1005, '学生查看他人上传的受限材料')

      // 学生的列表里也不应出现
      const studentList = await api('get', '/materials', { token: student.token, query: { projectId: 'p1' } })
      assertCode(studentList, 0, '学生取材料列表')
      assert(
        !studentList.data.list.some((m) => m.id === teacherRestrictedId),
        '学生列表里不该出现他人上传的受限材料',
      )
      // 但自己上传的受限材料要能看见
      assert(
        studentList.data.list.some((m) => m.id === studentMaterialId),
        '学生应该能看到自己上传的受限材料',
      )

      // 非本项目教师：连项目都看不见
      const outsider = await api('get', `/materials/${teacherRestrictedId}`, { token: otherTeacher.token })
      assertCode(outsider, 1005, '非本项目教师查看材料')

      // 院长：全院可见
      const principal = await session('principal')
      const principalView = await api('get', `/materials/${teacherRestrictedId}`, { token: principal.token })
      assertCode(principalView, 0, '院长查看受限材料')

      return '教师可见 / 同项目学生 1005 且列表不含 / 非项目教师 1005 / 院长可见'
    },
  ])

  // ---------------------------------------------------------------- C5
  checks.push([
    'C5 追加版本（FR-08）',
    async () => {
      const student = await session('student')
      const teacher = await session('teacher')

      // 非上传人（但同项目教师）可以追加
      const byTeacher = await api('post', `/materials/${studentMaterialId}/versions`, {
        token: teacher.token,
        body: (() => {
          const form = new FormData()
          form.append('file', makeFile('周报-第7周-教师批注版.docx', 6144))
          return form
        })(),
      })
      assertCode(byTeacher, 0, '教师追加版本')
      assert(byTeacher.data.currentVersion === 2, `版本号应 +1 为 2，实际 ${byTeacher.data.currentVersion}`)
      assert(byTeacher.data.versionCount === 2, '版本总数应为 2')
      assert(byTeacher.data.parseStatus === 'parsing', '追加版本后应回到 parsing')
      assert(!byTeacher.data.ragflowDocId, '追加版本后应清空引擎文档 id，等待重新解析')

      const detail = await api('get', `/materials/${studentMaterialId}`, { token: student.token })
      assertCode(detail, 0, '取版本历史')
      assert(detail.data.versions.length === 2, `应有 2 个版本，实际 ${detail.data.versions.length}`)
      const currents = detail.data.versions.filter((v) => v.isCurrent)
      assert(currents.length === 1 && currents[0].versionNo === 2, '应有且仅有 v2 是当前版本')

      return 'v1 → v2（教师追加）；isCurrent 只落在 v2；解析状态回退到 parsing'
    },
  ])

  // ---------------------------------------------------------------- C6
  checks.push([
    'C6 文件校验（空文件 / 超限 / 扩展名）',
    async () => {
      const teacher = await session('teacher')

      const missing = await api('post', '/materials', {
        token: teacher.token,
        body: materialForm({
          projectId: 'p1',
          type: 'requirement',
          classification: 'project',
          title: `W2验收-无文件-${stamp}`,
        }),
      })
      assertCode(missing, 1012, '不传文件')

      const empty = await api('post', '/materials', {
        token: teacher.token,
        body: materialForm({
          projectId: 'p1',
          type: 'requirement',
          classification: 'project',
          title: `W2验收-空文件-${stamp}`,
          file: makeFile('空文件.pdf', 0),
        }),
      })
      assertCode(empty, 1012, '空文件')

      const badExt = await api('post', '/materials', {
        token: teacher.token,
        body: materialForm({
          projectId: 'p1',
          type: 'requirement',
          classification: 'project',
          title: `W2验收-坏扩展名-${stamp}`,
          file: makeFile('恶意脚本.exe'),
        }),
      })
      assertCode(badExt, 1012, '不支持的扩展名')

      const tooBig = await api('post', '/materials', {
        token: teacher.token,
        body: materialForm({
          projectId: 'p1',
          type: 'requirement',
          classification: 'project',
          title: `W2验收-超大文件-${stamp}`,
          file: makeFile('大文件.pdf', 21 * 1024 * 1024),
        }),
      })
      assertCode(tooBig, 1012, '超过 20MB')

      return '无文件 / 空文件 / .exe / 21MB → 全部 1012'
    },
  ])

  // ---------------------------------------------------------------- 执行
  const startedAt = Date.now()
  const results = []

  console.log(`${COLOR.bold}W2 验收（材料库 · ${TARGET}${TARGET === 'http' ? ' ' + BASE : ''}）${COLOR.reset}\n`)

  for (const [name, run] of checks) {
    try {
      const detail = await run()
      results.push({ name, status: 'PASS', detail })
      console.log(`${COLOR.green}PASS${COLOR.reset}  ${pad(name, 42)} ${COLOR.dim}${detail}${COLOR.reset}`)
    } catch (error) {
      const message = error instanceof Error ? error.message : String(error)
      results.push({ name, status: 'FAIL', detail: message })
      console.log(`${COLOR.red}FAIL${COLOR.reset}  ${pad(name, 42)} ${message}`)
    }
  }

  const passed = results.filter((r) => r.status === 'PASS').length
  const failed = results.length - passed
  const elapsed = Date.now() - startedAt

  console.log('')
  console.log(`${COLOR.bold}结果${COLOR.reset}  ${passed} passed, ${failed} failed  ${COLOR.dim}(${elapsed}ms)${COLOR.reset}`)

  if (OUT) {
    await writeFile(
      path.resolve(ROOT, OUT),
      JSON.stringify(
        {
          suite: 'W2 验收（材料库）',
          target: TARGET,
          base: TARGET === 'http' ? BASE : 'inproc(mock)',
          startedAt: new Date(startedAt).toISOString(),
          elapsedMs: elapsed,
          passed,
          failed,
          checks: results,
        },
        null,
        2,
      ),
      'utf8',
    )
    console.log(`${COLOR.dim}报告已写入 ${OUT}${COLOR.reset}`)
  }

  process.exit(failed === 0 ? 0 : 1)
}

main().catch((error) => {
  console.error(`${COLOR.red}验收脚本自身出错：${COLOR.reset}`, error)
  process.exit(2)
})
