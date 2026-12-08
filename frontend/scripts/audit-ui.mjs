#!/usr/bin/env node
/**
 * 界面巡检：用 CDP 打开每个页面（三个角色），收集
 *   - 未捕获异常 / console.error
 *   - 4xx-5xx 网络请求
 *   - 页面上出现 "Not Found" 之类错误提示的次数
 *
 *   node scripts/audit-ui.mjs [--port=9340]
 *
 * 需要先手动起一个带 --remote-debugging-port 的 Edge（见输出提示）。
 */
import process from 'node:process'

const PORT = Number(process.env.CDP_PORT ?? 9340)
const BASE = `http://127.0.0.1:${PORT}`
const APP = 'http://127.0.0.1:5173'

const C = process.stdout.isTTY
  ? { g: '\u001b[32m', r: '\u001b[31m', y: '\u001b[33m', b: '\u001b[36m', d: '\u001b[2m', x: '\u001b[0m' }
  : { g: '', r: '', y: '', b: '', d: '', x: '' }

const ROUTES = [
  '/dashboard',
  '/projects',
  '/projects/5',
  '/materials',
  '/materials/14',
  '/qa',
  '/analysis',
  '/roles',
  '/audit',
]

const ROLES = ['teacher', 'principal', 'student']

/**
 * 已知缺失：后端还没实现、或按语义本来就该 404 的请求。
 * 命中这些不算 bug —— 否则每次巡检都会被已知问题淹没，真问题反而看不见。
 */
const EXPECTED = [
  /\/projects\/\d+\/join-requests$/,   // 后端未实现
  /\/projects\/\d+\/invites$/,         // 后端未实现
  /\/audit-logs/,                      // 后端未实现
  /\/materials\/\d+$/,                 // 学生看不可见材料 → 404 是正确语义
  /\/projects\/\d+$/,                  // 学生看未参与项目 → 404 是正确语义
]

const isExpected = (entry) => EXPECTED.some((re) => re.test(entry))

async function waitFor(fn, timeout = 20000) {
  const end = Date.now() + timeout
  while (Date.now() < end) {
    try {
      const v = await fn()
      if (v) return v
    } catch {}
    await new Promise((r) => setTimeout(r, 300))
  }
  throw new Error('CDP 连接超时：请先启动带 --remote-debugging-port 的 Edge')
}

async function main() {
  const list = await waitFor(async () => {
    const arr = await fetch(`${BASE}/json/list`).then((r) => r.json())
    return arr.find((t) => t.type === 'page') ? arr : null
  })
  const page = list.find((t) => t.type === 'page')
  const ws = new WebSocket(page.webSocketDebuggerUrl)
  await new Promise((res, rej) => {
    ws.onopen = res
    ws.onerror = rej
  })

  let seq = 0
  const pending = new Map()
  let exceptions = []
  let consoleErrors = []
  let httpErrors = []

  ws.onmessage = (event) => {
    const msg = JSON.parse(event.data)
    if (msg.id && pending.has(msg.id)) {
      const { resolve, reject } = pending.get(msg.id)
      pending.delete(msg.id)
      msg.error ? reject(new Error(JSON.stringify(msg.error))) : resolve(msg.result)
      return
    }
    if (msg.method === 'Runtime.exceptionThrown') {
      exceptions.push(msg.params.exceptionDetails?.exception?.description ?? msg.params.exceptionDetails?.text)
    }
    if (msg.method === 'Runtime.consoleAPICalled' && msg.params.type === 'error') {
      consoleErrors.push(msg.params.args.map((a) => a.value ?? a.description ?? '').join(' ').slice(0, 160))
    }
    if (msg.method === 'Network.responseReceived') {
      const { status, url } = msg.params.response
      if (status >= 400) httpErrors.push(`${status} ${url.replace(APP, '')}`)
    }
  }

  const send = (method, params = {}) =>
    new Promise((resolve, reject) => {
      const id = ++seq
      pending.set(id, { resolve, reject })
      ws.send(JSON.stringify({ id, method, params }))
    })
  const evaluate = async (expression) => {
    const r = await send('Runtime.evaluate', { expression, awaitPromise: true, returnByValue: true })
    return r.exceptionDetails ? null : r.result.value
  }
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms))

  await send('Page.enable')
  await send('Runtime.enable')
  await send('Network.enable')

  console.log(`\n界面巡检  ${APP}\n`)
  const findings = []

  for (const role of ROLES) {
    // ?as= 只在"未登录"时生效，所以每个角色开始前必须清掉上一个角色的令牌
    await evaluate('window.localStorage.clear(); true')
    for (const route of ROUTES) {
      exceptions = []
      consoleErrors = []
      httpErrors = []
      await send('Page.navigate', { url: `${APP}${route}?as=${role}` })
      await sleep(6000)

      const notFoundBadges = await evaluate(
        `document.querySelectorAll('.el-message--error').length`,
      )
      const bodyLen = await evaluate(`(document.body.innerText || '').length`)
      // 没权限的页面会被守卫跳到 /403（或未登录跳 /login）——这是正确行为，不算 bug
      const finalPath = await evaluate('location.pathname')
      const redirected = finalPath !== route

      const problems = []
      const realHttp = httpErrors.filter((e) => !isExpected(e))
      const expectedHttp = httpErrors.filter((e) => isExpected(e))
      if (!redirected) {
        if (exceptions.length) problems.push(`异常×${exceptions.length}`)
        if (consoleErrors.length) problems.push(`console.error×${consoleErrors.length}`)
        if (realHttp.length) problems.push(`HTTP ${realHttp.join(' ')}`)
        if (notFoundBadges) problems.push(`错误提示×${notFoundBadges}`)
        if (!bodyLen || bodyLen < 60) problems.push('页面几乎空白')
      }

      const ok = problems.length === 0
      const tag = ok ? `${C.g}OK  ${C.x}` : `${C.r}ISSUE${C.x}`
      const note = redirected
        ? `${C.d}（守卫跳转到 ${finalPath}，符合权限预期）${C.x}`
        : expectedHttp.length
          ? `${C.d}（预期 404 ×${expectedHttp.length}）${C.x}`
          : ''
      console.log(
        `${tag} ${role.padEnd(8)} ${route.padEnd(16)} ${ok ? `${C.d}${redirected ? '' : `${bodyLen} 字符`}${C.x}${note}` : problems.join(' | ')}`,
      )
      if (!ok) {
        findings.push({ role, route, problems, exceptions: [...exceptions], consoleErrors: [...consoleErrors], httpErrors: [...realHttp] })
      }
    }
  }

  console.log('')
  if (!findings.length) {
    console.log(`${C.g}没有发现界面问题${C.x}`)
  } else {
    console.log(`${C.b}发现 ${findings.length} 处问题${C.x}`)
    for (const f of findings) {
      console.log(`\n- ${f.role} ${f.route}`)
      if (f.exceptions.length) for (const e of f.exceptions) console.log(`    异常: ${String(e).split('\n')[0]}`)
      if (f.consoleErrors.length) for (const e of f.consoleErrors) console.log(`    console: ${e}`)
      if (f.httpErrors.length) for (const e of f.httpErrors) console.log(`    网络: ${e}`)
    }
  }
  ws.close()
}

main().catch((e) => {
  console.error('巡检失败：', e.message)
  process.exit(1)
})
