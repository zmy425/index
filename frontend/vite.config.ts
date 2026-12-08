import { defineConfig, loadEnv } from 'vite'
import vue from '@vitejs/plugin-vue'
import { fileURLToPath, URL } from 'node:url'

export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, process.cwd(), '')
  const target = env.VITE_PROXY_TARGET || 'http://127.0.0.1:8000'

  return {
    plugins: [vue()],
    resolve: {
      alias: { '@': fileURLToPath(new URL('./src', import.meta.url)) },
    },
    server: {
      port: 5173,
      open: false,
      watch: {
        // Windows 上编辑器/工具做原子替换时会短暂产生临时文件，Vite 的 fs watcher
        // 抓到它们会抛 EBUSY 并直接把 dev server 干掉（已实际踩到两次）：
        //   src/views/dashboard/DashboardView.vue~RF2bc998.TMP   ← ReplaceFile 临时文件
        //   src/api/mock/.handlers.ts.xxx.tmpdir/handlers.ts.tmp ← 编辑器的原子写入目录
        // 用函数式过滤，按"文件名含大写 TMP / 以 ~ 开头 / 隐藏目录"统一排除，避免大小写漏网。
        ignored: [
          '**/.*.tmpdir/**',
          '**/.git/**',
          '**/scripts/**',
          '**/docs/**',
          '**/eval/**',
          (filePath: string) => /(?:^|[\\/])\.|~RF|\.tmp$/i.test(filePath),
        ],
      },
      // 关闭 mock（VITE_USE_MOCK=false）时，/api 会被转发到乙的后端
      proxy: {
        '/api': { target, changeOrigin: true },
      },
    },
    build: {
      outDir: 'dist',
      sourcemap: mode !== 'production',
      chunkSizeWarningLimit: 1200,
      rollupOptions: {
        output: {
          // Element Plus 体积大，单独切一个 chunk，首屏更快
          manualChunks: {
            vue: ['vue', 'vue-router', 'pinia'],
            'element-plus': ['element-plus', '@element-plus/icons-vue'],
          },
        },
      },
    },
  }
})
