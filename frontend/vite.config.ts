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
      // 图片工作台（独立子应用，产物由后端 static/image-workbench 直出）。
      // 不代理的话，经 dev 服务（3000/隧道）访问时 /image-workbench/index.html 会 404。
      //
      // 注意：这里只能代理「子应用静态产物」，不能把裸路径 /image-workbench 也代理走——
      // 那是 ERP 自己的路由。全量前缀代理时，dev 访问 /image-workbench 会拿到后端的
      // 生产版 index.html（引用 /assets/index-<hash>.js），而 dev 服务上没有这份产物，
      // 于是 JS 404 → 整页白屏（Ctrl+F5 清缓存后必现）。
      '/image-workbench': {
        target: 'http://localhost:8002',
        changeOrigin: true,
        bypass(req) {
          const url = req.url || '';
          // 裸路由（可带 ?query / #hash）交回 SPA，由前端路由渲染 iframe 容器
          if (/^\/image-workbench(\?|#|$)/.test(url)) return '/index.html';
          return undefined;
        },
      },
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
