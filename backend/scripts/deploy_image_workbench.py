"""构建并部署「图片工作台」子应用到 backend/static/image-workbench/。

图片工作台是独立项目（amazon-image-studio，React 19 + Vite 6 + Tailwind），
与本项目 AI 生图模块零耦合；本脚本只做「构建 → 拷贝 → 中和 Service Worker」，
不修改子应用源码，也不触碰 ERP 前端。

用法：
    py -3.13 scripts/deploy_image_workbench.py
    py -3.13 scripts/deploy_image_workbench.py --src D:\\path\\to\\amazon-image-studio-main

部署后无需重启后端（静态文件由 main.py 的静态中间件直出），刷新页面即可。
"""
import argparse
import os
import shutil
import subprocess
import sys

BASE = "/image-workbench/"
DEFAULT_SRC = r"C:\Users\Administrator\Desktop\amazon-image-studio-main"

BACKEND_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TARGET = os.path.join(BACKEND_DIR, "static", "image-workbench")

# 子应用原 sw.js 按 URL 缓存 GET，会把 /image-proxy/ 的返回（同路径、不同 X-Image-Url）
# 错误命中成同一张图；ERP 同源部署下也不需要离线缓存，故用自注销版本替换。
NEUTRAL_SW = """/*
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
"""


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--src", default=DEFAULT_SRC, help="amazon-image-studio 源码目录")
    parser.add_argument("--out", default="dist-erp", help="临时构建目录（相对源码目录）")
    args = parser.parse_args()

    src = os.path.abspath(args.src)
    if not os.path.isdir(src):
        print(f"源码目录不存在: {src}")
        return 1
    vite = os.path.join(src, "node_modules", "vite", "bin", "vite.js")
    if not os.path.isfile(vite):
        print(f"未找到 vite（请先在源码目录 npm install）: {vite}")
        return 1

    print(f"构建: {src}  base={BASE}")
    node = shutil.which("node") or "node"
    proc = subprocess.run(
        [node, vite, "build", f"--base={BASE}", f"--outDir={args.out}"],
        cwd=src,
    )
    if proc.returncode != 0:
        print("构建失败")
        return proc.returncode

    dist = os.path.join(src, args.out)
    if not os.path.isfile(os.path.join(dist, "index.html")):
        print(f"构建产物异常（缺少 index.html）: {dist}")
        return 1

    if os.path.isdir(TARGET):
        shutil.rmtree(TARGET)
    shutil.copytree(dist, TARGET)

    with open(os.path.join(TARGET, "sw.js"), "w", encoding="utf-8") as f:
        f.write(NEUTRAL_SW)

    index = open(os.path.join(TARGET, "index.html"), encoding="utf-8").read()
    if f'src="{BASE}assets/' not in index:
        print("警告：index.html 里没有出现绝对路径前缀，检查 --base 是否生效")

    total = sum(len(fs) for _, _, fs in os.walk(TARGET))
    print(f"已部署 {total} 个文件 -> {TARGET}")
    print("访问: /image-workbench/index.html （ERP 菜单「媒体创作中心 > 图片工作台」）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
