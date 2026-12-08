<script setup lang="ts">
import { computed } from 'vue'
import { useRoute } from 'vue-router'

const route = useRoute()

const title = computed(() => route.meta.title ?? '功能模块')
const week = computed(() => route.meta.week ?? '后续周次')
</script>

<template>
  <div class="page">
    <div class="page-header">
      <div>
        <h2>{{ title }}</h2>
        <p class="sub">该模块计划在 {{ week }} 交付，当前为占位页</p>
      </div>
    </div>

    <div class="card">
      <div class="card-body">
        <el-empty :description="`${title} 正在开发中（${week}）`">
          <div class="hint-block" style="max-width: 620px; text-align: left">
            <div>· 菜单与权限位已经就绪：能进到这个页面，说明 can() 判定你有权限。</div>
            <div>· 页面实现时只需把 <code>views/ComingSoonView.vue</code> 换成真实组件，并在 router 里改 component。</div>
            <div>· 对应的接口契约见 <code>docs/openapi.yaml</code>，mock 里补 handler 就能继续前后端并行。</div>
          </div>
        </el-empty>
      </div>
    </div>
  </div>
</template>
