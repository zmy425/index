#!/usr/bin/env node
/**
 * 契约适配层验收 —— 锁定"后端 5 位码 / snake_case / 整数 id"到前端内部模型的翻译。
 *
 * 为什么单独一套：
 *   verify-w1/w2/w3 测的是 mock 的业务行为（用的是内部码 1001/1005/1007）；
 *   而"后端回 40400 时前端应当当成 1005 处理"这件事发生在 http.ts 与 adapters.ts，
 *   两者不在一个层面上。这套脚本只测翻译层，不依赖 mock，也不受后端进度影响。
 *
 * 跑法：npm run verify:contract
 */
import path from 'node:path'
import process from 'node:process'
import { build } from 'esbuild'

const ROOT = path.resolve(import.meta.dirname, '..')

const COLOR = process.stdout.isTTY
  ? { green: '\u001b[32m', red: '\u001b[31m', dim: '\u001b[2m', reset: '\u001b[0m' }
  : { green: '', red: '', dim: '', reset: '' }

function assert(condition, message) {
  if (!condition) throw new Error(message)
}

async function loadRuntime() {
  const result = await build({
    stdin: {
      contents: [
        "export { translateContractCode, fromContractPage, toContractId, toInternalId, ErrorCode, CONTRACT_ERROR_MAP } from '@/types/common'",
        "export { adaptProjectStatus, toContractStatus, adaptProjectStage, toContractStage, adaptTaskStatus, adaptTask, adaptCitation, adaptPage, adaptUser } from '@/api/adapters'",
      ].join('\n'),
      resolveDir: ROOT,
      loader: 'ts',
      sourcefile: 'verify-contract-entry.ts',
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

async function main() {
  const rt = await loadRuntime()
  const { ErrorCode } = rt
  const checks = []

  // ---------------------------------------------------------------- C1
  checks.push([
    'C1 5 位业务码 → 内部码（逐条对齐 error-codes）',
    () => {
      const cases = [
        [40400, 1005, '无权访问或不存在'],
        [40300, 1004, '角色无操作权限'],
        [42200, 1001, '参数校验失败'],
        [40001, 1001, '请求体问题'],
        [40003, 1001, '参数问题'],
        [40900, 1007, '冲突'],
        [40901, 1007, '非法状态流转'],
        [40903, 1007, '非法状态流转（另一种）'],
        [50301, 1010, '上游引擎不可用'],
        [0, 0, '成功'],
      ]
      for (const [input, expected, label] of cases) {
        const got = rt.translateContractCode(input)
        assert(got === expected, `${label}：${input} 应映射为 ${expected}，实际 ${got}`)
      }
      // 内部码原样透传，避免二次翻译把 1005 变成别的
      assert(rt.translateContractCode(1005) === 1005, '内部码应原样透传')
      return `10 条契约码 + 内部码透传，全部正确`
    },
  ])

  // ---------------------------------------------------------------- C2
  checks.push([
    'C2 未知码 + HTTP 状态兜底',
    () => {
      assert(rt.translateContractCode(99999, 404) === ErrorCode.NOT_FOUND, '未知码 + 404 → 1005')
      assert(rt.translateContractCode(99999, 401) === ErrorCode.TOKEN_EXPIRED, '未知码 + 401 → 1003')
      assert(rt.translateContractCode(99999, 403) === ErrorCode.FORBIDDEN, '未知码 + 403 → 1004')
      assert(rt.translateContractCode(99999, 503) === ErrorCode.ENGINE_UNAVAILABLE, '未知码 + 503 → 1010')
      assert(rt.translateContractCode(99999, 500) === ErrorCode.INTERNAL, '未知码 + 500 → 1011')
      assert(rt.translateContractCode(70000) === ErrorCode.INTERNAL, '未知码无状态 → 1011')
      return '5 种 HTTP 兜底全部落到正确内部码'
    },
  ])

  // ---------------------------------------------------------------- C3
  checks.push([
    'C3 分页：items/page_size → list/size',
    () => {
      const page = rt.fromContractPage(
        { items: [{ id: 1 }, { id: 2 }], total: 7, page: 2, page_size: 5 },
        (x) => rt.toInternalId(x.id),
      )
      assert(page.list.length === 2, 'items 应映射为 list')
      assert(page.list[0] === '1', 'list 元素应经过 map')
      assert(page.total === 7 && page.page === 2 && page.size === 5, '分页字段应一一对应')
      const empty = rt.fromContractPage({}, (x) => x)
      assert(empty.list.length === 0 && empty.size === 10 && empty.page === 1, '缺字段应有安全默认值')
      return '字段映射与空值默认都对'
    },
  ])

  // ---------------------------------------------------------------- C4
  checks.push([
    'C4 id 转换：整数 ↔ 字符串（含 mock 的 p1/mat6）',
    () => {
      assert(rt.toContractId('12') === 12, "'12' → 12")
      assert(rt.toContractId(7) === 7, '7 → 7')
      assert(rt.toContractId('p1') === 1, "'p1' → 1")
      assert(rt.toContractId('mat6') === 6, "'mat6' → 6")
      assert(rt.toInternalId(5) === '5', '5 → "5"')
      return "字符串/数字/占位 id 都能互转"
    },
  ])

  // ---------------------------------------------------------------- C5
  checks.push([
    'C5 枚举：状态 active↔approved、阶段 material↔materials',
    () => {
      assert(rt.adaptProjectStatus('active') === 'approved', "契约 active → 内部 approved")
      assert(rt.adaptProjectStatus('pending') === 'pending', 'pending 保持')
      assert(rt.adaptProjectStatus('rejected') === 'rejected', 'rejected 保持')
      assert(rt.adaptProjectStatus('closing') === 'archived', 'closing → archived')
      assert(rt.toContractStatus('approved') === 'active', "内部 approved → 契约 active")
      assert(rt.adaptProjectStage('material') === 'materials', "material → materials")
      assert(rt.adaptProjectStage('archived') === 'closing', 'archived 阶段 → closing')
      assert(rt.toContractStage('materials') === 'material', "materials → material")
      assert(rt.adaptTaskStatus('overdue') === 'todo', 'overdue 先归 todo（内部无该态）')
      assert(rt.adaptTaskStatus('doing') === 'doing', 'doing 保持')
      return '状态/阶段/任务状态双向映射正确'
    },
  ])

  // ---------------------------------------------------------------- C6
  checks.push([
    'C6 DTO 适配：任务 owner 嵌套 → ownerId、引用保留缺页码的事实',
    () => {
      const task = rt.adaptTask({
        id: 3,
        milestone_id: 9,
        title: '访谈保卫处',
        owner: { id: 2, name: '李文博' },
        due_date: '2026-12-01',
        status: 'doing',
      })
      assert(task.id === '3' && task.milestoneId === '9', '任务 id / 里程碑 id 应转字符串')
      assert(task.ownerId === '2' && task.ownerName === '李文博', 'owner 嵌套应展开成 ownerId/ownerName')
      assert(task.dueDate === '2026-12-01' && task.status === 'doing', '日期与状态应保留')

      const citation = rt.adaptCitation({
        material_id: 6,
        material_title: '第4次例会纪要-涉经费.docx',
        doc_id: 'doc-6',
        chunk_no: 2,
        offset_start: 120,
        offset_end: 180,
        snippet: '一期预算合计 4.8 万元',
        verified: true,
      })
      assert(citation.materialId === '6', '引用 material_id 应转字符串')
      assert(citation.pageNo === null && citation.positions.length === 0,
        '契约没有页码/包围盒，适配层必须显式留空（不能编造定位信息）')
      assert(citation.offsetStart === 120 && citation.offsetEnd === 180, 'offset 应保留，便于后续换算页码')

      // 乙补上 page_no / positions 之后，适配层必须自动透传（页面按这个画高亮框）
      const located = rt.adaptCitation({
        material_id: 6,
        material_title: '第4次例会纪要-涉经费.docx',
        doc_id: 'doc-6',
        chunk_no: 2,
        snippet: '一期预算合计 4.8 万元',
        verified: true,
        page_no: 9,
        positions: [
          [9, 69, 525, 747, 767],
          [9, 266, 350, 730, 743],
        ],
      })
      assert(located.pageNo === 9, '乙补 page_no 后应自动透传页码')
      assert(located.positions.length === 2, '乙补 positions 后应保留全部包围盒（可能是多个）')
      return '任务与引用的字段映射正确；缺页码时显式留空，补上后自动透传'
    },
  ])

  // ---------------------------------------------------------------- 执行
  const results = []
  for (const [name, run] of checks) {
    try {
      const detail = run()
      results.push({ name, ok: true, detail })
      console.log(`${COLOR.green}PASS${COLOR.reset}  ${name}  ${COLOR.dim}${detail}${COLOR.reset}`)
    } catch (error) {
      results.push({ name, ok: false, detail: error.message })
      console.log(`${COLOR.red}FAIL${COLOR.reset}  ${name}  ${error.message}`)
    }
  }

  const passed = results.filter((r) => r.ok).length
  const failed = results.length - passed
  console.log('')
  console.log(`结果  ${passed} passed, ${failed} failed`)
  if (failed > 0) process.exit(1)
}

main().catch((error) => {
  console.error(error)
  process.exit(1)
})
