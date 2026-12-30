import { useEffect, useState } from "react";
import { Alert, Button, ConfigProvider, Form, Input, Spin, Typography } from "antd";
import { Building2, Lock, User } from "lucide-react";
import { useLocation, useNavigate } from "react-router-dom";
import { useAuth } from "../contexts/AuthContext";
import "../styles/oa-mobile.css";

const { Title, Text } = Typography;

/**
 * OA 独立登录页（/oa/login）
 * 复用总系统同一套账号与 /api/auth/login 接口，移动端优先的单列布局，
 * 登录成功后停留在 /oa，不经过总系统首页。
 */
export default function OaLogin() {
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const { user, loading: authLoading, login } = useAuth();
  const navigate = useNavigate();
  const location = useLocation();
  const expired = new URLSearchParams(location.search).get("expired") === "1";

  // 已登录直接进入 OA
  useEffect(() => {
    if (!authLoading && user) {
      navigate("/oa", { replace: true });
    }
  }, [authLoading, user, navigate]);

  const onFinish = async (values: { username: string; password: string }) => {
    setLoading(true);
    setError("");
    try {
      await login(values.username.trim(), values.password);
      navigate("/oa", { replace: true });
    } catch (err: any) {
      setError(err?.response?.data?.detail || "登录失败，请检查账号密码或网络后重试");
    } finally {
      setLoading(false);
    }
  };

  if (authLoading) {
    return (
      <div className="oa-login-page">
        <Spin size="large" />
      </div>
    );
  }

  return (
    <ConfigProvider
      theme={{ token: { colorPrimary: "#3370ff", colorInfo: "#3370ff", borderRadius: 10 } }}
    >
      <div className="oa-login-page">
        <div className="oa-login-card">
          <div className="oa-login-brand">
            <div className="oa-login-logo">
              <Building2 size={30} color="#fff" />
            </div>
            <Title level={3} className="oa-login-title">
              宝鑫华盛行政 OA 系统
            </Title>
            <Text type="secondary" className="oa-login-sub">
              使用公司统一账号登录，登录后直接进入 OA
            </Text>
          </div>

          {!error && expired && (
            <Alert
              message="登录已过期，请重新登录"
              type="warning"
              showIcon
              style={{ marginBottom: 16, borderRadius: 8 }}
            />
          )}
          {error && (
            <Alert
              message={error}
              type="error"
              showIcon
              style={{ marginBottom: 16, borderRadius: 8 }}
            />
          )}

          <Form name="oa-login" onFinish={onFinish} autoComplete="on" layout="vertical" size="large">
            <Form.Item
              name="username"
              label="账号"
              rules={[{ required: true, message: "请输入账号" }]}
            >
              <Input
                prefix={<User size={17} color="#94a3b8" />}
                placeholder="姓名 / 用户名 / 邮箱"
                autoCapitalize="none"
                autoCorrect="off"
                style={{ height: 48 }}
              />
            </Form.Item>

            <Form.Item
              name="password"
              label="密码"
              rules={[{ required: true, message: "请输入密码" }]}
            >
              <Input.Password
                prefix={<Lock size={17} color="#94a3b8" />}
                placeholder="请输入密码"
                autoComplete="current-password"
                style={{ height: 48 }}
              />
            </Form.Item>

            <Form.Item style={{ marginTop: 20, marginBottom: 8 }}>
              <Button
                type="primary"
                htmlType="submit"
                block
                loading={loading}
                className="oa-login-submit"
              >
                登 录
              </Button>
            </Form.Item>
          </Form>

          <div className="oa-login-tip">
            <Text type="secondary" style={{ fontSize: 12 }}>
              账号由人事统一开通，忘记密码请联系管理员重置
            </Text>
          </div>
        </div>
        <div className="oa-login-footer">© 2026 宝鑫华盛 · 行政 OA 系统</div>
      </div>
    </ConfigProvider>
  );
}
