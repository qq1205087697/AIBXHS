import React from 'react';
import { Navigate, useLocation, useNavigate } from 'react-router-dom';
import { Button, Result, Spin } from 'antd';
import { useAuth } from '../contexts/AuthContext';

interface ProtectedRouteProps {
  children: React.ReactNode;
  /** 页面级权限码：非管理员且未授权时不渲染页面内容（admin 默认全部放行）；
   *  传数组时任一个命中即可（如高清处理页：查看权限 或 审批权限） */
  permission?: string | string[];
  /** 未登录时跳转的登录页，默认总系统 /login；OA 独立入口传 /oa/login */
  loginPath?: string;
}

const ProtectedRoute: React.FC<ProtectedRouteProps> = ({ children, permission, loginPath = "/login" }) => {
  const { user, loading, hasPermission } = useAuth();
  const navigate = useNavigate();
  const location = useLocation();

  if (loading) {
    return (
      <div style={{
        display: 'flex',
        justifyContent: 'center',
        alignItems: 'center',
        height: '100vh'
      }}>
        <Spin size="large" />
      </div>
    );
  }

  if (!user) {
    return <Navigate to={loginPath} replace />;
  }

  // 供应商自助账号只能访问供应商资料页面，其余路径统一重定向
  if (user.is_supplier && location.pathname !== '/supplier-documents') {
    return <Navigate to="/supplier-documents" replace />;
  }

  // 页面级权限：直接输入 URL 也无法绕过（菜单隐藏只是视觉层，这里兜底拦截）
  const allowed = !permission
    || (Array.isArray(permission)
      ? permission.some((code) => hasPermission(code))
      : hasPermission(permission));
  if (!allowed) {
    return (
      <Result
        status="403"
        title="无访问权限"
        subTitle="您没有访问该页面的权限，请联系管理员开通。"
        extra={<Button type="primary" onClick={() => navigate('/')}>返回首页</Button>}
      />
    );
  }

  return <>{children}</>;
};

export default ProtectedRoute;
