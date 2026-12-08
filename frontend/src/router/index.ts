import { createRouter, createWebHistory, type RouteRecordRaw } from 'vue-router'
import DefaultLayout from '@/layouts/DefaultLayout.vue'
import { resolveAccess } from '@/policy/guard'
import { useAuthStore } from '@/stores/auth'

const routes: RouteRecordRaw[] = [
  {
    path: '/login',
    name: 'login',
    component: () => import('@/views/login/LoginView.vue'),
    meta: { public: true, title: '登录' },
  },
  {
    path: '/',
    component: DefaultLayout,
    redirect: '/dashboard',
    children: [
      {
        path: 'dashboard',
        name: 'dashboard',
        component: () => import('@/views/dashboard/DashboardView.vue'),
        meta: { title: '工作台', action: 'project:view' },
      },
      {
        path: 'projects',
        name: 'projects',
        component: () => import('@/views/project/ProjectListView.vue'),
        meta: { title: '项目管理', action: 'project:view' },
      },
      {
        path: 'projects/new',
        name: 'project-new',
        component: () => import('@/views/project/ProjectFormView.vue'),
        meta: { title: '新建立项', action: 'project:create' },
      },
      {
        path: 'projects/:id',
        name: 'project-detail',
        component: () => import('@/views/project/ProjectDetailView.vue'),
        meta: { title: '项目详情', action: 'project:view' },
      },
      {
        path: 'approvals',
        name: 'approvals',
        component: () => import('@/views/project/ProjectApprovalView.vue'),
        meta: { title: '立项审批', action: 'project:approve' },
      },
      // ↓↓↓ 以下为后续周次的占位路由，菜单与权限已就位，页面在对应周次替换实现 ↓↓↓
      {
        path: 'materials',
        name: 'materials',
        component: () => import('@/views/material/MaterialListView.vue'),
        meta: { title: '材料库', action: 'material:view' },
      },
      {
        // 材料详情独立页：可分享链接，也是问答引用「定位原文」的落点
        path: 'materials/:id',
        name: 'material-detail',
        component: () => import('@/views/material/MaterialDetailView.vue'),
        meta: { title: '材料详情', action: 'material:view', activeMenu: '/materials' },
      },
      {
        path: 'qa',
        name: 'qa',
        component: () => import('@/views/qa/QaView.vue'),
        meta: { title: '智能问答', action: 'qa:use' },
      },
      {
        path: 'analysis',
        name: 'analysis',
        component: () => import('@/views/analysis/AnalysisView.vue'),
        meta: { title: '分析报告', action: 'analysis:run' },
      },
      {
        path: 'roles',
        name: 'roles',
        component: () => import('@/views/roles/MemberView.vue'),
        meta: { title: '授权管理', action: 'member:manage' },
      },
      {
        path: 'audit',
        name: 'audit',
        component: () => import('@/views/audit/AuditView.vue'),
        meta: { title: '审计日志', action: 'audit:view' },
      },
    ],
  },
  {
    path: '/403',
    name: 'forbidden',
    component: () => import('@/views/error/ForbiddenView.vue'),
    meta: { public: true, title: '无权限' },
  },
  {
    path: '/:pathMatch(.*)*',
    name: 'not-found',
    component: () => import('@/views/error/NotFoundView.vue'),
    meta: { public: true, title: '页面不存在' },
  },
]

const router = createRouter({
  history: createWebHistory(),
  routes,
})

router.beforeEach(async (to) => {
  const auth = useAuthStore()

  // 刷新页面后恢复用户信息；失败说明令牌过期/无效
  let restoreFailed = false
  if (!auth.user && auth.token) {
    try {
      await auth.fetchMe()
    } catch {
      auth.clear()
      restoreFailed = true
    }
  }

  // 判定逻辑抽在 policy/guard.ts（纯函数），这样验收脚本能直接测它
  const decision = resolveAccess({
    meta: to.meta,
    token: auth.token,
    user: auth.user,
    restoreFailed,
  })

  if (decision.type === 'allow') return true
  if (decision.type === 'forbidden') return { name: 'forbidden' }
  return { name: 'login', query: { redirect: to.fullPath } }
})

router.afterEach((to) => {
  const title = to.meta.title
  document.title = title ? `${title} · 项目知识库平台` : '项目团队智能化知识库平台'
})

export default router
