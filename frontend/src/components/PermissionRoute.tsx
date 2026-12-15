import React from 'react';
import { Navigate } from 'react-router-dom';
import { useAuth } from '../contexts/AuthContext';

/**
 * 页面级权限守卫。
 *
 * ProtectedRoute 只校验「是否登录」，菜单隐藏并不阻止直接输入 URL 访问；
 * 需要在路由层再拦一道，避免无权限用户进到页面里（接口仍会 403，但体验更差）。
 *
 * 无权限时回首页，而不是空白页——用户不会以为系统坏了。
 */
const PermissionRoute: React.FC<{ code: string; children: React.ReactNode }> = ({ code, children }) => {
  const { hasPermission, loading } = useAuth();

  // 权限列表还在加载时不做判断，避免刷新瞬间误跳首页
  if (loading) return <>{children}</>;
  if (!hasPermission(code)) return <Navigate to="/" replace />;

  return <>{children}</>;
};

export default PermissionRoute;
