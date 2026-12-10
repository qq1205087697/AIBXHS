import { useEffect } from "react";
import { BrowserRouter as Router, Routes, Route, Navigate, Outlet, useLocation } from "react-router-dom";
import { AuthProvider } from "./contexts/AuthContext";
import ProtectedRoute from "./components/ProtectedRoute";
import MainLayout from "./components/Layout/MainLayout";
import ErrorBoundary from "./components/ErrorBoundary";
import Home from "./pages/Home";
import ChatBot from "./pages/ChatBot";
import Dashboard from "./pages/Dashboard";
import InventoryBot from "./pages/InventoryBot";
import BusinessSettings from "./pages/BusinessSettings";
import ReviewBot from "./pages/ReviewBot";
import EmailBot from "./pages/EmailBot";
import DataAlertBot from "./pages/DataAlertBot";
import FinanceBot from "./pages/FinanceBot";
import OrgManagement from "./pages/OrgManagement";
import StoreManagement from "./pages/StoreManagement";
import ProductManagement from "./pages/ProductManagement";
import InboundManagement from './pages/InboundManagement'
import OutboundManagement from './pages/OutboundManagement'
import PurchaseManagement from './pages/PurchaseManagement'
import ReplenishmentManagement from './pages/ReplenishmentManagement'
import OperationLogs from './pages/OperationLogs'
import StockTransferManagement from './pages/StockTransferManagement'
import ShipmentManagement from './pages/ShipmentManagement'
import SupplierManagement from './pages/SupplierManagement'
import SupplierDocuments from './pages/SupplierDocuments'
import WarehouseManagement from './pages/WarehouseManagement'
import BaseTableManagement from './pages/BaseTableManagement'
import DeadStockManagement from './pages/DeadStockManagement'
import TenantManagement from "./pages/TenantManagement";
import PermissionManagement from "./pages/PermissionManagement";
import AllocateShipmentTest from "./pages/Inventory/AllocateShipmentTest";
import ProductSelection from "./pages/ProductSelection";
import ProductDevelopmentBot from "./pages/ProductDevelopmentBot";
import AdminRobot from "./pages/AdminRobot";
import OASystem from "./pages/OASystem";
import ProductDevelopmentCreate from "./pages/ProductDevelopmentCreate";
import AICreationCenter from './pages/AICreationCenter';
import UpscaleCenter from './pages/UpscaleCenter';
import AIImageStudio from './pages/AIImageStudio';
import VideoUploadCenter from './pages/VideoUploadCenter';
import MediaCheckCenter from './pages/MediaCheckCenter';
import ScheduledTasks from './pages/ScheduledTasks';
import GradePool from './pages/GradePool';
import PublishTask from './pages/PublishTask';
import Login from "./pages/Login";
import Register from "./pages/Register";
import { AI_IMAGE_STUDIO_ENABLED } from "./config/featureFlags";
import PermissionRoute from "./components/PermissionRoute";

function AppRoutes() {
  return (
    <Routes>
      <Route path="/login" element={<Login />} />
      <Route path="/register" element={<Register />} />
      <Route
        path="/"
        element={
          <ProtectedRoute>
            <MainLayout>
              <Dashboard />
            </MainLayout>
          </ProtectedRoute>
        }
      />
      <Route
        path="/todo"
        element={
          <ProtectedRoute>
            <MainLayout>
              <Home />
            </MainLayout>
          </ProtectedRoute>
        }
      />
      <Route
        path="/chat"
        element={
          <ProtectedRoute>
            <MainLayout>
              <ChatBot />
            </MainLayout>
          </ProtectedRoute>
        }
      />
      <Route
        path="/dashboard"
        element={
          <ProtectedRoute>
            <MainLayout>
              <Dashboard />
            </MainLayout>
          </ProtectedRoute>
        }
      />
      <Route
        path="/inventory"
        element={
          <ProtectedRoute>
            <MainLayout>
              <InventoryBot />
            </MainLayout>
          </ProtectedRoute>
        }
      />
      {/* 标签管理页已下线（后端 /api/tags/* 逻辑保留）；旧链接回落到库存机器人 */}
      <Route path="/tags" element={<Navigate to="/inventory" replace />} />
      <Route
        path="/grade-pool"
        element={
          <ProtectedRoute>
            <MainLayout>
              <GradePool />
            </MainLayout>
          </ProtectedRoute>
        }
      />
      <Route
        path="/business-settings"
        element={
          <ProtectedRoute>
            <MainLayout>
              <BusinessSettings />
            </MainLayout>
          </ProtectedRoute>
        }
      />
      <Route
        path="/review"
        element={
          <ProtectedRoute>
            <MainLayout>
              <ReviewBot />
            </MainLayout>
          </ProtectedRoute>
        }
      />
      <Route
        path="/email"
        element={
          <ProtectedRoute>
            <MainLayout>
              <EmailBot />
            </MainLayout>
          </ProtectedRoute>
        }
      />
      <Route
        path="/rating-optimization"
        element={
          <ProtectedRoute>
            <MainLayout>
              {/* 页面优化机器人由 KeepAliveHost 常驻缓存渲染，切换路由不卸载 */}
              {null}
            </MainLayout>
          </ProtectedRoute>
        }
      />
      {/* 图片工作台：独立子应用（amazon-image-studio）iframe 内嵌，由 KeepAliveHost 常驻渲染，
          切换页签不卸载，生图/策划的进行中状态不会被重载清掉。
          权限：image_workbench:use（2026-12-09 从 ai_image:use 拆出），无权限直接回首页。 */}
      <Route
        path="/image-workbench"
        element={
          <ProtectedRoute>
            <PermissionRoute code="image_workbench:use">
              <MainLayout>
                {null}
              </MainLayout>
            </PermissionRoute>
          </ProtectedRoute>
        }
      />
      <Route
        path="/data-alert"
        element={
          <ProtectedRoute>
            <MainLayout>
              <DataAlertBot />
            </MainLayout>
          </ProtectedRoute>
        }
      />
      <Route
        path="/finance"
        element={
          <ProtectedRoute>
            <MainLayout>
              <FinanceBot />
            </MainLayout>
          </ProtectedRoute>
        }
      />
      <Route
        path="/org"
        element={
          <ProtectedRoute>
            <MainLayout>
              <OrgManagement />
            </MainLayout>
          </ProtectedRoute>
        }
      />
      <Route
        path="/stores"
        element={
          <ProtectedRoute>
            <MainLayout>
              <StoreManagement />
            </MainLayout>
          </ProtectedRoute>
        }
      />
      <Route
        path="/products"
        element={
          <ProtectedRoute>
            <MainLayout>
              <ProductManagement />
            </MainLayout>
          </ProtectedRoute>
        }
      />
      <Route
        path="/inbound"
        element={
          <ProtectedRoute>
            <MainLayout>
              <InboundManagement />
            </MainLayout>
          </ProtectedRoute>
        }
      />
      <Route
        path="/outbound"
        element={
          <ProtectedRoute>
            <MainLayout>
              <OutboundManagement />
            </MainLayout>
          </ProtectedRoute>
        }
      />
      <Route
        path="/purchase"
        element={
          <ProtectedRoute>
            <MainLayout>
              <PurchaseManagement />
            </MainLayout>
          </ProtectedRoute>
        }
      />
      <Route
        path="/replenishment"
        element={
          <ProtectedRoute>
            <MainLayout>
              <ReplenishmentManagement />
            </MainLayout>
          </ProtectedRoute>
        }
      />
      <Route
        path="/operation-logs"
        element={
          <ProtectedRoute>
            <MainLayout>
              <OperationLogs />
            </MainLayout>
          </ProtectedRoute>
        }
      />
      <Route
        path="/stock-transfer"
        element={
          <ProtectedRoute>
            <MainLayout>
              <StockTransferManagement />
            </MainLayout>
          </ProtectedRoute>
        }
      />
      <Route
        path="/dead-stock"
        element={
          <ProtectedRoute>
            <MainLayout>
              <DeadStockManagement />
            </MainLayout>
          </ProtectedRoute>
        }
      />
      <Route
        path="/shipment"
        element={
          <ProtectedRoute>
            <MainLayout>
              <ShipmentManagement />
            </MainLayout>
          </ProtectedRoute>
        }
      />
      <Route
        path="/suppliers"
        element={
          <ProtectedRoute>
            <MainLayout>
              <SupplierManagement />
            </MainLayout>
          </ProtectedRoute>
        }
      />
      <Route
        path="/supplier-documents"
        element={
          <ProtectedRoute>
            <MainLayout>
              <SupplierDocuments />
            </MainLayout>
          </ProtectedRoute>
        }
      />
      <Route
        path="/warehouses"
        element={
          <ProtectedRoute>
            <MainLayout>
              <WarehouseManagement />
            </MainLayout>
          </ProtectedRoute>
        }
      />
      <Route
        path="/base-table"
        element={
          <ProtectedRoute>
            <MainLayout>
              <BaseTableManagement />
            </MainLayout>
          </ProtectedRoute>
        }
      />
      <Route
        path="/tenants"
        element={
          <ProtectedRoute>
            <MainLayout>
              <TenantManagement />
            </MainLayout>
          </ProtectedRoute>
        }
      />
      <Route
        path="/product-selection"
        element={
          <ProtectedRoute>
            <MainLayout>
              <ProductSelection />
            </MainLayout>
          </ProtectedRoute>
        }
      />
      <Route
        path="/development/new"
        element={
          <ProtectedRoute>
            <MainLayout>
              <ProductDevelopmentCreate />
            </MainLayout>
          </ProtectedRoute>
        }
      />
      <Route
        path="/admin-robot"
        element={
          <ProtectedRoute>
            <MainLayout>
              <AdminRobot />
            </MainLayout>
          </ProtectedRoute>
        }
      />
      <Route
        path="/oa"
        element={
          <ProtectedRoute>
            <OASystem />
          </ProtectedRoute>
        }
      />
      <Route
        path="/development"
        element={
          <ProtectedRoute>
            <MainLayout>
              <ProductDevelopmentBot />
            </MainLayout>
          </ProtectedRoute>
        }
      />
      <Route
        path="/permissions"
        element={
          <ProtectedRoute>
            <MainLayout>
              <PermissionManagement />
            </MainLayout>
          </ProtectedRoute>
        }
      />
      <Route
        path="/inventory/allocate-test"
        element={
          <ProtectedRoute>
            <MainLayout>
              <AllocateShipmentTest />
            </MainLayout>
          </ProtectedRoute>
        }
      />
      <Route
        path="/ai-creation"
        element={
          <ProtectedRoute>
            <MainLayout>
              <AICreationCenter />
            </MainLayout>
          </ProtectedRoute>
        }
      />
      <Route
        path="/upscale-center"
        element={
          <ProtectedRoute>
            <MainLayout>
              <ProtectedRoute permission={["upscale:view", "upscale:approve"]}>
                <UpscaleCenter />
              </ProtectedRoute>
            </MainLayout>
          </ProtectedRoute>
        }
      />
      {/* AI生图（A+套图 / 主副图）已由「图片工作台」替代，入口下线（AI_IMAGE_STUDIO_ENABLED=false）。
          开关为 true 时恢复原「两页共用同一布局实例」的行为；为 false 时下面把老地址重定向到工作台。
          后端 routers/ai_image.py 与 services/ai_image_service.py 未删除，仍在服务媒体任务中心与 AI视频。 */}
      {AI_IMAGE_STUDIO_ENABLED && (
        <Route
          element={
            <ProtectedRoute>
              <MainLayout>
                <Outlet />
              </MainLayout>
            </ProtectedRoute>
          }
        >
          <Route path="/ai-image-aplus" element={<AIImageStudio mode="aplus" />} />
          <Route path="/ai-image-main" element={<AIImageStudio mode="main" />} />
        </Route>
      )}
      {/* 旧路径兼容：书签/探针脚本仍指向 /ai-image */}
      <Route
        path="/ai-image"
        element={<Navigate to={AI_IMAGE_STUDIO_ENABLED ? "/ai-image-aplus" : "/image-workbench"} replace />}
      />
      {!AI_IMAGE_STUDIO_ENABLED && (
        <>
          <Route path="/ai-image-aplus" element={<Navigate to="/image-workbench" replace />} />
          <Route path="/ai-image-main" element={<Navigate to="/image-workbench" replace />} />
        </>
      )}
      <Route
        path="/video-binding-review"
        element={
          <ProtectedRoute>
            <MainLayout>
              {/* 旧路径兼容：待绑定页签已取消，与 /video-upload 渲染同一页面 */}
              <VideoUploadCenter />
            </MainLayout>
          </ProtectedRoute>
        }
      />
      <Route
        path="/video-upload"
        element={
          <ProtectedRoute>
            <MainLayout>
              <VideoUploadCenter />
            </MainLayout>
          </ProtectedRoute>
        }
      />
      <Route
        path="/media-check"
        element={
          <ProtectedRoute>
            <MainLayout>
              <MediaCheckCenter />
            </MainLayout>
          </ProtectedRoute>
        }
      />
      <Route
        path="/scheduled-tasks"
        element={
          <ProtectedRoute>
            <MainLayout>
              <ScheduledTasks />
            </MainLayout>
          </ProtectedRoute>
        }
      />
      <Route
        path="/publish-task"
        element={
          <ProtectedRoute>
            <MainLayout>
              <PublishTask />
            </MainLayout>
          </ProtectedRoute>
        }
      />
    </Routes>
  );
}

/** 根级错误边界：捕获Content之外的渲染错误（如布局本身），路由变化时自动重置 */
function RootErrorBoundary({ children }: { children: React.ReactNode }) {
  const location = useLocation();
  return <ErrorBoundary resetKey={location.pathname}>{children}</ErrorBoundary>;
}

/**
 * 前端版本看门狗：长驻 SPA 在服务端发布新版本后自动刷新。
 * 背景（2026-12-07）：页面开一整天不刷新时，内存里一直是旧 bundle，
 * 即便后端/静态资源已更新，用户也看不到新逻辑。每 60s 比对一次
 * /api/system/frontend-version（index.html 的 mtime 指纹），变化即整页刷新。
 * dev 模式（vite :3000）同样代理 /api → 指纹变化同样自动刷新（仅发布构建时触发）。
 */
function VersionWatchdog() {
  useEffect(() => {
    let base: string | null = null;
    let timer: ReturnType<typeof setInterval> | null = null;
    const check = async () => {
      try {
        const res = await fetch("/api/system/frontend-version", { cache: "no-store" });
        if (!res.ok) return;
        const data = await res.json();
        const ver = data?.version as string | undefined;
        if (!ver) return;
        if (base === null) {
          base = ver;
          return;
        }
        if (ver !== base) {
          base = ver;
          window.location.reload();
        }
      } catch {
        /* 网络抖动忽略，下一轮再试 */
      }
    };
    check();
    timer = setInterval(check, 60_000);
    return () => {
      if (timer) clearInterval(timer);
    };
  }, []);
  return null;
}

function App() {
  return (
    <AuthProvider>
      <VersionWatchdog />
      <Router>
        <RootErrorBoundary>
          <AppRoutes />
        </RootErrorBoundary>
      </Router>
    </AuthProvider>
  );
}

export default App;
