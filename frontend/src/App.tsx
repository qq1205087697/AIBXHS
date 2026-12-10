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
import AdBotPage from "./pages/AdBot";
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
import VideoBindingReview from './pages/VideoBindingReview';
import PublishTask from './pages/PublishTask';
import Login from "./pages/Login";
import Register from "./pages/Register";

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
      {/* AI生图两页共用同一个布局实例：切换 A+套图 ↔ 主副图 时侧边栏/通知不重挂载，
          只换页面内容，配合页面进场动效避免生硬跳变 */}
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
      {/* 旧路径兼容：书签/探针脚本仍指向 /ai-image */}
      <Route path="/ai-image" element={<Navigate to="/ai-image-aplus" replace />} />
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

function App() {
  return (
    <AuthProvider>
      <Router>
        <RootErrorBoundary>
          <AppRoutes />
        </RootErrorBoundary>
      </Router>
    </AuthProvider>
  );
}

export default App;
