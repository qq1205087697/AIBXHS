/**
 * 图片工作台：把独立子应用（amazon-image-studio）以 iframe 内嵌在当前页展开。
 *
 * 子应用是单独的 React 19 + Vite + Tailwind 构建产物（托管在
 * backend/static/image-workbench/），自带 Header、样式体系与哈希路由，
 * 与本项目 AI 生图模块零耦合，所以只能同源整页嵌入，不能合并进 ERP 前端。
 *
 * 该页面挂在 KeepAliveHost 上常驻：切换 ERP 页签时只隐藏不卸载，
 * 生图/策划进行中的状态不会被 iframe 重载清掉。
 *
 * 登录态传递：子应用的数据现在存在服务端（/api/ai-studio/*），需要 ERP 的 JWT。
 * iframe 与父页同源，子应用启动时 postMessage 索要，这里校验来源后回传；
 * token 只放在子应用内存里，不落它的 localStorage。
 */
import { useEffect, useRef } from "react";

const REQ_AUTH = "AI_STUDIO_REQ_AUTH";
const RES_AUTH = "AI_STUDIO_AUTH";

export default function ImageWorkbench() {
  const frameRef = useRef<HTMLIFrameElement | null>(null);

  useEffect(() => {
    const onMessage = (event: MessageEvent) => {
      if (event.origin !== window.location.origin) return;
      if (event.source !== frameRef.current?.contentWindow) return;
      const data = event.data as { type?: string } | null;
      if (!data || data.type !== REQ_AUTH) return;

      const token = localStorage.getItem("token") || "";
      frameRef.current?.contentWindow?.postMessage(
        { type: RES_AUTH, token },
        window.location.origin
      );
    };

    window.addEventListener("message", onMessage);
    return () => window.removeEventListener("message", onMessage);
  }, []);

  return (
    <div style={{ flex: 1, minHeight: 0, height: "100%", display: "flex" }}>
      <iframe
        ref={frameRef}
        src="/image-workbench/index.html?embed=1"
        title="图片工作台"
        style={{ flex: 1, width: "100%", border: "none", display: "block", background: "#f9fafb" }}
        allow="clipboard-read; clipboard-write"
      />
    </div>
  );
}
