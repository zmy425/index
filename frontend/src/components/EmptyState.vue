<script setup lang="ts">
/**
 * 统一空状态：一颗手绘感的"档案盒"SVG + 标题 + 说明 + 可选主行动。
 * 为什么不用 el-empty：它那套默认插画在浅暖色主题里会显脏，而且无法引导下一步动作。
 */
withDefaults(
  defineProps<{
    title: string
    hint?: string
    actionText?: string
    compact?: boolean
  }>(),
  { hint: '', actionText: '', compact: false },
)

defineEmits<{ (event: 'action'): void }>()
</script>

<template>
  <div class="empty" :class="{ compact }">
    <svg class="empty-art" viewBox="0 0 120 96" fill="none" aria-hidden="true">
      <!-- 盒体 -->
      <path
        d="M18 42c0-3 2-5 5-5h74c3 0 5 2 5 5v34c0 3-2 5-5 5H23c-3 0-5-2-5-5V42Z"
        fill="#fdf6ec"
        stroke="#dfcbb2"
        stroke-width="1.6"
      />
      <!-- 盒盖 -->
      <path
        d="M14 34c0-2.2 1.8-4 4-4h84c2.2 0 4 1.8 4 4v10H14V34Z"
        fill="#f7ead9"
        stroke="#dfcbb2"
        stroke-width="1.6"
      />
      <!-- 标签 -->
      <rect x="46" y="27" width="28" height="9" rx="4.5" fill="#c26a3f" opacity="0.75" />
      <!-- 露出的纸片 -->
      <path d="M38 60h44" stroke="#e3d0b7" stroke-width="2.4" stroke-linecap="round" />
      <path d="M44 69h32" stroke="#ecdcc6" stroke-width="2.4" stroke-linecap="round" />
      <!-- 小星点 -->
      <circle cx="97" cy="20" r="2.6" fill="#e2b48f" />
      <circle cx="24" cy="18" r="1.8" fill="#e8d3bb" />
      <circle cx="104" cy="66" r="1.8" fill="#e8d3bb" />
    </svg>

    <p class="empty-title">{{ title }}</p>
    <p v-if="hint" class="empty-hint">{{ hint }}</p>

    <el-button v-if="actionText" type="primary" size="default" class="empty-action" @click="$emit('action')">
      {{ actionText }}
    </el-button>
  </div>
</template>

<style scoped>
.empty {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 6px;
  padding: 36px 20px 30px;
  text-align: center;
}

.empty.compact {
  padding: 20px 12px 16px;
}

.empty-art {
  width: 132px;
  height: 106px;
  margin-bottom: 4px;
}

.empty.compact .empty-art {
  width: 104px;
  height: 84px;
}

.empty-title {
  margin: 0;
  font-size: 14px;
  font-weight: 600;
  color: var(--kb-text);
}

.empty-hint {
  margin: 0;
  max-width: 380px;
  font-size: 12.5px;
  line-height: 1.75;
  color: var(--kb-muted);
}

.empty-action {
  margin-top: 12px;
}
</style>
