<script setup lang="ts">
import { reactive, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage, type FormInstance, type FormRules } from 'element-plus'
import { USE_MOCK } from '@/api/http'
import { DEMO_PASSWORD } from '@/api/mock/data'
import { getAuthProvider } from '@/auth/providers'
import { useAuthStore } from '@/stores/auth'
import { isApiError } from '@/types/common'

const router = useRouter()
const route = useRoute()
const auth = useAuthStore()

/** SSO 是 PRD 待确认事项；未配置时明确显示"未接入"，而不是给一个点了报错的按钮 */
const ssoProvider = getAuthProvider('sso')
const ssoReady = ssoProvider.isReady()

const formRef = ref<FormInstance>()
const form = reactive({ account: '', password: '' })
const errorText = ref('')

const rules: FormRules = {
  account: [{ required: true, message: '请输入账号', trigger: 'blur' }],
  password: [{ required: true, message: '请输入密码', trigger: 'blur' }],
}

/**
 * 演示账号：mock 与真后端的账号名、密码都不同。
 *   mock：principal / teacher / student，密码 123456
 *   真后端：dean / teacher / student，密码 Passw0rd!（可用 VITE_DEV_PASSWORD 覆盖）
 */
const DEMO_PASSWORD_REAL = import.meta.env.VITE_DEV_PASSWORD || 'Passw0rd!'

const demoAccounts = USE_MOCK
  ? [
      { account: 'principal', password: DEMO_PASSWORD, label: '院长' },
      { account: 'teacher', password: DEMO_PASSWORD, label: '教师' },
      { account: 'student', password: DEMO_PASSWORD, label: '学生' },
    ]
  : [
      { account: 'dean', password: DEMO_PASSWORD_REAL, label: '院长' },
      { account: 'teacher', password: DEMO_PASSWORD_REAL, label: '教师' },
      { account: 'student', password: DEMO_PASSWORD_REAL, label: '学生' },
    ]

const showPassword = ref(false)

function fillDemo(item: { account: string; password: string }) {
  form.account = item.account
  form.password = item.password
  errorText.value = ''
}

async function onSubmit() {
  if (!formRef.value) return
  const valid = await formRef.value.validate().catch(() => false)
  if (!valid) return

  errorText.value = ''
  try {
    const user = await auth.login({ account: form.account.trim(), password: form.password })
    ElMessage.success(`欢迎，${user.name}`)
    const redirect = typeof route.query.redirect === 'string' ? route.query.redirect : '/dashboard'
    await router.replace(redirect)
  } catch (error) {
    errorText.value = isApiError(error) ? error.message : '登录失败，请重试'
  }
}
</script>

<template>
  <div class="auth">
    <!-- 左：品牌区 -->
    <aside class="auth-brand">
      <div class="brand-top">
        <span class="brand-mark">KB</span>
        <span class="brand-name">学院项目团队 · 知识库平台</span>
      </div>

      <div class="brand-copy">
        <h1>让项目材料<br />可查、可分析、可受限使用</h1>
        <p>
          以项目为主线，把散落在群文件、聊天记录和个人电脑里的需求、会议纪要与过程产物，
          沉淀成结构化、可检索、且按权限受控的知识。
        </p>
      </div>

      <ul class="brand-points">
        <li>
          <i>1</i>
          <span><b>项目隔离 × 角色收敛 × 密级定级</b>三层控制叠加，跨项目默认不可见</span>
        </li>
        <li>
          <i>2</i>
          <span><b>知识引擎只做解析与检索</b>权限判定留在平台侧，用数据集白名单注入</span>
        </li>
        <li>
          <i>3</i>
          <span><b>每条结论都能溯源</b>引用可点开到原文片段；无据则明确拒答</span>
        </li>
      </ul>

      <div class="brand-foot">PRD v1.1 · 内部 · 需求评审与上线验收</div>
    </aside>

    <!-- 右：登录卡片 -->
    <main class="auth-panel">
      <div class="auth-card">
        <header class="card-head">
          <h2>登录</h2>
          <p>使用学院账号登录；演示环境可点下方角色一键填充</p>
        </header>

        <el-form ref="formRef" :model="form" :rules="rules" label-position="top" @keyup.enter="onSubmit">
          <el-form-item label="账号" prop="account">
            <el-input v-model="form.account" placeholder="例如 dean / teacher / student" size="large" clearable />
          </el-form-item>

          <el-form-item label="密码" prop="password">
            <div class="pwd-wrap">
              <el-input
                v-model="form.password"
                :type="showPassword ? 'text' : 'password'"
                placeholder="请输入密码"
                size="large"
              />
              <button
                type="button"
                class="pwd-toggle"
                :aria-label="showPassword ? '隐藏密码' : '显示密码'"
                @click="showPassword = !showPassword"
              >
                {{ showPassword ? '隐藏' : '显示' }}
              </button>
            </div>
          </el-form-item>

          <div v-if="errorText" class="form-error">{{ errorText }}</div>

          <el-button
            class="submit"
            type="primary"
            size="large"
            :loading="auth.loading"
            @click="onSubmit"
          >
            登录
          </el-button>
        </el-form>

        <div class="demo">
          <div class="demo-head">
            <span class="line" />
            <span class="demo-title">
              演示账号 · {{ USE_MOCK ? 'MOCK' : '真实后端' }} · 密码 {{ demoAccounts[0].password }}
            </span>
            <span class="line" />
          </div>

          <div class="demo-grid">
            <button
              v-for="item in demoAccounts"
              :key="item.account"
              type="button"
              class="demo-item"
              @click="fillDemo(item)"
            >
              <span class="demo-role">{{ item.label }}</span>
              <span class="demo-acc">{{ item.account }}</span>
            </button>
          </div>

          <p class="demo-tip">
            三个账号看到的菜单与按钮不同 —— 由 <code>permissions.json</code> 的 can() 策略层计算。
          </p>
        </div>

        <p class="sso-note">
          <template v-if="!ssoReady">
            统一身份认证（SSO）尚未接入 —— PRD 待确认事项之一；协议确定后只需实现
            <code>auth/providers.ts</code> 的 ssoProvider，页面不用改。
          </template>
          <template v-else> 已配置统一身份认证入口，点击将跳转学院 SSO。 </template>
        </p>
      </div>
    </main>
  </div>
</template>

<style scoped>
/* ---------------------------------------------------------------- 整体布局 */
.auth {
  display: grid;
  grid-template-columns: minmax(0, 1fr) minmax(420px, 520px);
  min-height: 100vh;
  background:
    radial-gradient(120% 90% at 0% 0%, rgba(194, 106, 63, 0.1) 0%, rgba(194, 106, 63, 0) 55%),
    linear-gradient(135deg, #fdf8f1 0%, #f7f0e5 100%);
}

/* ---------------------------------------------------------------- 左侧品牌 */
.auth-brand {
  display: flex;
  flex-direction: column;
  justify-content: center;
  gap: 26px;
  padding: 56px clamp(40px, 7vw, 96px);
  border-right: 1px solid rgba(214, 197, 172, 0.55);
}

.brand-top {
  display: flex;
  align-items: center;
  gap: 10px;
  font-size: 13px;
  color: var(--kb-text-2);
}

.brand-mark {
  width: 34px;
  height: 34px;
  display: grid;
  place-items: center;
  border-radius: 10px;
  background: linear-gradient(135deg, #d98a5f, #a8542f);
  color: #fff;
  font-size: 13px;
  font-weight: 700;
  letter-spacing: 0.4px;
  box-shadow: 0 6px 16px rgba(168, 84, 47, 0.28);
}

.brand-copy h1 {
  margin: 0 0 14px;
  font-size: clamp(26px, 2.6vw, 34px);
  line-height: 1.35;
  font-weight: 700;
  letter-spacing: 0.4px;
  color: var(--kb-text);
}

.brand-copy p {
  margin: 0;
  max-width: 520px;
  font-size: 13.5px;
  line-height: 1.95;
  color: var(--kb-text-2);
}

.brand-points {
  list-style: none;
  margin: 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 14px;
  max-width: 560px;
}

.brand-points li {
  display: flex;
  gap: 12px;
  align-items: flex-start;
  font-size: 13px;
  line-height: 1.7;
  color: var(--kb-text-2);
}

.brand-points i {
  flex: none;
  width: 22px;
  height: 22px;
  margin-top: 1px;
  display: grid;
  place-items: center;
  border-radius: 50%;
  background: rgba(194, 106, 63, 0.12);
  color: var(--kb-primary-strong);
  font-size: 11.5px;
  font-style: normal;
  font-weight: 700;
}

.brand-points b {
  color: var(--kb-text);
  margin-right: 8px;
}

.brand-foot {
  font-size: 11.5px;
  letter-spacing: 0.04em;
  color: var(--kb-muted);
}

/* ---------------------------------------------------------------- 右侧卡片 */
.auth-panel {
  display: grid;
  place-items: center;
  padding: 40px clamp(20px, 4vw, 56px);
}

.auth-card {
  width: 100%;
  max-width: 392px;
  padding: 32px 30px 26px;
  border-radius: 22px;
  background: rgba(255, 255, 255, 0.92);
  border: 1px solid rgba(214, 197, 172, 0.75);
  box-shadow:
    0 1px 2px rgba(78, 55, 32, 0.05),
    0 24px 60px rgba(78, 55, 32, 0.12);
  backdrop-filter: blur(6px);
}

.card-head h2 {
  margin: 0;
  font-size: 24px;
  font-weight: 700;
  letter-spacing: 0.4px;
  color: var(--kb-text);
}

.card-head p {
  margin: 8px 0 22px;
  font-size: 12.5px;
  line-height: 1.7;
  color: var(--kb-muted);
}

/* 输入框：统一高度、去掉浏览器自动填充的黄蓝底、右侧不再留白块 */
.auth-card :deep(.el-input__wrapper) {
  height: 44px;
  padding: 0 12px;
  border-radius: 11px;
  background: #fdfaf5;
  box-shadow: 0 0 0 1px rgba(214, 197, 172, 0.85) inset;
  transition: box-shadow 0.16s ease, background 0.16s ease;
}

.auth-card :deep(.el-input__wrapper:hover) {
  box-shadow: 0 0 0 1px var(--kb-border-strong) inset;
}

.auth-card :deep(.el-input__wrapper.is-focus) {
  background: #fff;
  box-shadow: 0 0 0 1.5px var(--kb-primary) inset;
}

.auth-card :deep(.el-input__inner) {
  font-size: 14px;
  color: var(--kb-text);
}

/* 干掉浏览器自动填充的蓝底（截图里那块很显眼的蓝） */
.auth-card :deep(.el-input__inner:-webkit-autofill),
.auth-card :deep(.el-input__inner:-webkit-autofill:hover),
.auth-card :deep(.el-input__inner:-webkit-autofill:focus) {
  -webkit-box-shadow: 0 0 0 1000px #fdfaf5 inset !important;
  -webkit-text-fill-color: var(--kb-text) !important;
  transition: background-color 100000s ease-in-out 0s;
}

/* 密码框自带的显示/隐藏按钮 */
.pwd-wrap {
  position: relative;
  width: 100%;
}

.pwd-toggle {
  position: absolute;
  right: 10px;
  top: 50%;
  transform: translateY(-50%);
  padding: 2px 6px;
  border: none;
  border-radius: 6px;
  background: transparent;
  color: var(--kb-muted);
  font-size: 12px;
  cursor: pointer;
  font-family: inherit;
}

.pwd-toggle:hover {
  color: var(--kb-primary-strong);
  background: rgba(194, 106, 63, 0.08);
}

.form-error {
  margin: 0 0 12px;
  padding: 9px 12px;
  border-radius: 9px;
  background: rgba(180, 68, 58, 0.08);
  border: 1px solid rgba(180, 68, 58, 0.22);
  color: var(--kb-danger);
  font-size: 12.5px;
  line-height: 1.6;
}

.submit {
  width: 100%;
  height: 44px;
  font-size: 15px;
  letter-spacing: 2px;
  border-radius: 11px;
}

/* ---------------------------------------------------------------- 演示账号 */
.demo {
  margin-top: 22px;
}

.demo-head {
  display: flex;
  align-items: center;
  gap: 10px;
  margin-bottom: 12px;
}

.demo-head .line {
  flex: 1;
  height: 1px;
  background: rgba(214, 197, 172, 0.9);
}

.demo-title {
  font-size: 11.5px;
  color: var(--kb-muted);
  white-space: nowrap;
}

.demo-grid {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 8px;
}

.demo-item {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 3px;
  padding: 9px 6px;
  min-width: 0;
  border-radius: 11px;
  border: 1px solid rgba(214, 197, 172, 0.9);
  background: #fdfaf5;
  cursor: pointer;
  font-family: inherit;
  transition: border-color 0.15s ease, background 0.15s ease, transform 0.15s ease;
}

.demo-item:hover {
  border-color: var(--kb-primary);
  background: #fff;
  transform: translateY(-1px);
}

.demo-role {
  font-size: 12.5px;
  font-weight: 600;
  color: var(--kb-text);
}

.demo-acc {
  max-width: 100%;
  font-size: 11px;
  color: var(--kb-muted);
  font-family: var(--kb-mono, ui-monospace, monospace);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.demo-tip {
  margin: 12px 0 0;
  font-size: 11.5px;
  line-height: 1.75;
  color: var(--kb-muted);
}

.demo-tip code,
.sso-note code {
  padding: 1px 5px;
  border-radius: 5px;
  background: rgba(194, 106, 63, 0.09);
  color: var(--kb-primary-strong);
  font-size: 11px;
}

.sso-note {
  margin: 16px 0 0;
  padding-top: 14px;
  border-top: 1px dashed rgba(214, 197, 172, 0.9);
  font-size: 11px;
  line-height: 1.8;
  color: var(--kb-muted);
}

/* ---------------------------------------------------------------- 响应式 */
@media (max-width: 980px) {
  .auth {
    grid-template-columns: minmax(0, 1fr);
  }

  .auth-brand {
    display: none;
  }

  .auth-panel {
    min-height: 100vh;
  }
}
</style>
