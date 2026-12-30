import React, { useState, useEffect, useRef } from "react";
import {
  Layout,
  Menu,
  Button,
  Modal,
  Form,
  Input,
  message,
  Space,
  Tabs,
  Checkbox,
  Tag,
  Typography,
  Empty,
  Tooltip,
  Transfer,
  Dropdown,
  Table,
  Spin,
  Pagination,
} from "antd";
import {
    PlusOutlined,
    DeleteOutlined,
    EditOutlined,
    CopyOutlined,
    UserOutlined,
    KeyOutlined,
    SaveOutlined,
    MoreOutlined,
    UserAddOutlined,
    ShoppingOutlined,
    ArrowDownOutlined,
    ArrowUpOutlined,
    TruckOutlined,
    DatabaseOutlined,
    ShopOutlined,
    TeamOutlined,
    SafetyOutlined,
    FileTextOutlined,
    RobotOutlined,
    SwapOutlined,
    HomeOutlined,
    MailOutlined,
    PlusSquareOutlined,
    StarOutlined,
    TableOutlined,
    ContactsOutlined,
    VideoCameraOutlined,
    AlertOutlined,
    WalletOutlined,
    BookOutlined,
    FileImageOutlined,
    RocketOutlined,
    ProfileOutlined,
    FileSearchOutlined,
    AppstoreOutlined,
    DownOutlined,
    RightOutlined,
    SettingOutlined,
    ReconciliationOutlined,
} from "@ant-design/icons";
import { oaApi, permissionsApi } from "../api";
import { useResponsive } from "../hooks/useResponsive";

const { Sider, Content } = Layout;
const { Title, Text } = Typography;

interface Role {
  id: number;
  name: string;
  code: string;
  description: string;
  is_system: boolean;
  sort_order: number;
  created_at: string;
  user_count: number;
}

interface Permission {
  id: number;
  name: string;
  code: string;
  type: string;
  module: string;
  parent_id: number | null;
  selected: boolean;
}

interface User {
  id: number;
  username: string;
  nickname: string;
  email: string;
  status: string;
  roles?: { id: number; name: string }[];
}

// 历史遗留模块归并：数据库 module 字段保持不变，权限管理页面并入归属模块展示
const MODULE_ALIASES: Record<string, string> = {
  '知识库': '页面优化机器人',
  '平台商品': '产品管理',
};

// 已废弃权限码：业务实际使用 platform:*，旧的 platform_product:* 不再展示
const LEGACY_PERMISSION_CODES = new Set([
  'platform_product:view',
  'platform_product:create',
  'platform_product:edit',
  'platform_product:delete',
]);

// ===== OA 系统功能权限目录（与 OASystem.tsx 的 WIDGET_MODULES / NAV_MODULE_CATALOG 保持一致） =====
const OA_WIDGET_MODULES: { key: string; label: string }[] = [
  { key: "stats", label: "数据统计卡" },
  { key: "todo", label: "待处理事务（汇报提醒）" },
  { key: "sms-verify", label: "验证码提醒" },
  { key: "approve-leave", label: "审批中心·请假" },
  { key: "approve-overtime", label: "审批中心·加班" },
  { key: "approve-reimb", label: "审批中心·报销" },
  { key: "approve-hiring", label: "审批中心·招新" },
  { key: "approve-outing", label: "审批中心·外出" },
  { key: "approve-dinner", label: "审批中心·团建/聚餐" },
  { key: "approve-supply", label: "审批中心·设备领用" },
  { key: "price", label: "社保价目变动提醒" },
  { key: "ss", label: "社保/公积金缴纳期提醒" },
  { key: "hiring-notice", label: "招新通知" },
  { key: "offboard", label: "离职通知卡" },
  { key: "holiday-push", label: "休假推送提醒" },
  { key: "holiday", label: "休假通知（未来四周）" },
  { key: "my-leaves", label: "我的请假单" },
  { key: "publish-task", label: "任务中心" },
];

const OA_NAV_MODULES: { key: string; label: string; group: string }[] = [
  { key: "sub:meeting", label: "会议室预约", group: "行政管理" },
  { key: "sub:recruit", label: "招聘", group: "人事管理" },
  { key: "sub:onboard", label: "入职", group: "人事管理" },
  { key: "sub:social", label: "社保公积金缴纳情况", group: "人事管理" },
  { key: "sub:staff", label: "花名册", group: "人事管理" },
  { key: "sub:profile", label: "个人中心", group: "人事管理" },
  { key: "cat:外出团建", label: "外出团建", group: "行政管理" },
  { key: "cat:公司聚餐", label: "公司聚餐", group: "行政管理" },
  { key: "cat:下午茶", label: "下午茶", group: "行政管理" },
  { key: "cat:客人接待", label: "客人接待", group: "行政管理" },
  { key: "cat:公司耗材申请", label: "设备领用申请", group: "行政管理" },
  { key: "cat:行政资料库", label: "行政资料库", group: "行政管理" },
  { key: "sub:perf-att", label: "考勤绩效", group: "绩效板块" },
  { key: "sub:perf-biz", label: "业绩绩效", group: "绩效板块" },
  { key: "sub:perf-report", label: "汇报", group: "绩效板块" },
  { key: "sub:ap-offboard", label: "离职申请", group: "审批板块" },
  { key: "sub:ap-leave", label: "请假", group: "审批板块" },
  { key: "sub:ap-overtime", label: "加班申请", group: "审批板块" },
  { key: "sub:ap-outing", label: "外出", group: "审批板块" },
  { key: "sub:ap-expense", label: "报销", group: "审批板块" },
  { key: "sub:ap-hiring", label: "主管申请岗位招聘", group: "审批板块" },
  { key: "sub:notif-sms", label: "验证码", group: "通知中心" },
  { key: "sub:notif-call", label: "来电通知", group: "通知中心" },
  { key: "sub:notif-holiday", label: "放假通知", group: "通知中心" },
  { key: "sub:notif-custom", label: "机器人飞书通知中心", group: "通知中心" },
  { key: "sub:notif-task", label: "任务中心", group: "通知中心" },
  { key: "sub:notif-ziniao", label: "紫鸟IP监控", group: "通知中心" },
  { key: "sec:规章制度", label: "规章制度", group: "规章制度" },
  { key: "sec:企业文化建设", label: "企业文化建设", group: "企业文化建设" },
];

const PermissionManagement: React.FC = () => {
  const resp = useResponsive();
  const [roles, setRoles] = useState<Role[]>([]);
  const [selectedRole, setSelectedRole] = useState<Role | null>(null);
  const [loading, setLoading] = useState(false);
  const [rolesLoading, setRolesLoading] = useState(false);
  // 切换角色时的加载态：右侧内容（角色用户 + 功能权限）会整体换数据，
  // 期间用遮罩+进度条挡住旧数据，避免把上一个角色的勾选误认为当前角色。
  const [roleSwitching, setRoleSwitching] = useState(false);
  const [activeTab, setActiveTab] = useState("users");

  // 角色相关状态
  const [roleModalVisible, setRoleModalVisible] = useState(false);
  const [editingRole, setEditingRole] = useState<Role | null>(null);
  const [roleForm] = Form.useForm();
  const [copyRoleVisible, setCopyRoleVisible] = useState(false);
  const [copyingRole, setCopyingRole] = useState<Role | null>(null);
  const [copyForm] = Form.useForm();

  // 权限相关状态
  const [permissions, setPermissions] = useState<Record<string, Permission[]>>({});
  const [selectedPermissions, setSelectedPermissions] = useState<number[]>([]);
  // 功能权限类目：先选类目再显示该类目的权限
  const [activeModule, setActiveModule] = useState<string>("");
  // 权限分组折叠状态（默认全部展开）
  const [collapsedGroups, setCollapsedGroups] = useState<string[]>([]);

  // 用户相关状态
  const [usersLoading, setUsersLoading] = useState(false);
  const [allUsers, setAllUsers] = useState<User[]>([]);
  const [roleUsers, setRoleUsers] = useState<User[]>([]);
  const [selectedUserIds, setSelectedUserIds] = useState<number[]>([]);
  const [selectedRoleUserIds, setSelectedRoleUserIds] = useState<number[]>([]);
  const [showTransferModal, setShowTransferModal] = useState(false);
  const [pagination, setPagination] = useState({ current: 1, pageSize: 10 });

  // 初始化数据
  useEffect(() => {
    fetchRoles();
  }, []);

  // 当选中角色变化时，加载相关数据
  // 三个请求并发，全部结束才收起遮罩；用 alive 标记防止快速连点时
  // 上一个角色的请求先返回、把新角色的加载态提前关掉。
  useEffect(() => {
    if (!selectedRole) {
      setRoleSwitching(false);
      return;
    }
    let alive = true;
    setRoleSwitching(true);
    Promise.all([
      fetchRolePermissions(selectedRole.id),
      fetchRoleUsers(selectedRole.id),
      fetchAllUsers(),
    ]).finally(() => {
      if (alive) setRoleSwitching(false);
    });
    return () => {
      alive = false;
    };
  }, [selectedRole]);

  // ===== OA 系统功能权限设置（只按角色限制；与 OA 工作台「权限设置」同源） =====
  const [oaRoles, setOaRoles] = useState<Role[]>([]);
  const [oaAll, setOaAll] = useState<any[]>([]);
  const [oaWidget, setOaWidget] = useState<string[]>([]);
  const [oaNav, setOaNav] = useState<string[]>([]);
  const [oaTab, setOaTab] = useState("widget");
  const [oaSaving, setOaSaving] = useState(false);

  const oaWidgetKeys = OA_WIDGET_MODULES.map((m) => m.key);
  const oaNavKeys = OA_NAV_MODULES.map((m) => m.key);
  // 管理员/HR 角色默认拥有全部 OA 权限（后端对 admin/administrator/hr 直接放行，不受配置限制）
  const oaAdminLike = ["admin", "administrator", "hr"].includes(String(selectedRole?.code || "").toLowerCase());

  // 按「当前角色」计算真实生效的可见集：全部角色兜底 + 角色专属取并集；无任何配置则为空（OA 不可见）
  const applyOaByRole = (all: any[], roleId: number, adminLike: boolean) => {
    if (adminLike) {
      setOaWidget(oaWidgetKeys);
      setOaNav(oaNavKeys);
      return;
    }
    const hit = new Set<string>();
    for (const x of all) {
      const rid = x.role_id || 0;
      if (rid === 0 || rid === roleId) (x.modules || []).forEach((k: string) => hit.add(k));
    }
    const mods = Array.from(hit);
    setOaWidget(mods.filter((k) => oaWidgetKeys.includes(k)));
    setOaNav(mods.filter((k) => oaNavKeys.includes(k)));
  };

  // 加载 OA 权限配置（用请求序号防止快速切换角色时旧请求覆盖新结果）
  const oaReqSeq = useRef(0);
  const loadOaConfig = async (roleId: number, adminLike: boolean) => {
    const seq = ++oaReqSeq.current;
    try {
      const [rRes, pRes]: any[] = await Promise.all([
        permissionsApi.getRoles().catch(() => null),
        oaApi.getModulePerms().catch(() => null),
      ]);
      if (seq !== oaReqSeq.current) return;
      setOaRoles(
        ((rRes?.data?.data || []) as Role[])
          .slice()
          .sort((a, b) => (a.sort_order ?? 0) - (b.sort_order ?? 0)),
      );
      const all: any[] = pRes?.data?.data?.all || [];
      setOaAll(all);
      applyOaByRole(all, roleId, adminLike);
    } catch {
      /* ignore */
    }
  };

  // 进入「功能权限 → OA系统」分类或切换左侧角色时：按当前角色真实权限重算勾选状态
  useEffect(() => {
    if (activeTab !== "permissions" || activeModule !== "__oa__" || !selectedRole) return;
    loadOaConfig(selectedRole.id, oaAdminLike);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [activeTab, activeModule, selectedRole?.id]);

  const saveOaCombo = async () => {
    if (!selectedRole || oaAdminLike) return;
    setOaSaving(true);
    try {
      await oaApi.saveModulePerms([
        { department_id: 0, role_id: selectedRole.id, modules: [...oaWidget, ...oaNav] },
      ]);
      message.success(`已保存「${selectedRole.name}」的 OA 系统权限`);
      await loadOaConfig(selectedRole.id, false);
    } catch (e: any) {
      message.error(e?.response?.data?.detail || "保存失败");
    } finally {
      setOaSaving(false);
    }
  };

  const oaSummary = oaAll.map((x) => ({
    role: (x.role_id || 0) === 0 ? "全部角色" : (oaRoles.find((rr) => rr.id === x.role_id)?.name || `角色#${x.role_id}`),
    modules: (x.modules || []).map((k: string) =>
      OA_WIDGET_MODULES.find((m) => m.key === k)?.label || OA_NAV_MODULES.find((m) => m.key === k)?.label || k,
    ),
  }));

  // 获取角色列表
  const fetchRoles = async () => {
    setRolesLoading(true);
    try {
      const res = await permissionsApi.getRoles();
      if (res.data.success) {
        setRoles(res.data.data);
        if (res.data.data.length > 0 && !selectedRole) {
          setSelectedRole(res.data.data[0]);
        }
      }
    } catch (error) {
      message.error("获取角色列表失败");
    } finally {
      setRolesLoading(false);
    }
  };

  // 获取角色权限
  const fetchRolePermissions = async (roleId: number) => {
    try {
      const res = await permissionsApi.getRolePermissions(roleId);
      if (res.data.success) {
        // 归并历史遗留模块（知识库→页面优化机器人、平台商品→产品管理），并隐藏废弃权限码
        const merged: Record<string, Permission[]> = {};
        Object.entries(res.data.data as Record<string, Permission[]>).forEach(([module, perms]) => {
          const kept = perms.filter((p) => !LEGACY_PERMISSION_CODES.has(p.code));
          if (kept.length === 0) return;
          const target = MODULE_ALIASES[module] || module;
          merged[target] = [...(merged[target] || []), ...kept];
        });
        setPermissions(merged);
        const selected: number[] = [];
        Object.values(merged).forEach((perms) => {
          perms.forEach((p: Permission) => {
            if (p.selected) {
              selected.push(p.id);
            }
          });
        });
        setSelectedPermissions(selected);
      }
    } catch (error) {
      message.error("获取权限列表失败");
    }
  };

  // 获取角色用户
  const fetchRoleUsers = async (roleId: number) => {
    setUsersLoading(true);
    try {
      const res = await permissionsApi.getRoleUsers(roleId);
      if (res.data.success) {
        setRoleUsers(res.data.data);
        setSelectedUserIds(res.data.data.map((u: User) => u.id));
        setPagination({ current: 1, pageSize: 10 }); // 切换角色时重置分页
      }
    } catch (error) {
      message.error("获取角色用户失败");
    } finally {
      setUsersLoading(false);
    }
  };

  // 获取所有用户
  const fetchAllUsers = async () => {
    try {
      const res = await permissionsApi.getAllUsers();
      if (res.data.success) {
        setAllUsers(res.data.data);
      }
    } catch (error) {
      message.error("获取用户列表失败");
    }
  };

  // 创建角色
  const handleCreateRole = () => {
    setEditingRole(null);
    roleForm.resetFields();
    setRoleModalVisible(true);
  };

  // 编辑角色
  const handleEditRole = (role: Role) => {
    setEditingRole(role);
    roleForm.setFieldsValue({
      name: role.name,
      code: role.code,
      description: role.description,
    });
    setRoleModalVisible(true);
  };

  // 保存角色
  const handleSaveRole = async () => {
    try {
      const values = await roleForm.validateFields();
      if (editingRole) {
        await permissionsApi.updateRole(editingRole.id, values);
        message.success("角色更新成功");
      } else {
        await permissionsApi.createRole(values);
        message.success("角色创建成功");
      }
      setRoleModalVisible(false);
      fetchRoles();
    } catch (error: any) {
      message.error(error.response?.data?.detail || "保存失败");
    }
  };

  // 复制角色（复制权限，不复制用户）
  const handleCopyRole = (role: Role) => {
    setCopyingRole(role);
    copyForm.setFieldsValue({
      name: `${role.name}-副本`,
      code: `${role.code}_copy`,
      description: role.description,
    });
    setCopyRoleVisible(true);
  };

  // 保存复制的角色
  const handleSaveCopyRole = async () => {
    if (!copyingRole) return;
    setLoading(true);
    try {
      const values = await copyForm.validateFields();
      await permissionsApi.copyRole(copyingRole.id, values);
      message.success("角色复制成功");
      setCopyRoleVisible(false);
      fetchRoles();
    } catch (error: any) {
      if (error.errorFields) return;
      message.error(error.response?.data?.detail || "复制失败");
    } finally {
      setLoading(false);
    }
  };

  // 删除角色
  const handleDeleteRole = (role: Role) => {
    Modal.confirm({
      title: "删除角色",
      content: `确定要删除角色"${role.name}"吗？`,
      onOk: async () => {
        try {
          await permissionsApi.deleteRole(role.id);
          message.success("角色删除成功");
          if (selectedRole?.id === role.id) {
            setSelectedRole(null);
          }
          fetchRoles();
        } catch (error: any) {
          message.error(error.response?.data?.detail || "删除失败");
        }
      },
    });
  };

  // 保存权限
  const handleSavePermissions = async () => {
    if (!selectedRole) return;
    setLoading(true);
    try {
      await permissionsApi.updateRolePermissions(selectedRole.id, selectedPermissions);
      message.success("权限保存成功");
      fetchRolePermissions(selectedRole.id);
    } catch (error: any) {
      message.error(error.response?.data?.detail || "保存权限失败");
    } finally {
      setLoading(false);
    }
  };

  // 保存用户
  const handleSaveUsers = async () => {
    if (!selectedRole) return;
    setLoading(true);
    try {
      await permissionsApi.updateRoleUsers(selectedRole.id, selectedUserIds);
      message.success("用户保存成功");
      fetchRoleUsers(selectedRole.id);
      fetchRoles();
    } catch (error: any) {
      message.error(error.response?.data?.detail || "保存用户失败");
    } finally {
      setLoading(false);
    }
  };

  // 移除单个用户
  const handleRemoveUser = async (userId: number) => {
    if (!selectedRole) return;
    const newUserIds = roleUsers.filter(u => u.id !== userId).map(u => u.id);
    setLoading(true);
    try {
      await permissionsApi.updateRoleUsers(selectedRole.id, newUserIds);
      message.success("移除成功");
      fetchRoleUsers(selectedRole.id);
      fetchRoles();
    } catch (error: any) {
      message.error(error.response?.data?.detail || "移除失败");
    } finally {
      setLoading(false);
    }
  };

  // 批量移除用户
  const handleBatchRemoveUsers = async () => {
    if (!selectedRole || selectedRoleUserIds.length === 0) return;
    const newUserIds = roleUsers.filter(u => !selectedRoleUserIds.includes(u.id)).map(u => u.id);
    setLoading(true);
    try {
      await permissionsApi.updateRoleUsers(selectedRole.id, newUserIds);
      message.success("批量移除成功");
      setSelectedRoleUserIds([]);
      fetchRoleUsers(selectedRole.id);
      fetchRoles();
    } catch (error: any) {
      message.error(error.response?.data?.detail || "批量移除失败");
    } finally {
      setLoading(false);
    }
  };

  // 全选/取消全选权限
  const handleSelectAllModulePermissions = (moduleName: string, checked: boolean) => {
    const modulePermissions = permissions[moduleName] || [];
    let newSelected = [...selectedPermissions];
    if (checked) {
      modulePermissions.forEach((p) => {
        if (!newSelected.includes(p.id)) {
          newSelected.push(p.id);
        }
      });
    } else {
      const moduleIds = modulePermissions.map((p) => p.id);
      newSelected = newSelected.filter((id) => !moduleIds.includes(id));
    }
    setSelectedPermissions(newSelected);
  };

  // 检查模块是否全选
  const isModuleAllSelected = (moduleName: string) => {
    const modulePermissions = permissions[moduleName] || [];
    if (modulePermissions.length === 0) return false;
    return modulePermissions.every((p) => selectedPermissions.includes(p.id));
  };

  // 检查模块是否部分选中
  const isModuleIndeterminate = (moduleName: string) => {
    const modulePermissions = permissions[moduleName] || [];
    const selectedCount = modulePermissions.filter((p) => selectedPermissions.includes(p.id)).length;
    return selectedCount > 0 && selectedCount < modulePermissions.length;
  };

  // 模块配置 - 定义每个模块的图标和颜色
    const moduleConfig: Record<string, { icon: React.ReactNode; color: string }> = {
        '产品管理': { icon: <ShoppingOutlined />, color: '#722ed1' },
        '入库管理': { icon: <ArrowDownOutlined />, color: '#52c41a' },
        '出库管理': { icon: <ArrowUpOutlined />, color: '#fa541c' },
        '采购管理': { icon: <TruckOutlined />, color: '#fa8c16' },
        '挪货管理': { icon: <SwapOutlined />, color: '#eb2f96' },
        '仓库管理': { icon: <HomeOutlined />, color: '#fa8c16' },
        '库存管理': { icon: <DatabaseOutlined />, color: '#13c2c2' },
        '店铺管理': { icon: <ShopOutlined />, color: '#2f54eb' },
        '组织管理': { icon: <TeamOutlined />, color: '#eb2f96' },
        '权限管理': { icon: <SafetyOutlined />, color: '#f5222d' },
        '系统管理': { icon: <FileTextOutlined />, color: '#595959' },
        'AI聊天助手': { icon: <RobotOutlined />, color: '#1677ff' },
        '库存机器人': { icon: <DatabaseOutlined />, color: '#13c2c2' },
        '差评机器人': { icon: <RobotOutlined />, color: '#fa8c16' },
        '邮件机器人': { icon: <MailOutlined />, color: '#1890ff' },
        '页面优化机器人': { icon: <StarOutlined />, color: '#faad14' },
        'Listing生成机器人': { icon: <FileTextOutlined />, color: '#52c41a' },
        '补货管理': { icon: <PlusSquareOutlined />, color: '#7c3aed' },
        '发货管理': { icon: <ShopOutlined />, color: '#1890ff' },
        '选品管理': { icon: <StarOutlined />, color: '#eb2f96' },
        '底表管理': { icon: <TableOutlined />, color: '#13c2c2' },
        '供应商管理': { icon: <ContactsOutlined />, color: '#fa8c16' },
        '供应商资料': { icon: <FileTextOutlined />, color: '#fa8c16' },
        '媒体创作中心': { icon: <VideoCameraOutlined />, color: '#722ed1' },
        'AI视频': { icon: <VideoCameraOutlined />, color: '#722ed1' },
        '图片工作台': { icon: <FileImageOutlined />, color: '#722ed1' },
        '高清处理': { icon: <RocketOutlined />, color: '#fa8c16' },
        '媒体任务中心': { icon: <ProfileOutlined />, color: '#1677ff' },
        '媒体检测中心': { icon: <FileSearchOutlined />, color: '#52c41a' },
        '开发机器人': { icon: <RobotOutlined />, color: '#1677ff' },
        '数据驾驶舱': { icon: <AlertOutlined />, color: '#fa541c' },
        '知识库': { icon: <BookOutlined />, color: '#13c2c2' },
        '财务机器人': { icon: <WalletOutlined />, color: '#fa8c16' },
        '盘点管理': { icon: <ReconciliationOutlined />, color: '#13c2c2' },
    };

  // 一级分组：按业务菜单把页面级模块收纳起来，组内顺序即展示顺序
  const moduleGroups: {
    key: string;
    label: string;
    icon: React.ReactNode;
    color: string;
    modules: string[];
  }[] = [
    {
      key: 'inventory',
      label: '进销存',
      icon: <DatabaseOutlined />,
      color: '#52c41a',
      modules: [
        '产品管理', '补货管理', '采购管理', '入库管理', '出库管理',
        '挪货管理', '仓库管理', '库存管理', '盘点管理', '呆滞库存', '发货管理',
        '供应商管理', '供应商资料', '底表管理',
      ],
    },
    {
      key: 'robot',
      label: '机器人',
      icon: <RobotOutlined />,
      color: '#1677ff',
      modules: ['库存机器人', '差评机器人', '邮件机器人', '页面优化机器人', 'Listing生成机器人', '选品管理', '开发机器人', '财务机器人'],
    },
    {
      key: 'media',
      label: '媒体创作中心',
      icon: <VideoCameraOutlined />,
      color: '#722ed1',
      modules: ['媒体创作中心', 'AI视频', '图片工作台', '高清处理', '媒体任务中心', '媒体检测中心'],
    },
    {
      key: 'system',
      label: '系统设置',
      icon: <SettingOutlined />,
      color: '#f5222d',
      modules: ['组织管理', '权限管理', '系统管理', '店铺管理'],
    },
  ];

  // 功能权限类目列表 = 权限数据中出现的全部模块（moduleConfig 提供图标配色，未配置的用后备样式）
  const allModuleNames = [
    ...Object.keys(moduleConfig).filter((m) => (permissions[m] || []).length > 0),
    ...Object.keys(permissions).filter((m) => (permissions[m] || []).length > 0 && !moduleConfig[m]),
  ];

  // 按分组收纳实际存在的模块；未覆盖的模块统一收进「其他」
  const groupedModules = (() => {
    const groups = moduleGroups
      .map((g) => ({
        ...g,
        modules: g.modules.filter((m) => (permissions[m] || []).length > 0),
      }))
      .filter((g) => g.modules.length > 0);
    const assigned = new Set(groups.flatMap((g) => g.modules));
    const rest = allModuleNames.filter((m) => !assigned.has(m));
    if (rest.length > 0) {
      groups.push({ key: 'other', label: '其他', icon: <AppstoreOutlined />, color: '#8c8c8c', modules: rest });
    }
    return groups;
  })();
  // 当前生效类目：未选过或所选类目已无权限时，回落到第一个类目
  const oaActive = activeModule === "__oa__";
  const oaGroupCollapsed = collapsedGroups.includes("__oa__");
  const effectiveModule = oaActive
    ? ""
    : (activeModule && allModuleNames.includes(activeModule) ? activeModule : allModuleNames[0]);

  // 计算权限总数
  const totalPermissionsCount = Object.values(permissions).reduce(
    (sum, perms) => sum + perms.length, 0
  );

  // 角色菜单项
  const roleMenuItems = roles.map((role) => ({
    key: role.id.toString(),
    label: (
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', width: '100%', paddingRight: '8px' }}>
        <div style={{ display: 'flex', alignItems: 'center', gap: '8px', flex: 1, minWidth: 0 }}>
          <span style={{ whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }}>{role.name}</span>
        </div>
        <Dropdown
          menu={{
            items: [
              {
                key: 'edit',
                label: '编辑',
                icon: <EditOutlined />,
                disabled: role.code === 'admin',
                onClick: (e) => {
                  e.domEvent.stopPropagation();
                  handleEditRole(role);
                }
              },
              {
                key: 'copy',
                label: '复制',
                icon: <CopyOutlined />,
                onClick: (e) => {
                  e.domEvent.stopPropagation();
                  handleCopyRole(role);
                }
              },
              {
                key: 'delete',
                label: '删除',
                icon: <DeleteOutlined />,
                style: { color: '#ff4d4f' },
                disabled: role.code === 'admin' || role.user_count > 0,
                onClick: (e) => {
                  e.domEvent.stopPropagation();
                  handleDeleteRole(role);
                }
              }
            ]
          }}
          trigger={['click']}
          placement="bottomRight"
        >
          <Button 
            type="text" 
            size="small" 
            icon={<MoreOutlined />}
            onClick={(e) => e.stopPropagation()}
            style={{ flexShrink: 0 }}
          />
        </Dropdown>
      </div>
    ),
  }));

  const noRolePlaceholder = (
    <div style={{ height: 360, display: 'flex', alignItems: 'center', justifyContent: 'center' }}>
      <Empty description="请先在左侧选择角色" image={Empty.PRESENTED_IMAGE_SIMPLE} />
    </div>
  );

  return (
    <Layout style={{ height: "100%", background: "#fff" }}>
      {/* 左侧角色列表 */}
      <Sider width={260} theme="light" style={{ borderRight: "1px solid #f0f0f0" }}>
        <div style={{ padding: '16px', borderBottom: '1px solid #f0f0f0', display: 'flex', alignItems: 'center', gap: '12px', flexWrap: 'wrap' }}>
          <Title level={3} style={{ margin: 0, whiteSpace: 'nowrap' }}>角色</Title>
          <div style={{ flex: 1 }}></div>
          <Space>
            <Tooltip title="补充新权限">
              <Button 
                type="text" 
                icon={<SafetyOutlined />} 
                onClick={async () => {
                  try {
                    const res = await permissionsApi.addMissingPermissions()
                    if (res.data.success) {
                      message.success(res.data.message)
                      fetchRoles()
                      if (selectedRole) {
                        fetchRolePermissions(selectedRole.id)
                      }
                    }
                  } catch {
                    message.error('补充权限失败')
                  }
                }}
              />
            </Tooltip>
            <Tooltip title="新增角色">
              <Button type="text" icon={<PlusOutlined />} onClick={handleCreateRole} />
            </Tooltip>
          </Space>
        </div>
        <div className="p-2">
          <Input.Search placeholder="搜索角色" allowClear style={{ marginBottom: 16 }} />
          {rolesLoading ? (
            <div style={{ textAlign: 'center', padding: 20 }}><Spin /></div>
          ) : (
            <Menu
              mode="inline"
              selectedKeys={selectedRole ? [selectedRole.id.toString()] : []}
              onSelect={({ key }) => {
                const role = roles.find((r) => r.id === parseInt(key));
                if (role) setSelectedRole(role);
              }}
              items={roleMenuItems}
            />
          )}
        </div>
      </Sider>

      {/* 右侧内容区 */}
      <Content className="p-0" style={{ position: 'relative' }}>
        {selectedRole && roleSwitching && (
          <div className="perm-role-switch-mask">
            <div className="perm-role-switch-bar" />
            <Spin size="large" />
            <div className="perm-role-switch-text">
              正在加载「{selectedRole.name}」的角色数据…
            </div>
          </div>
        )}
        <div style={{ height: '100%' }}>
            <Tabs
              activeKey={activeTab}
              onChange={setActiveTab}
              style={{ paddingLeft: '40px' }}
              items={[
                {
                  key: "users",
                  label: (
                    <span>
                      <UserOutlined />
                      角色用户
                    </span>
                  ),
                  children: selectedRole ? (
                    <div style={{ padding: '24px', height: 'calc(100% - 64px)', display: 'flex', flexDirection: 'column' }}>
                      <div style={{ marginBottom: '16px', display: 'flex', gap: '8px', flexWrap: 'wrap' }}>
                        <Button
                          type="primary"
                          icon={<UserAddOutlined />}
                          onClick={() => {
                            setSelectedUserIds(roleUsers.map(u => u.id));
                            setShowTransferModal(true);
                          }}
                        >
                          添加用户
                        </Button>
                        {selectedRoleUserIds.length > 0 && (
                          <Button
                            danger
                            icon={<DeleteOutlined />}
                            onClick={() => {
                              Modal.confirm({
                                title: '批量移除用户',
                                content: `确定要移除选中的 ${selectedRoleUserIds.length} 个用户吗？`,
                                onOk: handleBatchRemoveUsers,
                              });
                            }}
                            loading={loading}
                          >
                            批量移除 ({selectedRoleUserIds.length})
                          </Button>
                        )}
                      </div>
                      <div style={{ flex: 1, display: 'flex', flexDirection: 'column', overflow: 'hidden' }}>
                        <Table
                          dataSource={roleUsers.slice((pagination.current - 1) * pagination.pageSize, pagination.current * pagination.pageSize)}
                          loading={usersLoading}
                          rowKey="id"
                          scroll={{ x: 'max-content' }}
                          pagination={false}
                          rowSelection={{
                            selectedRowKeys: selectedRoleUserIds,
                            onChange: (keys) => setSelectedRoleUserIds(keys as number[]),
                          }}
                          columns={[
                            {
                              title: '用户名',
                              dataIndex: 'username',
                              key: 'username',
                            },
                            {
                              title: '姓名',
                              dataIndex: 'nickname',
                              key: 'nickname',
                            },
                            {
                              title: '邮箱',
                              dataIndex: 'email',
                              key: 'email',
                            },
                            {
                              title: '操作',
                              key: 'action',
                              render: (_, record) => (
                                <Button
                                  type="text"
                                  danger
                                  size="small"
                                  icon={<DeleteOutlined />}
                                  onClick={() => {
                                    Modal.confirm({
                                      title: '移除用户',
                                      content: `确定要将用户"${record.nickname || record.username}"从当前角色中移除吗？`,
                                      onOk: () => handleRemoveUser(record.id),
                                    });
                                  }}
                                >
                                  移除
                                </Button>
                              ),
                              width: 100,
                            },
                          ]}
                        />
                      </div>
                      <div style={{ display: 'flex', justifyContent: 'flex-end', paddingTop: 16 }}>
                        <Pagination
                          current={pagination.current}
                          pageSize={pagination.pageSize}
                          total={roleUsers.length}
                          pageSizeOptions={['10', '20', '50', '100']}
                          showSizeChanger
                          showQuickJumper
                          showTotal={(total) => `共 ${total} 个用户`}
                          onChange={(page, size) => {
                            setPagination({ current: page, pageSize: size || 10 });
                            setSelectedRoleUserIds([]); // 切换页码时清空选中
                          }}
                        />
                      </div>
                    </div>
                  ) : noRolePlaceholder,
                },
                {
                  key: "permissions",
                  label: (
                    <span>
                      <KeyOutlined />
                      功能权限
                    </span>
                  ),
                  children: selectedRole ? (
                    <div style={{ padding: '24px', height: 'calc(100vh - 200px)', overflowY: 'auto' }}>
                      <div style={{ marginBottom: 20, display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 12 }}>
                        <div style={{ display: 'flex', alignItems: 'center', gap: 12 }}>
                          <span style={{ fontSize: 14, color: '#666' }}>
                            已选 <strong style={{ color: '#1890ff' }}>{selectedPermissions.length}</strong> / {totalPermissionsCount} 项权限
                          </span>
                          <Button size="small" onClick={() => setSelectedPermissions([])}>取消全选</Button>
                          <Button size="small" onClick={() => {
                            const allIds: number[] = [];
                            Object.values(permissions).forEach(perms => perms.forEach(p => allIds.push(p.id)));
                            setSelectedPermissions(allIds);
                          }}>全选</Button>
                        </div>
                        <Button
                          type="primary"
                          icon={<SaveOutlined />}
                          onClick={handleSavePermissions}
                          loading={loading}
                        >
                          保存权限
                        </Button>
                      </div>
                      {/* 左侧类目列表 + 右侧权限表格 */}
                      <div style={{ display: 'flex', border: '1px solid #e8e8e8', borderRadius: 8, overflow: 'hidden' }}>
                        {/* 类目侧栏：一级业务分组 + 二级页面模块 */}
                        <div style={{ width: 200, flexShrink: 0, background: '#fafafa', borderRight: '1px solid #f0f0f0', overflowY: 'auto', maxHeight: 'calc(100vh - 300px)' }}>
                          {groupedModules.map((group, groupIndex) => {
                            const collapsed = collapsedGroups.includes(group.key);
                            const groupPerms = group.modules.flatMap((m) => permissions[m] || []);
                            const groupSelCount = groupPerms.filter((p) => selectedPermissions.includes(p.id)).length;
                            return (
                              <div key={group.key}>
                                {/* 一级分组头：点击展开/收起 */}
                                <div
                                  onClick={() =>
                                    setCollapsedGroups((prev) =>
                                      prev.includes(group.key)
                                        ? prev.filter((k) => k !== group.key)
                                        : [...prev, group.key],
                                    )
                                  }
                                  style={{
                                    padding: '9px 12px',
                                    cursor: 'pointer',
                                    display: 'flex',
                                    alignItems: 'center',
                                    gap: 8,
                                    background: '#f5f5f5',
                                    borderTop: groupIndex === 0 ? 'none' : '1px solid #f0f0f0',
                                    fontWeight: 600,
                                    color: 'rgba(0,0,0,0.78)',
                                    userSelect: 'none',
                                  }}
                                >
                                  <span style={{ color: group.color, display: 'flex' }}>{group.icon}</span>
                                  <span style={{ flex: 1, whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }}>{group.label}</span>
                                  <span style={{ fontSize: 12, color: '#999', fontWeight: 400 }}>
                                    {groupSelCount}/{groupPerms.length}
                                  </span>
                                  {collapsed
                                    ? <RightOutlined style={{ fontSize: 10, color: '#999' }} />
                                    : <DownOutlined style={{ fontSize: 10, color: '#999' }} />}
                                </div>
                                {/* 二级页面模块 */}
                                {!collapsed && group.modules.map((moduleName) => {
                                  const cfg = moduleConfig[moduleName] || { icon: <AppstoreOutlined />, color: '#1677ff' };
                                  const perms = permissions[moduleName] || [];
                                  const selCount = perms.filter(p => selectedPermissions.includes(p.id)).length;
                                  const active = moduleName === effectiveModule;
                                  return (
                                    <div
                                      key={moduleName}
                                      onClick={() => setActiveModule(moduleName)}
                                      style={{
                                        padding: '9px 12px 9px 28px',
                                        cursor: 'pointer',
                                        display: 'flex',
                                        alignItems: 'center',
                                        justifyContent: 'space-between',
                                        gap: 8,
                                        background: active ? '#e6f4ff' : 'transparent',
                                        borderLeft: active ? '3px solid #1677ff' : '3px solid transparent',
                                        color: active ? '#1677ff' : 'rgba(0,0,0,0.78)',
                                        fontWeight: active ? 600 : 400,
                                        transition: 'background 0.2s',
                                      }}
                                      onMouseEnter={(e) => { if (!active) (e.currentTarget as HTMLElement).style.background = '#f0f0f0'; }}
                                      onMouseLeave={(e) => { if (moduleName !== effectiveModule) (e.currentTarget as HTMLElement).style.background = 'transparent'; }}
                                    >
                                      <span style={{ display: 'flex', alignItems: 'center', gap: 8, overflow: 'hidden' }}>
                                        <span style={{ color: active ? '#1677ff' : (cfg as any).color, display: 'flex' }}>{cfg.icon}</span>
                                        <span style={{ whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }}>{moduleName}</span>
                                      </span>
                                      <span style={{ fontSize: 12, color: active ? '#1677ff' : '#999', flexShrink: 0 }}>
                                        {selCount}/{perms.length}
                                      </span>
                                    </div>
                                  );
                                })}
                              </div>
                            );
                          })}
                          {/* OA系统：功能权限下的二级分组（与业务分组一致的折叠/缩进交互） */}
                          <div>
                            <div
                              onClick={() =>
                                setCollapsedGroups((prev) =>
                                  prev.includes("__oa__")
                                    ? prev.filter((k) => k !== "__oa__")
                                    : [...prev, "__oa__"],
                                )
                              }
                              style={{
                                padding: '9px 12px',
                                cursor: 'pointer',
                                display: 'flex',
                                alignItems: 'center',
                                gap: 8,
                                background: '#f5f5f5',
                                fontWeight: 600,
                                color: 'rgba(0,0,0,0.78)',
                                userSelect: 'none',
                              }}
                            >
                              <span style={{ color: '#1677ff', display: 'flex' }}><SettingOutlined /></span>
                              <span style={{ flex: 1, whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }}>OA系统</span>
                              <span style={{ fontSize: 12, color: '#999', fontWeight: 400 }}>
                                {oaWidget.length + oaNav.length}/{OA_WIDGET_MODULES.length + OA_NAV_MODULES.length}
                              </span>
                              {oaGroupCollapsed
                                ? <RightOutlined style={{ fontSize: 10, color: '#999' }} />
                                : <DownOutlined style={{ fontSize: 10, color: '#999' }} />}
                            </div>
                            {!oaGroupCollapsed && ([
                              { key: "widget", label: "工作台模块", icon: <AppstoreOutlined />, count: `${oaWidget.length}/${OA_WIDGET_MODULES.length}` },
                              { key: "nav", label: "功能板块", icon: <ProfileOutlined />, count: `${oaNav.length}/${OA_NAV_MODULES.length}` },
                              { key: "summary", label: "角色权限汇总", icon: <TeamOutlined />, count: `${oaSummary.length}` },
                            ] as { key: string; label: string; icon: React.ReactNode; count: string }[]).map((sub) => {
                              const active = oaActive && oaTab === sub.key;
                              return (
                                <div
                                  key={sub.key}
                                  onClick={() => {
                                    setActiveModule("__oa__");
                                    setOaTab(sub.key);
                                  }}
                                  style={{
                                    padding: '9px 12px 9px 28px',
                                    cursor: 'pointer',
                                    display: 'flex',
                                    alignItems: 'center',
                                    justifyContent: 'space-between',
                                    gap: 8,
                                    background: active ? '#e6f4ff' : 'transparent',
                                    borderLeft: active ? '3px solid #1677ff' : '3px solid transparent',
                                    color: active ? '#1677ff' : 'rgba(0,0,0,0.78)',
                                    fontWeight: active ? 600 : 400,
                                    transition: 'background 0.2s',
                                  }}
                                  onMouseEnter={(e) => { if (!active) (e.currentTarget as HTMLElement).style.background = '#f0f0f0'; }}
                                  onMouseLeave={(e) => { if (!active) (e.currentTarget as HTMLElement).style.background = 'transparent'; }}
                                >
                                  <span style={{ display: 'flex', alignItems: 'center', gap: 8, overflow: 'hidden' }}>
                                    <span style={{ color: active ? '#1677ff' : '#8c8c8c', display: 'flex' }}>{sub.icon}</span>
                                    <span style={{ whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }}>{sub.label}</span>
                                  </span>
                                  <span style={{ fontSize: 12, color: active ? '#1677ff' : '#999', flexShrink: 0 }}>
                                    {sub.count}
                                  </span>
                                </div>
                              );
                            })}
                          </div>
                        </div>
                        {/* 当前类目权限表格 / OA 权限配置 */}
                        <div style={{ flex: 1, minWidth: 0, overflowY: 'auto' }}>
                          {oaActive ? (
                            <div style={{ padding: '16px 20px' }}>
                              <div style={{ marginBottom: 14, display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 12 }}>
                                <Space wrap>
                                  <span style={{ fontSize: 14, fontWeight: 600 }}>OA系统 · {oaTab === "widget" ? "工作台模块" : oaTab === "nav" ? "功能板块" : "角色权限汇总"}</span>
                                  <span style={{ fontSize: 12, color: '#8c8c8c' }}>当前角色：</span>
                                  <Tag color="blue">{selectedRole.name}（{selectedRole.code}）</Tag>
                                  {oaAdminLike && <Tag color="green">管理员 / HR 默认拥有全部 OA 权限</Tag>}
                                </Space>
                                <Button
                                  type="primary"
                                  icon={<SaveOutlined />}
                                  loading={oaSaving}
                                  disabled={oaAdminLike}
                                  onClick={saveOaCombo}
                                >
                                  保存 OA 权限
                                </Button>
                              </div>
                              {!oaAdminLike && (
                                <div style={{ marginBottom: 14, fontSize: 12, color: '#8c8c8c' }}>
                                  OA 系统权限只按角色限制：仅可查看勾选的工作台模块与功能板块，<b>未勾选的板块在导航中隐藏且无法进入</b>；
                                  未配置任何权限的角色在 OA 中看不到任何内容（勾选全部为空）；已按「{selectedRole.name}」的真实权限回显勾选（共 {oaWidget.length + oaNav.length} 项）。
                                </div>
                              )}
                              {oaTab === "widget" && (
                                <Checkbox.Group
                                  value={oaWidget}
                                  disabled={oaAdminLike}
                                  onChange={(v) => setOaWidget(v as string[])}
                                  style={{ display: 'grid', gridTemplateColumns: '1fr 1fr 1fr', gap: 8, paddingTop: 6 }}
                                  options={OA_WIDGET_MODULES.map((m) => ({ label: m.label, value: m.key }))}
                                />
                              )}
                              {oaTab === "nav" && (
                                <Checkbox.Group
                                  value={oaNav}
                                  disabled={oaAdminLike}
                                  onChange={(v) => setOaNav(v as string[])}
                                  style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: '10px 16px', paddingTop: 6 }}
                                  options={OA_NAV_MODULES.map((m) => ({ label: `${m.group} · ${m.label}`, value: m.key }))}
                                />
                              )}
                              {oaTab === "summary" && (
                                <div style={{ paddingTop: 6 }}>
                                  {oaSummary.length === 0 && (
                                    <Text type="secondary" style={{ fontSize: 12 }}>暂无 OA 角色权限配置（未配置的角色在 OA 中不可见任何内容）</Text>
                                  )}
                                  {oaSummary.map((s, i) => (
                                    <div key={i} style={{ padding: '6px 0', borderBottom: '1px dashed #f0f0f0', fontSize: 12 }}>
                                      <Space size={6} wrap>
                                        <Tag color="geekblue">{s.role}</Tag>
                                        <Text type="secondary">可见 {s.modules.length} 项：</Text>
                                        <Text style={{ fontSize: 12 }}>{s.modules.join("、") || "（空 = 该角色在 OA 中不可见任何内容）"}</Text>
                                      </Space>
                                    </div>
                                  ))}
                                </div>
                              )}
                            </div>
                          ) : effectiveModule && (() => {
                            const config = moduleConfig[effectiveModule] || { icon: <AppstoreOutlined />, color: '#1677ff' };
                            const modulePerms = permissions[effectiveModule] || [];
                            const allSelected = isModuleAllSelected(effectiveModule);
                            const indeterminate = isModuleIndeterminate(effectiveModule);
                            const selectedCount = modulePerms.filter(p => selectedPermissions.includes(p.id)).length;
                            return (
                              <Table
                                size="middle"
                                rowKey="id"
                                dataSource={modulePerms}
                                pagination={false}
                                scroll={{ y: 'calc(100vh - 360px)' }}
                                columns={[
                                  {
                                    title: (
                                      <div style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
                                        <Checkbox
                                          checked={allSelected}
                                          indeterminate={indeterminate}
                                          onChange={(e) => handleSelectAllModulePermissions(effectiveModule, e.target.checked)}
                                        />
                                        <span style={{ color: config.color, fontSize: 16 }}>{config.icon}</span>
                                        <span style={{ fontWeight: 600 }}>{effectiveModule}</span>
                                        <span style={{ fontSize: 12, color: '#999' }}>{selectedCount}/{modulePerms.length}</span>
                                      </div>
                                    ),
                                    dataIndex: 'name',
                                    render: (name: string, perm: Permission) => (
                                      <div style={{ display: 'flex', alignItems: 'center', gap: 12 }}>
                                        <Checkbox
                                          checked={selectedPermissions.includes(perm.id)}
                                          onChange={(e) => {
                                            if (e.target.checked) {
                                              setSelectedPermissions(prev => [...prev, perm.id]);
                                            } else {
                                              setSelectedPermissions(prev => prev.filter(id => id !== perm.id));
                                            }
                                          }}
                                        />
                                        <span>{name}</span>
                                      </div>
                                    ),
                                  },
                                ]}
                              />
                            );
                          })()}
                        </div>
                      </div>
                    </div>
                  ) : noRolePlaceholder,
                },
              ]}
            />
          </div>
      </Content>

      {/* 角色编辑弹窗 */}
      <Modal
        title={editingRole ? "编辑角色" : "新增角色"}
        open={roleModalVisible}
        onOk={handleSaveRole}
        onCancel={() => setRoleModalVisible(false)}
        okText="确定"
        cancelText="取消"
        confirmLoading={loading}
        width={resp.isMobile ? '95vw' : 520}
      >
        <Form form={roleForm} layout="vertical">
          <Form.Item
            name="name"
            label="角色名称"
            rules={[{ required: true, message: "请输入角色名称" }]}
          >
            <Input placeholder="请输入角色名称" disabled={editingRole?.code === 'admin'} />
          </Form.Item>
          <Form.Item
            name="code"
            label="角色编码"
            rules={[{ required: true, message: "请输入角色编码" }]}
          >
            <Input placeholder="请输入角色编码" disabled={!!editingRole} />
          </Form.Item>
          <Form.Item
            name="description"
            label="角色描述"
          >
            <Input.TextArea rows={3} placeholder="请输入角色描述" disabled={editingRole?.code === 'admin'} />
          </Form.Item>
        </Form>
      </Modal>

      {/* 复制角色弹窗 */}
      <Modal
        title={copyingRole ? `复制角色：${copyingRole.name}` : "复制角色"}
        open={copyRoleVisible}
        onOk={handleSaveCopyRole}
        onCancel={() => setCopyRoleVisible(false)}
        okText="确定"
        cancelText="取消"
        confirmLoading={loading}
        width={resp.isMobile ? '95vw' : 520}
      >
        <Form form={copyForm} layout="vertical">
          <Form.Item
            name="name"
            label="新角色名称"
            rules={[{ required: true, message: "请输入新角色名称" }]}
          >
            <Input placeholder="请输入新角色名称" />
          </Form.Item>
          <Form.Item
            name="code"
            label="新角色编码"
            rules={[{ required: true, message: "请输入新角色编码" }]}
          >
            <Input placeholder="请输入新角色编码" />
          </Form.Item>
          <Form.Item
            name="description"
            label="角色描述"
          >
            <Input.TextArea rows={3} placeholder="请输入角色描述" />
          </Form.Item>
          <div style={{ color: "#999", fontSize: "12px" }}>
            复制将保留源角色的全部权限，不复制角色下的用户。
          </div>
        </Form>
      </Modal>

      {/* 穿梭框添加用户弹窗 */}
      <Modal
        title="添加用户"
        open={showTransferModal}
        onOk={async () => {
          await handleSaveUsers();
          setShowTransferModal(false);
        }}
        onCancel={() => setShowTransferModal(false)}
        okText="确定"
        cancelText="取消"
        confirmLoading={loading}
        width={resp.isMobile ? '95vw' : 900}
      >
        <Transfer
          dataSource={allUsers.map(user => {
            // 判断用户是否已有其他角色（非当前选中角色）
            const hasOtherRole = user.roles && user.roles.length > 0 &&
              user.roles.some((r: any) => r.id !== selectedRole?.id);
            return {
              key: user.id,
              title: user.username,
              description: user.nickname || user.email,
              roles: user.roles,
              disabled: hasOtherRole, // 已有其他角色的用户禁用，防止误操作
            };
          })}
          titles={['可用用户', '已选用户']}
          targetKeys={selectedUserIds}
          onChange={(targetKeys) => setSelectedUserIds(targetKeys as number[])}
          render={(item) => (
            <Space>
              <span>{item.title}</span>
              <Text type="secondary">{item.description}</Text>
              {item.roles && item.roles.length > 0 && (
                <Space size={[4, 0]} wrap>
                  {item.roles.map((r: any) => (
                    r.id !== selectedRole?.id && <Tag key={r.id} color="orange" style={{ fontSize: '12px', lineHeight: '18px' }}>已属于: {r.name}</Tag>
                  ))}
                </Space>
              )}
            </Space>
          )}
          listStyle={{
            width: 380,
            height: 400,
          }}
        />
      </Modal>
    </Layout>
  );
};

export default PermissionManagement;
