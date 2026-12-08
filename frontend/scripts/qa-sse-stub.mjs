#!/usr/bin/env node
/**
 * 本地 SSE 桩 —— 让前端在"乙的后端还没写"时就能跑真实流式问答。
 *
 * 它严格按 docs/openapi.yaml 的 /qa/ask 契约发帧：
 *   data: {"type":"delta","text":"..."}
 *   data: {"type":"citations","citations":[...]}
 *   data: {"type":"done","messageId":"...","sessionId":"...","degraded":false}
 *   data: {"type":"error","code":1010,"message":"..."}   （降级演练用）
 *
 * 用法：
 *   npm run qa:stub                    # 默认 8787 端口
 *   npm run qa:stub -- --port=8790     # 换端口
 *   curl -N -X POST "http://127.0.0.1:8787/qa/ask?degraded=1" -H "Content-Type: application/json" -d "{\"projectId\":\"p1\",\"question\":\"经费预算多少\"}"
 *
 * 注意：它只是联调替身，不实现检索、不实现权限。真实实现由乙按契约提供。
 */
import http from 'node:http'

const arg = (name, fallback) => {
  const hit = process.argv.slice(2).find((item) => item.startsWith(`--${name}=`))
  return hit ? hit.split('=')[1] : fallback
}

const PORT = Number(arg('port', 8787))

const wait = (ms) => new Promise((resolve) => setTimeout(resolve, ms))

/** 按问题给一小段答案与引用，引用结构与契约里的 Citation 一致 */
function buildAnswer(question) {
  const money = question.includes('经费') || question.includes('预算')
  if (money) {
    return {
      text: '按项目材料，一期预算为 4.8 万元：硬件改造 3.2 万、云资源 0.8 万、实施培训 0.8 万。',
      citations: [
        {
          materialId: 'mat6',
          chunkNo: 2,
          docName: '第4次例会纪要-涉经费.docx',
          pageNo: 3,
          positions: [[3, 88, 512, 420, 438]],
          snippet: '一期预算合计 4.8 万元：硬件 3.2 万、云资源 0.8 万、实施与培训 0.8 万。',
          classification: 'restricted',
          verified: true,
        },
      ],
    }
  }
  return {
    text: '验收标准有三条：三个校门全部支持二维码核验；误识率低于 0.5%；任一条访客记录可回溯到预约人、审批人与放行时间。',
    citations: [
      {
        materialId: 'mat2',
        chunkNo: 4,
        docName: '第3次例会纪要.docx',
        pageNo: 2,
        positions: [[2, 88, 520, 300, 318], [2, 88, 480, 322, 340]],
        snippet: '验收以三个校门全量可用为准，二维码误识率控制在 0.5% 以下。',
        classification: 'project',
        verified: true,
      },
      {
        materialId: 'mat1',
        chunkNo: 7,
        docName: '需求说明V1.0.docx',
        pageNo: 1,
        positions: [[1, 92, 508, 210, 228]],
        snippet: '访客进出记录需包含预约人、审批人、放行时间三项，支持按人按时间检索。',
        classification: 'project',
        verified: true,
      },
    ],
  }
}

function send(res, payload) {
  res.write(`data: ${JSON.stringify(payload)}\n\n`)
}

const server = http.createServer(async (req, res) => {
  const url = new URL(req.url ?? '/', `http://${req.headers.host}`)

  // 浏览器直连时会有预检
  res.setHeader('Access-Control-Allow-Origin', '*')
  res.setHeader('Access-Control-Allow-Headers', 'Content-Type, Authorization')
  res.setHeader('Access-Control-Allow-Methods', 'POST, OPTIONS')
  if (req.method === 'OPTIONS') {
    res.writeHead(204).end()
    return
  }

  if (url.pathname !== '/qa/ask' || req.method !== 'POST') {
    res.writeHead(404, { 'Content-Type': 'application/json' })
    res.end(JSON.stringify({ code: 1005, message: '只有 POST /qa/ask', data: null }))
    return
  }

  let raw = ''
  for await (const chunk of req) raw += chunk
  let body = {}
  try {
    body = JSON.parse(raw || '{}')
  } catch {
    body = {}
  }
  const question = String(body.question ?? '')

  res.writeHead(200, {
    'Content-Type': 'text/event-stream; charset=utf-8',
    'Cache-Control': 'no-cache, no-transform',
    Connection: 'keep-alive',
  })

  const sessionId = body.sessionId || `qs-stub-${Date.now()}`

  // 降级演练：先发 error，再发 done(degraded=true)，前端应展示降级提示而不是瞎编
  if (url.searchParams.get('degraded') === '1') {
    await wait(120)
    send(res, { type: 'error', code: 1010, message: '知识引擎暂不可用（演练）' })
    send(res, { type: 'done', messageId: `qm-${Date.now()}`, sessionId, degraded: true })
    res.end()
    return
  }

  const { text, citations } = buildAnswer(question)
  // 逐段吐字，模拟真实流式
  for (let i = 0; i < text.length; i += 6) {
    send(res, { type: 'delta', text: text.slice(i, i + 6) })
    await wait(28)
  }
  send(res, { type: 'citations', citations })
  send(res, { type: 'done', messageId: `qm-${Date.now()}`, sessionId, degraded: false })
  res.end()
})

server.listen(PORT, '127.0.0.1', () => {
  console.log(`QA SSE 桩已启动：http://127.0.0.1:${PORT}/qa/ask`)
  console.log('  降级演练：加 ?degraded=1')
  console.log('  前端在 mock 模式下会自动连这个端口（VITE_QA_SSE_URL 可覆盖）')
})
