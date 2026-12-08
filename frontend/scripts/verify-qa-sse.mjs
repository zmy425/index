#!/usr/bin/env node
/**
 * 问答流式协议验证（不依赖浏览器）
 *
 * 分四段：
 *   A. 纯函数：dispatchFrame 对 delta / citations / done 的分派，未知帧与坏帧被忽略
 *   B. error 帧：code / message 透传
 *   C. 真链路：直接 POST 本地 SSE 桩，按前端同样的算法切帧，断言 delta → citations → done
 *   D. 降级演练：?degraded=1 时先 error 再 done(degraded=true)
 *
 * 用法：
 *   npm run qa:stub                 # 先起桩（另开一个终端）
 *   node scripts/verify-qa-sse.mjs
 */
import path from 'node:path'
import process from 'node:process'
import { build } from 'esbuild'

const ROOT = path.resolve(import.meta.dirname, '..')
const args = Object.fromEntries(
  process.argv.slice(2).map((item) => {
    const [key, value] = item.replace(/^--/, '').split('=')
    return [key, value ?? true]
  }),
)
const STUB = String(args.stub ?? 'http://127.0.0.1:8787/qa/ask')

const COLOR = process.stdout.isTTY
  ? { green: '\u001b[32m', red: '\u001b[31m', dim: '\u001b[2m', reset: '\u001b[0m' }
  : { green: '', red: '', dim: '', reset: '' }

function assert(condition, message) {
  if (!condition) throw new Error(message)
}

async function loadParser() {
  const result = await build({
    stdin: {
      contents: ["export { dispatchFrame } from '@/api/sse'"].join('\n'),
      resolveDir: ROOT,
      loader: 'ts',
      sourcefile: 'verify-qa-entry.ts',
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

function recorder() {
  const events = []
  return {
    events,
    handlers: {
      onDelta: (text) => events.push({ type: 'delta', text }),
      onCitations: (list) => events.push({ type: 'citations', count: list.length, first: list[0] }),
      onMeta: (meta) => events.push({ type: 'meta', ...meta }),
      onDone: (info) => events.push({ type: 'done', degraded: info.degraded }),
      onError: (error) => events.push({ type: 'error', code: error.code }),
    },
  }
}

async function main() {
  const { dispatchFrame } = await loadParser()

  // ---------------- A
  const a = recorder()
  dispatchFrame('data: {"type":"delta","text":"你好"}', a.handlers)
  dispatchFrame(
    'data: {"type":"citations","citations":[{"materialId":"m1","docName":"a.pdf","snippet":"x","classification":"project","pageNo":1}]}',
    a.handlers,
  )
  dispatchFrame('data: {"type":"done","messageId":"q1","sessionId":"s1","degraded":false}', a.handlers)
  dispatchFrame('data: {"type":"future-event","x":1}', a.handlers)
  dispatchFrame('data: 不是 JSON', a.handlers)
  dispatchFrame('event: ping', a.handlers)

  assert(a.events[0]?.type === 'delta' && a.events[0].text === '你好', 'delta 帧解析错误')
  assert(a.events[1]?.type === 'citations' && a.events[1].count === 1, 'citations 帧解析错误')
  assert(a.events[2]?.type === 'done' && a.events[2].degraded === false, 'done 帧解析错误')
  assert(a.events.length === 3, `未知帧/坏帧应被忽略，实际多出 ${a.events.length - 3} 条`)
  console.log(`${COLOR.green}PASS${COLOR.reset}  A 帧解析：delta / citations / done 正确，未知帧与坏帧被忽略`)

  // ---------------- B
  const b = recorder()
  dispatchFrame('data: {"type":"error","code":1010,"message":"引擎挂了"}', b.handlers)
  assert(b.events[0]?.type === 'error' && b.events[0].code === 1010, 'error 帧解析错误')
  console.log(`${COLOR.green}PASS${COLOR.reset}  B error 帧：code / message 透传`)

  // ---------------- B2 命名事件帧（契约 v1.0.0 的写法）
  const b2 = recorder()
  for (const frame of [
    'event: meta\ndata: {"message_id":12,"session_id":3}',
    'event: delta\ndata: {"text":"验收"}',
    'event: citation\ndata: {"material_id":6,"chunk_no":2,"snippet":"预算 4.8 万","classification":"restricted","verified":true}',
    'event: done\ndata: {"degraded":false}',
  ]) {
    dispatchFrame(frame, b2.handlers)
  }
  const b2types = b2.events.map((e) => e.type).join('>')
  assert(b2types === 'meta>delta>citations>done', `命名事件顺序应为 meta>delta>citations>done，实际 ${b2types}`)
  const b2cite = b2.events.find((e) => e.type === 'citations')
  assert(b2cite.first.materialId === '6', '契约 citation 的 material_id 应转成内部 materialId')
  assert(b2cite.first.snippet === '预算 4.8 万', 'citation snippet 丢失')
  console.log(`${COLOR.green}PASS${COLOR.reset}  B2 命名事件帧：meta / delta / citation / done 与契约一致`)

  // ---------------- C（桩没起就跳过）
  let live = true
  try {
    await fetch(STUB, { method: 'OPTIONS' })
  } catch {
    live = false
  }

  if (!live) {
    console.log(`${COLOR.dim}SKIP  本地 SSE 桩未启动（npm run qa:stub），跳过真链路断言${COLOR.reset}`)
    return
  }

  const c = recorder()
  const res = await fetch(STUB, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ projectId: 'p1', question: '这个项目的验收标准是什么？' }),
  })
  assert(res.ok, `桩返回 HTTP ${res.status}`)
  const text = await res.text()
  for (const frame of text.split('\n\n')) {
    if (frame.trim()) dispatchFrame(frame, c.handlers)
  }

  const deltas = c.events.filter((e) => e.type === 'delta')
  const citations = c.events.find((e) => e.type === 'citations')
  const done = c.events.find((e) => e.type === 'done')

  assert(deltas.length > 1, `应有多个 delta 帧，实际 ${deltas.length}`)
  assert(citations && citations.count > 0, 'citations 帧应至少带 1 条引用')
  assert(citations.first.materialId && citations.first.docName && citations.first.snippet, '引用缺字段')
  assert(done && done.degraded === false, 'done 帧应为 degraded=false')
  assert(
    c.events.findIndex((e) => e.type === 'citations') < c.events.findIndex((e) => e.type === 'done'),
    '顺序应为 citations 在 done 之前',
  )
  console.log(
    `${COLOR.green}PASS${COLOR.reset}  C 真链路：${deltas.length} 个 delta → ${citations.count} 条引用 → done`,
  )

  // ---------------- D
  const d = recorder()
  const dres = await fetch(`${STUB}?degraded=1`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ projectId: 'p1', question: '随便问问' }),
  })
  const dtext = await dres.text()
  for (const frame of dtext.split('\n\n')) {
    if (frame.trim()) dispatchFrame(frame, d.handlers)
  }
  const derror = d.events.find((e) => e.type === 'error')
  const ddone = d.events.find((e) => e.type === 'done')
  assert(derror && derror.code === 1010, '降级模式应先发 error 帧')
  assert(ddone && ddone.degraded === true, '降级模式 done.degraded 应为 true')
  console.log(`${COLOR.green}PASS${COLOR.reset}  D 降级演练：error(1010) + done(degraded=true)`)
}

main().catch((error) => {
  console.error(`${COLOR.red}FAIL${COLOR.reset}  ${error.message}`)
  process.exit(1)
})
