#!/usr/bin/env node
/**
 * P0 契约冒烟 —— 直接打乙的真后端，验证那 6 个接口是否符合契约 v1.0.0。
 *
 * 为什么单独写一套，而不是改 verify-w1/w2/w3：
 *   那三套测的是 mock 的内部形状（`list` / `size` / 字符串 id / 内部错误码），
 *   真后端给的是 `items` / `page_size` / 整数 id / 5 位码。硬套只会互相折磨。
 *   这套只做一件事：**在乙交付当天，用 10 分钟判断他做的对不对**。
 *
 * 用法：
 *   node scripts/verify-p0.mjs                                  # 默认 http://127.0.0.1:8000/api/v1
 *   node scripts/verify-p0.mjs --base=http://127.0.0.1:8002/api/v1
 *   node scripts/verify-p0.mjs --account=teacher --password='Passw0rd!'
 *
 * 退出码：0 全过 / 1 有失败（可直接挂 CI 或让脚本在交付日报里引用）
 */
import process from 'node:process'

const args = Object.fromEntries(
  process.argv.slice(2).map((item) => {
    const [key, value] = item.replace(/^--/, '').split('=')
    return [key, value ?? true]
  }),
)

const BASE = String(args.base ?? 'http://127.0.0.1:8000/api/v1').replace(/\/$/, '')
const ACCOUNT = String(args.account ?? 'teacher')
const PASSWORD = String(args.password ?? 'Passw0rd!')
const DEAN = String(args.dean ?? 'dean')
const DEAN_PASSWORD = String(args.deanPassword ?? PASSWORD)

const COLOR = process.stdout.isTTY
  ? { green: '\u001b[32m', red: '\u001b[31m', yellow: '\u001b[33m', dim: '\u001b[2m', reset: '\u001b[0m' }
  : { green: '', red: '', yellow: '', dim: '', reset: '' }

const results = []
const record = (name, ok, detail) => {
  results.push({ name, ok, skipped: false, detail })
  const tag = ok ? `${COLOR.green}PASS${COLOR.reset}` : `${COLOR.red}FAIL${COLOR.reset}`
  console.log(`${tag}  ${name}  ${COLOR.dim}${detail}${COLOR.reset}`)
}

/** 依赖前置数据（比如"至少有一个项目"）的检查，没数据时如实标 SKIP，不算通过也不算失败 */
const skip = (name, reason) => {
  results.push({ name, ok: true, skipped: true, detail: reason })
  console.log(`${COLOR.yellow}SKIP${COLOR.reset}  ${name}  ${COLOR.dim}${reason}${COLOR.reset}`)
}

function assert(condition, message) {
  if (!condition) throw new Error(message)
}

/** 统一请求：返回 { http, code, message, data, raw } */
async function call(method, path, options = {}) {
  const headers = { ...(options.headers ?? {}) }
  if (options.token) headers.Authorization = `Bearer ${options.token}`
  let body = options.body
  if (body !== undefined && !(body instanceof FormData)) {
    headers['Content-Type'] = 'application/json'
    body = JSON.stringify(body)
  }
  const response = await fetch(`${BASE}${path}`, { method, headers, body }).catch((error) => {
    throw new Error(
      `连不上 ${BASE}（${error?.cause?.code ?? error?.message ?? '网络错误'}）——乙的后端没启动？先起服务再跑（uvicorn app.main:app --port 8000）`,
    )
  })
  const text = await response.text()
  let json = null
  try {
    json = JSON.parse(text)
  } catch {
    json = null
  }
  return {
    http: response.status,
    code: json && typeof json.code === 'number' ? json.code : null,
    message: json?.message ?? text.slice(0, 120),
    data: json?.data,
    raw: json,
  }
}

/** 业务码归一：把 5 位契约码与内部码都折成"语义类别"，断言只认语义 */
function category(code) {
  if (code === 0) return 'ok'
  if (code === null) return 'no-envelope'
  const five = {
    40001: 'invalid',
    40003: 'invalid',
    42200: 'invalid',
    40300: 'forbidden',
    40400: 'not-found',
    40900: 'conflict',
    40901: 'conflict',
    40903: 'conflict',
    50301: 'engine-down',
  }
  if (five[code]) return five[code]
  if (code === 1001) return 'invalid'
  if (code === 1004) return 'forbidden'
  if (code === 1005) return 'not-found'
  if (code === 1007) return 'conflict'
  if (code === 1010) return 'engine-down'
  if (code >= 400 && code < 600) return 'http-' + code
  return 'other-' + code
}

async function login(account, password) {
  const res = await call('post', '/auth/login', { body: { account, password } })
  assert(res.code === 0, `登录失败：code=${res.code} ${res.message}`)
  assert(typeof res.data?.token === 'string' && res.data.token.length > 20, '登录未返回 token')
  return res.data.token
}

async function main() {
  console.log(`\nP0 契约冒烟  base=${BASE}  account=${ACCOUNT}\n`)

  // ---------------------------------------------------------------- C0 登录与身份
  let token = ''
  try {
    token = await login(ACCOUNT, PASSWORD)
    const me = await call('get', '/auth/me', { token })
    assert(me.code === 0, `/auth/me code=${me.code} ${me.message}`)
    assert(typeof me.data.id === 'number', `id 应为整数，实际 ${typeof me.data.id}`)
    assert(Array.isArray(me.data.roles) && me.data.roles.length > 0, 'roles 缺失')
    assert(me.raw?.request_id, '信封缺 request_id')
    record('C0 登录 + /auth/me（含整数 id、roles、request_id）', true, `user=${me.data.account} id=${me.data.id}`)
  } catch (error) {
    record('C0 登录 + /auth/me', false, error.message)
    finish()
    return
  }

  // ---------------------------------------------------------------- C1 项目列表
  let projectId = null
  try {
    const res = await call('get', '/projects?page=1&page_size=10', { token })
    assert(res.code === 0, `code=${res.code} ${res.message}`)
    assert(Array.isArray(res.data?.items), `data.items 应为数组，实际 ${typeof res.data?.items}`)
    assert(typeof res.data?.page_size === 'number', 'data.page_size 缺失（协议要求 page_size，不是 size）')
    assert(typeof res.data?.total === 'number', 'data.total 缺失')
    if (res.data.items.length > 0) {
      const first = res.data.items[0]
      assert(typeof first.id === 'number', `项目 id 应为整数，实际 ${typeof first.id}`)
      assert(typeof first.name === 'string', '项目 name 缺失')
      assert(first.owner && typeof first.owner.id === 'number', 'owner 应为 {id,name} 对象')
      projectId = first.id
    }
    record(
      'C1 GET /projects（items + page_size + 整数 id + owner 嵌套）',
      true,
      `total=${res.data.total} items=${res.data.items.length}`,
    )
  } catch (error) {
    record('C1 GET /projects', false, error.message)
  }

  // ---------------------------------------------------------------- C2 创建项目
  if (projectId === null) {
    try {
      const created = await call('post', '/projects', {
        token,
        body: { name: `冒烟项目-${Date.now()}`, description: '由 verify-p0 自动创建，用于验证 P0 接口' },
      })
      assert(created.code === 0, `code=${created.code} ${created.message}`)
      assert(typeof created.data?.id === 'number', '创建后应返回整数 id')
      projectId = created.data.id
      record('C2 POST /projects（创建）', true, `id=${projectId} status=${created.data.status}`)
    } catch (error) {
      record('C2 POST /projects', false, error.message)
    }
  } else {
    record('C2 POST /projects（跳过：列表已有数据）', true, `用现有项目 #${projectId}`)
  }

  // 没有项目可用时，后面四条依赖项目 id 的检查如实标 SKIP（不算通过）
  if (projectId === null) {
    const reason = '无可用项目：列表为空且创建失败，先看 C1/C2'
    skip('C3 GET /projects/{id}', reason)
    skip('C4 审批（空意见 / 越权）', reason)
    skip('C5 GET /projects/{id}/materials', reason)
    skip('C6 POST /projects/{id}/materials', reason)
  }

  // ---------------------------------------------------------------- C3 项目详情
  if (projectId !== null) {
    try {
      const res = await call('get', `/projects/${projectId}`, { token })
      assert(res.code === 0, `code=${res.code} ${res.message}`)
      assert(typeof res.data?.id === 'number', 'id 应为整数')
      assert('description' in res.data || 'goals' in res.data, '缺少 description/goals（详情字段）')
      record('C3 GET /projects/{id}（详情含 description/goals）', true, `name=${res.data.name}`)
    } catch (error) {
      record('C3 GET /projects/{id}', false, error.message)
    }
  }

  // ---------------------------------------------------------------- C4 审批（含错误语义）
  // 审批只能作用在 pending 项目上；用**院长视角**找待审项目（教师看不到别人的待审）
  let pendingProjectId = null
  let deanToken = ''
  try {
    deanToken = await login(DEAN, DEAN_PASSWORD)
    const pendingList = await call('get', '/projects?page=1&page_size=50&status=pending', {
      token: deanToken,
    })
    pendingProjectId = pendingList.data?.items?.[0]?.id ?? null
  } catch {
    pendingProjectId = null
  }

  if (pendingProjectId !== null) {
    try {
      const bad = await call('post', `/projects/${pendingProjectId}/approval`, {
        token: deanToken,
        body: { decision: 'reject', comment: '   ' },
      })
      assert(category(bad.code) === 'invalid', `空意见驳回应返回参数错误，实际 code=${bad.code}`)
      record('C4a 审批：空意见驳回被拒（40001/1001）', true, `#${pendingProjectId} code=${bad.code}`)
    } catch (error) {
      record('C4a 审批：空意见驳回', false, error.message)
    }
    try {
      const teacherTried = await call('post', `/projects/${pendingProjectId}/approval`, {
        token,
        body: { decision: 'approve', comment: '我不该能批' },
      })
      assert(
        ['forbidden', 'conflict'].includes(category(teacherTried.code)),
        `教师审批应被拒，实际 code=${teacherTried.code}`,
      )
      record('C4b 审批：教师无权审批（40300/1004）', true, `code=${teacherTried.code}`)
    } catch (error) {
      record('C4b 审批：教师越权被拒', false, error.message)
    }
  } else {
    skip('C4a/C4b 审批', '没有处于 pending 的项目可用来验证审批规则')
  }

  // ---------------------------------------------------------------- C5 材料列表
  let materialCount = 0
  if (projectId !== null) {
    try {
      const res = await call('get', `/projects/${projectId}/materials?page=1&page_size=10`, { token })
      assert(res.code === 0, `code=${res.code} ${res.message}`)
      assert(Array.isArray(res.data?.items), 'data.items 应为数组')
      assert(typeof res.data?.page_size === 'number', 'data.page_size 缺失')
      materialCount = res.data.items.length
      if (materialCount > 0) {
        const first = res.data.items[0]
        assert(typeof first.id === 'number', '材料 id 应为整数')
        assert(typeof first.parse_status === 'string', 'parse_status 缺失')
        assert(first.uploader && typeof first.uploader.id === 'number', 'uploader 应为 {id,name}')
      }
      record('C5 GET /projects/{id}/materials（items + parse_status + uploader）', true, `items=${materialCount}`)
    } catch (error) {
      record('C5 GET /projects/{id}/materials', false, error.message)
    }
  }

  // ---------------------------------------------------------------- C6 上传材料
  if (projectId !== null) {
    try {
      const form = new FormData()
      const content = new Blob([`冒烟测试材料 ${new Date().toISOString()}`], { type: 'text/plain' })
      form.append('file', content, 'smoke.txt')
      form.append('type', 'requirement')
      form.append('title', `冒烟材料-${Date.now()}`)
      const res = await call('post', `/projects/${projectId}/materials`, { token, body: form })
      assert(res.code === 0, `code=${res.code} ${res.message}`)
      assert(typeof res.data?.id === 'number', '上传后应返回材料 id')
      assert(
        ['uploaded', 'parsing', 'searchable'].includes(String(res.data.parse_status)),
        `parse_status 应为 uploaded/parsing/searchable，实际 ${res.data.parse_status}`,
      )
      record('C6 POST /projects/{id}/materials（multipart 上传）', true, `id=${res.data.id} ${res.data.parse_status}`)
    } catch (error) {
      record('C6 POST /projects/{id}/materials', false, error.message)
    }
  }

  // ---------------------------------------------------------------- C7 错误语义（不暴露存在性）
  // 只有在项目接口真的实现了（C1/C2 通过、拿到 id）时，这条才有意义；
  // 否则"路由不存在"也会返回 40400，得出假通过。
  if (projectId !== null) {
    try {
      const ghost = await call('get', '/projects/999999', { token })
      assert(category(ghost.code) === 'not-found', `不存在的项目应返回 40400/1005，实际 code=${ghost.code}`)
      record('C7a 不存在的项目 → 40400（不暴露存在性）', true, `code=${ghost.code}`)
    } catch (error) {
      record('C7a 不存在的项目', false, error.message)
    }
  } else {
    skip('C7a 不存在的项目 → 40400', '项目接口未实现，无法区分"不存在"与"路由缺失"')
  }
  try {
    // 用 /auth/me 而不是 /projects：后者在接口还没实现时也会 404，会得出"假通过"
    const anon = await call('get', '/auth/me')
    assert(
      anon.http === 401 || ['forbidden', 'invalid', 'http-401'].includes(category(anon.code)),
      `未登录访问 /auth/me 应被拒，实际 http=${anon.http} code=${anon.code}`,
    )
    record('C7b 未登录访问 → 被拒（401/1003）', true, `http=${anon.http} code=${anon.code}`)
  } catch (error) {
    record('C7b 未登录访问', false, error.message)
  }

  finish()
}

function finish() {
  const passed = results.filter((r) => r.ok && !r.skipped).length
  const failed = results.filter((r) => !r.ok).length
  const skipped = results.filter((r) => r.skipped).length
  console.log('')
  console.log(`结果  ${passed} passed, ${failed} failed, ${skipped} skipped`)
  if (failed > 0) {
    console.log(`${COLOR.yellow}提示：失败项就是需要乙补的接口 / 要改的字段${COLOR.reset}`)
    process.exit(1)
  }
}

main().catch((error) => {
  console.error(error)
  process.exit(1)
})
