import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'
import pkg from './package.json'

export default defineConfig({
  plugins: [react()],
  // 工作台源码里 SettingsModal / useVersionCheck 会引用 __APP_VERSION__，
  // 独立版靠自己的 vite.config 注入；并入 ERP 后必须在这里补上，
  // 否则打开「设置」会抛 ReferenceError → ErrorBoundary 兜底 → 整页空白。
  define: {
    __APP_VERSION__: JSON.stringify(pkg.version),
  },
  server: {
    host: "0.0.0.0",
    port: 3000,
    allowedHosts: ['.trycloudflare.com'],
    proxy: {
      '/api': {
        target: 'http://127.0.0.1:8002',
        changeOrigin: true,
        // 修复：FastAPI 307 重定向的 Location 会带 target 主机（跨源），
        // 浏览器跟随跨源重定向会丢弃 Authorization 头导致 403，autoRewrite 改写回请求方主机
        autoRewrite: true,
      },
      // 图片工作台已并入 ERP 前端（原生页面），/image-workbench 就是普通 SPA 路由，
      // 不再需要代理到后端的旧子应用产物；下面两个同源转发仍然需要。
      // 子应用的同源转发：图片下载代理 / API 代理
      '/image-proxy': {
        target: 'http://localhost:8002',
        changeOrigin: true,
      },
      '/api-proxy': {
        target: 'http://localhost:8002',
        changeOrigin: true,
      },
    }
  }
})
