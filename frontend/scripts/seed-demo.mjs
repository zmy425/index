#!/usr/bin/env node
/**
 * 演示数据补齐：给缺里程碑的项目补里程碑 + 任务，并给项目 #2 传真实材料。
 *
 *   node scripts/seed-demo.mjs
 *
 * 为什么需要：任务必须挂在里程碑下，没有里程碑的项目任务清单是空的；
 * 项目 #2 没有材料，问答进去必然拒答。
 */
import { readFile } from 'node:fs/promises'
import path from 'node:path'

const BASE = 'http://127.0.0.1:8000/api/v1'
const PWD = 'Passw0rd!'

const C = process.stdout.isTTY
  ? { g: '\u001b[32m', r: '\u001b[31m', y: '\u001b[33m', d: '\u001b[2m', x: '\u001b[0m' }
  : { g: '', r: '', y: '', d: '', x: '' }

const call = async (method, p, { token, body } = {}) => {
  const headers = {}
  if (token) headers.Authorization = `Bearer ${token}`
  let payload = body
  if (body !== undefined && !(body instanceof FormData)) {
    headers['Content-Type'] = 'application/json'
    payload = JSON.stringify(body)
  }
  const res = await fetch(`${BASE}${p}`, { method: method.toUpperCase(), headers, body: payload })
  const text = await res.text()
  let parsed = null
  try {
    parsed = JSON.parse(text)
  } catch {
    parsed = null
  }
  return { http: res.status, code: parsed?.code ?? null, data: parsed?.data, message: parsed?.message }
}

const login = async (a) => {
  const r = await call('post', '/auth/login', { body: { account: a, password: PWD } })
  if (r.code !== 0) throw new Error(`登录 ${a} 失败`)
  return { token: r.data.token, user: r.data.user }
}

const day = (offset) => {
  const d = new Date()
  d.setDate(d.getDate() + offset)
  return d.toISOString().slice(0, 10)
}

const main = async () => {
  const teacher = await login('teacher')
  const token = teacher.token

  // ---------------------------------------------------------------- 1 补里程碑与任务
  const projects = await call('get', '/projects?page=1&page_size=20', { token })
  const active = (projects.data?.items ?? []).filter((p) => p.status === 'active')
  console.log(`${C.d}进行中的项目：${active.map((p) => `#${p.id}`).join(' ')}${C.x}\n`)

  for (const project of active) {
    const ms = await call('get', `/projects/${project.id}/milestones`, { token })
    const list = ms.data ?? []
    if (list.length >= 2) {
      console.log(`#${project.id} ${project.name} 已有 ${list.length} 个里程碑，跳过`)
      continue
    }

    console.log(`#${project.id} ${project.name} 只有 ${list.length} 个里程碑 → 补齐`)
    const plan = [
      { title: '需求确认与原型评审', due_date: day(14) },
      { title: '核心功能开发完成', due_date: day(35) },
      { title: '试运行与验收', due_date: day(60) },
    ]
    for (const item of plan) {
      const created = await call('post', `/projects/${project.id}/milestones`, { token, body: item })
      if (created.code !== 0) {
        console.log(`  ${C.r}里程碑创建失败${C.x} ${item.title} code=${created.code} ${created.message ?? ''}`)
        continue
      }
      console.log(`  ${C.g}+${C.x} 里程碑 #${created.data.id} ${item.title}`)

      const tasks = [
        { title: '访谈并整理需求清单', due_date: day(7) },
        { title: '输出原型并评审', due_date: day(12) },
      ]
      for (const t of tasks) {
        const task = await call('post', `/milestones/${created.data.id}/tasks`, {
          token,
          body: { title: t.title, due_date: t.due_date },
        })
        if (task.code === 0) {
          console.log(`    ${C.g}+${C.x} 任务 #${task.data.id} ${t.title}`)
        } else {
          console.log(`    ${C.r}任务创建失败${C.x} code=${task.code}`)
        }
      }
    }
  }

  // ---------------------------------------------------------------- 2 给项目 2 传材料
  const target = active.find((p) => p.id === 2) ?? active[1] ?? active[0]
  const materials = await call('get', `/projects/${target.id}/materials?page=1&page_size=20`, { token })
  if ((materials.data?.items ?? []).length > 0) {
    console.log(`\n#${target.id} 已有材料，跳过上传`)
  } else {
    console.log(`\n给 #${target.id} ${target.name} 上传材料`)
    const files = [
      { path: 'E:\\大三pbl项目实战\\学院项目团队智能化管理平台产品需求文档.pdf', type: 'requirement', title: '平台需求说明（PRD）' },
      { path: 'E:\\大三pbl项目实战\\frontend\\docs\\演示脚本-M2.md', type: 'minutes', title: '项目例会与演示安排' },
      { path: 'E:\\大三pbl项目实战\\frontend\\docs\\ragflow-integration.md', type: 'process', title: '知识引擎接入过程记录' },
    ]
    const created = []
    for (const f of files) {
      const buf = await readFile(f.path)
      const form = new FormData()
      form.append('file', new Blob([buf]), path.basename(f.path))
      form.append('type', f.type)
      form.append('title', f.title)
      const res = await call('post', `/projects/${target.id}/materials`, { token, body: form })
      console.log(`  ${res.code === 0 ? `${C.g}+${C.x}` : `${C.r}x${C.x}`} ${f.title}（${f.type}）code=${res.code} ${res.code === 0 ? `材料 #${res.data.id}` : res.message ?? ''}`)
      if (res.code === 0) created.push(res.data.id)
    }

    console.log('  等待解析…')
    const pending = new Set(created)
    const deadline = Date.now() + 8 * 60 * 1000
    while (pending.size && Date.now() < deadline) {
      await new Promise((r) => setTimeout(r, 5000))
      for (const id of [...pending]) {
        const st = await call('get', `/materials/${id}/parse-status`, { token })
        const status = st.data?.parse_status
        if (status === 'searchable' || status === 'failed') {
          pending.delete(id)
          console.log(`  ${status === 'searchable' ? `${C.g}√${C.x}` : `${C.r}x${C.x}`} 材料 #${id} → ${status}`)
        }
      }
      if (pending.size) console.log(`  …等待 ${pending.size} 份`)
    }
  }

  // ---------------------------------------------------------------- 3 汇总
  console.log('\n=== 结果 ===')
  for (const project of active) {
    const ms = await call('get', `/projects/${project.id}/milestones`, { token })
    const mlist = ms.data ?? []
    let taskCount = 0
    for (const m of mlist) {
      const t = await call('get', `/milestones/${m.id}/tasks`, { token })
      taskCount += (t.data ?? []).length
    }
    const mats = await call('get', `/projects/${project.id}/materials?page=1&page_size=50`, { token })
    const items = mats.data?.items ?? []
    const searchable = items.filter((m) => m.parse_status === 'searchable').length
    console.log(
      `#${project.id} ${project.name.padEnd(20)} 里程碑 ${mlist.length} · 任务 ${taskCount} · 材料 ${items.length}（可检索 ${searchable}）`,
    )
  }
}

main().catch((e) => {
  console.error(e)
  process.exit(1)
})
