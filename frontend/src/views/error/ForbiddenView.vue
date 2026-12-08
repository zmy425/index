<script setup lang="ts">
import { useRouter } from 'vue-router'

const router = useRouter()
</script>

<template>
  <div class="error-wrap">
    <el-result icon="error" title="403" sub-title="当前角色无权访问该页面">
      <template #extra>
        <el-button type="primary" @click="router.replace({ name: 'dashboard' })">回到工作台</el-button>
      </template>
    </el-result>
  </div>
</template>

<style scoped>
.error-wrap {
  min-height: 60vh;
  display: flex;
  align-items: center;
  justify-content: center;
  background: #f4f6fa;
}
</style>
