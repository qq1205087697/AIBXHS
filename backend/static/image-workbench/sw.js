/*
 * 图片工作台在 ERP 内为同源子应用，不使用离线缓存（原 SW 会把 /image-proxy/ 的
 * 不同图片按同一 URL 命中成一张，且残留缓存会掩盖 ERP 新版本）。
 * 安装后立即接管、清空缓存并注销自身。
 */
self.addEventListener('install', () => {
  self.skipWaiting()
})

self.addEventListener('activate', (event) => {
  event.waitUntil(
    (async () => {
      const keys = await caches.keys()
      await Promise.all(keys.map((key) => caches.delete(key)))
      await self.registration.unregister()
    })(),
  )
})
