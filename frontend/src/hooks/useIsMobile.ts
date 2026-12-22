import { useEffect, useState } from "react";

/**
 * 真实手机断点（max-width: 768px）。
 * 注：useResponsive 里的 isMobile 被固定为 false（主系统内容区保持桌面布局），
 * OA 独立入口需要真实断点，因此单独提供该 Hook。
 */
export function useIsMobile(breakpoint = 768): boolean {
  const query = `(max-width: ${breakpoint}px)`;
  const [isMobile, setIsMobile] = useState<boolean>(() =>
    typeof window !== "undefined" ? window.matchMedia(query).matches : false,
  );

  useEffect(() => {
    const mql = window.matchMedia(query);
    const onChange = () => setIsMobile(mql.matches);
    onChange();
    mql.addEventListener("change", onChange);
    return () => mql.removeEventListener("change", onChange);
  }, [query]);

  return isMobile;
}
