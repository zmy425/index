<script setup lang="ts">
import { computed } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessageBox } from 'element-plus'
import { USE_MOCK } from '@/api/http'
import { menusOf, type MenuItem } from '@/policy/can'
import { useAuthStore } from '@/stores/auth'
import { ROLE_META } from '@/types/auth'

const route = useRoute()
const router = useRouter()
const auth = useAuthStore()

/** 菜单分组：只影响观感，权限仍然由 can() 决定 */
const GROUP_DEFS = [
  { title: '项目', keys: ['dashboard', 'projects', 'approvals'] },
  { title: '知识', keys: ['materials', 'qa', 'analysis'] },
  { title: '管理', keys: ['roles', 'audit'] },
]

const menus = computed(() => menusOf(auth.user))

const groups = computed(() =>
  GROUP_DEFS.map((group) => ({
    title: group.title,
    items: menus.value.filter((item) => group.keys.includes(item.key)),
  })).filter((group) => group.items.length > 0),
)

const activeMenu = computed(() => route.path)
const roleTags = computed(() => (auth.user?.roles ?? []).map((role) => ROLE_META[role]))
const initial = computed(() => (auth.displayName === '未登录' ? '?' : auth.displayName.slice(0, 1)))
const pageTitle = computed(() => (route.meta.title as string | undefined) ?? '工作台')

/** 工作台是根页面，不显示返回；其余页面（含详情/表单页）都显示 */
const showBack = computed(() => route.name !== 'dashboard')

/**
 * 上一页：优先走浏览器历史；直接打开链接（没有历史）时按路径推断父级，
 * 避免"点了返回却退出整个应用"。
 */
function parentPathOf(path: string): string {
  if (path.startsWith('/projects/')) return '/projects'
  if (path.startsWith('/materials/')) return '/materials'
  if (path.startsWith('/preview')) return '/dashboard'
  return '/dashboard'
}

function goBack() {
  const state = window.history.state as { back?: string | null } | null
  if (state?.back) {
    router.back()
    return
  }
  void router.push(parentPathOf(route.path))
}

async function handleLogout() {
  try {
    await ElMessageBox.confirm('确认退出登录？', '提示', {
      type: 'warning',
      confirmButtonText: '退出',
      cancelButtonText: '取消',
    })
  } catch {
    return
  }
  await auth.logout()
  await router.replace({ name: 'login' })
}

function onCommand(command: string) {
  if (command === 'logout') void handleLogout()
}

function isSoon(item: MenuItem): boolean {
  return Boolean(item.week)
}
</script>

<template>
  <el-container class="app-shell">
    <el-aside width="228px" class="app-aside">
      <div class="logo">
        <div class="logo-mark">KB</div>
        <div class="logo-text">
          <strong>项目知识库平台</strong>
          <small>学院项目团队</small>
        </div>
      </div>

      <el-scrollbar class="aside-scroll">
        <nav v-for="group in groups" :key="group.title" class="menu-group">
          <div class="group-title">{{ group.title }}</div>
          <el-menu :default-active="activeMenu" router class="app-menu">
            <el-menu-item v-for="item in group.items" :key="item.key" :index="item.path">
              <el-icon><component :is="item.icon" /></el-icon>
              <span class="menu-title">{{ item.title }}</span>
              <span v-if="isSoon(item)" class="menu-week">{{ item.week }}</span>
            </el-menu-item>
          </el-menu>
        </nav>
      </el-scrollbar>

      <div class="aside-foot">
        <span class="foot-ver">v0.2 · W2</span>
        <span v-if="USE_MOCK" class="foot-env">MOCK</span>
      </div>
    </el-aside>

    <el-container>
      <el-header class="app-header">
        <div class="header-left">
          <button v-if="showBack" class="back-btn" title="返回上一页" @click="goBack">
            <el-icon><ArrowLeft /></el-icon>
            <span>返回</span>
          </button>
          <button class="home-btn" title="回到工作台" @click="router.push({ name: 'dashboard' })">
            <el-icon><HomeFilled /></el-icon>
          </button>
          <span class="crumb-sep">/</span>
          <span class="page-name">{{ pageTitle }}</span>
        </div>

        <div class="header-right">
          <el-tag v-if="USE_MOCK" type="warning" effect="plain" size="small" class="mock-tag">MOCK</el-tag>
          <el-tag v-for="tag in roleTags" :key="tag.label" :type="tag.tag" size="small" effect="light">
            {{ tag.label }}
          </el-tag>

          <span class="divider" />

          <el-dropdown trigger="click" @command="onCommand">
            <span class="user-entry">
              <span class="avatar">{{ initial }}</span>
              <span class="user-meta">
                <strong>{{ auth.displayName }}</strong>
                <small>{{ auth.user?.title ?? '—' }}</small>
              </span>
              <el-icon class="caret"><ArrowDown /></el-icon>
            </span>
            <template #dropdown>
              <el-dropdown-menu>
                <el-dropdown-item disabled>{{ auth.user?.account }}</el-dropdown-item>
                <el-dropdown-item command="logout" divided>退出登录</el-dropdown-item>
              </el-dropdown-menu>
            </template>
          </el-dropdown>
        </div>
      </el-header>

      <el-main class="app-main">
        <router-view v-slot="{ Component }">
          <component :is="Component" />
        </router-view>
      </el-main>
    </el-container>
  </el-container>
</template>

<style scoped>
.app-shell {
  height: 100vh;
}

/* ---------------------------------------------------------------- 侧栏 */
.app-aside {
  display: flex;
  flex-direction: column;
  background: #fbf6ee;
  border-right: 1px solid var(--kb-border);
  color: var(--kb-text);
  overflow: hidden;
}

.logo {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 18px 18px 16px;
  border-bottom: 1px solid var(--kb-border);
}

.logo-mark {
  width: 34px;
  height: 34px;
  border-radius: 10px;
  background: linear-gradient(135deg, #c26a3f, #a8542f);
  display: flex;
  align-items: center;
  justify-content: center;
  font-size: 13px;
  font-weight: 700;
  color: #fff;
  letter-spacing: 0.5px;
  flex: none;
}

.logo-text {
  display: flex;
  flex-direction: column;
  line-height: 1.32;
  min-width: 0;
}

.logo-text strong {
  font-size: 13px;
  font-weight: 600;
  white-space: nowrap;
}

.logo-text small {
  font-size: 11px;
  color: #9c8b76;
}

.aside-scroll {
  flex: 1;
  padding: 10px 10px 4px;
}

.menu-group + .menu-group {
  margin-top: 12px;
}

.group-title {
  padding: 0 10px 6px;
  font-size: 11px;
  letter-spacing: 1.2px;
  color: #a3927c;
  text-transform: uppercase;
}

.app-menu {
  border-right: none;
  background: transparent;
  --el-menu-bg-color: transparent;
  --el-menu-text-color: #5b5045;
  --el-menu-hover-bg-color: rgba(194, 106, 63, 0.08);
  --el-menu-active-color: #a8542f;
}

.app-menu :deep(.el-menu-item) {
  height: 40px;
  line-height: 40px;
  border-radius: 9px;
  margin-bottom: 2px;
  font-size: 13px;
  padding-left: 12px !important;
  position: relative;
}

.app-menu :deep(.el-menu-item .el-icon) {
  margin-right: 9px;
  font-size: 16px;
  color: #a3927c;
}

.app-menu :deep(.el-menu-item.is-active),
.app-menu :deep(.el-menu-item.is-active:hover) {
  /* Element Plus 自带的 active 样式会盖掉主题色，这里显式压过去 */
  background-color: rgba(194, 106, 63, 0.14) !important;
  color: #a8542f;
  font-weight: 600;
}

.app-menu :deep(.el-menu-item.is-active .el-icon) {
  color: #f0b287;
}

.app-menu :deep(.el-menu-item.is-active)::before {
  content: '';
  position: absolute;
  left: 0;
  top: 9px;
  bottom: 9px;
  width: 3px;
  border-radius: 0 3px 3px 0;
  background: #c26a3f !important;
}

.menu-title {
  flex: 1;
}

.menu-week {
  font-size: 10px;
  line-height: 1;
  padding: 3px 5px;
  border-radius: 4px;
  color: #a3927c;
  background: rgba(122, 92, 62, 0.1);
}

.aside-foot {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 11px 16px;
  border-top: 1px solid var(--kb-border);
  font-size: 11px;
  color: #a3927c;
}

.foot-env {
  color: #b7791f;
  letter-spacing: 0.6px;
}

/* ---------------------------------------------------------------- 顶栏 */
.app-header {
  height: 62px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
  background: var(--kb-surface);
  border-bottom: 1px solid var(--kb-border);
  padding: 0 24px;
}

.header-left {
  display: flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
}

.back-btn {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  height: 28px;
  padding: 0 10px 0 8px;
  margin-right: 2px;
  border: 1px solid var(--kb-border);
  border-radius: 8px;
  background: #fff;
  color: var(--kb-text-2);
  font-size: 12.5px;
  cursor: pointer;
  transition: background 0.16s ease, border-color 0.16s ease, color 0.16s ease;
}

.back-btn:hover {
  border-color: var(--kb-border-strong);
  background: var(--kb-surface-2);
  color: var(--kb-primary);
}

.back-btn .el-icon {
  font-size: 13px;
}

.home-btn {
  display: grid;
  place-items: center;
  width: 28px;
  height: 28px;
  padding: 0;
  border: none;
  border-radius: 7px;
  background: transparent;
  color: var(--kb-muted);
  font-size: 15px;
  cursor: pointer;
  transition: background 0.16s ease, color 0.16s ease;
}

.home-btn:hover {
  background: var(--kb-primary-soft);
  color: var(--kb-primary);
}

.crumb-sep {
  font-size: 12px;
  color: var(--kb-border-strong);
  user-select: none;
}

.page-name {
  font-size: 13.5px;
  font-weight: 500;
  color: var(--kb-text);
  letter-spacing: 0.2px;
  white-space: nowrap;
}

.header-right {
  display: flex;
  align-items: center;
  gap: 8px;
}

.mock-tag {
  font-weight: 600;
  letter-spacing: 0.5px;
}

.divider {
  width: 1px;
  height: 22px;
  background: var(--kb-border);
  margin: 0 4px;
}

.user-entry {
  display: inline-flex;
  align-items: center;
  gap: 9px;
  cursor: pointer;
  outline: none;
  padding: 5px 6px;
  border-radius: 9px;
  transition: background 0.16s ease;
}

.user-entry:hover {
  background: var(--kb-surface-2);
}

.avatar {
  width: 32px;
  height: 32px;
  border-radius: 50%;
  display: grid;
  place-items: center;
  flex: none;
  font-size: 13px;
  font-weight: 600;
  color: #fff;
  background: linear-gradient(135deg, #c26a3f, #b7791f);
}

.user-meta {
  display: flex;
  flex-direction: column;
  line-height: 1.25;
  min-width: 0;
}

.user-meta strong {
  font-size: 13px;
  font-weight: 600;
  color: var(--kb-text);
}.user-meta small {
  font-size: 11px;
  color: var(--kb-muted);
  white-space: nowrap;
}

.caret {
  font-size: 12px;
  color: var(--kb-muted);
}

.app-main {
  padding: 0;
  background: var(--kb-bg);
  overflow-y: auto;
}

@media (max-width: 1366px) {
  .user-meta small {
    display: none;
  }
}
</style>
