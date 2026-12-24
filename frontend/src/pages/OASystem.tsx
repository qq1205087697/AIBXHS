import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import {
  Alert,
  AutoComplete,
  Avatar,
  Badge,
  Button,
  Card,
  Checkbox,
  Collapse,
  DatePicker,
  Descriptions,
  Drawer,
  Empty,
  Form,
  Input,
  InputNumber,
  Image,
  Modal,
  Popconfirm,
  Progress,
  Segmented,
  Select,
  Space,
  Spin,
  Switch,
  Table,
  Tabs,
  Tag,
  Typography,
  Tooltip,
  Upload,
  ConfigProvider,
  message,
} from "antd";
import { UploadOutlined } from "@ant-design/icons";
import zhCN from "antd/locale/zh_CN";
import {
  ArrowLeft,
  BarChart3,
  Bell,
  Bot,
  Building2,
  ClipboardList,
  Copy,
  Download,
  Eye,
  ChevronDown,
  CircleDollarSign,
  Clock,
  FileText,
  Home,
  LayoutGrid,
  LogOut,
  Menu as MenuIcon,
  PartyPopper,
  Plus,
  RefreshCw,
  Search,
  Send,
  Settings2,
  ShieldCheck,
  Trash2,
  Upload as UploadIcon,
  UserPlus,
  Users,
  Warehouse,
} from "lucide-react";
import dayjs, { Dayjs } from "dayjs";
import "dayjs/locale/zh-cn";
import { useAuth } from "../contexts/AuthContext";
import { adminRobotApi, apiClient, candidateApi, chatApi, departmentsApi, dinnerApi, notificationsApi, notifyApi, oaApi, outingApi, perfApi, permissionsApi, socialPriceApi, socialSecurityApi, teamBuildingApi } from "../api";
import { useIsMobile } from "../hooks/useIsMobile";
import OaPublishTask from "./OaPublishTask";
import "../styles/oa-mobile.css";

const { TextArea } = Input;
const { Text } = Typography;

// 管理级角色（管理员/HR 同级）：前后端共用判定口径
export const isAdminRole = (role?: string | null) =>
  ["admin", "administrator", "hr"].includes(String(role || "").toLowerCase());

// 工作台模块目录（权限设置用）
export const WIDGET_MODULES: { key: string; label: string }[] = [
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

// 功能板块目录（左侧导航，权限设置用）
export const NAV_MODULE_CATALOG: { key: string; label: string; group: string }[] = [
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

// 简历在线查看/下载弹窗（面试/背调/候选/个人中心共用）
function ResumeModal({ url, name, onClose }: { url: string | null; name?: string; onClose: () => void }) {
  const isImg = /\.(png|jpe?g|gif|webp|bmp)(\?|#|$)/i.test(url || "");
  const isPdf = /\.(pdf)(\?|#|$)/i.test(url || "");
  const ext = ((url || "").split("?")[0].split("#")[0].match(/\.([a-zA-Z0-9]+)$/) || [])[1]?.toUpperCase() || "";
  const fileType = isImg ? "图片" : isPdf ? "PDF" : ext || "附件";
  const fileColor = isImg ? "geekblue" : isPdf ? "volcano" : "default";
  const [pdfLoading, setPdfLoading] = useState(true);
  // PDF 隐藏浏览器默认工具栏，打开后适配宽度
  const pdfSrc = url ? `${url}${url.includes("#") ? "" : "#toolbar=0&navpanes=0&view=FitH"}` : undefined;
  useEffect(() => { setPdfLoading(true); }, [url]);
  const cardStyle: React.CSSProperties = {
    borderRadius: 8, background: "#fff", boxShadow: "0 2px 12px rgba(0,0,0,0.08)",
  };
  return (
    <Drawer
      title={null}
      open={!!url}
      onClose={onClose}
      width={820}
      styles={{ body: { padding: 0, background: "#f5f6f8", display: "flex", flexDirection: "column" }, header: { display: "none" } }}
    >
      {/* 头部信息栏 */}
      <div style={{
        padding: "16px 24px", background: "linear-gradient(135deg, #1677ff 0%, #4096ff 100%)",
        color: "#fff", display: "flex", alignItems: "center", gap: 14,
      }}>
        <div style={{
          width: 44, height: 44, borderRadius: 10, background: "rgba(255,255,255,0.2)",
          display: "flex", alignItems: "center", justifyContent: "center", flexShrink: 0,
        }}>
          <FileText size={24} />
        </div>
        <div style={{ flex: 1, minWidth: 0 }}>
          <div style={{ fontSize: 17, fontWeight: 600, lineHeight: "22px" }}>
            {name ? `${name} 的简历` : "简历预览"}
          </div>
          <div style={{ fontSize: 12, opacity: 0.85, marginTop: 4 }}>
            {fileType} 文件{url ? ` · ${(url.split("?")[0].split("/").pop() || "").slice(0, 40)}` : ""}
          </div>
        </div>
        <Tag color={fileColor} style={{ marginRight: 4 }}>{fileType}</Tag>
      </div>

      {/* 预览区 */}
      <div style={{ flex: 1, overflow: "auto", padding: isPdf ? 0 : "20px 24px" }}>
        {!url && <Empty description="未上传简历" />}
        {url && isPdf && (
          <div style={{ position: "relative", height: "100%", minHeight: "calc(100vh - 130px)" }}>
            {pdfLoading && (
              <div style={{
                position: "absolute", inset: 0, display: "flex", alignItems: "center",
                justifyContent: "center", background: "#f5f6f8",
              }}>
                <Spin tip="简历加载中..." ><div style={{ minHeight: 60, minWidth: 120 }} /></Spin>
              </div>
            )}
            <iframe
              src={pdfSrc}
              title="简历"
              onLoad={() => setPdfLoading(false)}
              style={{
                width: "100%", height: "100%", border: "none", display: "block",
                background: "#fff", visibility: pdfLoading ? "hidden" : "visible",
              }}
            />
          </div>
        )}
        {url && isImg && (
          <div style={{ textAlign: "center" }}>
            <Image
              src={url}
              alt="简历"
              width="100%"
              style={{ ...cardStyle, padding: 16, objectFit: "contain" }}
            />
          </div>
        )}
        {url && !isImg && !isPdf && (
          <div style={{ ...cardStyle, textAlign: "center", padding: "80px 0" }}>
            <div style={{
              width: 72, height: 72, margin: "0 auto 16px", borderRadius: 16,
              background: "#f0f5ff", display: "flex", alignItems: "center", justifyContent: "center",
            }}>
              <FileText size={36} color="#1677ff" />
            </div>
            <Text strong style={{ fontSize: 15 }}>{ext ? `${ext} 格式暂不支持在线预览` : "该格式暂不支持在线预览"}</Text>
            <div style={{ marginTop: 6 }}><Text type="secondary">下载后使用本地软件查看</Text></div>
          </div>
        )}
      </div>

      {/* 底部操作栏 */}
      <div style={{
        padding: "12px 24px", background: "#fff", borderTop: "1px solid #f0f0f0",
        display: "flex", justifyContent: "flex-end", gap: 12,
      }}>
        <Button onClick={onClose}>关闭</Button>
        {url && (
          <>
            <a href={url} target="_blank" rel="noreferrer">
              <Button icon={<Eye size={14} />}>新窗口打开</Button>
            </a>
            <a href={url} download target="_blank" rel="noreferrer">
              <Button type="primary" icon={<Download size={14} />}>下载附件</Button>
            </a>
          </>
        )}
      </div>
    </Drawer>
  );
}

// 社保公积金缴纳单位选项
const COMPANY_OPTIONS = ["杰温莱文特", "宝鑫华盛", "东方嘉呈", "宝华德旺", "圆瑞源", "派园贸易"];
// demo 租户使用模拟单位（见 demo/oaDemoMock.ts）
const DEMO_COMPANY_OPTIONS = [
  "演示科技有限公司",
  "演示网络股份公司",
  "演示贸易有限责任公司",
  "演示人力资源服务有限公司",
  "演示电子商务有限公司",
];
const isDemoUser = (u?: { tenant_id?: number | null; username?: string } | null) =>
  !!u && (u.tenant_id === 6 || u.tenant_id === 8 || (u.username || "").toLowerCase().startsWith("demo"));

// ==================== 通用小工具 ====================

function pickUrl(res: any): string {
  const d = res?.data ?? res;
  return d?.url || d?.data?.url || d?.data?.url_path || "";
}

/** 后端响应统一为 {success, data: [...]}，data 直接是数组（部分为 {items}) */
/** 通知/待办列表按时间倒序：新通知在上，旧通知在下（无时间字段时按 id 倒序兜底） */
function sortByNewestFirst(list: any[]): any[] {
  return [...(list || [])].sort((a, b) => {
    const ta = String(a?.created_at || a?.created_time || a?.apply_time || "");
    const tb = String(b?.created_at || b?.created_time || b?.apply_time || "");
    if (ta !== tb) return tb.localeCompare(ta);
    return (Number(b?.id) || 0) - (Number(a?.id) || 0);
  });
}

function pickList(res: any): any[] {
  const d = res?.data?.data ?? res?.data;
  if (Array.isArray(d)) return d;
  return d?.items || d?.data || [];
}

// ==================== 行政：团建活动报名 ====================

const TB_STATUS_COLOR: Record<string, string> = {
  待审批: "orange", 报名中: "blue", 进行中: "orange", 已结束: "green", 已取消: "default", 已驳回: "red",
};

// 团建审批通过后同步发布全员任务（工作台发布任务卡 + 任务板块可见，详情可报名）
async function syncTbPublishTask(tbId: number, f: { title: string; time?: [Dayjs, Dayjs] | null; deadline?: Dayjs | null; location?: string; budget?: number; max_people?: number; description?: string }) {
  try {
    const ur: any = await apiClient.get("/tasks/users");
    const ids: number[] = (ur?.data?.data || []).map((u: any) => u.id).filter(Boolean);
    const body = [
      f.time ? `时间：${f.time[0].format("YYYY-MM-DD HH:mm")} ~ ${f.time[1].format("YYYY-MM-DD HH:mm")}` : "时间：待定",
      `地点：${f.location || "待定"}`,
      f.budget ? `预算：${f.budget} 元/人` : "",
      f.max_people ? `人数上限：${f.max_people}` : "",
      f.deadline ? `报名截止：${f.deadline.format("YYYY-MM-DD HH:mm")}` : "",
      f.description || "",
      `#TB:${tbId}#`,
    ].filter(Boolean).join("\n");
    await apiClient.post("/tasks", {
      subject: `【团建】${f.title}`,
      body,
      deadline: f.deadline?.format("YYYY-MM-DD") || null,
      priority: "普通",
      platforms: [],
      assignee_ids: ids,
      scope: "oa",
    });
  } catch { /* 任务同步失败不影响审批 */ }
}

function TeamBuildingModule() {
  const { user } = useAuth();
  const isAdmin = isAdminRole((user as any)?.role);
  const [items, setItems] = useState<any[]>([]);
  const [loading, setLoading] = useState(false);
  const [form] = Form.useForm();
  const [createOpen, setCreateOpen] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [editingAct, setEditingAct] = useState<any>(null); // 编辑活动
  const [expenseTarget, setExpenseTarget] = useState<any>(null); // 消费明细
  const [expenseForm] = Form.useForm();
  const [expenseAtts, setExpenseAtts] = useState<{ name: string; url: string }[]>([]);
  const [expenseSaving, setExpenseSaving] = useState(false);
  const [finishTarget, setFinishTarget] = useState<any>(null);
  const [finishForm] = Form.useForm();
  const [finishing, setFinishing] = useState(false);
  const [acting, setActing] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const r: any = await teamBuildingApi.list();
      setItems(r?.data?.data || []);
    } finally {
      setLoading(false);
    }
  }, []);
  useEffect(() => { load(); }, [load]);

  const doSignup = async (a: any) => {
    if (acting) return;
    setActing(`signup-${a.id}`);
    try {
      const r: any = await teamBuildingApi.signup(a.id);
      const d = r?.data?.data || {};
      message.success(d.message || (d.signed ? "报名成功" : "已取消报名"));
      load();
    } catch (e: any) {
      message.error(e?.response?.data?.detail || "操作失败");
    } finally {
      setActing(null);
    }
  };

  const create = async () => {
    if (submitting) return;
    let v: any;
    try {
      v = await form.validateFields();
    } catch {
      return;
    }
    setSubmitting(true);
    try {
      const payload = {
        title: v.title,
        description: v.description,
        start_at: v.time?.[0]?.format("YYYY-MM-DD HH:mm"),
        end_at: v.time?.[1]?.format("YYYY-MM-DD HH:mm"),
        location: v.location,
        budget: v.budget,
        max_people: v.max_people,
        deadline: v.deadline?.format("YYYY-MM-DD HH:mm"),
      };
      if (editingAct) {
        await teamBuildingApi.update(editingAct.id, payload);
        message.success("团建活动已更新");
        setCreateOpen(false);
        setEditingAct(null);
        form.resetFields();
        load();
        return;
      }
      await teamBuildingApi.create(payload);
      message.success("团建申请已提交，等待管理员/HR 审批，通过后自动发布报名任务");
      setCreateOpen(false);
      form.resetFields();
      load();
    } catch (e: any) {
      message.error(e?.response?.data?.detail || "保存失败，请稍后重试");
    } finally {
      setSubmitting(false);
    }
  };

  const openEdit = (a: any) => {
    setEditingAct(a);
    form.setFieldsValue({
      title: a.title,
      description: a.description,
      time: a.start_at && a.end_at && dayjs(a.start_at).isValid() && dayjs(a.end_at).isValid() ? [dayjs(a.start_at), dayjs(a.end_at)] : undefined,
      location: a.location,
      budget: a.budget || undefined,
      max_people: a.max_people || 0,
      deadline: a.deadline && dayjs(a.deadline).isValid() ? dayjs(a.deadline) : undefined,
    });
    setCreateOpen(true);
  };

  // 消费明细弹窗
  const openExpense = (a: any) => {
    setExpenseTarget(a);
    expenseForm.setFieldsValue({ items: (a.cost_detail || []).map((x: any) => ({ name: x.name, amount: x.amount })) });
    setExpenseAtts(a.attachments || []);
  };

  const saveExpense = async () => {
    if (expenseSaving) return;
    let v: any;
    try {
      v = await expenseForm.validateFields();
    } catch {
      return;
    }
    const items = (v.items || []).filter((x: any) => x?.name).map((x: any) => ({ name: x.name, amount: Number(x.amount) || 0 }));
    if (items.length === 0) {
      message.warning("请至少填写一条消费明细");
      return;
    }
    setExpenseSaving(true);
    try {
      await teamBuildingApi.saveExpense(expenseTarget.id, { items, attachments: expenseAtts });
      message.success(`消费明细已保存（${items.length} 项，附件 ${expenseAtts.length} 个）`);
      setExpenseTarget(null);
      load();
    } catch (e: any) {
      message.error(e?.response?.data?.detail || "保存失败，请稍后重试");
    } finally {
      setExpenseSaving(false);
    }
  };

  // 生成账单 → 报销流程
  const genBill = async (a: any) => {
    if (acting) return;
    if (!a.cost_detail?.length) {
      message.warning("请先编辑消费明细");
      return;
    }
    setActing(`bill-${a.id}`);
    try {
      const r: any = await teamBuildingApi.createBill(a.id);
      message.success(`账单已生成（¥${r?.data?.data?.total ?? a.cost_total}），报销单已提交进入审批流程`);
      load();
    } catch (e: any) {
      message.error(e?.response?.data?.detail || "生成账单失败");
    } finally {
      setActing(null);
    }
  };

  const openCreateModal = () => {
    setEditingAct(null);
    form.resetFields();
    setCreateOpen(true);
  };

  const finish = async () => {
    if (finishing) return;
    let v: any;
    try {
      v = await finishForm.validateFields();
    } catch {
      return;
    }
    setFinishing(true);
    try {
      await teamBuildingApi.setStatus(finishTarget.id, {
        status: "已结束",
        actual_cost: v.actual_cost ?? undefined,
        photo_url: v.photo_url || undefined,
      });
      message.success("活动已结束");
      setFinishTarget(null);
      finishForm.resetFields();
      load();
    } catch (e: any) {
      message.error(e?.response?.data?.detail || "操作失败，请稍后重试");
    } finally {
      setFinishing(false);
    }
  };

  const setStatus = async (a: any, status: string) => {
    if (acting) return;
    setActing(`status-${a.id}`);
    try {
      await teamBuildingApi.setStatus(a.id, { status });
      message.success(`已${status === "已取消" ? "取消" : "更新"}活动`);
      load();
    } catch (e: any) {
      message.error(e?.response?.data?.detail || "操作失败，请稍后重试");
    } finally {
      setActing(null);
    }
  };

  const remove = async (a: any) => {
    if (acting) return;
    setActing(`del-${a.id}`);
    try {
      await teamBuildingApi.remove(a.id);
      message.success("已删除活动");
      load();
    } catch (e: any) {
      message.error(e?.response?.data?.detail || "删除失败，请稍后重试");
    } finally {
      setActing(null);
    }
  };

  const statusTag = (s: string) => <Tag color={TB_STATUS_COLOR[s] || "blue"}>{s}</Tag>;

  return (
    <Spin spinning={loading}>
      <div style={{ marginBottom: 12, display: "flex", justifyContent: "space-between", alignItems: "center" }}>
        <div>
          <span style={{ fontSize: 16, fontWeight: 600 }}>外出团建</span>
          <div style={{ fontSize: 12, color: "#8c8c8c" }}>HR/管理员发起团建活动，全员报名参加</div>
        </div>
        {isAdmin && (
          <Button type="primary" icon={<Plus size={13} />} onClick={openCreateModal}>
            发起团建活动
          </Button>
        )}
      </div>
      {items.length === 0 ? (
        <Empty description="暂无团建活动，等待 HR/管理员发起" />
      ) : (
        <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fill, minmax(340px, 1fr))", gap: 14 }}>
          {items.map((a) => {
            const full = (a.max_people || 0) > 0 && a.signup_count >= a.max_people;
            return (
              <Card
                key={a.id}
                size="small"
                title={
                  <div style={{ display: "flex", alignItems: "center", gap: 8, overflow: "hidden" }}>
                    {statusTag(a.status)}
                    <span
                      style={{
                        fontWeight: 600, overflow: "hidden", textOverflow: "ellipsis",
                        whiteSpace: "nowrap", flex: 1, minWidth: 0,
                      }}
                      title={a.title}
                    >
                      {a.title}
                    </span>
                  </div>
                }
              >
                <div style={{ display: "grid", gridTemplateColumns: "auto 1fr", gap: "4px 10px", fontSize: 13 }}>
                  <Text type="secondary">时间</Text><span>{a.start_at || "待定"} ~ {a.end_at || "待定"}</span>
                  <Text type="secondary">地点</Text><span>{a.location || "待定"}</span>
                  <Text type="secondary">预算</Text><span>{a.budget ? `${a.budget} 元/人` : "—"}</span>
                  <Text type="secondary">截止</Text><span>{a.deadline || "不限"}</span>
                </div>
                {a.description && <div style={{ marginTop: 8, fontSize: 12, color: "#595959", whiteSpace: "pre-wrap" }}>{a.description}</div>}
                {a.status === "待审批" && <div style={{ marginTop: 8, fontSize: 12, color: "#d46b08" }}>申请审批中，通过后开放报名</div>}
                {a.status === "已驳回" && (
                  <div style={{ marginTop: 8, fontSize: 12, color: "#cf1322" }}>
                    申请被驳回{a.approve_note ? `：${a.approve_note}` : ""}
                  </div>
                )}
                <div style={{ marginTop: 10, display: "flex", alignItems: "center", justifyContent: "space-between" }}>
                  <Text type="secondary" style={{ fontSize: 12 }}>
                    已报名 <b style={{ color: full ? "#ff4d4f" : "#3370ff" }}>{a.signup_count}</b>
                    {a.max_people ? ` / 上限 ${a.max_people}` : " 人"}
                  </Text>
                  <Button
                    size="small"
                    type={a.my_signed ? "default" : "primary"}
                    danger={a.my_signed}
                    loading={acting === `signup-${a.id}`}
                    disabled={acting !== null && acting !== `signup-${a.id}` || a.status !== "报名中" || (!a.my_signed && full)}
                    onClick={() => doSignup(a)}
                  >
                    {a.my_signed ? "取消报名" : full ? "已满员" : "报名参加"}
                  </Button>
                </div>
                {a.signups?.length > 0 && (
                  <div style={{ marginTop: 8, borderTop: "1px dashed #eee", paddingTop: 8 }}>
                    {a.signups.map((s: any) => (
                      <Tag key={s.username} style={{ marginBottom: 4 }}>{s.name || s.username}</Tag>
                    ))}
                  </div>
                )}
                {a.cost_detail?.length > 0 && (
                  <div style={{ marginTop: 8, borderTop: "1px dashed #eee", paddingTop: 8, fontSize: 12 }}>
                    <div style={{ marginBottom: 4 }}>
                      <Text type="secondary">消费明细（合计 <b>¥{a.cost_total}</b>）</Text>
                    </div>
                    {a.cost_detail.map((c: any, i: number) => (
                      <div key={i} style={{ display: "flex", justifyContent: "space-between" }}>
                        <Text type="secondary">{c.name}</Text>
                        <Text type="secondary">¥{c.amount}</Text>
                      </div>
                    ))}
                    {a.attachments?.length > 0 && (
                      <div style={{ marginTop: 4, display: "flex", flexWrap: "wrap", gap: 8 }}>
                        {a.attachments.map((x: any, i: number) => (
                          <a key={i} href={x.url} target="_blank" rel="noreferrer" style={{ fontSize: 12 }}>
                            附件{i + 1}：{x.name}
                          </a>
                        ))}
                      </div>
                    )}
                  </div>
                )}
                {a.status === "已结束" && (a.actual_cost || a.photo_url) && (
                  <div style={{ marginTop: 8, fontSize: 12, color: "#8c8c8c" }}>
                    {a.actual_cost ? <>实际费用：{a.actual_cost} 元<br /></> : null}
                    {a.photo_url ? <a href={a.photo_url} target="_blank" rel="noreferrer">查看活动照片</a> : null}
                  </div>
                )}
                {isAdmin && (
                  <div style={{ marginTop: 10, borderTop: "1px solid #f0f1f5", paddingTop: 8, display: "flex", flexWrap: "wrap", gap: 2 }}>
                    <Button size="small" type="link" style={{ padding: "0 6px" }} onClick={() => openEdit(a)}>编辑</Button>
                    <Button size="small" type="link" style={{ padding: "0 6px" }} onClick={() => openExpense(a)}>消费明细{a.cost_detail?.length ? `（${a.cost_detail.length}）` : ""}</Button>
                    {a.cost_detail?.length > 0 && <Button size="small" type="link" style={{ padding: "0 6px" }} loading={acting === `bill-${a.id}`} disabled={acting !== null && acting !== `bill-${a.id}`} onClick={() => genBill(a)}>生成账单</Button>}
                    {a.status === "报名中" && <Button size="small" type="link" style={{ padding: "0 6px" }} loading={acting === `status-${a.id}`} disabled={acting !== null && acting !== `status-${a.id}`} onClick={() => setStatus(a, "进行中")}>开始</Button>}
                    {a.status !== "已结束" && <Button size="small" type="link" style={{ padding: "0 6px" }} disabled={acting !== null} onClick={() => setFinishTarget(a)}>结束</Button>}
                    {a.status !== "已取消" && a.status !== "已结束" && <Button size="small" type="link" danger style={{ padding: "0 6px" }} loading={acting === `status-${a.id}`} disabled={acting !== null && acting !== `status-${a.id}`} onClick={() => setStatus(a, "已取消")}>取消</Button>}
                    <Popconfirm title="删除该活动及报名记录？" onConfirm={() => remove(a)}>
                      <Button size="small" type="link" danger style={{ padding: "0 6px" }} loading={acting === `del-${a.id}`} disabled={acting !== null && acting !== `del-${a.id}`} icon={<Trash2 size={12} />} />
                    </Popconfirm>
                  </div>
                )}
              </Card>
            );
          })}
        </div>
      )}

      {/* 发起/编辑团建活动 */}
      <Modal
        title={editingAct ? "编辑团建活动" : "发起团建活动"}
        open={createOpen}
        onOk={create}
        confirmLoading={submitting}
        onCancel={() => { setCreateOpen(false); setEditingAct(null); }}
        okText={editingAct ? "保存修改" : "发布活动"}
        cancelText="取消"
      >
        <Form form={form} layout="vertical">
          <Form.Item name="title" label="活动主题" rules={[{ required: true, message: "请输入活动主题" }]}>
            <Input placeholder="如：深圳湾公园徒步团建" />
          </Form.Item>
          <Form.Item name="time" label="活动时间">
            <DatePicker.RangePicker showTime={{ minuteStep: 30 as any }} format="YYYY-MM-DD HH:mm" style={{ width: "100%" }} />
          </Form.Item>
          <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 12 }}>
            <Form.Item name="location" label="活动地点"><Input placeholder="如：深圳湾公园" /></Form.Item>
            <Form.Item name="budget" label="预算（元/人）"><InputNumber min={0} style={{ width: "100%" }} /></Form.Item>
            <Form.Item name="max_people" label="人数上限（0=不限）"><InputNumber min={0} style={{ width: "100%" }} /></Form.Item>
            <Form.Item name="deadline" label="报名截止时间"><DatePicker showTime={{ minuteStep: 30 as any }} format="YYYY-MM-DD HH:mm" style={{ width: "100%" }} /></Form.Item>
          </div>
          <Form.Item name="description" label="活动说明"><TextArea rows={3} placeholder="行程安排、注意事项等" /></Form.Item>
        </Form>
      </Modal>

      {/* 结束活动：登记实际费用与照片 */}
      <Modal
        title="结束活动"
        open={!!finishTarget}
        onOk={finish}
        confirmLoading={finishing}
        onCancel={() => { if (!finishing) setFinishTarget(null); }}
        okText="确认结束"
        cancelText="取消"
      >
        <Form form={finishForm} layout="vertical">
          <div style={{ marginBottom: 8 }}><Text type="secondary">活动「{finishTarget?.title}」结束后可登记费用与照片，也可留空稍后补充。</Text></div>
          <Form.Item name="actual_cost" label="实际总费用（元）"><InputNumber min={0} style={{ width: "100%" }} /></Form.Item>
          <Form.Item name="photo_url" label="活动照片链接（可选）"><Input placeholder="粘贴相册/网盘链接" /></Form.Item>
        </Form>
      </Modal>

      {/* 消费明细与附件 */}
      <Modal
        title={`消费明细 - ${expenseTarget?.title || ""}`}
        open={!!expenseTarget}
        onOk={saveExpense}
        confirmLoading={expenseSaving}
        onCancel={() => { if (!expenseSaving) setExpenseTarget(null); }}
        okText="保存"
        cancelText="取消"
        width={640}
      >
        <Form form={expenseForm} layout="vertical">
          <Form.List name="items">
            {(fields, { add, remove }) => (
              <>
                {fields.map(({ key, name }) => (
                  <Space key={key} style={{ display: "flex", marginBottom: 4 }} align="baseline">
                    <Form.Item name={[name, "name"]} rules={[{ required: true, message: "项目必填" }]} style={{ marginBottom: 0, flex: 1 }}>
                      <Input placeholder="消费项目，如：聚餐/租车/门票" style={{ width: 320 }} />
                    </Form.Item>
                    <Form.Item name={[name, "amount"]} rules={[{ required: true, message: "金额必填" }]} style={{ marginBottom: 0 }}>
                      <InputNumber min={0} placeholder="金额" style={{ width: 140 }} />
                    </Form.Item>
                    <Button size="small" type="text" danger icon={<Trash2 size={13} />} onClick={() => remove(name)} />
                  </Space>
                ))}
                <Button size="small" type="dashed" icon={<Plus size={13} />} onClick={() => add({ name: "", amount: undefined })} style={{ marginTop: 4 }}>
                  添加消费项目
                </Button>
              </>
            )}
          </Form.List>
          <div style={{ marginTop: 16 }}>
            <Text type="secondary" style={{ fontSize: 12 }}>报销凭证附件（发票/收据照片，可多选）</Text>
            <div style={{ marginTop: 6 }}>
              <Upload
                multiple
                showUploadList={false}
                beforeUpload={() => false}
                onChange={async ({ file }: any) => {
                  if (file.status !== "uploading" && file.originFileObj) {
                    try {
                      const r: any = await oaApi.uploadResume(file.originFileObj);
                      const url = r?.data?.data?.url || r?.data?.url || "";
                      if (url) {
                        setExpenseAtts((prev) => [...prev, { name: file.name, url }]);
                        message.success(`${file.name} 上传成功`);
                      }
                    } catch {
                      message.error(`${file.name} 上传失败`);
                    }
                  }
                }}
              >
                <Button size="small" icon={<UploadIcon size={13} />}>添加附件</Button>
              </Upload>
              <div style={{ marginTop: 6 }}>
                {expenseAtts.map((x, i) => (
                  <Tag key={i} closable onClose={() => setExpenseAtts((prev) => prev.filter((_, j) => j !== i))}>
                    <a href={x.url} target="_blank" rel="noreferrer">{x.name}</a>
                  </Tag>
                ))}
              </div>
            </div>
          </div>
        </Form>
      </Modal>
    </Spin>
  );
}

// ==================== 行政：公司聚餐（申请审批式） ====================

const DINNER_TYPES = ["部门建设", "项目庆功", "客户招待", "新人欢迎", "生日会"];
const DINNER_STATUS_COLOR: Record<string, string> = {
  待审批: "orange", 已通过: "green", 已驳回: "red", 已报销: "blue",
};

function DinnerModule() {
  const { user } = useAuth();
  const canReview = isAdminRole((user as any)?.role) || (user as any)?.role === "operator_zhuguan";
  const [items, setItems] = useState<any[]>([]);
  const [loading, setLoading] = useState(false);
  const [form] = Form.useForm();
  const [open, setOpen] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [scope, setScope] = useState<"mine" | "all">("mine");
  const [rejectTarget, setRejectTarget] = useState<any>(null);
  const [rejectNote, setRejectNote] = useState("");
  const [reimbTarget, setReimbTarget] = useState<any>(null);
  const [reimbForm] = Form.useForm();
  const [reimbAtts, setReimbAtts] = useState<{ name: string; url: string }[]>([]);
  const [reimbSubmitting, setReimbSubmitting] = useState(false);
  const [reviewingId, setReviewingId] = useState<number | null>(null);

  const load = useCallback(async (s: "mine" | "all" = scope) => {
    setLoading(true);
    try {
      const r: any = await dinnerApi.list(s);
      setItems(r?.data?.data || []);
    } catch {
      setItems([]);
    } finally {
      setLoading(false);
    }
  }, [scope]);
  useEffect(() => { load(); }, [load]);

  const submit = async () => {
    const v = await form.validateFields();
    setSubmitting(true);
    try {
      await dinnerApi.create({
        type: v.type, reason: v.reason,
        start_at: v.time?.format("YYYY-MM-DD HH:mm"),
        location: v.location, headcount: v.headcount, budget: v.budget, note: v.note,
      });
      message.success("聚餐申请已提交，等待主管/管理员审批");
      setOpen(false);
      form.resetFields();
      load();
    } catch (e: any) {
      message.error(e?.response?.data?.detail || "提交失败");
    } finally {
      setSubmitting(false);
    }
  };

  const review = async (a: any, status: "已通过" | "已驳回") => {
    if (!a || reviewingId !== null) return;
    if (status === "已驳回" && !rejectNote.trim()) { message.warning("请填写驳回原因"); return; }
    setReviewingId(a.id);
    try {
      if (status === "已通过") {
        await dinnerApi.review(a.id, { status });
        message.success("已通过该聚餐申请");
      } else {
        await dinnerApi.review(a.id, { status, note: rejectNote });
        message.success("已驳回该聚餐申请");
        setRejectTarget(null);
        setRejectNote("");
      }
      load();
    } catch (e: any) {
      message.error(e?.response?.data?.detail || "审批失败，请稍后重试");
    } finally {
      setReviewingId(null);
    }
  };

  const doReimburse = async () => {
    const a = reimbTarget;
    if (!a) return;
    const v = await reimbForm.validateFields();
    const rows = (v.items || []).filter((x: any) => (x?.name || "").trim());
    if (rows.length === 0) { message.warning("请至少填写一条消费明细"); return; }
    setReimbSubmitting(true);
    try {
      const res: any = await dinnerApi.reimburse(a.id, {
        items: rows.map((x: any) => ({ name: x.name, amount: x.amount || 0 })),
        attachments: reimbAtts,
      });
      message.success(`报销单已生成（合计 ¥${res?.data?.data?.total ?? a.budget}），已进入报销审批流程`);
      setReimbTarget(null);
      setReimbAtts([]);
      reimbForm.resetFields();
      load();
    } catch (e: any) {
      message.error(e?.response?.data?.detail || "生成报销单失败");
    } finally {
      setReimbSubmitting(false);
    }
  };

  return (
    <Spin spinning={loading}>
      <div style={{ marginBottom: 12, display: "flex", justifyContent: "space-between", alignItems: "center" }}>
        <div>
          <span style={{ fontSize: 16, fontWeight: 600 }}>公司聚餐</span>
          <div style={{ fontSize: 12, color: "#8c8c8c" }}>先申请后花钱：发起聚餐申请 → 主管/管理员审批 → 通过后凭票报销</div>
        </div>
        <Space>
          <Segmented
            value={scope}
            onChange={(v: any) => setScope(v)}
            options={canReview ? [{ value: "mine", label: "我的申请" }, { value: "all", label: "全部申请" }] : [{ value: "mine", label: "我的申请" }]}
          />
          <Button type="primary" icon={<Plus size={13} />} onClick={() => setOpen(true)}>发起聚餐申请</Button>
        </Space>
      </div>
      {items.length === 0 ? (
        <Empty description="暂无聚餐申请" />
      ) : (
        <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fill, minmax(360px, 1fr))", gap: 14 }}>
          {items.map((a) => (
            <Card key={a.id} size="small"
              title={
                <div style={{ display: "flex", alignItems: "center", gap: 8, overflow: "hidden" }}>
                  <Tag color="purple">{a.type}</Tag>
                  <span style={{ fontWeight: 600, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap", flex: 1, minWidth: 0 }} title={a.reason}>{a.reason}</span>
                  <Tag color={DINNER_STATUS_COLOR[a.status] || "blue"}>{a.status}</Tag>
                </div>
              }
            >
              <div style={{ display: "grid", gridTemplateColumns: "auto 1fr", gap: "4px 10px", fontSize: 13 }}>
                <Text type="secondary">申请人</Text><span>{a.nickname || a.username}</span>
                <Text type="secondary">时间</Text><span>{a.start_at || "待定"}</span>
                <Text type="secondary">地点</Text><span>{a.location || "待定"}</span>
                <Text type="secondary">人数</Text><span>{a.headcount || "—"} 人</span>
                <Text type="secondary">预算</Text><span><b>¥{a.budget}</b></span>
              </div>
              {a.note && <div style={{ marginTop: 8, fontSize: 12, color: "#595959" }}>备注：{a.note}</div>}
              {a.approver && (
                <div style={{ marginTop: 8, fontSize: 12, color: "#8c8c8c" }}>
                  {a.status === "已驳回" ? `驳回人：${a.approver}${a.approve_note ? `（${a.approve_note}）` : ""}` : `审批人：${a.approver}`}
                </div>
              )}
              <div style={{ marginTop: 10, borderTop: "1px solid #f0f1f5", paddingTop: 8, display: "flex", flexWrap: "wrap", gap: 2 }}>
                {a.username === (user as any)?.username && a.status === "待审批" && (
                  <Popconfirm title="撤回该聚餐申请？" onConfirm={async () => { try { await dinnerApi.withdraw(a.id); message.success("已撤回"); load(); } catch (e: any) { message.error(e?.response?.data?.detail || "撤回失败"); } }}>
                    <Button size="small" type="link" style={{ padding: "0 6px" }}>撤回</Button>
                  </Popconfirm>
                )}
                {a.username === (user as any)?.username && a.status === "已通过" && (
                  <Button size="small" type="primary" style={{ padding: "0 8px" }} onClick={() => { setReimbTarget(a); setReimbAtts([]); reimbForm.resetFields(); }}>
                    去报销
                  </Button>
                )}
                {canReview && a.status === "待审批" && (
                  <>
                    <Button size="small" type="link" style={{ padding: "0 6px" }} loading={reviewingId === a.id} disabled={reviewingId !== null && reviewingId !== a.id} onClick={() => review(a, "已通过")}>通过</Button>
                    <Button size="small" type="link" danger style={{ padding: "0 6px" }} disabled={reviewingId !== null} onClick={() => { setRejectTarget(a); setRejectNote(""); }}>驳回</Button>
                  </>
                )}
              </div>
            </Card>
          ))}
        </div>
      )}

      {/* 发起聚餐申请 */}
      <Modal
        title="发起聚餐申请"
        open={open}
        onOk={submit}
        confirmLoading={submitting}
        onCancel={() => setOpen(false)}
        okText="提交申请"
        cancelText="取消"
      >
        <Form form={form} layout="vertical">
          <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 12 }}>
            <Form.Item name="type" label="聚餐类型" initialValue="部门建设">
              <Select options={DINNER_TYPES.map((t) => ({ value: t, label: t }))} />
            </Form.Item>
            <Form.Item name="time" label="聚餐时间"><DatePicker showTime={{ minuteStep: 30 as any }} format="YYYY-MM-DD HH:mm" style={{ width: "100%" }} /></Form.Item>
            <Form.Item name="location" label="聚餐地点"><Input placeholder="如：xxx 餐厅" /></Form.Item>
            <Form.Item name="headcount" label="预计人数"><InputNumber min={1} style={{ width: "100%" }} /></Form.Item>
            <Form.Item name="budget" label="预算（元）" rules={[{ required: true, message: "请填写预算金额" }]}>
              <InputNumber min={0} style={{ width: "100%" }} />
            </Form.Item>
          </div>
          <Form.Item name="reason" label="聚餐缘由" rules={[{ required: true, message: "请填写聚餐缘由" }]}>
            <TextArea rows={3} placeholder="如：项目庆功、部门团建等" />
          </Form.Item>
          <Form.Item name="note" label="备注"><TextArea rows={2} /></Form.Item>
        </Form>
      </Modal>

      {/* 驳回原因 */}
      <Modal
        title="驳回聚餐申请"
        open={!!rejectTarget}
        onOk={() => review(rejectTarget, "已驳回")}
        confirmLoading={reviewingId !== null}
        onCancel={() => { if (reviewingId === null) setRejectTarget(null); }}
        okText="确认驳回"
        okButtonProps={{ danger: true }}
        cancelText="取消"
      >
        <div style={{ marginBottom: 8 }}><Text type="secondary">驳回「{rejectTarget?.reason}」</Text></div>
        <TextArea rows={3} value={rejectNote} onChange={(e) => setRejectNote(e.target.value)} placeholder="请填写驳回原因（必填）" />
      </Modal>

      {/* 去报销：填写消费明细 + 发票附件 */}
      <Modal
        title="填写报销明细"
        open={!!reimbTarget}
        onOk={doReimburse}
        confirmLoading={reimbSubmitting}
        onCancel={() => setReimbTarget(null)}
        okText="生成报销单"
        cancelText="取消"
      >
        <div style={{ marginBottom: 10, fontSize: 12, color: "#8c8c8c" }}>
          {reimbTarget?.type} · {reimbTarget?.reason}（批准预算 ¥{reimbTarget?.budget}）
        </div>
        <Form form={reimbForm} layout="vertical">
          <Form.List name="items" initialValue={[{ name: "", amount: undefined }]}>
            {(fields, { add, remove }) => (
              <>
                {fields.map((field) => (
                  <Space key={field.key} align="baseline" style={{ display: "flex", marginBottom: 4 }}>
                    <Form.Item name={[field.name, "name"]} rules={[{ required: true, message: "填写项目" }]} style={{ marginBottom: 4 }}>
                      <Input placeholder="消费项目（如：餐费/酒水）" style={{ width: 220 }} />
                    </Form.Item>
                    <Form.Item name={[field.name, "amount"]} rules={[{ required: true, message: "金额" }]} style={{ marginBottom: 4 }}>
                      <InputNumber min={0} placeholder="金额" style={{ width: 140 }} />
                    </Form.Item>
                    <Button size="small" type="text" danger icon={<Trash2 size={13} />} onClick={() => remove(field.name)} />
                  </Space>
                ))}
                <Button size="small" type="dashed" icon={<Plus size={13} />} onClick={() => add({ name: "", amount: undefined })} style={{ marginTop: 4 }}>
                  添加消费项目
                </Button>
              </>
            )}
          </Form.List>
          <div style={{ marginTop: 16 }}>
            <Text type="secondary" style={{ fontSize: 12 }}>发票/凭证附件（发票、收据照片，可多选）</Text>
            <div style={{ marginTop: 6 }}>
              <Upload
                multiple
                showUploadList={false}
                beforeUpload={() => false}
                onChange={async ({ file }: any) => {
                  if (file.status !== "uploading" && file.originFileObj) {
                    try {
                      const r: any = await oaApi.uploadResume(file.originFileObj);
                      const url = r?.data?.data?.url || r?.data?.url || "";
                      if (url) {
                        setReimbAtts((prev) => [...prev, { name: file.name, url }]);
                        message.success(`${file.name} 上传成功`);
                      }
                    } catch {
                      message.error(`${file.name} 上传失败`);
                    }
                  }
                }}
              >
                <Button size="small" icon={<UploadIcon size={13} />}>添加发票附件</Button>
              </Upload>
              <div style={{ marginTop: 6 }}>
                {reimbAtts.map((x, i) => (
                  <Tag key={i} closable onClose={() => setReimbAtts((prev) => prev.filter((_, j) => j !== i))}>
                    <a href={x.url} target="_blank" rel="noreferrer">{x.name}</a>
                  </Tag>
                ))}
              </div>
            </div>
          </div>
        </Form>
      </Modal>
    </Spin>
  );
}

const SUMMARY_LABELS: Record<string, string> = {
  todo_total: "待办事项总数",
  todo_done: "已完成事项",
  todo_mine: "我的待办",
  pending_leaves: "待审批请假",
  my_supplies_month: "本月耗材领用",
};

function statusTag(status?: string | null) {
  if (!status) return <Tag>未知</Tag>;
  if (status.includes("通过") && !status.includes("驳回")) return <Tag color="green">{status}</Tag>;
  if (status.includes("驳回") || status.includes("未")) return <Tag color="red">{status}</Tag>;
  if (status.includes("待")) return <Tag color="orange">{status}</Tag>;
  return <Tag color="blue">{status}</Tag>;
}

async function copyText(text: string) {
  try {
    if (navigator.clipboard && window.isSecureContext) {
      await navigator.clipboard.writeText(text);
    } else {
      const ta = document.createElement("textarea");
      ta.value = text;
      ta.style.position = "fixed";
      ta.style.top = "-9999px";
      ta.style.opacity = "0";
      document.body.appendChild(ta);
      ta.focus();
      ta.select();
      const ok = document.execCommand("copy");
      document.body.removeChild(ta);
      if (!ok) throw new Error("execCommand copy failed");
    }
    message.success("已复制");
  } catch {
    Modal.info({
      title: "复制内容（请手动全选复制）",
      width: 520,
      content: (
        <Input.TextArea
          readOnly
          value={text}
          autoSize={{ minRows: 6, maxRows: 14 }}
          onFocus={(e) => e.target.select()}
          onClick={(e) => (e.target as HTMLTextAreaElement).select()}
        />
      ),
      okText: "关闭",
    });
  }
}

// ==================== 工作台 ====================

function DashboardModule({ onNavigate }: { onNavigate: (key: string) => void }) {
  const [summary, setSummary] = useState<any>(null);
  const [loading, setLoading] = useState(true);
  const [offNotices, setOffNotices] = useState<any[]>([]);

  const loadOffNotices = useCallback(async () => {
    try {
      const r: any = await oaApi.offboardNotices();
      setOffNotices(r?.data?.data || []);
    } catch {
      /* 无权限或失败忽略 */
    }
  }, []);

  // 工作台对接通知中心休假通知：未来四周发送安排 + 管理员推送提醒（点击查看跳转预发送内容）
  const WEEK_CN_D = ["周日", "周一", "周二", "周三", "周四", "周五", "周六"];
  const [holidayPreview, setHolidayPreview] = useState<any[]>([]);
  const [holidayPush, setHolidayPush] = useState<any[]>([]);
  const [holidayNodes, setHolidayNodes] = useState<any[]>([]);
  const [holidayModal, setHolidayModal] = useState(false);
  // 弹窗内编辑：{id, range:[开始,结束], send_day}
  const [holidayEditing, setHolidayEditing] = useState<{ id: number; range: [Dayjs, Dayjs]; send_day: Dayjs | null } | null>(null);
  const loadHoliday = useCallback(async () => {
    try {
      const p: any = await notifyApi.preview().catch(() => null);
      setHolidayPreview(p?.data?.data || []);
    } catch { /* ignore */ }
    try {
      const n: any = await notifyApi.listNodes();
      setHolidayNodes(n?.data?.data || []);
    } catch { /* ignore */ }
    try {
      const n: any = await notificationsApi.getList({ page: 1, page_size: 10 });
      const list: any[] = n?.data?.data || n?.data || [];
      setHolidayPush(list.filter((x) => (x.link || "") === "sub:notif-holiday").slice(0, 3));
    } catch { /* ignore */ }
  }, []);
  useEffect(() => { loadHoliday(); const t = setInterval(loadHoliday, 60000); return () => clearInterval(t); }, [loadHoliday]);

  useEffect(() => {
    (async () => {
      setLoading(true);
      try {
        const s = await oaApi.getSummary().catch(() => null);
        setSummary(s?.data?.data ?? s?.data ?? null);
      } finally {
        setLoading(false);
      }
      loadOffNotices();
    })();
  }, [loadOffNotices]);

  const statCards = useMemo(() => {
    if (!summary || typeof summary !== "object") return [];
    const skip = new Set(["success", "message", "detail", "announcements", "my_leaves"]);
    return Object.entries(summary)
      .filter(([k, v]) => !skip.has(k) && (typeof v === "number" || typeof v === "string"))
      .slice(0, 8);
  }, [summary]);

  const myLeaves: any[] = summary?.my_leaves || [];

  // 社保/公积金缴纳期提醒：社保每月 16-19 号，公积金每月 25 号起
  const today = dayjs();
  const dayOfMonth = today.date();
  const curMonth = today.format("YYYY-MM");
  const [ssRecorded, setSsRecorded] = useState<boolean | null>(null); // 当月是否已有明细

  useEffect(() => {
    // 仅在提醒期查询当月是否已生成明细
    if (!(dayOfMonth >= 16 && dayOfMonth <= 19) && dayOfMonth < 25) return;
    socialSecurityApi.list(curMonth)
      .then((res: any) => setSsRecorded(pickList(res).length > 0))
      .catch(() => setSsRecorded(null));
  }, [curMonth, dayOfMonth]);

  const ssReminder = dayOfMonth >= 16 && dayOfMonth <= 19;
  const fundReminder = dayOfMonth >= 25;

  // 社保价目变动通知（未读 > 0 时提醒）
  const [priceChanges, setPriceChanges] = useState<any[]>([]);
  useEffect(() => {
    socialPriceApi.get()
      .then((res: any) => setPriceChanges(res?.data?.data?.unread_changes || []))
      .catch(() => setPriceChanges([]));
  }, []);

  // 集中审批中心：请假/加班/报销/招新申请统一展示与审批（管理员）
  const { user } = useAuth();
  const isAdmin = isAdminRole(user?.role);
  const [pendingLeaves, setPendingLeaves] = useState<any[]>([]);
  // 请假详情查看（详情 + 事假通知部门主管截图 / 主管代请凭证）
  const [leaveDetail, setLeaveDetail] = useState<{ open: boolean; item: any; urls: string[] }>({ open: false, item: null, urls: [] });
  const viewLeaveDetail = async (it: any) => {
    setLeaveDetail({ open: true, item: it, urls: [] });
    try {
      const r: any = await oaApi.leaveAttachmentsMap([it.id]);
      const urls: string[] = r?.data?.data?.[String(it.id)] || [];
      setLeaveDetail((prev) => (prev.open && prev.item?.id === it.id ? { ...prev, urls } : prev));
    } catch {
      /* 获取截图失败不阻塞详情 */
    }
  };
  const [otPending, setOtPending] = useState<any[]>([]);
  const [pendingReimb, setPendingReimb] = useState<any[]>([]);
  const [pendingHiring, setPendingHiring] = useState<any[]>([]);
  const [pendingOuting, setPendingOuting] = useState<any[]>([]);
  const [pendingDinner, setPendingDinner] = useState<any[]>([]);
  const [pendingTb, setPendingTb] = useState<any[]>([]);
  const [pendingSupplies, setPendingSupplies] = useState<any[]>([]);
  const [hiringNotices, setHiringNotices] = useState<any[]>([]);

  const loadPending = useCallback(async () => {
    if (!isAdmin) return;
    const safe = <T,>(p: Promise<any>, pick: (r: any) => T[], fallback: T[]) =>
      p.then((r: any) => pick(r)).catch(() => fallback);
    const [leaves, ots, reimbs, hiring, notices, outings, dinners, tbs, supplies] = await Promise.all([
      safe(oaApi.listLeaves("all"), (r) => (r?.data?.data || r?.data || []).filter((x: any) => x.status === "待审批"), []),
      safe(oaApi.listOvertimes("all"), (r) => (r?.data?.data || []).filter((x: any) => x.status === "待审批"), []),
      safe(oaApi.listReimbursements("all"), (r) => (r?.data?.data || []).filter((x: any) => x.status === "待审批"), []),
      safe(oaApi.listHiringRequests("all"), (r) => (r?.data?.data || []).filter((x: any) => x.status === "待审批"), []),
      safe(oaApi.hiringNotices(), (r) => r?.data?.data || [], []),
      safe(outingApi.list("all"), (r) => (r?.data?.data || []).filter((x: any) => (x.status || outingStatusOf(x)) === "待审批"), []),
      safe(dinnerApi.list("all"), (r) => (r?.data?.data || []).filter((x: any) => x.status === "待审批"), []),
      safe(teamBuildingApi.list(), (r) => (r?.data?.data || []).filter((x: any) => x.status === "待审批"), []),
      safe(oaApi.listSupplies(), (r) => (r?.data?.data || []).filter((x: any) => (x.status || "待审批") === "待审批"), []),
    ]);
    setPendingLeaves(sortByNewestFirst(leaves));
    setOtPending(sortByNewestFirst(ots));
    setPendingReimb(sortByNewestFirst(reimbs));
    setPendingHiring(sortByNewestFirst(hiring));
    setPendingOuting(sortByNewestFirst(outings));
    setPendingDinner(sortByNewestFirst(dinners));
    setPendingTb(sortByNewestFirst(tbs));
    setPendingSupplies(sortByNewestFirst(supplies));
    setHiringNotices(sortByNewestFirst(notices));
  }, [isAdmin]);
  useEffect(() => { loadPending(); }, [loadPending]);

  // 集中审批中心：点击某个申请窗口激活其内部滚动条，点击窗口外部后滚动条失效
  const [activeApprovalWin, setActiveApprovalWin] = useState<string | null>(null);
  useEffect(() => {
    const onPointerDown = (e: PointerEvent) => {
      const target = e.target as Element | null;
      const win = target && typeof target.closest === "function" ? target.closest("[data-approval-window]") : null;
      const key = win ? win.getAttribute("data-approval-window") : null;
      setActiveApprovalWin((prev) => (prev === key ? prev : key));
    };
    document.addEventListener("pointerdown", onPointerDown);
    return () => document.removeEventListener("pointerdown", onPointerDown);
  }, []);

  // 权限设置：工作台模块 + 功能板块（key 与主组件导航一致，由 WIDGET/NAV 目录驱动）
  const [myModules, setMyModules] = useState<string[] | null>(null); // null=未配置默认全部可见
  const loadMyModules = useCallback(async () => {
    try {
      const r: any = await oaApi.getModulePerms();
      setMyModules(r?.data?.data?.mine ?? null);
    } catch {
      setMyModules(null);
    }
  }, []);
  useEffect(() => { loadMyModules(); }, [loadMyModules]);
  const showMod = useCallback((key: string) => !myModules || myModules.includes(key), [myModules]);

  // 管理员设置弹窗：部门×角色 → 可见模块
  const [permModal, setPermModal] = useState(false);
  const [permRole, setPermRole] = useState<number>(0);
  const [permWidget, setPermWidget] = useState<string[]>([]);
  const [permNav, setPermNav] = useState<string[]>([]);
  const [permRoles, setPermRoles] = useState<any[]>([]);
  const [permSaving, setPermSaving] = useState(false);
  const [permSummary, setPermSummary] = useState<{ role: string; modules: string[] }[]>([]);
  const [permTab, setPermTab] = useState<string>("widget");
  const buildPermSummary = (all: any[], roles: any[]) =>
    all.map((x) => ({
      role: (x.role_id || 0) === 0 ? "全部角色" : (roles.find((rr) => rr.id === x.role_id)?.name || `角色#${x.role_id}`),
      modules: (x.modules || []).map((k: string) =>
        WIDGET_MODULES.find((m) => m.key === k)?.label || NAV_MODULE_CATALOG.find((m) => m.key === k)?.label || k),
    }));
  const openPermModal = async () => {
    setPermModal(true);
    loadPermCombo(permRole);
  };
  // 各角色当前可见板块汇总
  const refreshSummary = async () => {
    try {
      const r: any = await oaApi.getModulePerms();
      setPermSummary(buildPermSummary(r?.data?.data?.all || [], permRoles));
    } catch { setPermSummary([]); }
  };
  const loadPermCombo = async (roleId: number) => {
    const wKeys = WIDGET_MODULES.map((m) => m.key);
    const nKeys = NAV_MODULE_CATALOG.map((m) => m.key);
    try {
      const [pRes, rRes]: any[] = await Promise.all([
        oaApi.getModulePerms(),
        permRoles.length ? Promise.resolve(null) : permissionsApi.getRoles().catch(() => null),
      ]);
      let roles = permRoles;
      if (rRes) {
        roles = ((rRes?.data?.data || []) as any[]).slice().sort((a, b) => (a.sort_order ?? 0) - (b.sort_order ?? 0));
        setPermRoles(roles);
      }
      const all: any[] = pRes?.data?.data?.all || [];
      // 该角色真实生效的可见集：全部角色兜底 + 角色专属取并集；无配置则为空（OA 不可见）
      const hit = new Set<string>();
      for (const x of all) {
        const rid = x.role_id || 0;
        if (rid === 0 || rid === roleId) (x.modules || []).forEach((k: string) => hit.add(k));
      }
      const mods = Array.from(hit);
      setPermWidget(mods.filter((k) => wKeys.includes(k)));
      setPermNav(mods.filter((k) => nKeys.includes(k)));
      setPermSummary(buildPermSummary(all, roles));
    } catch {
      setPermWidget([]);
      setPermNav([]);
    }
  };
  const savePermCombo = async () => {
    setPermSaving(true);
    try {
      await oaApi.saveModulePerms([{ department_id: 0, role_id: permRole, modules: [...permWidget, ...permNav] }]);
      message.success("权限已保存");
      await loadPermCombo(permRole);
      await refreshSummary();
      loadMyModules();
    } finally {
      setPermSaving(false);
    }
  };

  // 待处理事务：汇报提交提醒（管理员设置的截止日前 5 个工作日开始显示，按新到旧排序）
  const [todoItems, setTodoItems] = useState<{ id: string; title: string; desc: string; overdue: boolean; done?: boolean; dueMs: number; onClick?: () => void }[]>([]);
  useEffect(() => {
    (async () => {
      try {
        const [tr, mr]: any[] = await Promise.all([
          perfApi.reportTypes().catch(() => null),
          perfApi.my(curMonth).catch(() => null),
        ]);
        const types: any[] = tr?.data?.data || [];
        const myRaw = mr?.data?.data;
        const myReports: any[] = Array.isArray(myRaw) ? myRaw : myRaw?.reports || [];
        const submitted = new Set(myReports.filter((r: any) => r.status !== "草稿").map((r: any) => r.rtype));
        const items = types
          .filter((t: any) => t.enabled && t.due_day)
          .map((t: any) => {
            const dd = Math.min(t.due_day, today.daysInMonth());
            const due = today.date(dd);
            // 截止日往前推 5 个工作日（跳过周六日）作为提醒起点
            let s = due.subtract(1, "day");
            let c = 0;
            while (c < 5) {
              const dow = s.day();
              if (dow !== 0 && dow !== 6) c++;
              if (c < 5) s = s.subtract(1, "day");
            }
            if (today.isBefore(s, "day")) return null;
            const overdue = today.isAfter(due, "day");
            const done = !overdue && submitted.has(t.name);
            const diffDays = Math.abs(today.diff(due, "day"));
            return {
              id: `report-${t.id}`,
              title: done ? `${t.name}已提交` : overdue ? `${t.name}已逾期未提交` : `${t.name}待提交`,
              desc: done
                ? `截止 ${due.format("M月D日")}，本月汇报已完成`
                : overdue
                  ? `截止 ${due.format("M月D日")}，已逾期 ${diffDays} 天，请尽快提交`
                  : `截止 ${due.format("M月D日")}，还剩 ${diffDays || "不足 1"} 天（${s.format("M月D日")}起提醒）`,
              overdue,
              done,
              dueMs: due.valueOf(),
              onClick: () => onNavigate("sub:perf-report"),
            };
          })
          .filter(Boolean) as typeof todoItems;
        // 排序：新到旧（截止日近的在前）
        items.sort((a, b) => b.dueMs - a.dueMs);
        setTodoItems(items);
      } catch {
        setTodoItems([]);
      }
    })();
  }, [curMonth, onNavigate]);

  // 驳回原因弹窗（报销/聚餐申请）：居中弹窗替代 window.prompt
  const [rbReject, setRbReject] = useState<{ open: boolean; kind: "rb" | "dinner" | "tb" | "supply" | null; id: number; title: string; note: string }>({ open: false, kind: null, id: 0, title: "", note: "" });
  const [approving, setApproving] = useState(false);
  const [confirmingSmsId, setConfirmingSmsId] = useState<number | null>(null);

  const approveGeneric = async (
    kind: "leave" | "ot" | "rb" | "hr" | "outing" | "dinner" | "tb" | "supply",
    id: number,
    status: "已通过" | "已驳回",
    note = "",
  ) => {
    if (status === "已驳回" && (kind === "rb" || kind === "dinner" || kind === "tb" || kind === "supply")) {
      const it = kind === "rb" ? pendingReimb.find((x) => x.id === id)
        : kind === "dinner" ? pendingDinner.find((x) => x.id === id)
        : kind === "supply" ? pendingSupplies.find((x) => x.id === id)
        : pendingTb.find((x) => x.id === id);
      setRbReject({ open: true, kind, id, title: ((it?.item_name || it?.title || it?.reason || "") as string).slice(0, 40), note: "" });
      return;
    }
    await doApprove(kind, id, status, note);
  };

  const doApprove = async (
    kind: "leave" | "ot" | "rb" | "hr" | "outing" | "dinner" | "tb" | "supply",
    id: number,
    status: "已通过" | "已驳回",
    note: string,
  ) => {
    if (approving) return;
    setApproving(true);
    try {
      if (kind === "leave") {
        // 考勤联动、调休扣减/恢复已由后端审批接口在同一事务内完成，前端不再二次调用
        await oaApi.reviewLeave(id, { status, approve_note: note });
      }
      if (kind === "ot") await oaApi.reviewOvertime(id, { status, approve_note: note });
      if (kind === "rb") await oaApi.reviewReimbursement(id, { status, approve_note: note });
      if (kind === "hr") await oaApi.reviewHiringRequest(id, { status, approve_note: note });
      if (kind === "dinner") await dinnerApi.review(id, { status, note });
      if (kind === "supply") await oaApi.reviewSupply(id, { status, note });
      if (kind === "tb") {
        await teamBuildingApi.review(id, { status, note });
        // 审批通过后同步发布全员报名任务（含 #TB:id# 标记，详情弹窗可报名）
        if (status === "已通过") {
          const a = pendingTb.find((x) => x.id === id);
          if (a) {
            const tj = (s: string) => (s && dayjs(s).isValid() ? dayjs(s) : null);
            await syncTbPublishTask(id, {
              title: a.title, time: a.start_at && a.end_at ? [tj(a.start_at)!, tj(a.end_at)!] : null,
              deadline: tj(a.deadline), location: a.location, budget: a.budget || undefined,
              max_people: a.max_people || undefined, description: a.description,
            }).catch(() => {});
          }
        }
      }
      if (kind === "outing") {
        await outingApi.review(id, {
          status,
          approve_note: status === "已驳回" ? (note || "不批准") : (note || ""),
        });
      }
      message.success(status === "已通过" ? "已通过该申请" : "已驳回该申请");
      loadPending();
    } catch (e: any) {
      message.error(e?.response?.data?.detail || "审批失败，请稍后重试");
    } finally {
      setApproving(false);
    }
  };

  // 报销明细查看（财务审批前可核对费用明细）
  const [rbDetail, setRbDetail] = useState<any>(null);

  // 驳回原因弹窗（居中 + 样式化）
  const confirmReject = async () => {
    const { kind, id, note } = rbReject;
    if (approving) return;
    if (!note.trim()) { message.warning("请填写驳回原因"); return; }
    await doApprove(kind as "rb" | "dinner" | "tb" | "supply", id, "已驳回", note.trim());
    setRbReject({ open: false, kind: null, id: 0, title: "", note: "" });
  };

  // 验证码提醒卡片：最新短信验证码 + 一键确认（记录确认人）
  const [smsItems, setSmsItems] = useState<any[]>([]);
  const loadSms = useCallback(async () => {
    try {
      const r: any = await oaApi.listSms({ only_unread: true });
      // 最新验证码通知在上（最近 → 最远）
      setSmsItems(sortByNewestFirst(r?.data?.data?.items || r?.data?.items || []));
    } catch {
      setSmsItems([]);
    }
  }, []);
  useEffect(() => { loadSms(); const t = setInterval(loadSms, 30000); return () => clearInterval(t); }, [loadSms]);
  const confirmSmsItem = async (id: number) => {
    if (confirmingSmsId !== null) return;
    setConfirmingSmsId(id);
    try {
      await oaApi.confirmSms(id);
      message.success("已确认");
      loadSms();
    } catch (e: any) {
      message.error(e?.response?.data?.detail || "确认失败");
    } finally {
      setConfirmingSmsId(null);
    }
  };

  return (
    <Spin spinning={loading}>
      {showMod("todo") && todoItems.length > 0 && (
        <Card
          size="small"
          style={{ marginBottom: 12 }}
          title={
            <Space size={6}>
              <Bell size={14} />
              <span>待处理事务</span>
            </Space>
          }
          extra={<Tag color={todoItems.some((it) => it.overdue) ? "red" : todoItems.every((it) => it.done) ? "green" : "orange"}>{todoItems.length} 项</Tag>}
        >
          <div className="oa-dash-scroll" style={{ display: "grid", gap: 8 }}>
            {todoItems.map((it) => (
              <div
                key={it.id}
                onClick={it.onClick}
                style={{
                  cursor: "pointer",
                  background: it.overdue ? "#fff1f0" : it.done ? "#f6ffed" : "#fffbe6",
                  border: `1px solid ${it.overdue ? "#ffa39e" : it.done ? "#b7eb8f" : "#ffd591"}`,
                  borderRadius: 8,
                  padding: "8px 12px",
                }}
              >
                <Text strong style={{ fontSize: 13, color: it.overdue ? "#cf1322" : it.done ? "#389e0d" : "#d46b08" }}>{it.title}</Text>
                <div><Text type="secondary" style={{ fontSize: 12 }}>{it.desc}</Text></div>
              </div>
            ))}
          </div>
        </Card>
      )}
      {showMod("price") && priceChanges.length > 0 && (
        <Card
          size="small"
          style={{ marginBottom: 12, borderColor: "#ffa39e", background: "#fff1f0" }}
          title={<span style={{ color: "#cf1322" }}>{priceChanges[0]?.item || "社保价目已变动"}</span>}
          extra={
            <Button
              size="small"
              type="primary"
              onClick={async () => {
                try {
                  await socialPriceApi.readChanges();
                } catch {
                  /* 非管理员无权标记已读，不影响跳转查看 */
                }
                setPriceChanges([]);
                onNavigate("sub:social");
              }}
            >
              去查看缴纳明细
            </Button>
          }
        >
          <Text type="secondary" style={{ fontSize: 13 }}>
            {priceChanges
              .map((c) => c.detail || `${c.item}：${c.old_amount ?? "—"} → ${c.new_amount ?? "—"} 元/月`)
              .join("；")}
            ，请在「社保公积金缴纳情况」中核对并处理。
          </Text>
        </Card>
      )}
      {showMod("ss") && (ssReminder || fundReminder) && (
        <div style={{ marginBottom: 16, display: "grid", gap: 12 }}>
          {ssReminder && (
            <Card
              size="small"
              style={{ borderColor: "#ffd591", background: "#fffbe6" }}
              title={<span style={{ color: "#d46b08" }}>本月社保缴纳期（每月 16-19 日）</span>}
              extra={
                <Button size="small" type="primary" onClick={() => onNavigate("sub:social")}>
                  {ssRecorded ? "查看全员缴纳明细" : "生成全员缴纳明细"}
                </Button>
              }
            >
              <Text type="secondary" style={{ fontSize: 13 }}>
                {ssRecorded
                  ? `${curMonth} 的全员社保缴纳明细已生成，请核对档位与金额后及时缴纳。`
                  : `${curMonth} 的全员社保缴纳明细尚未生成，请及时在「社保公积金缴纳情况」板块生成并确认。`}
              </Text>
            </Card>
          )}
          {fundReminder && (
            <Card
              size="small"
              style={{ borderColor: "#91caff", background: "#f0f9ff" }}
              title={<span style={{ color: "#0958d9" }}>本月公积金缴纳期（每月 25 日起）</span>}
              extra={
                <Button size="small" type="primary" onClick={() => onNavigate("sub:social")}>
                  {ssRecorded ? "查看全员缴纳明细" : "生成全员缴纳明细"}
                </Button>
              }
            >
              <Text type="secondary" style={{ fontSize: 13 }}>
                公积金按月于 25 号前完成缴纳，请前往「社保公积金缴纳情况」核对或生成 {curMonth} 全员缴纳明细。
              </Text>
            </Card>
          )}
        </div>
      )}

      {/* 集中审批中心（管理员）：请假 / 加班 / 报销 / 招新申请 —— 各子模块可按部门角色配置可见性 */}
      {isAdmin && ["approve-leave", "approve-overtime", "approve-reimb", "approve-hiring", "approve-outing", "approve-dinner", "approve-supply"].some(showMod) && (
        <Card
          size="small"
          style={{ marginBottom: 16 }}
          title={
            <Space wrap>
              <span style={{ fontWeight: 600 }}>集中审批中心</span>
              <Badge count={pendingLeaves.length + otPending.length + pendingReimb.length + pendingHiring.length + pendingOuting.length + pendingDinner.length + pendingTb.length + pendingSupplies.length} color="#faad14" overflowCount={99} />
            </Space>
          }
        >
          <div className="oa-dash-scroll" style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(320px, 1fr))", gap: 12 }}>
            {([
              { key: "approve-leave" as const, kind: "leave" as const, title: "请假申请", list: pendingLeaves, nav: "sub:ap-leave" },
              { key: "approve-overtime" as const, kind: "ot" as const, title: "加班申请", list: otPending, nav: "sub:ap-overtime" },
              { key: "approve-reimb" as const, kind: "rb" as const, title: "报销申请", list: pendingReimb, nav: "sub:ap-expense" },
              { key: "approve-hiring" as const, kind: "hr" as const, title: "岗位招新申请", list: pendingHiring, nav: "sub:ap-hiring" },
              { key: "approve-outing" as const, kind: "outing" as const, title: "外出申请", list: pendingOuting, nav: "sub:ap-outing" },
              { key: "approve-supply" as const, kind: "supply" as const, title: "设备领用申请", list: pendingSupplies, nav: "cat:公司耗材申请" },
              { key: "approve-dinner" as const, kind: "dinner" as const, title: "团建申请（聚餐+团建）", list: sortByNewestFirst([
                ...pendingDinner.map((x: any) => ({ ...x, _kind: "dinner" as const })),
                ...pendingTb.map((x: any) => ({ ...x, _kind: "tb" as const })),
              ]), nav: "cat:外出团建" },
            ].filter((g) => showMod(g.key))).map((g) => (
              <div
                key={g.key}
                data-approval-window={g.key}
                data-active={activeApprovalWin === g.key ? "1" : "0"}
                style={{ border: "1px solid #f0f0f0", borderRadius: 8, padding: "8px 12px" }}
              >
                <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 4 }}>
                  <Text strong>{g.title}（{g.list.length}）</Text>
                  <a onClick={() => onNavigate(g.nav)}>去处理</a>
                </div>
                {g.list.length === 0 && <Text type="secondary" style={{ fontSize: 12 }}>暂无待审批</Text>}
                {g.list.length > 0 && (
                <div className="oa-approval-scroll">
                {g.list.map((it: any) => {
                  const on = g.key === "approve-outing" ? parseOutingNote(it.note) : null;
                  const st = g.key === "approve-outing" ? outingStatusOf(it) : null;
                  return (
                  <div key={it.id} style={{ padding: "6px 0", borderTop: "1px solid #f5f5f5" }}>
                    <div style={{ display: "flex", justifyContent: "space-between", gap: 8, alignItems: "center" }}>
                      <Text style={{ fontSize: 13 }}>
                        <b>{it.username || it.nickname || it.requester_name || it.creator || it.applicant || it.name || it.assignee || "—"}</b>
                        {g.key === "approve-outing" && it.group ? ` · ${it.group}` : it.leave_type ? ` · ${it.leave_type}` : it.category ? ` · ${it.category}` : it.position_name ? ` · ${it.position_name}` : ""}
                        {g.key === "approve-supply" && it.item_name ? ` · ${it.item_name} ×${it.quantity}` : ""}
                        {g.kind === "rb" && it.type ? ` · ${it.type}` : ""}
                        {it._kind === "dinner" && it.type ? ` · ${it.type}` : ""}
                        {it._kind === "tb" && (it.location || it.start_at) ? ` · ${it.location || it.start_at}` : ""}
                        {it.duration != null ? ` · ${it.duration}${it.unit || ""}` : ""}
                        {it.amount != null ? ` · ¥${it.amount}` : it.budget != null && (it._kind === "dinner" || it._kind === "tb") ? ` · 预算 ¥${it.budget}` : ""}
                        {g.key === "approve-outing" && <Tag style={{ marginLeft: 6 }} color={st === "已通过" ? "green" : st === "已驳回" ? "red" : "orange"}>{st}</Tag>}
                      </Text>
                      <Space size={4}>
                        {g.kind === "rb" && Array.isArray(it.details) && it.details.length > 0 && (
                          <Button size="small" onClick={() => setRbDetail(it)}>明细</Button>
                        )}
                        {g.key === "approve-leave" && (
                          <Button size="small" onClick={() => viewLeaveDetail(it)}>查看详情</Button>
                        )}
                        <Button size="small" type="primary" onClick={() => approveGeneric(it._kind || g.kind, it.id, "已通过")}>通过</Button>
                        <Button size="small" danger onClick={() => approveGeneric(it._kind || g.kind, it.id, "已驳回")}>驳回</Button>
                      </Space>
                    </div>
                    {on && (
                      <div style={{ fontSize: 12, color: "#8c8c8c", marginTop: 2, lineHeight: 1.9 }}>
                        <div>事由：{it.title}</div>
                        {on.time && <div>时间：{on.time[1]} ~ {on.time[2]}</div>}
                        {on.addr && <div>地址：{on.addr[1]}</div>}
                        {on.att && <div>附件：{on.att[1]}</div>}
                      </div>
                    )}
                    {!on && (it.reason || it.title || it.note || it.requirement) && (
                      <div style={{ fontSize: 12, color: "#8c8c8c", marginTop: 2, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
                        {it.reason || it.title || it.note || it.requirement}
                      </div>
                    )}
                  </div>
                  );
                })}
                </div>
                )}
              </div>
            ))}
          </div>
        </Card>
      )}

      {/* 请假详情弹窗 */}
      <Modal
        title={leaveDetail.item ? `请假详情（${leaveDetail.item.nickname || leaveDetail.item.username}）` : "请假详情"}
        open={leaveDetail.open}
        onCancel={() => setLeaveDetail({ open: false, item: null, urls: [] })}
        footer={null}
        width={680}
      >
        {leaveDetail.item && (
          <>
            <Descriptions size="small" column={2} bordered>
              <Descriptions.Item label="申请人">{leaveDetail.item.nickname || leaveDetail.item.username}</Descriptions.Item>
              <Descriptions.Item label="请假类型">
                <Tag color={leaveDetail.item.leave_type === "主管代请" ? "geekblue" : "blue"}>{leaveDetail.item.leave_type || "—"}</Tag>
              </Descriptions.Item>
              <Descriptions.Item label="开始时间">{leaveDetail.item.start_date || "—"}</Descriptions.Item>
              <Descriptions.Item label="结束时间">{leaveDetail.item.end_date || "—"}</Descriptions.Item>
              <Descriptions.Item label="状态">{statusTag(leaveDetail.item.status)}</Descriptions.Item>
              <Descriptions.Item label="审批人">{leaveDetail.item.approver || "—"}</Descriptions.Item>
              <Descriptions.Item label="请假事由" span={2}>{leaveDetail.item.reason || "—"}</Descriptions.Item>
              {leaveDetail.item.approve_note && <Descriptions.Item label="审批备注" span={2}>{leaveDetail.item.approve_note}</Descriptions.Item>}
            </Descriptions>
            {leaveDetail.urls.length > 0 && (
              <>
                <div style={{ marginTop: 16, marginBottom: 8 }}><Text strong>通知部门主管截图</Text></div>
                <Image.PreviewGroup>
                  <div style={{ display: "flex", flexWrap: "wrap", gap: 12 }}>
                    {leaveDetail.urls.map((u, i) => (
                      <Image key={i} src={u} width={200} style={{ borderRadius: 6 }} />
                    ))}
                  </div>
                </Image.PreviewGroup>
              </>
            )}
          </>
        )}
      </Modal>

      {/* 报销费用明细弹窗 */}
      <Modal
        title={rbDetail ? `费用明细（${rbDetail.username || "—"}｜${rbDetail.type}｜合计 ¥${Number(rbDetail.total || 0).toFixed(2)}）` : "费用明细"}
        open={!!rbDetail}
        onCancel={() => setRbDetail(null)}
        footer={[
          Array.isArray(rbDetail?.details) && rbDetail.details.length > 0 && (
            <Button key="dl" icon={<Download size={14} />} onClick={() => downloadReimbCsv(rbDetail)}>下载明细</Button>
          ),
          <Button key="ok" type="primary" onClick={() => setRbDetail(null)}>知道了</Button>,
        ].filter(Boolean)}
        width={rbDetail?.detail_table?.kind === "social_security" ? 1120 : 620}
      >
        {rbDetail && (
          <div style={{ display: "grid", gap: 10 }}>
            <div style={{ fontSize: 13 }}>
              <Text type="secondary">事由：</Text>{rbDetail.reason || "—"}
            </div>
            <ReimbDetails details={rbDetail.details} detailTable={rbDetail.detail_table} />
            {rbDetail.attachment_name && (
              <div style={{ fontSize: 13 }}>
                <Text type="secondary">附件：</Text>
                <a href={rbDetail.attachment_url} target="_blank" rel="noreferrer">{rbDetail.attachment_name}</a>
              </div>
            )}
          </div>
        )}
      </Modal>

      {/* 驳回原因弹窗（报销/聚餐） */}
      <Modal
        title={null}
        open={rbReject.open}
        onCancel={() => setRbReject({ open: false, kind: null, id: 0, title: "", note: "" })}
        onOk={confirmReject}
        okText="确认驳回"
        okButtonProps={{ danger: true }}
        cancelText="取消"
        centered
        width={440}
        styles={{ content: { borderRadius: 12, padding: 0, overflow: "hidden" }, header: { display: "none" } }}
      >
        <div style={{ padding: "20px 24px 8px", display: "flex", alignItems: "center", gap: 12 }}>
          <div style={{
            width: 40, height: 40, borderRadius: 10, flexShrink: 0,
            background: "#fff1f0", display: "flex", alignItems: "center", justifyContent: "center",
          }}>
            <Trash2 size={20} color="#cf1322" />
          </div>
          <div>
            <div style={{ fontSize: 16, fontWeight: 600 }}>驳回该申请</div>
            {rbReject.title && <div style={{ fontSize: 12, color: "#8c8c8c", marginTop: 2 }}>{rbReject.title}</div>}
          </div>
        </div>
        <div style={{ padding: "8px 24px 20px" }}>
          <div style={{ fontSize: 12, color: "#8c8c8c", marginBottom: 6 }}>驳回原因（必填，将通知申请人）</div>
          <TextArea
            rows={3}
            value={rbReject.note}
            onChange={(e) => setRbReject((prev) => ({ ...prev, note: e.target.value }))}
            placeholder="请填写驳回原因，如：发票不全、超预算等"
            maxLength={200}
            showCount
          />
        </div>
      </Modal>

      {/* 招新通知（管理层/人事可见） */}
      {showMod("hiring-notice") && hiringNotices.length > 0 && (
        <div style={{ marginBottom: 16, display: "grid", gap: 8 }}>
          {hiringNotices.slice(0, 5).map((n: any) => (
            <Alert
              key={n.id}
              type="info"
              showIcon
              message={
                <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 8 }}>
                  <span>{n.message || `${n.department || ""}新增岗位招新申请`}</span>
                  <Button size="small" onClick={async () => { await oaApi.readHiringNotice(n.id); loadPending(); }}>知道了</Button>
                </div>
              }
            />
          ))}
        </div>
      )}

      {/* 离职通知卡：准备离职（可挽留） / 已离职（财务人事） */}
      {showMod("offboard") && offNotices.length > 0 && (
        <div style={{ marginBottom: 16, display: "grid", gap: 8 }}>
          {offNotices.map((n) => (
            <Alert
              key={n.id}
              type={n.kind === "apply" ? "warning" : "info"}
              showIcon
              message={
                <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
                  <span>
                    {n.kind === "apply" ? (
                      <>
                        <b>{n.name}</b> 准备离职（{n.level}）—— 是否需要挽留？
                      </>
                    ) : (
                      <>
                        <b>{n.name}</b> 已经离职（{n.target_dept}通知）
                      </>
                    )}
                  </span>
                  <Space size={6}>
                    {n.kind === "apply" ? (
                      <>
                        <Button size="small" type="primary" onClick={async () => { await oaApi.offboardRetain(n.id); message.success("已记录挽留，请尽快与员工沟通"); loadOffNotices(); }}>尝试挽留</Button>
                        <Button size="small" onClick={async () => { await oaApi.offboardIgnore(n.id); loadOffNotices(); }}>暂不挽留</Button>
                      </>
                    ) : (
                      <Button size="small" onClick={async () => { await oaApi.offboardIgnore(n.id); loadOffNotices(); }}>知道了</Button>
                    )}
                  </Space>
                </div>
              }
              description={
                n.kind === "apply" ? (
                  <span>
                    {n.message}
                    {n.attachment_url && (
                      <>
                        {" "}
                        <a href={n.attachment_url} target="_blank" rel="noreferrer">{n.attachment_name ? `下载附件：${n.attachment_name}` : "下载离职申请附件"}</a>
                      </>
                    )}
                  </span>
                ) : undefined
              }
            />
          ))}
        </div>
      )}

      <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fill, minmax(220px, 1fr))", gap: 16, marginBottom: 16 }}>
        {showMod("stats") && statCards.map(([k, v]) => (
          <Card key={k as string} size="small">
            <div style={{ fontSize: 13, color: "#8c8c8c" }}>{SUMMARY_LABELS[k as string] || k}</div>
            <div style={{ fontSize: 26, fontWeight: 600, marginTop: 4 }}>{String(v)}</div>
          </Card>
        ))}
        {statCards.length === 0 && (
          <Card size="small" style={{ gridColumn: "1 / -1" }}>
            <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="暂无统计数据" />
          </Card>
        )}
      </div>

      {/* 休假通知推送提醒（每 28 天推送给管理员，点击查看跳转预发送内容） */}
      {showMod("holiday-push") && holidayPush.length > 0 && (
        <div style={{ marginBottom: 16, display: "grid", gap: 8 }}>
          {holidayPush.map((n: any) => (
            <Alert
              key={n.id}
              type="warning"
              showIcon
              message={
                <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 8 }}>
                  <span>{n.title}</span>
                  <Button size="small" type="primary" onClick={() => { setHolidayModal(true); onNavigate("sub:notif-holiday"); }}>查看</Button>
                </div>
              }
              description={<div style={{ whiteSpace: "pre-wrap", fontSize: 12 }}>{n.content}</div>}
            />
          ))}
        </div>
      )}

      <div style={{ display: "grid", gridTemplateColumns: "minmax(0, 1fr) minmax(0, 1fr)", gap: 16 }}>
        {showMod("publish-task") && (
          <div
            data-approval-window="win-task"
            data-active={activeApprovalWin === "win-task" ? "1" : "0"}
            style={{ minWidth: 0 }}
          >
            <OaPublishTask compact />
          </div>
        )}
        {showMod("holiday") && (
        <div
          data-approval-window="win-notify"
          data-active={activeApprovalWin === "win-notify" ? "1" : "0"}
          style={{ minWidth: 0 }}
        >
        <Card
          size="small"
          title="通知中心"
          style={{ height: "100%" }}
        >
          <div className="oa-approval-scroll">
          {holidayPreview.length === 0 && smsItems.length === 0 && <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="暂无未来休假安排" />}
          {holidayPreview.length > 0 && (() => {
            const p = holidayPreview[0];
            return (
              <div style={{ padding: "8px 0" }}>
                <Space wrap>
                  <Tag color="blue">{p.start_date} ~ {p.end_date}</Tag>
                  <Tag color={p.mode === "confirm" ? (p.confirmed ? "green" : "red") : "orange"}>
                    {dayjs(p.send_day).format("M月D日")}（{WEEK_CN_D[dayjs(p.send_day).day()]}）{p.send_time} 发送
                    {p.mode === "confirm" ? (p.confirmed ? " · 已确认" : " · 待确认") : ""}
                  </Tag>
                  <Button size="small" type="primary" onClick={() => setHolidayModal(true)}>查看未来四周</Button>
                </Space>
                <div style={{ fontSize: 12, color: "#8c8c8c", marginTop: 6 }}>共 {holidayPreview.length} 周安排，点击「查看未来四周」可预览、修改与确认发送</div>
              </div>
            );
          })()}

          {/* 验证码提醒：最新短信验证码 + 一键确认（记录确认人） */}
          {showMod("sms-verify") && smsItems.length > 0 && (
            <div style={{ marginTop: 8, paddingTop: 8, borderTop: "1px solid #f0f0f0" }}>
              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 8 }}>
                <Space size={6}>
                  <span style={{ fontWeight: 600 }}>验证码提醒</span>
                  <Badge count={smsItems.length} color="#faad14" overflowCount={9} />
                </Space>
                <Button size="small" onClick={() => onNavigate("sub:notif-sms")}>查看全部</Button>
              </div>
              <div style={{ display: "grid", gap: 6 }}>
                {smsItems.map((it) => {
                  const ph = String(it.phone || "");
                  const maskedPhone = ph.length >= 7 ? `${ph.slice(0, 3)}****${ph.slice(-4)}` : ph;
                  return (
                    <div key={it.id} className="oa-sms-item">
                      <div style={{ minWidth: 0 }}>
                        {/* 手机号脱敏展示在验证码上方 */}
                        <Space wrap size={4}>
                          <Text strong style={{ fontSize: 12 }}>{it.platform || "验证码"}</Text>
                          {it.channel && <Tag color="geekblue" style={{ fontSize: 11, lineHeight: "16px", padding: "0 6px" }}>{it.channel}</Tag>}
                          {maskedPhone && <Text type="secondary" style={{ fontSize: 12 }}>{maskedPhone}</Text>}
                          <Text type="secondary" style={{ fontSize: 12 }}>
                            {it.created_at ? dayjs(it.created_at).format("MM-DD HH:mm") : ""}
                          </Text>
                          {it.confirmed_by && <Tag color="green" style={{ fontSize: 11, lineHeight: "16px", padding: "0 6px" }}>已确认：{it.confirmed_by}</Tag>}
                        </Space>
                        <div>
                          <Text strong className="oa-sms-code">{it.code || "—"}</Text>
                        </div>
                      </div>
                      <Space size={4}>
                        <Button size="small" onClick={() => copyText(it.code || "")}>复制</Button>
                        {!it.confirmed_by && (
                          <Button size="small" type="primary" onClick={() => confirmSmsItem(it.id)}>确认</Button>
                        )}
                      </Space>
                    </div>
                  );
                })}
              </div>
            </div>
          )}
          </div>
        </Card>
        </div>
        )}

        {showMod("my-leaves") && (
        <div
          data-approval-window="win-myleaves"
          data-active={activeApprovalWin === "win-myleaves" ? "1" : "0"}
          style={{ minWidth: 0 }}
        >
        <Card
          size="small"
          title="我的审批单"
          style={{ height: "100%" }}
          extra={<a onClick={() => onNavigate("__leave__")}>去请假</a>}
        >
          <div className="oa-approval-scroll">
          {myLeaves.length === 0 && <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="暂无请假记录" />}
          {sortByNewestFirst(myLeaves).map((it: any) => (
            <div key={it.id} style={{ padding: "8px 0", borderBottom: "1px solid #f0f0f0" }}>
              <Space wrap>
                <Text strong>{it.leave_type || it.type}</Text>
                <Text type="secondary">{it.start_date} ~ {it.end_date}</Text>
                {statusTag(it.status)}
              </Space>
              {it.approve_note && <div style={{ fontSize: 12, color: "#8c8c8c" }}>审批备注：{it.approve_note}</div>}
            </div>
          ))}
          </div>
        </Card>
        </div>
        )}
      </div>

      {/* 管理员：工作台模块可见性设置 */}
      {isAdmin && (
        <div style={{ marginTop: 4, textAlign: "right" }}>
          <Button size="small" type="primary" ghost onClick={openPermModal}>权限设置</Button>
        </div>
      )}
      <Modal
        title="权限设置（按角色）"
        open={permModal}
        onCancel={() => setPermModal(false)}
        width={720}
        footer={
          <Space>
            <Button onClick={() => setPermModal(false)}>关闭</Button>
            <Button type="primary" loading={permSaving} onClick={savePermCombo}>保存当前角色权限</Button>
          </Space>
        }
      >
        <div style={{ display: "grid", gap: 12 }}>
          <Space wrap>
            <span>角色：</span>
            <Select
              style={{ width: 200 }}
              value={permRole}
              onChange={(v) => { setPermRole(v); loadPermCombo(v); }}
              options={[{ value: 0, label: "全部角色" }, ...permRoles.map((r) => ({ value: r.id, label: r.name }))]}
            />
          </Space>
          <Text type="secondary" style={{ fontSize: 12 }}>
            角色按层级排列；保存后，该角色仅可查看勾选的工作台模块与功能板块，<b>未勾选的板块在导航中隐藏且无法进入</b>；未配置任何权限的角色在 OA 中不可见任何内容（勾选全部为空）；「全部角色」为全局兜底配置，与角色专属配置取并集。管理员/HR 默认拥有全部权限。两组分别勾选、一次保存。
          </Text>
          <div>
            <Tabs
              activeKey={permTab}
              onChange={setPermTab}
              items={[
                {
                  key: "widget",
                  label: "工作台模块",
                  children: (
                    <Checkbox.Group
                      value={permWidget}
                      onChange={(v) => setPermWidget(v as string[])}
                      style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 8, paddingTop: 6 }}
                      options={WIDGET_MODULES.map((m) => ({ label: m.label, value: m.key }))}
                    />
                  ),
                },
                {
                  key: "nav",
                  label: "功能板块",
                  children: (
                    <Checkbox.Group
                      value={permNav}
                      onChange={(v) => setPermNav(v as string[])}
                      style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 8, paddingTop: 6 }}
                      options={NAV_MODULE_CATALOG.map((m) => ({ label: `${m.group} · ${m.label}`, value: m.key }))}
                    />
                  ),
                },
                {
                  key: "summary",
                  label: "当前各角色可见板块",
                  children: (
                    <div style={{ paddingTop: 6 }}>
                      {permSummary.length === 0 && (
                        <Text type="secondary" style={{ fontSize: 12 }}>暂无 OA 角色权限配置（未配置的角色在 OA 中不可见任何内容）</Text>
                      )}
                      {permSummary.map((s, i) => (
                        <div key={i} style={{ padding: "6px 0", borderBottom: "1px dashed #f0f0f0", fontSize: 12 }}>
                          <Space size={6} wrap>
                            <Tag color="geekblue">{s.role}</Tag>
                            <Text type="secondary">可见 {s.modules.length} 项：</Text>
                            <Text style={{ fontSize: 12 }}>{s.modules.join("、") || "（空 = 该角色在 OA 中不可见任何内容）"}</Text>
                          </Space>
                        </div>
                      ))}
                    </div>
                  ),
                },
              ]}
            />
          </div>
        </div>
      </Modal>

      {/* 未来四周预发送内容弹窗：可修改时段，点击「确定」确认后才可发送 */}
      <Modal
        title="未来四周休假通知预发送内容"
        open={holidayModal}
        onCancel={() => { setHolidayModal(false); setHolidayEditing(null); }}
        footer={<Button onClick={() => { setHolidayModal(false); setHolidayEditing(null); }}>关闭</Button>}
        width={680}
      >
        <div style={{ display: "grid", gap: 12 }}>
          {holidayPreview.length === 0 && <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="暂无未来休假安排" />}
          {holidayPreview.map((p) => {
            const editing = holidayEditing?.id === p.node_id ? holidayEditing : null;
            const node = holidayNodes.find((x) => x.id === p.node_id);
            return (
              <div key={p.node_id} style={{ border: "1px solid #f0f0f0", borderRadius: 8, padding: "10px 12px" }}>
                {editing ? (
                  <div style={{ display: "grid", gap: 8 }}>
                    <Space wrap>
                      <DatePicker.RangePicker
                        value={editing.range}
                        onChange={(v) => setHolidayEditing((prev) => prev ? { ...prev, range: v as [Dayjs, Dayjs] } : prev)}
                      />
                      <DatePicker
                        value={editing.send_day}
                        placeholder="发送日（默认前一天/仅周日休息默认周五）"
                        onChange={(v) => setHolidayEditing((prev) => prev ? { ...prev, send_day: v } : prev)}
                      />
                    </Space>
                    <Space>
                      <Button size="small" type="primary" onClick={async () => {
                        if (!node) { message.error("未找到节点数据"); return; }
                        try {
                          await notifyApi.updateNode(p.node_id, {
                            name: node.name,
                            start_date: editing.range[0].format("YYYY-MM-DD"),
                            end_date: editing.range[1].format("YYYY-MM-DD"),
                            template_id: node.template_id ?? null,
                            overrides: node.overrides || {},
                            enabled: node.enabled,
                            send_day: editing.send_day ? editing.send_day.format("YYYY-MM-DD") : null,
                          });
                          message.success("已修改；确认后于发送日 18:00 自动发送");
                          setHolidayEditing(null);
                          loadHoliday();
                        } catch (e: any) { message.error(e?.response?.data?.detail || "修改失败"); }
                      }}>保存</Button>
                      <Button size="small" onClick={() => setHolidayEditing(null)}>取消</Button>
                    </Space>
                  </div>
                ) : (
                  <>
                    <Space wrap size={6}>
                      <Tag color="purple">{p.name}</Tag>
                      <Tag color="blue">{p.start_date} ~ {p.end_date}</Tag>
                      <Tag color={p.mode === "confirm" ? (p.confirmed ? "green" : "red") : "orange"}>
                        {dayjs(p.send_day).format("M月D日")}（{WEEK_CN_D[dayjs(p.send_day).day()]}）{p.send_time} 发送
                        {p.mode === "confirm" ? (p.confirmed ? "（已确认）" : "（待确认）") : "（常规周五发送）"}
                      </Tag>
                      {isAdmin && (
                        <Button size="small" onClick={() => setHolidayEditing({
                          id: p.node_id,
                          range: [dayjs(p.start_date), dayjs(p.end_date)],
                          send_day: p.send_day ? dayjs(p.send_day) : null,
                        })}>修改</Button>
                      )}
                      {isAdmin && !p.confirmed && !p.sent && (
                        <Popconfirm title={`确定后将于 ${p.send_label} 自动发送到各群，确认发送内容？`} onConfirm={async () => {
                          try {
                            await notifyApi.confirmNode(p.node_id);
                            message.success("已确定，将在发送日 18:00 自动发送");
                            loadHoliday();
                          } catch (e: any) { message.error(e?.response?.data?.detail || "确认失败"); }
                        }}>
                          <Button size="small" type="primary">确定</Button>
                        </Popconfirm>
                      )}
                    </Space>
                    {(p.per_bot || []).map((b: any) => (
                      <div key={b.bot_id} style={{ fontSize: 13, marginTop: 8, background: "#fafafa", borderRadius: 6, padding: "6px 10px", whiteSpace: "pre-wrap" }}>
                        {b.content}
                      </div>
                    ))}
                  </>
                )}
              </div>
            );
          })}
        </div>
      </Modal>
    </Spin>
  );
}

// ==================== 招聘：招聘岗位 ====================

function PositionModule({ onJumpInterview }: { onJumpInterview?: () => void }) {
  const [positions, setPositions] = useState<any[]>([]);
  const [loading, setLoading] = useState(false);
  const [modalOpen, setModalOpen] = useState(false);
  const [jumpOpen, setJumpOpen] = useState(false);
  const [editing, setEditing] = useState<any>(null);
  const [form] = Form.useForm();
  // 发布平台（当前仅 Boss直聘）
  const [platform, setPlatform] = useState("boss");
  // 职位关键词（标签，Select tags 模式：兼容中文输入法回车）
  const [keywords, setKeywords] = useState<string[]>([]);
  // 结构化候选人：一人一行
  const [candidates, setCandidates] = useState<{ name: string; resume_url: string | null; id?: number }[]>([]);
  const [departments, setDepartments] = useState<string[]>([]);
  const [uploadingIdx, setUploadingIdx] = useState<number | null>(null);
  const [uploadProgress, setUploadProgress] = useState(0);
  const [submitting, setSubmitting] = useState<"save" | "publish" | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const res = await oaApi.listRecruit();
      setPositions(pickList(res));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => { load(); }, [load]);

  useEffect(() => {
    // 所属部门选项引用角色（roles）名称
    permissionsApi.getRoles()
      .then((res: any) => {
        const list = res?.data?.data || [];
        setDepartments(list.map((r: any) => r.name).filter(Boolean));
      })
      .catch(() => setDepartments([]));
  }, []);

  const openModal = (pos?: any) => {
    setEditing(pos || null);
    setCandidates(
      pos?.candidates?.map((c: any) => ({ name: c.name, resume_url: c.resume_url ?? null, id: c.id })) || [],
    );
    setKeywords(pos?.requirement?.match(/职位关键词：([^　\n]+)/)?.[1]?.split("、").filter(Boolean) || []);
    form.resetFields();
    form.setFieldsValue({
      position_name: pos?.position_name,
      requirement: pos?.requirement,
      salary: pos?.salary,
      department: pos?.department,
      // Boss 风格字段回填（旧数据合并在 requirement 文本中）
      job_desc: pos?.requirement?.split("\n\n【")[0],
      recruit_type: "应届校园招聘",
      exp: "在校/应届",
      edu: "大专",
      salary_months: "12个月",
    });
    setModalOpen(true);
  };

  const uploadResume = async (file: File, idx: number) => {
    if (uploadingIdx !== null) {
      message.warning("当前有简历正在上传，请稍候");
      return;
    }
    if (!/\.(pdf|doc|docx)$/i.test(file.name)) {
      message.error("仅支持上传 PDF / Word（.pdf/.doc/.docx）简历文件");
      return;
    }
    if (file.size > 20 * 1024 * 1024) {
      message.error("简历大小不能超过 20MB");
      return;
    }
    setUploadingIdx(idx);
    setUploadProgress(0);
    try {
      const res = await oaApi.uploadResume(file, (p) => setUploadProgress(p));
      const url = pickUrl(res);
      if (!url) {
        message.error("上传失败：服务端未返回文件地址，请稍后重试");
        return;
      }
      setCandidates((prev) => prev.map((c, i) => (i === idx ? { ...c, resume_url: url } : c)));
      message.success("简历上传成功");
    } catch (e: any) {
      const status = e?.response?.status;
      const detail = e?.response?.data?.detail;
      if (e?.code === "ECONNABORTED" || e?.message?.includes("timeout")) {
        message.error("简历上传超时，请检查网络或稍后重试");
      } else if (detail) {
        message.error(`简历上传失败：${detail}`);
      } else if (!status) {
        message.error("简历上传失败：网络异常，请检查网络后重试");
      } else {
        message.error("简历上传失败，请稍后重试");
      }
    } finally {
      setUploadingIdx(null);
      setUploadProgress(0);
    }
  };

  const submit = async (publish: boolean) => {
    if (submitting) return;
    if (uploadingIdx !== null) {
      message.warning("简历正在上传中，请等待上传完成后再保存");
      return;
    }
    let v: any;
    try {
      v = await form.validateFields();
    } catch {
      return;
    }
    const mode = publish ? "publish" : "save";
    setSubmitting(mode);
    try {
      // 薪资范围组合为 "3k-4k·12个月"
      const salary = v.salary_min && v.salary_max
        ? `${v.salary_min}-${v.salary_max}·${v.salary_months || "12个月"}`
        : (v.salary_min || v.salary_max ? `${v.salary_min || v.salary_max}-${v.salary_max || v.salary_min}·${v.salary_months || "12个月"}` : undefined);
      // Boss 风格字段合成岗位需求文本
      const extras: string[] = [];
      if (v.exp) extras.push(`经验：${v.exp}`);
      if (v.edu) extras.push(`学历：${v.edu}`);
      if (v.job_type) extras.push(`职位类型：${v.job_type}`);
      if (v.work_place) extras.push(`工作地点：${v.work_place}`);
      if (v.grad_year) extras.push(`毕业时间：${v.grad_year}`);
      if (keywords.length) extras.push(`职位关键词：${keywords.join("、")}`);
      if (v.deadline) extras.push(`招聘截止：${(v.deadline as dayjs.Dayjs).format("YYYY-MM-DD")}`);
      const requirement = [v.job_desc, extras.length ? extras.join("　") : ""].filter(Boolean).join("\n\n") || undefined;
      const payload = {
        position_name: v.position_name,
        requirement,
        salary,
        department: v.department || null,
        ...(publish ? { status: "招聘中" } : {}),
        candidates: candidates.filter((c) => c.name.trim()),
      };
      if (editing) {
        await oaApi.updatePosition(editing.id, { ...payload, id: editing.id });
        // 候选人整体替换（同名候选人后端保留 id 防面试断链）
        if (payload.candidates.length) {
          await oaApi.replaceCandidates(editing.id, payload.candidates).catch(() => undefined);
        }
        message.success(publish ? "岗位已发布" : "岗位已保存");
      } else {
        await oaApi.createPosition(payload);
        message.success(publish ? "岗位已发布" : "岗位已保存");
      }
      setModalOpen(false);
      load();
    } catch (e: any) {
      message.error(e?.response?.data?.detail || "保存失败，请稍后重试");
    } finally {
      setSubmitting(null);
    }
  };

  const [confirmStart, setConfirmStart] = useState<any>(null);
  const [confirmStarting, setConfirmStarting] = useState(false);

  const startInterview = (pos: any) => {
    setConfirmStart(pos);
  };

  const doStartInterview = async () => {
    if (!confirmStart) return;
    setConfirmStarting(true);
    try {
      const r: any = await oaApi.createInterview(confirmStart.id, { round: 1, result: "待面试" });
      const n = r?.data?.data?.created ?? 0;
      message.success(`已开始一轮面试，为 ${n} 位候选人生成待面试记录`);
      setConfirmStart(null);
      load();
      // 通知面试板块立即刷新（跨组件）
      window.dispatchEvent(new CustomEvent("oa-interviews-updated"));
      setJumpOpen(true);
    } catch (e: any) {
      message.error(e?.response?.data?.detail || "开启面试失败");
    } finally {
      setConfirmStarting(false);
    }
  };

  return (
    <Spin spinning={loading}>
      <div style={{ marginBottom: 12, display: "flex", justifyContent: "space-between", alignItems: "center" }}>
        <Space size={10}>
          <Text type="secondary">岗位字段：岗位名称 / 岗位需求 / 薪资 / 候选人列表（一人一行，可各自上传简历附件）</Text>
        </Space>
        <Space size={10}>
          <Text type="secondary">发布平台</Text>
          <Select
            value={platform}
            onChange={setPlatform}
            style={{ width: 160 }}
            options={[{ value: "boss", label: "Boss直聘" }]}
          />
          <Button type="primary" onClick={() => openModal()}>添加岗位</Button>
        </Space>
      </div>

      {positions.length === 0 && <Empty description="暂无招聘岗位" />}

      <div style={{ display: "grid", gap: 12 }}>
        {positions.map((pos) => (
          <Card key={pos.id} size="small">
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: 8 }}>
              <Space wrap>
                <Text strong style={{ fontSize: 15 }}>{pos.position_name}</Text>
                {pos.department && <Tag color="blue">{pos.department}</Tag>}
                {pos.salary && <Tag color="green">薪资：{pos.salary}</Tag>}
                {pos.status && statusTag(pos.status)}
                <Text type="secondary">候选人 {pos.candidates?.length || 0} 人</Text>
              </Space>
              <Space>
                <Button size="small" onClick={() => openModal(pos)}>编辑</Button>
                <Button size="small" type="primary" ghost onClick={() => startInterview(pos)}>开始一轮面试</Button>
                <Popconfirm title="确认删除该岗位？" onConfirm={async () => { await oaApi.deletePosition(pos.id); message.success("已删除"); load(); }}>
                  <Button size="small" danger icon={<Trash2 size={14} />} />
                </Popconfirm>
              </Space>
            </div>
            {pos.requirement && (
              <div style={{ marginTop: 8, fontSize: 13, color: "#595959", whiteSpace: "pre-wrap" }}>{pos.requirement}</div>
            )}
            {pos.candidates?.length > 0 && (
              <div style={{ marginTop: 8, display: "flex", flexWrap: "wrap", gap: 6 }}>
                {pos.candidates.map((c: any) => (
                  <Space key={c.id ?? c.name} size={4} style={{ border: "1px solid #f0f0f0", borderRadius: 6, padding: "2px 8px" }}>
                    <Text>{c.name}</Text>
                    {c.resume_url && (
                      <a onClick={() => window.open(c.resume_url, "_blank")}><Eye size={13} /></a>
                    )}
                  </Space>
                ))}
              </div>
            )}
          </Card>
        ))}
      </div>

      <Modal
        title={<span>发布职位 <Tag color="orange">{platform === "boss" ? "Boss直聘" : platform}</Tag></span>}
        open={modalOpen}
        onCancel={() => { if (!submitting) setModalOpen(false); }}
        maskClosable={!submitting}
        closable={!submitting}
        width={720}
        footer={[
          <Button key="cancel" disabled={!!submitting} onClick={() => setModalOpen(false)}>取消</Button>,
          <Button key="save" loading={submitting === "save"} disabled={submitting === "publish"} onClick={() => submit(false)}>保存</Button>,
          <Button key="pub" type="primary" loading={submitting === "publish"} disabled={submitting === "save"} onClick={() => submit(true)}>发布</Button>,
        ]}
      >
        <Form form={form} layout="vertical">
          <div style={{ display: "flex", alignItems: "baseline", gap: 8, marginBottom: 12 }}>
            <span style={{ fontSize: 16, fontWeight: 700, color: "#00bebd" }}>1</span>
            <span style={{ fontSize: 15, fontWeight: 600 }}>职位基本信息</span>
            <Text type="secondary" style={{ fontSize: 12 }}>职位名称请勿包含标点、联系方式等无法抵达招聘意图的无效信息</Text>
          </div>
          <Form.Item label="公司">
            <Input value="宝鑫华盛科技有限公司" disabled />
          </Form.Item>
          <Form.Item name="department" label="所属部门">
            <Select
              showSearch
              allowClear
              placeholder="选择部门（角色）"
              options={departments.map((d) => ({ value: d, label: d }))}
              filterOption={(input, option) => (option?.label as string)?.toLowerCase().includes(input.toLowerCase())}
            />
          </Form.Item>
          <Form.Item name="recruit_type" label="招聘类型" initialValue="应届校园招聘">
            <Select options={["应届校园招聘", "社会招聘", "实习招聘"].map((v) => ({ value: v, label: v }))} />
          </Form.Item>
          <Form.Item name="position_name" label="职位名称" rules={[{ required: true, message: "请输入职位名称" }]}>
            <Input placeholder="如：运营专员" />
          </Form.Item>
          <Form.Item
            label={
              <Space size={6} wrap>
                <span>职位描述</span>
                <Text type="secondary" style={{ fontSize: 12 }}>可添加：</Text>
                {[
                  { label: "职位职责", text: "\n【工作内容】\n1、\n2、" },
                  { label: "任职要求", text: "\n【任职要求】\n1、\n2、" },
                  { label: "岗位福利", text: "\n【岗位福利】\n" },
                ].map((t) => (
                  <Tag
                    key={t.label}
                    style={{ cursor: "pointer", marginInlineEnd: 0 }}
                    onClick={() => {
                      const cur = form.getFieldValue("job_desc") || "";
                      form.setFieldsValue({ job_desc: cur + t.text });
                    }}
                  >
                    {t.label}
                  </Tag>
                ))}
              </Space>
            }
            name="job_desc"
          >
            <TextArea rows={6} maxLength={5000} showCount placeholder="请输入职位描述，如：\n【工作内容】\n1、与客户沟通RPA自动化项目需求；\n2、使用python/node.js实现手机、浏览器自动化技能。" />
          </Form.Item>
          <Form.Item name="job_type" label="职位类型">
            <Input placeholder="如：Python" />
          </Form.Item>

          <div style={{ display: "flex", alignItems: "baseline", gap: 8, margin: "8px 0 12px" }}>
            <span style={{ fontSize: 16, fontWeight: 700, color: "#00bebd" }}>2</span>
            <span style={{ fontSize: 15, fontWeight: 600 }}>职位要求</span>
            <Text type="secondary" style={{ fontSize: 12 }}>我们将通过以下条件，为招聘筛选合适的中人，请尽量详细填写</Text>
          </div>
          <div style={{ display: "flex", gap: 16, flexWrap: "wrap" }}>
            <Form.Item name="exp" label="经验" initialValue="在校/应届" style={{ minWidth: 160 }}>
              <Select options={["在校/应届", "1年以内", "1-3年", "3-5年", "5-10年", "10年以上", "不限"].map((v) => ({ value: v, label: v }))} />
            </Form.Item>
            <Form.Item name="edu" label="学历" initialValue="大专" style={{ minWidth: 160 }}>
              <Select options={["大专", "本科", "硕士", "博士", "学历不限"].map((v) => ({ value: v, label: v }))} />
            </Form.Item>
          </div>
          <Form.Item label={<span>薪资范围　<Text type="secondary" style={{ fontSize: 12 }}><CircleDollarSign size={12} style={{ verticalAlign: -2 }} />1k=1千元 10k=1万元</Text></span>} required>
            <Space.Compact>
              <Form.Item name="salary_min" noStyle>
                <Select style={{ width: 110 }} placeholder="3k" allowClear options={["1k","2k","3k","4k","5k","6k","8k","10k","15k","20k","25k","30k"].map((v) => ({ value: v, label: v }))} />
              </Form.Item>
              <Form.Item name="salary_max" noStyle>
                <Select style={{ width: 110 }} placeholder="4k" allowClear options={["1k","2k","3k","4k","5k","6k","8k","10k","15k","20k","25k","30k"].map((v) => ({ value: v, label: v }))} />
              </Form.Item>
              <Form.Item name="salary_months" noStyle initialValue="12个月">
                <Select style={{ width: 130 }} options={["12个月","13个月","14个月","15个月","16个月"].map((v) => ({ value: v, label: v }))} />
              </Form.Item>
            </Space.Compact>
          </Form.Item>
          <Form.Item label="职位关键词" extra="输入后按回车添加（兼容中文输入法），逗号分隔可批量添加，点标签 × 删除">
            <Select
              mode="tags"
              style={{ width: "100%" }}
              placeholder="输入关键词后按回车添加"
              value={keywords}
              onChange={(vals) => setKeywords([...new Set((vals as string[]).map((v) => v.trim()).filter(Boolean))])}
              tokenSeparators={[",", "，"]}
              open={false}
            />
          </Form.Item>
          <Form.Item
            label="工作地点"
            name="work_place"
            extra="请填写真实有效地址，将遵守当地、平台对外检规范。"
          >
            <Input placeholder="如：湖州吴兴区太湖实验室411" />
          </Form.Item>
          <div style={{ display: "flex", gap: 16, flexWrap: "wrap" }}>
            <Form.Item name="grad_year" label="毕业时间" style={{ minWidth: 200 }}>
              <Select allowClear placeholder="请选择毕业时间" options={[2025, 2026, 2027, 2028].map((y) => ({ value: String(y), label: String(y) }))} />
            </Form.Item>
            <Form.Item name="deadline" label="招聘截止时间">
              <DatePicker placeholder="如：2026-09-04" style={{ width: 200 }} />
            </Form.Item>
          </div>
        </Form>
        <div style={{ margin: "4px 0 12px" }}>
          <Text strong>候选人列表（一人一行）</Text>
          <Button size="small" type="dashed" style={{ marginLeft: 8 }} onClick={() => setCandidates((p) => [...p, { name: "", resume_url: null }])}>
            添加候选人
          </Button>
        </div>
        {candidates.map((c, i) => (
          <div key={i} style={{ display: "flex", gap: 8, marginBottom: 8, alignItems: "center" }}>
            <Input
              placeholder="候选人姓名"
              value={c.name}
              onChange={(e) => setCandidates((p) => p.map((x, j) => (j === i ? { ...x, name: e.target.value } : x)))}
              style={{ width: 200 }}
            />
            <Button
              size="small"
              icon={<Download size={14} />}
              loading={uploadingIdx === i}
              disabled={uploadingIdx !== null && uploadingIdx !== i}
              onClick={() => document.getElementById(`resume-file-${i}`)?.click()}
            >
              {uploadingIdx === i
                ? `上传中${uploadProgress > 0 ? ` ${uploadProgress}%` : "..."}`
                : (c.resume_url ? "重新上传简历" : "上传简历")}
            </Button>
            <input
              id={`resume-file-${i}`}
              type="file"
              style={{ display: "none" }}
              accept=".pdf,.doc,.docx"
              disabled={uploadingIdx !== null}
              onChange={(e) => {
                const f = e.target.files?.[0];
                if (f) uploadResume(f, i);
                e.target.value = "";
              }}
            />
            {uploadingIdx === i && (
              <Text type="secondary" style={{ fontSize: 12, whiteSpace: "nowrap" }}>
                正在上传，请勿关闭弹窗...
              </Text>
            )}
            {c.resume_url && <a onClick={() => window.open(c.resume_url!, "_blank")}>查看</a>}
            <Button size="small" danger onClick={() => setCandidates((p) => p.filter((_, j) => j !== i))}>移除</Button>
          </div>
        ))}
        <div style={{ textAlign: "center", color: "#646a73", fontSize: 12, marginTop: 8 }}>
          已阅读并遵守 <a style={{ color: "#00bebd" }}>《招聘行为管理规范》</a>
        </div>
      </Modal>
      {/* 开始一轮面试确认弹窗 */}
      <Modal
        title="开始一轮面试"
        open={!!confirmStart}
        onOk={doStartInterview}
        confirmLoading={confirmStarting}
        onCancel={() => setConfirmStart(null)}
        okText="确认开启面试"
        cancelText="取消"
      >
        <Text>
          即将为岗位 <b>{confirmStart?.position_name}</b> 下的全部候选人开启第一轮面试，
          共 <b>{confirmStart?.candidates?.length || 0} 人</b>。
          确认后候选人将从岗位清空并转移到「面试」栏（按本次开启时间分组），确定开始吗？
        </Text>
      </Modal>
      {/* 开启成功后询问是否跳转到面试 */}
      <Modal
        title="面试已开启"
        open={jumpOpen}
        onOk={() => { setJumpOpen(false); onJumpInterview?.(); }}
        onCancel={() => setJumpOpen(false)}
        okText="跳转到面试"
        cancelText="留在本页"
      >
        <Text>一轮面试已成功开启，是否立即跳转到「面试」板块查看候选人面试记录？</Text>
      </Modal>
    </Spin>
  );
}

// ==================== 招聘：面试 ====================

function InterviewModule() {
  const { user } = useAuth();
  const isAdmin = isAdminRole((user as any)?.role);
  const [positions, setPositions] = useState<any[]>([]);
  const [loading, setLoading] = useState(false);
  const [editing, setEditing] = useState<any>(null);
  const [form] = Form.useForm();
  const [resumeView, setResumeView] = useState<{ url: string | null; name?: string }>({ url: null });
  // 面试人下拉：系统人员名单
  const [interviewerOptions, setInterviewerOptions] = useState<{ value: string; label: string }[]>([]);

  useEffect(() => {
    departmentsApi.getAllUsers()
      .then((r: any) => {
        const list: any[] = r?.data?.data || r?.data || [];
        setInterviewerOptions(list.map((u) => ({ value: u.username, label: u.nickname ? `${u.nickname}（${u.username}）` : u.username })));
      })
      .catch(() => setInterviewerOptions([]));
  }, []);

  const viewResume = async (name: string) => {
    try {
      const r: any = await oaApi.getResume({ name });
      const url = r?.data?.data?.resume_url || null;
      if (!url) { message.warning(`${name} 未上传简历`); return; }
      setResumeView({ url, name });
    } catch {
      message.error("获取简历失败");
    }
  };

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const res = await oaApi.listRecruit();
      setPositions(pickList(res));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => { load(); }, [load]);
  // 招聘岗位模块「开始一轮面试」后立即刷新新候选人记录
  useEffect(() => {
    const h = () => { load(); };
    window.addEventListener("oa-interviews-updated", h);
    return () => window.removeEventListener("oa-interviews-updated", h);
  }, [load]);

  const save = async () => {
    const v = await form.validateFields();
    await oaApi.updateInterview(editing.id, {
      result: v.result,
      situation: v.situation,
      interview_time: v.interview_time ? v.interview_time.format("YYYY-MM-DD HH:mm") : "",
      interviewer: v.interviewer || "",
    });
    message.success("面试记录已更新");
    setEditing(null);
    load();
  };

  return (
    <Spin spinning={loading}>
      <Text type="secondary" style={{ display: "block", marginBottom: 12 }}>
        「开始一轮面试」后岗位下候选人清空并转移至此，按开启面试的时间分组；同一岗位不同时间开启会产生新分组。结果标「通过」自动为该人生成下一轮待面试，三轮通过后岗位自动招满。
      </Text>
      {positions.length === 0 && <Empty description="暂无面试记录" />}
      {positions.map((pos) => {
        const interviews = pos.interviews || [];
        if (interviews.length === 0) return null;
        // 按开启一轮面试的批次时间分组；同一岗位不同时间点击产生新一组，时间倒序（最新在前）
        const byBatch: Record<string, any[]> = {};
        interviews.forEach((iv: any) => {
          const key = iv.round_started_at || iv.start_time || iv.created_at || "未记录时间";
          (byBatch[key] = byBatch[key] || []).push(iv);
        });
        const batches = Object.entries(byBatch).sort((a, b) => String(b[0]).localeCompare(String(a[0])));
        return (
          <div key={pos.id}>
          {batches.map(([batchTime, list]) => {
            // 该批次下的候选人一览（沿用招聘岗位卡的候选人格式）
            const batchNames: string[] = [];
            list.forEach((iv: any) => {
              const n = iv.candidate_name || iv.candidate || "";
              if (n && !batchNames.includes(n)) batchNames.push(n);
            });
            const byCandidate: Record<string, any[]> = {};
            list.forEach((iv: any) => {
              const key = iv.candidate_name || iv.candidate || "未关联候选人";
              (byCandidate[key] = byCandidate[key] || []).push(iv);
            });
            return (
            <Card key={`${pos.id}-${batchTime}`} size="small" style={{ marginBottom: 12 }}
              title={
                <Space wrap>
                  <Text strong style={{ fontSize: 15 }}>{pos.position_name}</Text>
                  <Tag color="blue">开启一轮面试：{batchTime}</Tag>
                  <Text type="secondary">候选人 {batchNames.length} 人 · {list.length} 条面试</Text>
                </Space>
              }
              extra={
                <Popconfirm title="确认删除该岗位？" onConfirm={async () => { await oaApi.deletePosition(pos.id); message.success("已删除"); load(); }}>
                  <Button size="small" danger icon={<Trash2 size={14} />} />
                </Popconfirm>
              }
            >
              {/* 候选人一览：姓名 + 简历查看（与招聘岗位卡一致） */}
              <div style={{ display: "flex", flexWrap: "wrap", gap: 6, marginBottom: 8 }}>
                {batchNames.map((name) => (
                  <Space key={name} size={4} style={{ border: "1px solid #f0f0f0", borderRadius: 6, padding: "2px 8px" }}>
                    <Text>{name}</Text>
                    <a onClick={() => viewResume(name)}><Eye size={13} /></a>
                  </Space>
                ))}
              </div>
              <Collapse
                items={Object.entries(byCandidate).map(([name, ivList]) => ({
                  key: name,
                  label: (
                    <Space wrap>
                      <Text strong>{name}</Text>
                      {ivList.map((iv: any) => (
                        <Tag key={iv.id} color={iv.result === "通过" ? "green" : iv.result === "未通过" ? "red" : "orange"}>
                          第{iv.round}轮 {iv.result || "待面试"}
                        </Tag>
                      ))}
                    </Space>
                  ),
                  children: (
                    <div>
                      {ivList.map((iv: any) => (
                        <div key={iv.id} style={{ padding: "8px 0", borderBottom: "1px dashed #f0f0f0", display: "flex", justifyContent: "space-between", gap: 8, flexWrap: "wrap" }}>
                          <div style={{ minWidth: 0 }}>
                            <Space wrap>
                              <Text strong>第 {iv.round} 轮</Text>
                              {statusTag(iv.result || "待面试")}
                              {iv.interview_time && (
                                <Text type="secondary" style={{ fontSize: 12 }}>面试时间：{iv.interview_time}</Text>
                              )}
                              {iv.interviewer && (
                                <Text type="secondary" style={{ fontSize: 12 }}>
                                  面试人：{interviewerOptions.find((o) => o.value === iv.interviewer)?.label || iv.interviewer}
                                </Text>
                              )}
                            </Space>
                            {iv.situation && <div style={{ fontSize: 13, color: "#595959", marginTop: 4, whiteSpace: "pre-wrap" }}>{iv.situation}</div>}
                          </div>
                          <Space>
                            <Button size="small" onClick={() => {
                              setEditing(iv);
                              form.setFieldsValue({
                                result: iv.result || "待面试", situation: iv.situation,
                                interviewer: iv.interviewer,
                                interview_time: iv.interview_time && dayjs(iv.interview_time).isValid() ? dayjs(iv.interview_time) : undefined,
                              });
                            }}>编辑</Button>
                            {isAdmin && (
                              <Popconfirm title="确认删除该面试记录？" onConfirm={async () => { await oaApi.deleteInterview(iv.id); message.success("已删除"); load(); }}>
                                <Button size="small" danger icon={<Trash2 size={13} />} />
                              </Popconfirm>
                            )}
                          </Space>
                        </div>
                      ))}
                    </div>
                  ),
                }))}
              />
            </Card>
            );
          })}
          </div>
        );
      })}
      <Modal
        title="编辑面试记录"
        open={!!editing}
        onOk={save}
        onCancel={() => setEditing(null)}
        okText="保存"
        cancelText="取消"
      >
        <Form form={form} layout="vertical">
          <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 12 }}>
            <Form.Item name="interview_time" label="面试时间">
              <DatePicker showTime={{ format: "HH:mm" }} format="YYYY-MM-DD HH:mm" style={{ width: "100%" }} placeholder="选择面试时间" />
            </Form.Item>
            <Form.Item name="interviewer" label="面试人">
              <Select
                showSearch
                allowClear
                placeholder="选择面试人"
                options={interviewerOptions}
                filterOption={(input, option) => String(option?.label ?? "").toLowerCase().includes(input.toLowerCase())}
              />
            </Form.Item>
          </div>
          <Form.Item name="result" label="面试结果">
            <Select
              options={["待面试", "通过", "未通过"].map((v) => ({ value: v, label: v }))}
            />
          </Form.Item>
          <Form.Item name="situation" label="面试纪要" rules={[{ required: true, message: "请填写面试纪要" }]}>
            <TextArea rows={4} placeholder="必填：记录面试要点与评价" />
          </Form.Item>
        </Form>
      </Modal>
      <ResumeModal url={resumeView.url} name={resumeView.name} onClose={() => setResumeView({ url: null })} />
    </Spin>
  );
}

// ==================== 招聘：背景调查 ====================

function BackgroundCheckModule() {
  const [items, setItems] = useState<any[]>([]);
  const [loading, setLoading] = useState(false);
  const [editing, setEditing] = useState<any>(null);
  const [form] = Form.useForm();
  const [resumeView, setResumeView] = useState<{ url: string | null; name?: string }>({ url: null });

  const viewResume = async (name: string) => {
    try {
      const r: any = await oaApi.getResume({ name });
      const url = r?.data?.data?.resume_url || null;
      if (!url) { message.warning(`${name} 未上传简历`); return; }
      setResumeView({ url, name });
    } catch {
      message.error("获取简历失败");
    }
  };

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const res = await oaApi.listBackgroundChecks();
      setItems(pickList(res));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => { load(); }, [load]);

  const save = async () => {
    const v = await form.validateFields();
    await oaApi.updateBackgroundCheck(editing.id, {
      job_performance: v.job_performance,
      resignation_match: v.resignation_match,
      resignation_remark: v.resignation_remark,
      previous_salary: v.previous_salary,
    });
    message.success("背调信息已保存");
    setEditing(null);
    load();
  };

  return (
    <Spin spinning={loading}>
      <Text type="secondary" style={{ display: "block", marginBottom: 12 }}>
        三轮面试「通过」后自动生成背调记录；「背调通过」仅将候选人标记进入候选池——最终结果请在「候选」板块选择：选「入职」并点击确定后，才会生成入职板块记录。
      </Text>
      {items.length === 0 && <Empty description="暂无背景调查记录" />}
      <div style={{ display: "grid", gap: 12 }}>
        {items.map((it) => (
          <Card key={it.id} size="small">
            <div style={{ display: "flex", justifyContent: "space-between", flexWrap: "wrap", gap: 8 }}>
              <Space wrap>
                <Text strong style={{ fontSize: 15 }}>{it.candidate_name || it.name}</Text>
                {it.position_name && <Tag color="blue">{it.position_name}</Tag>}
                {it.passed ? <Tag color="green">已通过</Tag> : <Tag color="orange">待背调</Tag>}
                {it.operator_name && <Text type="secondary" style={{ fontSize: 12 }}>操作人：{it.operator_name}</Text>}
              </Space>
              <Space>
                <Button size="small" onClick={() => viewResume(it.candidate_name || it.name)}>查看简历</Button>
                <Button size="small" onClick={() => {
                  setEditing(it);
                  form.setFieldsValue({
                    job_performance: it.job_performance,
                    resignation_match: it.resignation_match || "未核实",
                    resignation_remark: it.resignation_remark,
                    previous_salary: it.previous_salary,
                  });
                }}>编辑</Button>
                {!it.passed && (
                  <Popconfirm title="确认背调通过？通过后候选人进入候选池，最终结果在「候选」板块确定。" onConfirm={async () => { await oaApi.passBackgroundCheck(it.id); message.success("背调通过，候选人已进入候选池"); load(); }}>
                    <Button size="small" type="primary">背调通过</Button>
                  </Popconfirm>
                )}
                <Popconfirm title="确认删除该背调记录？" onConfirm={async () => { await oaApi.deleteBackgroundCheck(it.id); message.success("已删除"); load(); }}>
                  <Button size="small" danger icon={<Trash2 size={14} />} />
                </Popconfirm>
              </Space>
            </div>
            <div style={{ marginTop: 8, display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(240px, 1fr))", gap: 8 }}>
              <div><Text type="secondary">面试表现：</Text>{it.job_performance || "—"}</div>
              <div><Text type="secondary">离职原因是否一致：</Text>{it.resignation_match || "未核实"}{it.resignation_remark ? `（${it.resignation_remark}）` : ""}</div>
              <div><Text type="secondary">上家公司薪资：</Text>{it.previous_salary || "—"}</div>
            </div>
          </Card>
        ))}
      </div>
      <Modal title="编辑背调信息" open={!!editing} onOk={save} onCancel={() => setEditing(null)} okText="保存" cancelText="取消">
        <Form form={form} layout="vertical">
          <Form.Item name="job_performance" label="面试表现">
            <TextArea rows={3} />
          </Form.Item>
          <Form.Item name="resignation_match" label="离职原因是否一致">
            <Select options={["一致", "不一致", "未核实"].map((v) => ({ value: v, label: v }))} />
          </Form.Item>
          <Form.Item name="resignation_remark" label="备注">
            <TextArea rows={2} />
          </Form.Item>
          <Form.Item name="previous_salary" label="上家公司薪资">
            <Input />
          </Form.Item>
        </Form>
      </Modal>
      <ResumeModal url={resumeView.url} name={resumeView.name} onClose={() => setResumeView({ url: null })} />
    </Spin>
  );
}

// ==================== 招聘：候选 ====================

function CandidateModule() {
  const { user } = useAuth();
  const isAdmin = isAdminRole((user as any)?.role);
  const [items, setItems] = useState<any[]>([]);
  const [loading, setLoading] = useState(false);
  const [resumeView, setResumeView] = useState<{ url: string | null; name?: string }>({ url: null });
  // 批量删除候选（管理员）
  const [selectedIds, setSelectedIds] = useState<React.Key[]>([]);
  const [delOpen, setDelOpen] = useState(false);
  const [deleting, setDeleting] = useState(false);

  const viewResume = async (r: any) => {
    try {
      const res: any = await oaApi.getResume({ candidate_id: r.candidate_id, name: r.name });
      const url = res?.data?.data?.resume_url || null;
      if (!url) { message.warning(`${r.name} 未上传简历`); return; }
      setResumeView({ url, name: r.name });
    } catch {
      message.error("获取简历失败");
    }
  };

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const res = await candidateApi.pool();
      setItems(pickList(res));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => { load(); }, [load]);

  const resultTag = (v?: string | null) => {
    if (v === "入职") return <Tag color="green">入职</Tag>;
    if (v === "淘汰") return <Tag color="red">淘汰</Tag>;
    if (v === "待定") return <Tag color="orange">待定</Tag>;
    return <Tag color="default">未定</Tag>;
  };

  const setResult = async (record: any, val: string) => {
    // 选「入职」需二次确认，确认后才生成入职板块记录
    if (val === "入职") {
      Modal.confirm({
        title: `确认将 ${record.name} 办理入职？`,
        content: "确认后将在入职板块生成该候选人的入职记录（一人一条，重复选择不重复生成）。",
        okText: "确定入职",
        cancelText: "取消",
        centered: true,
        onOk: async () => {
          try {
            await candidateApi.setResult(record.candidate_id, val);
            message.success(`已设为「入职」，入职板块已生成 ${record.name} 的入职记录`);
            load();
          } catch (e: any) {
            message.error(e?.response?.data?.detail || "设置入职失败，请重试");
            throw e; // 保持弹窗打开，避免静默失败
          }
        },
        onCancel: () => load(),
      });
      return;
    }
    await candidateApi.setResult(record.candidate_id, val);
    message.success(`已设为「${val}」`);
    load();
  };

  // 批量彻底删除候选人（级联删除面试/背调/入职记录）
  const doDeleteCandidates = async () => {
    setDeleting(true);
    try {
      const r: any = await candidateApi.deleteCandidates(selectedIds.map(Number));
      message.success(`已彻底删除 ${r?.data?.data?.deleted ?? selectedIds.length} 名候选人及其相关记录`);
      setDelOpen(false);
      setSelectedIds([]);
      load();
    } catch (e: any) {
      message.error(e?.response?.data?.detail || "删除失败");
    } finally {
      setDeleting(false);
    }
  };

  const selectedNames = items
    .filter((it) => selectedIds.includes(it.candidate_id))
    .map((it) => it.name);

  return (
    <Spin spinning={loading}>
      <div style={{ marginBottom: 12, display: "flex", justifyContent: "space-between", alignItems: "center" }}>
        <Text type="secondary">
          候选池：有面试或背景调查记录的候选人；背调通过后在此定最终结果（待定/淘汰/入职），选「入职」自动在入职板块生成对应记录。
        </Text>
        {isAdmin && (
          <Button
            danger
            disabled={selectedIds.length === 0}
            icon={<Trash2 size={13} />}
            onClick={() => setDelOpen(true)}
          >
            批量删除{selectedIds.length > 0 ? `（已选 ${selectedIds.length} 人）` : ""}
          </Button>
        )}
      </div>
      {items.length === 0 ? (
        <Empty description="暂无候选人（需先有面试或背调记录）" />
      ) : (
        <Table
          rowKey="candidate_id"
          size="small"
          dataSource={items}
          pagination={{ pageSize: 10 }}
          rowSelection={isAdmin ? {
            selectedRowKeys: selectedIds,
            onChange: (keys: React.Key[]) => setSelectedIds(keys),
          } : undefined}
          columns={[
            { title: "姓名", dataIndex: "name", width: 110, render: (v) => <Text strong>{v}</Text> },
            { title: "应聘岗位", dataIndex: "position_name", width: 150, ellipsis: true, render: (v) => v || "—" },
            {
              title: "面试进度",
              dataIndex: "max_round",
              width: 150,
              render: (v, r) =>
                v ? (
                  <Space size={4}>
                    <Tag color="blue">第 {v} 轮</Tag>
                    {r.last_result && statusTag(r.last_result)}
                  </Space>
                ) : (
                  "未面试"
                ),
            },
            {
              title: "背景调查",
              dataIndex: "passed",
              width: 100,
              render: (v) =>
                v === 1 || v === true ? <Tag color="green">已通过</Tag> : v === 0 || v === false ? <Tag color="red">未通过</Tag> : <Tag color="default">未背调</Tag>,
            },
            {
              title: "最终结果",
              dataIndex: "final_result",
              width: 140,
              render: (v) => resultTag(v),
            },
            {
              title: "入职状态",
              dataIndex: "onboarding_status",
              width: 110,
              render: (v) => (v ? statusTag(v) : "—"),
            },
            {
              title: "简历",
              dataIndex: "resume",
              width: 140,
              render: (_, r) => (
                <Space size={6}>
                  <a onClick={() => viewResume(r)}>在线查看</a>
                  <a onClick={async () => {
                    const res: any = await oaApi.getResume({ candidate_id: r.candidate_id, name: r.name });
                    const url = res?.data?.data?.resume_url;
                    if (!url) { message.warning(`${r.name} 未上传简历`); return; }
                    window.open(url, "_blank");
                  }}>下载</a>
                </Space>
              ),
            },
            {
              title: "设置结果",
              dataIndex: "op",
              width: 130,
              render: (_, r) => (
                <Select
                  size="small"
                  style={{ width: 105 }}
                  value={r.final_result || undefined}
                  placeholder="选择"
                  options={["待定", "淘汰", "入职"].map((v) => ({ value: v, label: v }))}
                  onChange={(val) => setResult(r, val)}
                />
              ),
            },
          ]}
        />
      )}
      <ResumeModal url={resumeView.url} name={resumeView.name} onClose={() => setResumeView({ url: null })} />
      {/* 批量删除确认弹窗 */}
      <Modal
        title="确认移除候选人"
        open={delOpen}
        onOk={doDeleteCandidates}
        confirmLoading={deleting}
        onCancel={() => setDelOpen(false)}
        okText="确认移除"
        okButtonProps={{ danger: true }}
        cancelText="取消"
      >
        <Text>以下 <b>{selectedNames.length}</b> 位候选人将被<b style={{ color: "#e5484d" }}>彻底删除</b>（含其面试、背调、入职记录）：</Text>
        <div style={{ marginTop: 8, maxHeight: 200, overflow: "auto", background: "#fafafa", borderRadius: 8, padding: "8px 12px" }}>
          {selectedNames.map((n) => (
            <div key={n}><Text>· {n}</Text></div>
          ))}
        </div>
        <div style={{ marginTop: 8 }}>
          <Text type="secondary">删除后不可恢复，请确认是否移除。</Text>
        </div>
      </Modal>
    </Spin>
  );
}

// ==================== 招聘：入职 ====================

function OnboardingModule() {
  const [items, setItems] = useState<any[]>([]);
  const [loading, setLoading] = useState(false);
  const [editing, setEditing] = useState<any>(null);
  const [form] = Form.useForm();
  const [uploading, setUploading] = useState(false);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const res = await oaApi.listOnboardings();
      setItems(pickList(res));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => { load(); }, [load]);

  // 选择「已入职」时显示「确定入职结果」按钮
  const watchStatus = Form.useWatch("status", form);

  const uploadFile = async (file: File, field: string) => {
    setUploading(true);
    try {
      const res = await oaApi.uploadResume(file);
      const url = pickUrl(res);
      if (url) {
        form.setFieldsValue({ [field]: url });
        message.success("上传成功");
      } else {
        message.error("上传失败");
      }
    } finally {
      setUploading(false);
    }
  };

  const save = async () => {
    const v = await form.validateFields();
    await oaApi.updateOnboarding(editing.id, {
      status: v.status,
      note: v.note,
      salary: v.salary,
      ...v,
      hire_date: v.hire_date ? v.hire_date.format("YYYY-MM-DD") : "",
    });
    // 花名册同步：把入职填写的人员信息实时更新到员工档案（按姓名定位，无档案自动新建）
    try {
      await oaApi.staffProfileUpdate({
        username: editing?.username || "",
        nickname: editing?.name || editing?.candidate_name || "",
        title: editing?.position_name || "",
        phone: v.phone || "",
        id_number: v.id_number || "",
        ethnicity: v.ethnicity || "",
        living_address: v.address || "",
        bank_card: v.bank_card_no || "",
        bank_name: v.bank_name || "",
        hire_date: v.hire_date ? v.hire_date.format("YYYY-MM-DD") : "",
        emergency_contact: v.emergency_contact || "",
      });
    } catch { /* 档案同步失败不影响入职保存 */ }
    // 入职状态改为「已入职」时，自动在系统注册账号（初始密码 123456）
    if (v.status === "已入职") {
      message.success("入职结果已确定");
      try {
        const res: any = await candidateApi.registerOnboarding(editing.id);
        const d = res?.data?.data || {};
        if (d.created) {
          Modal.success({
            title: "系统账号已创建",
            content: (
              <div>
                <div>账号：{d.username}，初始密码：{d.initial_password}，请提醒员工首次登录后修改密码。</div>
                {d.social_month && (
                  <div style={{ marginTop: 6 }}>
                    已在「社保公积金缴纳情况」的 <b>{d.social_month}</b> 生成缴纳记录
                    （每月15号前入职生成当月，之后生成下月）。
                  </div>
                )}
              </div>
            ),
          });
        } else if (d.username) {
          message.info(`该员工已有系统账号：${d.username}`);
        }
      } catch {
        message.warning("系统账号注册失败，请稍后在入职记录中重试");
      }
    } else {
      message.success("入职资料已保存");
    }
    setEditing(null);
    load();
  };

  const attachmentFields: { field: string; label: string; accept: string }[] = [
    { field: "id_card_url", label: "身份证", accept: "image/*,.pdf" },
    { field: "medical_report_url", label: "体检报告", accept: "image/*,.pdf" },
    { field: "diploma_url", label: "毕业证", accept: "image/*,.pdf" },
    { field: "resignation_cert_url", label: "上家公司离职证明", accept: "image/*,.pdf" },
  ];

  return (
    <Spin spinning={loading}>
      <Text type="secondary" style={{ display: "block", marginBottom: 12 }}>
        背调通过后自动为候选人生成入职记录（一人一条）；展开条目可填写入职资料。
      </Text>
      {items.length === 0 && <Empty description="暂无入职记录" />}
      <Collapse
        items={items.map((it) => ({
          key: it.id,
          label: (
            <Space wrap>
              <Text strong>{it.name || it.candidate_name}</Text>
              {it.position_name && <Tag color="blue">{it.position_name}</Tag>}
              {it.salary && <Tag color="green">底薪：{it.salary}</Tag>}
              {it.commission && <Tag color="cyan">提成：{it.commission}</Tag>}
              {it.status && statusTag(it.status)}
            </Space>
          ),
          extra: (
            <Space onClick={(e) => e.stopPropagation()}>
              <Button size="small" onClick={() => {
                setEditing(it);
                form.setFieldsValue({
                  ...it,
                  hire_date: it.hire_date ? dayjs(it.hire_date) : undefined,
                });
              }}>填写资料</Button>
              <Popconfirm title="确认删除该入职记录？" onConfirm={async () => { await oaApi.deleteOnboarding(it.id); message.success("已删除"); load(); }}>
                <Button size="small" danger icon={<Trash2 size={13} />} />
              </Popconfirm>
            </Space>
          ),
          children: (
            <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(280px, 1fr))", gap: 12 }}>
              <Card size="small" title="资料附件">
                {attachmentFields.map((f) => (
                  <div key={f.field} style={{ display: "flex", alignItems: "center", gap: 8, marginBottom: 6 }}>
                    <Text style={{ width: 120 }}>{f.label}</Text>
                    {it[f.field] ? (
                      <a onClick={() => window.open(it[f.field], "_blank")}>查看</a>
                    ) : (
                      <Text type="secondary">未上传</Text>
                    )}
                  </div>
                ))}
              </Card>
              <Card size="small" title="银行卡 / 社保公积金">
                <div><Text type="secondary">银行卡号：</Text>{it.bank_card_no || "—"}</div>
                <div><Text type="secondary">开户行：</Text>{it.bank_name || "—"}</div>
                <div><Text type="secondary">社保：</Text>{it.social_security || "—"}</div>
                <div><Text type="secondary">公积金：</Text>{it.housing_fund || "—"}</div>
              </Card>
              <Card size="small" title="签署合同">
                <div>
                  <Text type="secondary">状态：</Text>
                  {it.contract_status === "已签署" ? <Tag color="green">已签署</Tag> : <Tag color="orange">{it.contract_status || "未签署"}</Tag>}
                </div>
                {it.contract_url ? (
                  <a onClick={() => window.open(it.contract_url, "_blank")}>查看合同</a>
                ) : (
                  <Text type="secondary">未上传合同</Text>
                )}
              </Card>
              <Card size="small" title="公司资料记录">
                <div><Text type="secondary">入职时间：</Text>{it.hire_date ? dayjs(it.hire_date).format("YYYY-MM-DD") : "—"}</div>
                <div><Text type="secondary">住址：</Text>{it.address || "—"}</div>
                <div><Text type="secondary">电话：</Text>{it.phone || "—"}</div>
                {it.note && <div style={{ marginTop: 4 }}><Text type="secondary">备注：</Text>{it.note}</div>}
              </Card>
            </div>
          ),
        }))}
      />

      <Modal
        title="填写入职资料"
        open={!!editing}
        onOk={save}
        onCancel={() => setEditing(null)}
        width={720}
        okText="保存"
        cancelText="取消"
        confirmLoading={uploading}
      >
        <Form form={form} layout="vertical">
          <Form.Item label="资料附件（身份证 / 体检报告 / 毕业证 / 离职证明）">
            {attachmentFields.map((f) => (
              <div key={f.field} style={{ display: "flex", alignItems: "center", gap: 8, marginBottom: 6 }}>
                <Text style={{ width: 130 }}>{f.label}</Text>
                <label style={{ cursor: "pointer" }}>
                  <Button size="small">上传</Button>
                  <input
                    type="file"
                    style={{ display: "none" }}
                    accept={f.accept}
                    onChange={(e) => {
                      const file = e.target.files?.[0];
                      if (file) uploadFile(file, f.field);
                      e.target.value = "";
                    }}
                  />
                </label>
                <Form.Item name={f.field} noStyle>
                  <Input placeholder="上传后自动填入附件地址，也可直接粘贴URL" style={{ flex: 1 }} />
                </Form.Item>
              </div>
            ))}
          </Form.Item>
          <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 12 }}>
            <Form.Item name="bank_card_no" label="银行卡号"><Input /></Form.Item>
            <Form.Item name="bank_name" label="开户行"><Input /></Form.Item>
            <Form.Item name="social_security" label="社保"><Input /></Form.Item>
            <Form.Item name="housing_fund" label="公积金"><Input /></Form.Item>
            <Form.Item name="contract_status" label="合同签署状态">
              <Select options={["未签署", "已签署"].map((v) => ({ value: v, label: v }))} />
            </Form.Item>
            <Form.Item name="salary" label="底薪"><Input /></Form.Item>
            <Form.Item name="commission" label="提成"><Input placeholder="如：业绩 3%" /></Form.Item>
            <Form.Item name="id_number" label="身份证号"><Input /></Form.Item>
            <Form.Item name="ethnicity" label="民族"><Input /></Form.Item>
            <Form.Item name="hire_date" label="入职时间"><DatePicker style={{ width: "100%" }} /></Form.Item>
            <Form.Item name="address" label="住址"><Input /></Form.Item>
            <Form.Item name="phone" label="电话"><Input /></Form.Item>
            <Form.Item name="emergency_contact" label="紧急联系人"><Input placeholder="姓名 + 电话" /></Form.Item>
            <Form.Item name="status" label="入职状态">
              <Select options={["待入职", "已入职", "已放弃"].map((v) => ({ value: v, label: v }))} />
            </Form.Item>
          </div>
          {/* 合同附件上传（TOS） */}
          <Form.Item label="签署合同附件" required={false}>
            <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
              <Upload accept="image/*,.pdf" showUploadList={false} customRequest={async (opts: any) => {
                try {
                  const fd = new FormData();
                  fd.append("file", opts.file as File);
                  const r: any = await oaApi.uploadResume(opts.file as File);
                  const url = pickUrl(r);
                  if (!url) throw new Error("no url");
                  form.setFieldsValue({ contract_url: url });
                  message.success("合同上传成功");
                  opts.onSuccess?.(url, opts.file);
                } catch {
                  message.error("合同上传失败");
                  opts.onError?.(new Error("上传失败"), opts.file);
                }
              }}>
                <Button size="small" icon={<UploadIcon size={13} />}>上传合同附件</Button>
              </Upload>
              <Form.Item name="contract_url" noStyle>
                <Input placeholder="上传后自动填入附件地址，也可直接粘贴URL" style={{ flex: 1 }} />
              </Form.Item>
            </div>
          </Form.Item>
          <Form.Item name="note" label="备注"><TextArea rows={2} /></Form.Item>
          {watchStatus === "已入职" && (
            <Button
              block
              type="primary"
              size="large"
              onClick={save}
              style={{ marginTop: 4 }}
            >
              确定入职结果
            </Button>
          )}
        </Form>
      </Modal>
    </Spin>
  );
}

// ==================== 公告管理 ====================

function AnnouncementModule() {
  const [items, setItems] = useState<any[]>([]);
  const [loading, setLoading] = useState(false);
  const [modalOpen, setModalOpen] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [form] = Form.useForm();

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const res = await oaApi.listAnnouncements();
      setItems(pickList(res));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => { load(); }, [load]);

  const submit = async () => {
    if (submitting) return;
    let v: any;
    try {
      v = await form.validateFields();
    } catch {
      return;
    }
    setSubmitting(true);
    try {
      await oaApi.createAnnouncement(v);
      message.success("公告已发布");
      setModalOpen(false);
      form.resetFields();
      load();
    } catch (e: any) {
      message.error(e?.response?.data?.detail || "发布失败，请稍后重试");
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <Spin spinning={loading}>
      <div style={{ marginBottom: 12, display: "flex", justifyContent: "space-between" }}>
        <Text type="secondary">公告全员可见，重要公告将标红显示</Text>
        <Button type="primary" onClick={() => setModalOpen(true)}>发布公告</Button>
      </div>
      {items.length === 0 && <Empty description="暂无公告" />}
      <div style={{ display: "grid", gap: 12 }}>
        {items.map((it) => (
          <Card key={it.id} size="small">
            <div style={{ display: "flex", justifyContent: "space-between", flexWrap: "wrap", gap: 8 }}>
              <Space wrap>
                <Tag color={it.level === "重要" ? "red" : it.level === "紧急" ? "volcano" : "blue"}>{it.level || "通知"}</Tag>
                <Text strong style={{ fontSize: 15 }}>{it.title}</Text>
                <Text type="secondary" style={{ fontSize: 12 }}>
                  {it.publisher || it.created_by || ""} {it.created_at ? dayjs(it.created_at).format("YYYY-MM-DD HH:mm") : ""}
                </Text>
              </Space>
              <Popconfirm title="确认删除该公告？" onConfirm={async () => { try { await oaApi.deleteAnnouncement(it.id); message.success("已删除"); load(); } catch (e: any) { message.error(e?.response?.data?.detail || "删除失败"); } }}>
                <Button size="small" danger icon={<Trash2 size={14} />} />
              </Popconfirm>
            </div>
            {it.content && <div style={{ marginTop: 8, fontSize: 13, color: "#595959", whiteSpace: "pre-wrap" }}>{it.content}</div>}
          </Card>
        ))}
      </div>
      <Modal title="发布公告" open={modalOpen} onOk={submit} confirmLoading={submitting} onCancel={() => { if (!submitting) setModalOpen(false); }} okText="发布" cancelText="取消">
        <Form form={form} layout="vertical" initialValues={{ level: "普通" }}>
          <Form.Item name="title" label="标题" rules={[{ required: true, message: "请输入标题" }]}>
            <Input />
          </Form.Item>
          <Form.Item name="level" label="级别">
            <Select options={["普通", "重要", "紧急"].map((v) => ({ value: v, label: v }))} />
          </Form.Item>
          <Form.Item name="content" label="内容"><TextArea rows={4} /></Form.Item>
        </Form>
      </Modal>
    </Spin>
  );
}

// ==================== 耗材领用 ====================

const SUPPLY_DEVICE_TYPES = ["笔记本电脑", "显示器", "键鼠套装", "耳机耳麦", "移动硬盘/U盘", "打印耗材", "其他设备"];
const SUPPLY_STATUS_META: Record<string, { color: string; label: string }> = {
  待审批: { color: "gold", label: "待审批" },
  已通过: { color: "green", label: "已通过" },
  已驳回: { color: "red", label: "已驳回" },
};

function SupplyModule() {
  const { user } = useAuth();
  const isAdmin = isAdminRole(user?.role);
  const [items, setItems] = useState<any[]>([]);
  const [loading, setLoading] = useState(false);
  const [form] = Form.useForm();
  const [rejectRow, setRejectRow] = useState<any>(null);
  const [rejectNote, setRejectNote] = useState("");
  const [returnRow, setReturnRow] = useState<any>(null);
  const [returnNote, setReturnNote] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [returnSaving, setReturnSaving] = useState(false);
  const [reviewingId, setReviewingId] = useState<number | null>(null);
  const isBorrow = Form.useWatch("is_borrow", form);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const res = await oaApi.listSupplies();
      setItems(pickList(res));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => { load(); }, [load]);

  const submit = async (v: any) => {
    if (submitting) return;
    setSubmitting(true);
    try {
      await oaApi.createSupply({
        item_name: v.item_name,
        quantity: v.quantity,
        note: v.note || "",
        is_borrow: !!v.is_borrow,
        expected_return_date: v.expected_return_date ? dayjs(v.expected_return_date).format("YYYY-MM-DD") : undefined,
      });
      message.success(v.is_borrow ? "借用申请已提交，等待管理员审批" : "领用申请已提交，等待管理员审批");
      form.resetFields();
      load();
    } catch (e: any) {
      message.error(e?.response?.data?.detail || "提交失败，请稍后重试");
    } finally {
      setSubmitting(false);
    }
  };

  const doReturn = async () => {
    if (!returnRow || returnSaving) return;
    setReturnSaving(true);
    try {
      await oaApi.returnSupply(returnRow.id, returnNote.trim());
      message.success("归还已登记");
      setReturnRow(null);
      setReturnNote("");
      load();
    } catch (e: any) {
      message.error(e?.response?.data?.detail || "登记失败");
    } finally {
      setReturnSaving(false);
    }
  };

  const review = async (record: any, status: "已通过" | "已驳回", note = "") => {
    if (reviewingId !== null) return;
    setReviewingId(record.id);
    try {
      await oaApi.reviewSupply(record.id, { status, note });
      message.success(status === "已通过" ? "已通过，已通知申请人" : "已驳回，已通知申请人");
      setRejectRow(null);
      load();
    } catch (e: any) {
      message.error(e?.response?.data?.detail || "操作失败");
    } finally {
      setReviewingId(null);
    }
  };

  const stats = {
    total: items.length,
    pending: items.filter((x) => (x.status || "待审批") === "待审批").length,
    approved: items.filter((x) => x.status === "已通过").length,
    rejected: items.filter((x) => x.status === "已驳回").length,
  };

  return (
    <Spin spinning={loading}>
      {/* 统计卡 */}
      <div style={{ display: "flex", gap: 12, marginBottom: 14, flexWrap: "wrap" }}>
        {[
          { label: "全部申请", value: stats.total, color: "#1677ff" },
          { label: "待审批", value: stats.pending, color: "#faad14" },
          { label: "已通过", value: stats.approved, color: "#52c41a" },
          { label: "已驳回", value: stats.rejected, color: "#ff4d4f" },
        ].map((s) => (
          <Card key={s.label} size="small" style={{ flex: 1, minWidth: 130, borderRadius: 10 }} styles={{ body: { padding: "12px 16px" } }}>
            <Text type="secondary" style={{ fontSize: 12 }}>{s.label}</Text>
            <div style={{ fontSize: 24, fontWeight: 700, color: s.color, lineHeight: 1.3 }}>{s.value}</div>
          </Card>
        ))}
      </div>

      {/* 领用申请 */}
      <Card size="small" title="设备领用申请" style={{ marginBottom: 16, borderRadius: 10 }}>
        <Form form={form} layout="vertical" onFinish={submit} style={{ maxWidth: 720 }}>
          <div style={{ display: "flex", gap: 12, flexWrap: "wrap" }}>
            <Form.Item name="item_name" label="设备名称" rules={[{ required: true, message: "请输入设备名称" }]} style={{ flex: 1, minWidth: 220 }}>
              <AutoComplete
                placeholder="选择常见设备或直接输入"
                options={SUPPLY_DEVICE_TYPES.map((d) => ({ value: d }))}
                filterOption={(input: string, option?: any) => (option?.value ?? "").toLowerCase().includes(input.toLowerCase())}
              />
            </Form.Item>
            <Form.Item name="quantity" label="数量" rules={[{ required: true, message: "请输入数量" }]} style={{ width: 100 }}>
              <InputNumber min={1} max={99} style={{ width: "100%" }} />
            </Form.Item>
            <Form.Item name="is_borrow" label="需归还（借用）" valuePropName="checked" style={{ width: 140 }}>
              <Switch checkedChildren="借用" unCheckedChildren="领用" />
            </Form.Item>
            {isBorrow && (
              <Form.Item name="expected_return_date" label="预计归还日期" style={{ width: 170 }}>
                <DatePicker style={{ width: "100%" }} placeholder="选择日期" />
              </Form.Item>
            )}
          </div>
          <Form.Item name="note" label="用途说明" rules={[{ required: true, message: "请简要说明用途，便于审批" }]}>
            <Input.TextArea rows={2} placeholder="如：新入职同事办公使用 / 会议室投影替换" />
          </Form.Item>
          <Button type="primary" htmlType="submit" loading={submitting} icon={<Plus size={14} />}>提交申请</Button>
        </Form>
      </Card>

      {/* 领用记录 */}
      {items.length === 0 ? (
        <Empty description="暂无领用记录" />
      ) : (
        <Table
          rowKey="id"
          size="small"
          dataSource={items}
          pagination={{ pageSize: 10 }}
          columns={[
            { title: "申请人", dataIndex: "nickname", width: 100, render: (v, r) => v || r.username || "—" },
            {
              title: "设备 / 数量",
              render: (_, r) => (
                <span><b>{r.item_name}</b><Text type="secondary"> ×{r.quantity}</Text></span>
              ),
            },
            { title: "用途", dataIndex: "note", ellipsis: true, render: (v) => v || "—" },
            {
              title: "类型",
              width: 90,
              render: (_, r) => (r.is_borrow ? <Tag color="blue">借用</Tag> : <Tag>领用</Tag>),
            },
            {
              title: "借还状态",
              width: 130,
              render: (_, r) => {
                if (!r.is_borrow) return <Text type="secondary">—</Text>;
                const bs = r.borrow_status || (r.status === "已通过" ? "借出中" : "");
                if (!bs) return <Text type="secondary">—</Text>;
                return (
                  <Tooltip title={r.expected_return_date ? `预计归还：${r.expected_return_date}` : undefined}>
                    <Tag color={bs === "已归还" ? "green" : "orange"}>{bs}</Tag>
                  </Tooltip>
                );
              },
            },
            {
              title: "状态",
              dataIndex: "status",
              width: 90,
              render: (v) => {
                const meta = SUPPLY_STATUS_META[v || "待审批"] || SUPPLY_STATUS_META["待审批"];
                return <Tag color={meta.color}>{meta.label}</Tag>;
              },
            },
            {
              title: "审批信息",
              width: 200,
              render: (_, r) => (r.status === "待审批" ? <Text type="secondary">—</Text> : (
                <Tooltip title={r.review_note || undefined}>
                  <span style={{ fontSize: 12 }}>
                    {r.reviewer_name || "—"}
                    {r.review_note ? <Text type="secondary"> · {r.review_note}</Text> : null}
                  </span>
                </Tooltip>
              )),
            },
            { title: "申请时间", dataIndex: "created_at", width: 150, render: (v) => (v ? dayjs(v).format("MM-DD HH:mm") : "—") },
            {
              title: "操作",
              width: 150,
              render: (_, record) => {
                const st = record.status || "待审批";
                return (
                  <Space size={4}>
                    {isAdmin && st === "待审批" && (
                      <>
                        <Button size="small" type="primary" loading={reviewingId === record.id} disabled={reviewingId !== null && reviewingId !== record.id} onClick={() => review(record, "已通过")}>通过</Button>
                        <Button size="small" danger disabled={reviewingId !== null} onClick={() => { setRejectRow(record); setRejectNote(""); }}>驳回</Button>
                      </>
                    )}
                    {record.is_borrow && st === "已通过" && (record.borrow_status || "借出中") === "借出中"
                      && (isAdmin || record.username === user?.username) && (
                      <Button size="small" type="primary" ghost onClick={() => { setReturnRow(record); setReturnNote(""); }}>归还登记</Button>
                    )}
                    {(isAdmin || record.username === user?.username) && st === "待审批" && (
                      <Popconfirm title="确认撤回该申请？" onConfirm={async () => { await oaApi.deleteSupply(record.id); message.success("已撤回"); load(); }}>
                        <Button size="small">撤回</Button>
                      </Popconfirm>
                    )}
                  </Space>
                );
              },
            },
          ]}
        />
      )}

      {/* 驳回原因弹窗 */}
      <Modal
        title={`驳回「${rejectRow?.item_name || ""}」申请`}
        open={!!rejectRow}
        onCancel={() => { if (reviewingId === null) setRejectRow(null); }}
        confirmLoading={reviewingId !== null}
        onOk={async () => {
          if (!rejectNote.trim()) { message.error("请填写驳回原因"); return; }
          await review(rejectRow, "已驳回", rejectNote.trim());
        }}
        okText="确认驳回"
        okButtonProps={{ danger: true }}
        cancelText="取消"
      >
        <Text type="secondary" style={{ fontSize: 12 }}>驳回原因将通知申请人（{rejectRow?.nickname || rejectRow?.username || "—"}）</Text>
        <Input.TextArea rows={3} value={rejectNote} onChange={(e) => setRejectNote(e.target.value)} placeholder="如：该设备已分配给其他同事 / 数量超出预算" style={{ marginTop: 8 }} />
      </Modal>

      {/* 归还登记弹窗 */}
      <Modal
        title={`归还登记「${returnRow?.item_name || ""} ×${returnRow?.quantity || 1}」`}
        open={!!returnRow}
        onCancel={() => { if (!returnSaving) setReturnRow(null); }}
        onOk={doReturn}
        confirmLoading={returnSaving}
        okText="确认归还"
        cancelText="取消"
      >
        <Text type="secondary" style={{ fontSize: 12 }}>
          借用人：{returnRow?.nickname || returnRow?.username || "—"}
          {returnRow?.expected_return_date ? ` · 预计归还：${returnRow.expected_return_date}` : ""}
        </Text>
        <Input.TextArea rows={3} value={returnNote} onChange={(e) => setReturnNote(e.target.value)} placeholder="归还备注（选填），如：设备完好 / 配件齐全" style={{ marginTop: 8 }} />
      </Modal>
    </Spin>
  );
}

// ==================== 行政资料库（文件打印留存/合同/发票 + 打印需求） ====================

const ADMIN_DOC_CATEGORIES = ["打印留存", "合同留存", "发票留存", "其他留存"] as const;
const ADMIN_DOC_STATUS_META: Record<string, { color: string }> = {
  已归档: { color: "blue" },
  待打印: { color: "gold" },
  已打印: { color: "green" },
};

function AdminDocsModule() {
  const { user } = useAuth();
  const isAdmin = isAdminRole(user?.role);
  const [docs, setDocs] = useState<any[]>([]);
  const [loading, setLoading] = useState(false);
  const [modalOpen, setModalOpen] = useState(false);
  const [saving, setSaving] = useState(false);
  const [filter, setFilter] = useState<string>("全部");
  const [form] = Form.useForm();
  const [uploadFile, setUploadFile] = useState<File | null>(null);
  const [customCats, setCustomCats] = useState<{ id: number; name: string }[]>([]);
  const [catModalOpen, setCatModalOpen] = useState(false);
  const [newCatName, setNewCatName] = useState("");
  // 打印需求文件来源：上传新文件 / 从留存库选择已归档文件
  const [printSource, setPrintSource] = useState<"upload" | "library">("upload");
  const [sourceDocId, setSourceDocId] = useState<number | null>(null);

  const loadCats = useCallback(async () => {
    try {
      const r: any = await oaApi.listDocCategories();
      setCustomCats(pickList(r).map((c: any) => ({ id: c.id, name: c.name })));
    } catch {
      setCustomCats([]);
    }
  }, []);

  useEffect(() => { loadCats(); }, [loadCats]);

  const allCats = [...ADMIN_DOC_CATEGORIES, ...customCats.map((c) => c.name)];

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const r: any = await oaApi.listAdminDocs();
      setDocs(pickList(r));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => { load(); }, [load]);

  const openModal = (mode: "archive" | "print") => {
    form.setFieldsValue({
      mode,
      category: mode === "print" ? "打印需求" : "打印留存",
      title: "", note: "",
    });
    setUploadFile(null);
    setPrintSource("upload");
    setSourceDocId(null);
    setModalOpen(true);
  };

  const mode = Form.useWatch("mode", form) || "archive";

  const submit = async (v: any) => {
    const isPrint = v.mode === "print";
    const useLibrary = isPrint && printSource === "library";
    // 打印模式下「留存分类」字段未挂载，onFinish 不含该值，这里显式兜底
    const category = isPrint ? "打印需求" : v.category;
    if (isPrint) {
      // 打印需求：不选分类，固定走「打印需求」，自动通知行政；文件可上传或从留存库选
      if (printSource === "upload" && !uploadFile) { message.error("打印需求请上传需要打印的文件"); return; }
      if (useLibrary && !sourceDocId) { message.error("请从留存库选择要打印的文件"); return; }
    } else if (!category) {
      message.error("请选择留存分类");
      return;
    }
    setSaving(true);
    try {
      await oaApi.uploadAdminDoc(useLibrary ? null : uploadFile, {
        category,
        title: v.title,
        note: v.note,
        ...(useLibrary ? { sourceDocId: sourceDocId! } : {}),
      });
      message.success(isPrint ? "打印需求已提交，已通知人事行政" : "资料已归档");
      setModalOpen(false);
      load();
    } catch (e: any) {
      message.error(e?.response?.data?.detail || "提交失败");
    } finally {
      setSaving(false);
    }
  };

  const pendingPrints = docs.filter((d) => d.category === "打印需求" && (d.status || "待打印") === "待打印");
  const filtered = filter === "全部" ? docs : docs.filter((d) => d.category === filter);

  return (
    <Spin spinning={loading}>
      {/* 统计 + 操作 */}
      <div style={{ display: "flex", gap: 12, marginBottom: 14, flexWrap: "wrap", alignItems: "stretch" }}>
        {[
          { label: "资料总数", value: docs.length, color: "#1677ff" },
          { label: "打印需求待处理", value: pendingPrints.length, color: "#faad14" },
          ...allCats.map((c) => ({ label: c, value: docs.filter((d) => d.category === c).length, color: "#8c8c8c" })),
        ].map((s) => (
          <Card key={s.label} size="small" style={{ flex: 1, minWidth: 110, borderRadius: 10 }} styles={{ body: { padding: "12px 16px" } }}>
            <Text type="secondary" style={{ fontSize: 12 }}>{s.label}</Text>
            <div style={{ fontSize: 22, fontWeight: 700, color: s.color, lineHeight: 1.3 }}>{s.value}</div>
          </Card>
        ))}
      </div>
      <div style={{ marginBottom: 12, display: "flex", justifyContent: "space-between", flexWrap: "wrap", gap: 8 }}>
        <Segmented
          value={filter}
          onChange={(v) => setFilter(v as string)}
          options={["全部", ...allCats, "打印需求"]}
        />
        <Space>
          {isAdmin && <Button onClick={() => { setNewCatName(""); setCatModalOpen(true); }}>新建留存</Button>}
          <Button onClick={() => openModal("print")}>提交打印需求</Button>
          <Button type="primary" icon={<Plus size={14} />} onClick={() => openModal("archive")}>上传资料留存</Button>
        </Space>
      </div>

      {filtered.length === 0 ? (
        <Empty description="暂无资料（上传文件打印拍照留存、合同留存、发票留存，或提交打印需求）" />
      ) : (
        <div style={{ display: "grid", gap: 10 }}>
          {filtered.map((d) => {
            const isPrint = d.category === "打印需求";
            const stMeta = ADMIN_DOC_STATUS_META[d.status] || ADMIN_DOC_STATUS_META["已归档"];
            return (
              <Card
                key={d.id}
                size="small"
                style={{ borderRadius: 10, borderLeft: `3px solid ${isPrint ? "#faad14" : "#1677ff"}` }}
                styles={{ body: { padding: "10px 14px" } }}
              >
                <div style={{ display: "flex", justifyContent: "space-between", gap: 8, flexWrap: "wrap", alignItems: "flex-start" }}>
                  <div style={{ minWidth: 240, flex: 1 }}>
                    <Space wrap size={6}>
                      <Text strong style={{ fontSize: 14 }}>{d.title}</Text>
                      {isPrint
                        ? <Tag color={stMeta.color}>{d.status}</Tag>
                        : <Tag>{d.category}</Tag>}
                      {isPrint && d.category !== "打印需求" ? null : null}
                    </Space>
                    <div style={{ fontSize: 12, color: "#8c8c8c", marginTop: 4, display: "flex", gap: 14, flexWrap: "wrap" }}>
                      <span>提交人：{d.requester_name || d.requester}</span>
                      <span>{d.created_at ? dayjs(d.created_at).format("MM-DD HH:mm") : ""}</span>
                    </div>
                    {d.note && <div style={{ fontSize: 12, color: "#595959", marginTop: 4 }}>备注：{d.note}</div>}
                  </div>
                  <Space size={6} wrap>
                    {d.file_url && (
                      <a href={d.file_url} target="_blank" rel="noreferrer">
                        <Button size="small" icon={<FileText size={13} />}>{d.file_name ? "查看附件" : "查看"}</Button>
                      </a>
                    )}
                    {isAdmin && isPrint && (d.status || "待打印") === "待打印" && (
                      <Button size="small" type="primary" onClick={async () => { await oaApi.setAdminDocStatus(d.id, "已打印"); message.success("已标记为已打印"); load(); }}>标记已打印</Button>
                    )}
                    {isAdmin && isPrint && d.status === "已打印" && (
                      <Button size="small" onClick={async () => { await oaApi.setAdminDocStatus(d.id, "待打印"); load(); }}>撤销打印标记</Button>
                    )}
                    {(isAdmin || d.requester === user?.username) && (
                      <Popconfirm title="确认删除该资料？" onConfirm={async () => { await oaApi.deleteAdminDoc(d.id); message.success("已删除"); load(); }}>
                        <Button size="small" danger icon={<Trash2 size={13} />} />
                      </Popconfirm>
                    )}
                  </Space>
                </div>
              </Card>
            );
          })}
        </div>
      )}

      {/* 上传弹窗 */}
      <Modal
        title={mode === "print" ? "提交打印需求" : "上传资料留存"}
        open={modalOpen}
        onCancel={() => setModalOpen(false)}
        footer={null}
        width={560}
      >
        <Form form={form} layout="vertical" onFinish={submit} style={{ marginTop: 8 }}>
          <Form.Item name="mode" hidden><Input /></Form.Item>
          {mode !== "print" && (
            <Form.Item name="category" label="留存分类" rules={[{ required: true, message: "请选择分类" }]}>
              <Select
                options={allCats.map((c) => ({ value: c }))}
                placeholder="文件打印留存 / 合同留存 / 发票留存 / 自建分类"
              />
            </Form.Item>
          )}
          {mode === "print" && (
            <Form.Item label="打印文件来源">
              <Segmented
                block
                value={printSource}
                onChange={(v) => setPrintSource(v as "upload" | "library")}
                options={[{ label: "上传新文件", value: "upload" }, { label: "从留存库选择", value: "library" }]}
              />
            </Form.Item>
          )}
          {mode === "print" && printSource === "library" && (
            <Form.Item label="选择留存文件" required>
              <Select
                showSearch
                optionFilterProp="label"
                value={sourceDocId ?? undefined}
                placeholder="从打印留存 / 合同留存 / 发票留存等已归档资料中选择"
                options={docs
                  .filter((d) => d.file_url && d.category !== "打印需求")
                  .map((d) => ({ value: d.id, label: `${d.category}｜${d.title}` }))}
                onChange={(id: number) => {
                  setSourceDocId(id);
                  const src = docs.find((d) => d.id === id);
                  if (src?.title && !form.getFieldValue("title")) form.setFieldsValue({ title: src.title });
                }}
                notFoundContent="留存库中暂无带附件的资料"
              />
            </Form.Item>
          )}
          <Form.Item name="title" label="标题" rules={[{ required: true, message: "请填写标题" }]}>
            <Input placeholder={mode === "print" ? "如 3月考勤表打印" : "如 2025年办公室租赁合同"} />
          </Form.Item>
          {(mode !== "print" || printSource === "upload") && (
            <Form.Item
              name="file"
              label={mode === "print" ? "打印文件（必传，支持图片/PDF/Word 等）" : "附件（支持图片/PDF/Word 等）"}
              rules={[{ required: mode === "print", message: "请上传文件" }]}
            >
              <Upload
                maxCount={1}
                accept="image/*,.pdf,.doc,.docx,.xls,.xlsx"
                beforeUpload={(f) => { setUploadFile(f); return false; }}
                onRemove={() => setUploadFile(null)}
              >
                <Button icon={<UploadOutlined />}>选择文件</Button>
              </Upload>
            </Form.Item>
          )}
          <Form.Item name="note" label={mode === "print" ? "打印要求（份数/彩印/双面等）" : "备注"}>
            <Input.TextArea rows={2} placeholder={mode === "print" ? "如：A4 双面 3 份，周五前要" : "补充说明（可选）"} />
          </Form.Item>
          {mode === "print" && (
            <Alert
              type="info"
              showIcon
              style={{ marginBottom: 12 }}
              message="提交后将自动通知人事行政人员处理"
            />
          )}
          <Button type="primary" htmlType="submit" loading={saving} block>{mode === "print" ? "提交打印需求" : "归档留存"}</Button>
        </Form>
      </Modal>

      {/* 新建留存分类（管理员） */}
      <Modal
        title="新建留存分类"
        open={catModalOpen}
        onCancel={() => setCatModalOpen(false)}
        onOk={async () => {
          const name = newCatName.trim();
          if (!name) { message.error("请填写分类名称"); return; }
          try {
            await oaApi.createDocCategory(name);
            message.success("留存分类已创建");
            setCatModalOpen(false);
            loadCats();
            setFilter(name);
          } catch (e: any) {
            message.error(e?.response?.data?.detail || "创建失败");
          }
        }}
        okText="保存创建"
        cancelText="取消"
      >
        <Input
          value={newCatName}
          onChange={(e) => setNewCatName(e.target.value)}
          placeholder="如 部门制度留存 / 培训签到留存（20 字以内）"
          maxLength={20}
          showCount
          onPressEnter={async () => {
            const name = newCatName.trim();
            if (!name) return;
            try {
              await oaApi.createDocCategory(name);
              message.success("留存分类已创建");
              setCatModalOpen(false);
              loadCats();
              setFilter(name);
            } catch (e: any) {
              message.error(e?.response?.data?.detail || "创建失败");
            }
          }}
        />
        {customCats.length > 0 && (
          <div style={{ marginTop: 12 }}>
            <Text type="secondary" style={{ fontSize: 12 }}>已建分类（点击 × 删除，分类下有资料时不可删）</Text>
            <div style={{ marginTop: 6, display: "flex", gap: 6, flexWrap: "wrap" }}>
              {customCats.map((c) => (
                <Tag
                  key={c.id}
                  closable
                  onClose={async (e) => {
                    e.preventDefault();
                    try {
                      await oaApi.deleteDocCategory(c.id);
                      message.success("已删除");
                      loadCats();
                      if (filter === c.name) setFilter("全部");
                    } catch (e2: any) {
                      message.error(e2?.response?.data?.detail || "删除失败");
                    }
                  }}
                >
                  {c.name}
                </Tag>
              ))}
            </div>
          </div>
        )}
      </Modal>
    </Spin>
  );
}

// ==================== 会议室预约 ====================

function MeetingRoomModule() {
  const { user } = useAuth();
  const isAdmin = isAdminRole(user?.role);
  const [rooms, setRooms] = useState<any[]>([]);
  const [bookings, setBookings] = useState<any[]>([]);
  const [date, setDate] = useState<string>(dayjs().format("YYYY-MM-DD"));
  const [loading, setLoading] = useState(false);
  const [roomModal, setRoomModal] = useState(false);
  const [editingRoom, setEditingRoom] = useState<any>(null);
  const [roomForm] = Form.useForm();
  const [bookModal, setBookModal] = useState(false);
  const [bookRoom, setBookRoom] = useState<any>(null);
  const [bookForm] = Form.useForm();
  const [saving, setSaving] = useState(false);
  const [now, setNow] = useState(dayjs());
  const [userOptions, setUserOptions] = useState<{ label: string; value: string; name: string; role: string }[]>([]);
  const lastFailedBooking = useRef<any>(null);

  useEffect(() => {
    apiClient.get("/tasks/users").then((res: any) => {
      const users: { id: number; name: string; username: string; role?: string }[] = res.data?.data || [];
      setUserOptions(users.filter((u) => u.name).map((u) => ({ label: u.name, value: u.username, name: u.name, role: u.role || "" })));
    }).catch(() => undefined);
  }, []);

  const load = useCallback(async (d: string) => {
    setLoading(true);
    try {
      const [r, b] = await Promise.all([
        oaApi.listMeetingRooms().catch(() => null),
        oaApi.listMeetingBookings(d).catch(() => null),
      ]);
      setRooms(pickList(r));
      setBookings(pickList(b));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => { load(date); }, [date, load]);
  useEffect(() => {
    const t = setInterval(() => setNow(dayjs()), 30000); // 30 秒刷新实时状态
    return () => clearInterval(t);
  }, []);

  const dayBookings = bookings.filter((b) => (b.start_time || "").slice(0, 10) === date);

  // 实时状态：当前时间落在某预约的 start~end 内 → 使用中
  const statusOf = (roomId: number) => {
    const active = dayBookings.find((b) => b.room_id === roomId && !now.isBefore(dayjs(b.start_time)) && now.isBefore(dayjs(b.end_time)));
    if (active) return { busy: true, booking: active };
    const next = dayBookings
      .filter((b) => b.room_id === roomId && dayjs(b.start_time).isAfter(now))
      .sort((a, b) => dayjs(a.start_time).valueOf() - dayjs(b.start_time).valueOf())[0];
    return { busy: false, next };
  };

  const openRoomModal = (row?: any) => {
    setEditingRoom(row || null);
    roomForm.setFieldsValue(row
      ? { name: row.name, capacity: row.capacity, location: row.location, equipment: row.equipment, owner: row.owner, remark: row.remark }
      : { name: "", capacity: 8, location: "", equipment: "", owner: "", remark: "" });
    setRoomModal(true);
  };

  const saveRoom = async (v: any) => {
    setSaving(true);
    try {
      const ownerName = userOptions.find((o) => o.value === v.owner)?.name || "";
      if (editingRoom) {
        await oaApi.updateMeetingRoom(editingRoom.id, { ...v, owner_name: ownerName, enabled: editingRoom.enabled });
        message.success("会议室已更新");
      } else {
        await oaApi.createMeetingRoom({ ...v, owner_name: ownerName, enabled: true });
        message.success("会议室已添加");
      }
      setRoomModal(false);
      load(date);
    } catch (e: any) {
      message.error(e?.response?.data?.detail || "保存失败");
    } finally {
      setSaving(false);
    }
  };

  const submitBooking = async (v: any, force = false) => {
    const [s, e] = v.range || [];
    if (!s || !e) { message.error("请选择时间段"); return; }
    setSaving(true);
    try {
      const r: any = await oaApi.createMeetingBooking({
        room_id: bookRoom.id,
        title: v.title,
        start_time: s.format("YYYY-MM-DD HH:mm:ss"),
        end_time: e.format("YYYY-MM-DD HH:mm:ss"),
        participants: v.participants,
        note: v.note,
        force,
      });
      message.success(r?.data?.data?.forced ? "已强制占用，冲突预约已取消并通知相关人" : "预约成功");
      setBookModal(false);
      load(date);
    } catch (e: any) {
      const d = e?.response?.data?.detail;
      const msg = typeof d === "string" ? d : "预约失败，时间段可能已被占用";
      if (typeof d === "string" && d.includes("时间冲突") && isAdmin) {
        Modal.confirm({
          title: "时间冲突，是否强制占用？",
          content: `${msg}。强制占用将自动取消冲突预约，并通过站内通知告知原预约人与会议室负责人。`,
          okText: "强制占用",
          cancelText: "放弃",
          onOk: () => submitBooking(lastFailedBooking.current || v, true),
        });
        lastFailedBooking.current = v;
      } else {
        message.error(msg);
      }
    } finally {
      setSaving(false);
    }
  };

  const saveBooking = async (v: any) => {
    const [s, e] = v.range || [];
    if (!s || !e) { message.error("请选择时间段"); return; }
    setSaving(true);
    try {
      await oaApi.createMeetingBooking({
        room_id: bookRoom.id,
        title: v.title,
        start_time: s.format("YYYY-MM-DD HH:mm:ss"),
        end_time: e.format("YYYY-MM-DD HH:mm:ss"),
        participants: v.participants,
        note: v.note,
      });
      message.success("预约成功");
      setBookModal(false);
      load(date);
    } catch (e: any) {
      const d = e?.response?.data?.detail;
      message.error(typeof d === "string" ? d : "预约失败，时间段可能已被占用");
    } finally {
      setSaving(false);
    }
  };

  const openBookModal = (room: any, startAt?: string) => {
    setBookRoom(room);
    const base = dayjs(`${date} ${startAt || now.format("HH:mm")}`, "YYYY-MM-DD HH:mm");
    const rounded = base.minute() % 30 === 0 ? base : base.add(30 - (base.minute() % 30), "minute");
    bookForm.setFieldsValue({
      title: "", participants: "", note: "",
      range: [rounded, rounded.add(1, "hour")],
    });
    setBookModal(true);
  };

  return (
    <Spin spinning={loading}>
      <div style={{ marginBottom: 12, display: "flex", justifyContent: "space-between", flexWrap: "wrap", gap: 8 }}>
        <Space wrap>
          <DatePicker value={dayjs(date)} onChange={(d) => d && setDate(d.format("YYYY-MM-DD"))} allowClear={false} />
          <Tag color="blue">当前时间 {now.format("HH:mm")}</Tag>
          <Text type="secondary" style={{ fontSize: 12 }}>状态每 30 秒自动刷新</Text>
        </Space>
        {isAdmin && <Button type="primary" onClick={() => openRoomModal()}>会议室管理</Button>}
      </div>

      {/* 实时状态看板 */}
      {rooms.length === 0 && <Empty description="暂无会议室，请联系管理员在「会议室管理」中添加" />}
      <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fill, minmax(260px, 1fr))", gap: 12 }}>
        {rooms.filter((r) => r.enabled || isAdmin).map((r) => {
          const st = statusOf(r.id);
          const roomDayBookings = dayBookings.filter((b) => b.room_id === r.id);
          return (
            <Card
              key={r.id}
              size="small"
              style={{ borderColor: st.busy ? "#ffa39e" : "#b7eb8f", background: st.busy ? "#fff1f0" : "#f6ffed" }}
              title={
                <Space size={6}>
                  <span style={{ fontWeight: 600 }}>{r.name}</span>
                  {r.enabled ? (
                    <Tag color={st.busy ? "red" : "green"} style={{ marginRight: 0 }}>
                      {st.busy ? "使用中" : "空闲"}
                    </Tag>
                  ) : (
                    <Tag color="default" style={{ marginRight: 0 }}>已停用</Tag>
                  )}
                </Space>
              }
              extra={<Button size="small" type="primary" disabled={!r.enabled} onClick={() => openBookModal(r)}>预约</Button>}
            >
              <div style={{ fontSize: 12, color: "#595959", display: "grid", gap: 2 }}>
                {r.location && <div>位置：{r.location}</div>}
                {r.capacity > 0 && <div>容纳：{r.capacity} 人</div>}
                {r.equipment && <div>设备：{r.equipment}</div>}
                {r.owner_name && <div>负责人：{r.owner_name}</div>}
              </div>
              <div style={{ marginTop: 8 }}>
                {st.busy ? (
                  <div style={{ background: "#fff", border: "1px solid #ffa39e", borderRadius: 6, padding: "6px 10px", fontSize: 12 }}>
                    <Text strong style={{ fontSize: 12 }}>{st.booking.title}</Text>
                    <div><Text type="secondary">{st.booking.booker_name || st.booking.booker} · {st.booking.start_time.slice(11, 16)}~{st.booking.end_time.slice(11, 16)}</Text></div>
                    {st.booking.participants && <div><Text type="secondary">参与：{st.booking.participants}</Text></div>}
                  </div>
                ) : st.next ? (
                  <div style={{ background: "#fff", border: "1px solid #d9d9d9", borderRadius: 6, padding: "6px 10px", fontSize: 12 }}>
                    <Text type="secondary">下一场：{st.next.title}</Text>
                    <div><Text type="secondary">{st.next.booker_name || st.next.booker} · {st.next.start_time.slice(11, 16)}~{st.next.end_time.slice(11, 16)}</Text></div>
                  </div>
                ) : (
                  <Text type="secondary" style={{ fontSize: 12 }}>当日暂无预约</Text>
                )}
              </div>
              {roomDayBookings.length > 0 && (
                <Collapse
                  size="small"
                  ghost
                  style={{ marginTop: 4 }}
                  items={[{
                    key: "list",
                    label: <span style={{ fontSize: 12 }}>当日共 {roomDayBookings.length} 场预约</span>,
                    children: (
                      <div style={{ display: "grid", gap: 4, fontSize: 12 }}>
                        {roomDayBookings.map((b) => (
                          <div key={b.id} style={{ display: "flex", justifyContent: "space-between", gap: 8, borderBottom: "1px dashed #f0f0f0", paddingBottom: 4 }}>
                            <div>
                              <Text strong style={{ fontSize: 12 }}>{b.start_time.slice(11, 16)}~{b.end_time.slice(11, 16)} {b.title}</Text>
                              <div><Text type="secondary" style={{ fontSize: 12 }}>{b.booker_name || b.booker}{b.participants ? ` · ${b.participants}` : ""}</Text></div>
                            </div>
                            {b.can_cancel && (
                              <Popconfirm title="取消该预约？" onConfirm={async () => { await oaApi.cancelMeetingBooking(b.id); message.success("已取消"); load(date); }}>
                                <Button size="small" danger>取消</Button>
                              </Popconfirm>
                            )}
                          </div>
                        ))}
                      </div>
                    ),
                  }]}
                />
              )}
            </Card>
          );
        })}
      </div>

      {/* 会议室管理（管理员） */}
      <Modal
        title="会议室管理"
        open={roomModal}
        onCancel={() => setRoomModal(false)}
        footer={null}
        width={720}
      >
        <Form form={roomForm} layout="inline" style={{ marginBottom: 12 }} onFinish={saveRoom}>
          <Form.Item name="name" label="名称" rules={[{ required: true, message: "请输入名称" }]}>
            <Input placeholder="如 大会议室A" style={{ width: 130 }} />
          </Form.Item>
          <Form.Item name="capacity" label="人数">
            <InputNumber min={0} style={{ width: 70 }} />
          </Form.Item>
          <Form.Item name="location" label="位置">
            <Input placeholder="如 3楼东侧" style={{ width: 120 }} />
          </Form.Item>
          <Form.Item name="equipment" label="设备">
            <Input placeholder="如 投影仪/白板" style={{ width: 150 }} />
          </Form.Item>
          <Form.Item name="owner" label="负责人">
            <Select
              allowClear
              showSearch
              placeholder="占用后通知该负责人"
              options={userOptions}
              optionFilterProp="label"
              style={{ width: 140 }}
            />
          </Form.Item>
          <Form.Item>
            <Button type="primary" htmlType="submit" loading={saving}>{editingRoom ? "保存" : "添加"}</Button>
            {editingRoom && <Button style={{ marginLeft: 8 }} onClick={() => { setEditingRoom(null); roomForm.resetFields(); }}>取消编辑</Button>}
          </Form.Item>
        </Form>
        {rooms.length === 0 ? (
          <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="暂无会议室" />
        ) : (
          <Table
            rowKey="id"
            size="small"
            dataSource={rooms}
            pagination={false}
            columns={[
              { title: "名称", dataIndex: "name", width: 130 },
              { title: "人数", dataIndex: "capacity", width: 60, render: (v) => v || "—" },
              { title: "位置", dataIndex: "location", width: 110, render: (v) => v || "—" },
              { title: "负责人", dataIndex: "owner_name", width: 90, render: (v) => v || "—" },
              { title: "设备", dataIndex: "equipment", render: (v) => v || "—" },
              {
                title: "启用",
                dataIndex: "enabled",
                width: 70,
                render: (v: boolean, record) => (
                  <Switch
                    checked={v}
                    onChange={async (c) => {
                      await oaApi.updateMeetingRoom(record.id, { name: record.name, capacity: record.capacity, location: record.location, equipment: record.equipment, owner: record.owner, owner_name: record.owner_name, remark: record.remark, enabled: c });
                      load(date);
                    }}
                  />
                ),
              },
              {
                title: "操作",
                width: 120,
                render: (_, record) => (
                  <Space>
                    <Button size="small" onClick={() => openRoomModal(record)}>编辑</Button>
                    <Popconfirm title="删除后该会议室的历史预约仅作展示，确认删除？" onConfirm={async () => { await oaApi.deleteMeetingRoom(record.id); message.success("已删除"); load(date); }}>
                      <Button size="small" danger>删除</Button>
                    </Popconfirm>
                  </Space>
                ),
              },
            ]}
          />
        )}
      </Modal>

      {/* 预约弹窗 */}
      <Modal
        title={`预约会议室 · ${bookRoom?.name || ""}`}
        open={bookModal}
        onCancel={() => setBookModal(false)}
        footer={null}
        width={480}
      >
        <Form form={bookForm} layout="vertical" onFinish={saveBooking}>
          <Form.Item name="title" label="会议主题" rules={[{ required: true, message: "请输入会议主题" }]}>
            <Input placeholder="如 周会/项目评审" />
          </Form.Item>
          <Form.Item name="range" label="时间段（30 分钟粒度，冲突自动拦截）" rules={[{ required: true, message: "请选择时间段" }]}>
            <DatePicker.RangePicker showTime={{ format: "HH:mm", minuteStep: 30 }} format="MM-DD HH:mm" style={{ width: "100%" }} />
          </Form.Item>
          <Form.Item name="participants" label="参与人（选填，逗号分隔）">
            <Input placeholder="如 张三、李四" />
          </Form.Item>
          <Form.Item name="note" label="备注（选填）">
            <Input.TextArea rows={2} placeholder="会议材料/设备需求等" />
          </Form.Item>
          <Button type="primary" htmlType="submit" loading={saving} block>提交预约</Button>
        </Form>
      </Modal>
    </Spin>
  );
}

// ==================== 客人接待 ====================

function GuestReceptionModule() {
  const { user } = useAuth();
  const isAdmin = isAdminRole(user?.role);
  const [visits, setVisits] = useState<any[]>([]);
  const [userOptions, setUserOptions] = useState<{ label: string; value: string; name: string; role: string }[]>([]);
  const [meetingRooms, setMeetingRooms] = useState<any[]>([]);
  const [selectedRoomId, setSelectedRoomId] = useState<number | null>(null);
  const [selectedRoomUsage, setSelectedRoomUsage] = useState<any[]>([]);
  const [loading, setLoading] = useState(false);
  const [modalOpen, setModalOpen] = useState(false);
  const [editing, setEditing] = useState<any>(null);
  const [saving, setSaving] = useState(false);
  const [form] = Form.useForm();

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const r: any = await oaApi.listGuestVisits();
      setVisits(pickList(r));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => { load(); }, [load]);
  useEffect(() => {
    apiClient.get("/tasks/users").then((res: any) => {
      const users: { id: number; name: string; username: string; role?: string }[] = res.data?.data || [];
      const opts = users
        .filter((u) => u.name)
        .map((u) => ({ label: `${u.name}${u.role ? `（${u.role}）` : ""}`, value: u.username, name: u.name, role: u.role || "" }));
      // HR 角色排最前，下拉第一眼即为 HR 员工
      opts.sort((a, b) => (/hr|人事|人力资源/i.test(b.role) ? 1 : 0) - (/hr|人事|人力资源/i.test(a.role) ? 1 : 0));
      setUserOptions(opts);
      // 用户列表异步加载完成时：若新建弹窗已打开且未选主接待人，自动补选 HR
      if (modalOpen && !editing) {
        form.getFieldValue("receptionist") || form.setFieldsValue({ receptionist: (opts.find((o) => /hr|人事|人力资源/i.test(o.role)) || {}).value || "" });
      }
    }).catch(() => undefined);
    oaApi.listMeetingRooms().then((res: any) => {
      setMeetingRooms(pickList(res).filter((r: any) => r.enabled));
    }).catch(() => undefined);
  }, [modalOpen, editing]);

  // 选中会议室后加载其当天使用情况（按到达日期）
  const loadRoomUsage = useCallback(async (roomId: number | null, arriveDate: string) => {
    if (!roomId || !arriveDate) { setSelectedRoomUsage([]); return; }
    try {
      const r: any = await oaApi.listMeetingBookings(arriveDate);
      setSelectedRoomUsage(pickList(r).filter((b: any) => b.room_id === roomId));
    } catch {
      setSelectedRoomUsage([]);
    }
  }, []);

  // 表单到达时间变化时刷新所选会议室使用情况
  const handleArriveChange = (v: any) => {
    if (selectedRoomId) loadRoomUsage(selectedRoomId, v ? v.format("YYYY-MM-DD") : "");
  };

  const statusColor = (s: string) => s === "接待中" ? "processing" : s === "已完成" ? "success" : s === "已取消" ? "default" : "warning";

  const openModal = (row?: any) => {
    setEditing(row || null);
    if (row) {
      form.setFieldsValue({
        guest_name: row.guest_name, guest_company: row.guest_company,
        arrive: dayjs(row.arrive_time), place: row.place,
        receptionist: row.receptionist, note: row.note,
        tasks: (row.tasks || []).map((t: any) => ({ assignee: t.assignee, assignee_name: t.assignee_name, content: t.content })),
      });
      const roomId = meetingRooms.find((r) => r.name === row.place)?.id || null;
      setSelectedRoomId(roomId);
      loadRoomUsage(roomId, dayjs(row.arrive_time).format("YYYY-MM-DD"));
    } else {
      // 主接待人默认选 HR 角色（人事/HR）人员，无 HR 则留空
      const hr = userOptions.find((o) => /hr|人事|人力资源/i.test(o.role));
      form.setFieldsValue({
        guest_name: "", guest_company: "", arrive: dayjs().add(1, "hour"), place: "",
        receptionist: hr?.value || "", note: "", tasks: [{ assignee: "", assignee_name: "", content: "" }],
      });
      setSelectedRoomId(null);
      setSelectedRoomUsage([]);
    }
    setModalOpen(true);
  };

  const save = async (v: any) => {
    const tasks = (v.tasks || [])
      .map((t: any) => ({ assignee: t.assignee || "", assignee_name: userOptions.find((o) => o.value === t.assignee)?.name || "", content: t.content }))
      .filter((t: any) => t.content && t.content.trim());
    const payload = {
      guest_name: v.guest_name,
      guest_company: v.guest_company || "",
      arrive_time: v.arrive.format("YYYY-MM-DD HH:mm:ss"),
      place: v.place || "",
      receptionist: v.receptionist || "",
      receptionist_name: userOptions.find((o) => o.value === v.receptionist)?.name || "",
      note: v.note || "",
      tasks,
    };
    setSaving(true);
    try {
      if (editing) {
        await oaApi.updateGuestVisit(editing.id, payload);
        message.success("接待单已更新（已完成任务的打勾记录已保留）");
      } else {
        await oaApi.createGuestVisit(payload);
        message.success("接待单已创建，准备工作已通知到人");
      }
      setModalOpen(false);
      load();
    } catch (e: any) {
      message.error(e?.response?.data?.detail || "保存失败");
    } finally {
      setSaving(false);
    }
  };

  const doneTask = async (id: number) => {
    await oaApi.doneGuestTask(id);
    load();
  };

  const setVisitStatus = async (id: number, status: string) => {
    await oaApi.setGuestVisitStatus(id, status);
    message.success(`已${status === "已完成" ? "完结" : "标记为 " + status}`);
    load();
  };

  const now = dayjs();
  return (
    <Spin spinning={loading}>
      <div style={{ marginBottom: 12, display: "flex", justifyContent: "space-between", flexWrap: "wrap", gap: 8 }}>
        <Space wrap>
          <Text type="secondary" style={{ fontSize: 12 }}>管理员创建接待单并分配准备工作，被指派人打勾完成、全程留痕</Text>
        </Space>
        {isAdmin && <Button type="primary" onClick={() => openModal()}>新建接待</Button>}
      </div>

      {visits.length === 0 && <Empty description="暂无接待单（管理员点击「新建接待」创建）" />}
      <div style={{ display: "grid", gap: 12 }}>
        {visits.map((v) => {
          const doneCount = (v.tasks || []).filter((t: any) => t.status === "已完成").length;
          const taskTotal = (v.tasks || []).length || 0;
          const arrive = dayjs(v.arrive_time);
          const isToday = arrive.isSame(now, "day");
          const countdown = arrive.diff(now, "hour");
          return (
            <Card
              key={v.id}
              size="small"
              style={{ borderLeft: `3px solid ${v.status === "已完成" ? "#b7eb8f" : v.status === "接待中" ? "#91caff" : v.status === "已取消" ? "#d9d9d9" : "#ffd591"}` }}
              title={
                <Space wrap size={6}>
                  <span style={{ fontWeight: 600 }}>{v.guest_name}</span>
                  {v.guest_company && <Text type="secondary" style={{ fontSize: 12 }}>{v.guest_company}</Text>}
                  <Tag color={statusColor(v.status)}>{v.status}</Tag>
                  {v.status === "待准备" && !v.receptionist && <Tag color="red">未指定接待人</Tag>}
                </Space>
              }
              extra={
                isAdmin && v.status !== "已取消" && (
                  <Space size={4}>
                    {v.status === "待准备" && <Button size="small" type="primary" onClick={() => setVisitStatus(v.id, "接待中")}>开始接待</Button>}
                    {v.status === "接待中" && <Button size="small" type="primary" onClick={() => setVisitStatus(v.id, "已完成")}>完成</Button>}
                    <Button size="small" onClick={() => openModal(v)}>编辑</Button>
                    <Popconfirm title="确认作废该接待单？" onConfirm={async () => { await oaApi.deleteGuestVisit(v.id); message.success("已作废"); load(); }}>
                      <Button size="small" danger>作废</Button>
                    </Popconfirm>
                  </Space>
                )
              }
            >
              <div style={{ display: "flex", flexWrap: "wrap", gap: "4px 16px", fontSize: 13 }}>
                <span><Clock size={13} style={{ marginRight: 4, verticalAlign: -2 }} />到达：{arrive.format("M月D日 HH:mm")}
                  {isToday && <Tag color="orange" style={{ marginLeft: 6 }}>今天</Tag>}
                  {!isToday && v.status === "待准备" && countdown >= 0 && <Text type="secondary" style={{ fontSize: 12 }}>（约 {countdown} 小时后）</Text>}
                </span>
                {v.place && <span><Text type="secondary">地点：</Text>{v.place}</span>}
                <span><Text type="secondary">主接待：</Text><Text strong style={{ fontSize: 13 }}>{v.receptionist_name || v.receptionist || "—"}</Text></span>
                {taskTotal > 0 && <span><Text type="secondary">准备进度：</Text><Text strong style={{ fontSize: 13 }}>{doneCount}/{taskTotal}</Text></span>}
              </div>
              {v.note && <div style={{ fontSize: 12, color: "#8c8c8c", marginTop: 4 }}>备注：{v.note}</div>}
              {taskTotal > 0 && (
                <div style={{ marginTop: 8, display: "grid", gap: 6 }}>
                  {(v.tasks || []).map((t: any) => (
                    <div
                      key={t.id}
                      style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 8, flexWrap: "wrap", background: t.status === "已完成" ? "#f6ffed" : "#fafafa", border: `1px solid ${t.status === "已完成" ? "#b7eb8f" : "#f0f0f0"}`, borderRadius: 6, padding: "6px 10px" }}
                    >
                      <div style={{ fontSize: 13 }}>
                        <Text strong style={{ fontSize: 13 }}>{t.content}</Text>
                        <Text type="secondary" style={{ fontSize: 12, marginLeft: 8 }}>负责人：{t.assignee_name || t.assignee || "未指定"}</Text>
                        {t.status === "已完成" && <Tag color="green" style={{ marginLeft: 8 }}>{t.done_by} 已完成{t.done_at ? ` · ${dayjs(t.done_at).format("MM-DD HH:mm")}` : ""}</Tag>}
                      </div>
                      {t.can_done && (
                        <Button size="small" type={t.status === "已完成" ? "default" : "primary"} onClick={() => doneTask(t.id)}>
                          {t.status === "已完成" ? "撤销完成" : "完成 ✓"}
                        </Button>
                      )}
                    </div>
                  ))}
                </div>
              )}
              {isAdmin && (
                <div style={{ marginTop: 8 }}>
                  <AddGuestTaskInline visitId={v.id} onAdded={load} userOptions={userOptions} />
                </div>
              )}
            </Card>
          );
        })}
      </div>

      {/* 新建/编辑接待单 */}
      <Modal
        title={editing ? "编辑接待单" : "新建接待"}
        open={modalOpen}
        onCancel={() => setModalOpen(false)}
        footer={null}
        width={640}
      >
        <Form form={form} layout="vertical" onFinish={save}>
          <Space wrap style={{ width: "100%" }}>
            <Form.Item name="guest_name" label="客户名称" rules={[{ required: true, message: "请输入客户名称" }]}>
              <Input placeholder="如 XX公司 王总" style={{ width: 200 }} />
            </Form.Item>
            <Form.Item name="guest_company" label="客户单位（选填）">
              <Input placeholder="单位名称" style={{ width: 180 }} />
            </Form.Item>
          </Space>
          <Space wrap style={{ width: "100%" }}>
            <Form.Item name="arrive" label="到达时间" rules={[{ required: true, message: "请选择到达时间" }]}>
              <DatePicker showTime={{ format: "HH:mm", minuteStep: 15 }} format="YYYY-MM-DD HH:mm" style={{ width: 200 }} onChange={handleArriveChange} />
            </Form.Item>
            <Form.Item name="place" label="接待地点（可选已有会议室）">
              <AutoComplete
                style={{ width: 200 }}
                placeholder="选择会议室或自由输入"
                options={meetingRooms.map((r) => ({ label: `${r.name}${r.capacity ? `（${r.capacity}人）` : ""}${r.location ? ` · ${r.location}` : ""}`, value: r.name }))}
                filterOption={(input: string, option?: any) => (option?.value ?? "").toLowerCase().includes(input.toLowerCase())}
                onChange={(v: string) => {
                  const room = meetingRooms.find((r) => r.name === v);
                  setSelectedRoomId(room?.id || null);
                  const arriveDate = form.getFieldValue("arrive") ? form.getFieldValue("arrive").format("YYYY-MM-DD") : "";
                  loadRoomUsage(room?.id || null, arriveDate);
                }}
              />
            </Form.Item>
          </Space>
          {selectedRoomId && (
            <div style={{ marginBottom: 12, padding: 8, background: "#fafafa", border: "1px solid #f0f0f0", borderRadius: 6, fontSize: 12 }}>
              <div style={{ fontWeight: 600, marginBottom: 4 }}>所选会议室当天使用情况</div>
              {selectedRoomUsage.length === 0 ? (
                <Text type="secondary">当天暂无预约，可放心安排</Text>
              ) : (
                <div style={{ display: "grid", gap: 2 }}>
                  {selectedRoomUsage.map((b) => (
                    <div key={b.id}>
                      <Text type="secondary">{b.start_time.slice(11, 16)}~{b.end_time.slice(11, 16)}</Text>
                      <Text strong style={{ fontSize: 12 }}> {b.title}</Text>
                      <Text type="secondary">（{b.booker_name || b.booker}）</Text>
                    </div>
                  ))}
                </div>
              )}
            </div>
          )}
          <Form.Item name="receptionist" label="指定主接待人（默认 HR）">
            <Select
              allowClear
              showSearch
              placeholder="选择同租户在职员工"
              options={userOptions}
              optionFilterProp="label"
              style={{ width: 200 }}
            />
          </Form.Item>
          <div style={{ fontWeight: 600, marginBottom: 8 }}>准备工作（按人员拆分，完成后打勾留痕）</div>
          <Form.List name="tasks">
            {(fields, { add, remove }) => (
              <>
                {fields.map((field) => (
                  <Space key={field.key} align="baseline" style={{ display: "flex", marginBottom: 4 }}>
                    <Form.Item name={[field.name, "assignee"]} noStyle>
                      <Select
                        allowClear
                        showSearch
                        placeholder="负责人"
                        options={userOptions}
                        optionFilterProp="label"
                        style={{ width: 130 }}
                      />
                    </Form.Item>
                    <Form.Item
                      name={[field.name, "content"]}
                      rules={[{ required: true, message: "填写工作内容" }]}
                      style={{ flex: 1, minWidth: 300 }}
                    >
                      <Input placeholder="如 准备茶水/整理资料/前台引导" />
                    </Form.Item>
                    <Button size="small" type="text" danger onClick={() => remove(field.name)}><Trash2 size={13} /></Button>
                  </Space>
                ))}
                <Button size="small" type="dashed" onClick={() => add({ assignee: "", content: "" })} icon={<Plus size={13} />} style={{ marginTop: 4 }}>添加准备工作</Button>
              </>
            )}
          </Form.List>
          <Form.Item name="note" label="备注（选填）" style={{ marginTop: 12 }}>
            <Input.TextArea rows={2} placeholder="客户背景/注意事项等" />
          </Form.Item>
          <Button type="primary" htmlType="submit" loading={saving} block>{editing ? "保存" : "创建接待单"}</Button>
        </Form>
      </Modal>
    </Spin>
  );
}

/** 接待单卡片内：快速补一条准备工作（管理员） */
function AddGuestTaskInline({ visitId, onAdded, userOptions }: { visitId: number; onAdded: () => void; userOptions: { label: string; value: string; name: string }[] }) {
  const [assignee, setAssignee] = useState("");
  const [content, setContent] = useState("");
  const [saving, setSaving] = useState(false);
  return (
    <Space size={6} wrap>
      <Select
        allowClear
        showSearch
        size="small"
        placeholder="补加负责人"
        options={userOptions}
        optionFilterProp="label"
        value={assignee || undefined}
        onChange={(v) => setAssignee(v || "")}
        style={{ width: 130 }}
      />
      <Input size="small" placeholder="补充准备工作内容" value={content} onChange={(e) => setContent(e.target.value)} style={{ width: 240 }} />
      <Button
        size="small"
        loading={saving}
        onClick={async () => {
          if (!content.trim()) { message.error("请填写工作内容"); return; }
          setSaving(true);
          try {
            await oaApi.addGuestTask(visitId, { assignee, assignee_name: userOptions.find((o) => o.value === assignee)?.name || "", content: content.trim() });
            setContent(""); setAssignee("");
            message.success("已添加");
            onAdded();
          } catch (e: any) {
            message.error(e?.response?.data?.detail || "添加失败");
          } finally {
            setSaving(false);
          }
        }}
      >补加</Button>
    </Space>
  );
}

// ==================== 验证码中心 ====================

function SmsModule() {
  const { isAdmin } = useAuth();
  const [items, setItems] = useState<any[]>([]);
  const [forwarders, setForwarders] = useState<any[]>([]);
  const [onlyUnread, setOnlyUnread] = useState(false);
  const [keyword, setKeyword] = useState("");
  const [platFilter, setPlatFilter] = useState("");
  const [phoneFilter, setPhoneFilter] = useState("");
  const [fwdOpen, setFwdOpen] = useState(false);
  const [editingFwd, setEditingFwd] = useState<any>(null);
  const [fwdForm] = Form.useForm();
  const [lastCreatedToken, setLastCreatedToken] = useState("");
  // 转发地址的站点部分可自定义（默认取当前浏览器地址；手机端应填局域网 IP 或域名）
  const [siteBase, setSiteBase] = useState<string>(() => localStorage.getItem("oa_sms_site_base") || window.location.origin);
  const [siteBaseDraft, setSiteBaseDraft] = useState<string>(siteBase.replace(/\/+$/, ""));

  const load = useCallback(async () => {
    try {
      const [s, f] = await Promise.all([
        oaApi.listSms({ keyword: keyword || undefined, only_unread: onlyUnread || undefined }),
        oaApi.listSmsForwarders().catch(() => null),
      ]);
      setItems(pickList(s));
      setForwarders(pickList(f));
    } catch {
      /* 静默 */
    }
  }, [keyword, onlyUnread]);

  useEffect(() => {
    load();
    const timer = setInterval(load, 30000); // 30 秒自动刷新
    return () => clearInterval(timer);
  }, [load]);

  const platforms = Array.from(new Set(items.map((i) => i.platform).filter(Boolean)));
  const phones = Array.from(new Set(items.map((i) => i.phone).filter(Boolean)));
  const filtered = items.filter(
    (i) => (!platFilter || i.platform === platFilter) && (!phoneFilter || i.phone === phoneFilter)
  );

  const webhookUrl = (token: string) => `${siteBase.replace(/\/+$/, "")}/api/oa/sms/webhook/${token}`;

  const openFwdModal = (row?: any) => {
    setEditingFwd(row || null);
    fwdForm.setFieldsValue(row ? { name: row.name, phone: row.phone, token: row.token, remark: row.remark } : { name: "", phone: "", token: "", remark: "" });
    setFwdOpen(true);
  };

  const [savingFwd, setSavingFwd] = useState(false);
  const saveFwd = async (v: any) => {
    if (savingFwd) return;
    setSavingFwd(true);
    try {
      if (editingFwd) {
        await oaApi.updateSmsForwarder(editingFwd.id, { ...v, enabled: editingFwd.enabled });
        message.success("配置已保存");
        setLastCreatedToken("");
      } else {
        const r: any = await oaApi.createSmsForwarder({ ...v, enabled: true });
        const newToken = r?.data?.data?.token || "";
        setLastCreatedToken(newToken);
        message.success("转发器已添加，转发地址已生成");
        fwdForm.resetFields();
      }
      load();
    } catch (e: any) {
      const detail = e?.response?.data?.detail;
      message.error(detail === "Not authenticated" ? "请先登录管理员账号" : detail || "保存失败，请重试");
    } finally {
      setSavingFwd(false);
    }
  };

  return (
    <div>
      <div style={{ marginBottom: 12, display: "flex", justifyContent: "space-between", flexWrap: "wrap", gap: 8 }}>
        <Space wrap>
          <Input.Search
            placeholder="搜索平台 / 内容 / 号码"
            allowClear
            style={{ width: 220 }}
            onSearch={(v) => setKeyword(v)}
          />
          <Select
            allowClear
            placeholder="按平台分类"
            style={{ width: 150 }}
            value={platFilter || undefined}
            onChange={(v) => setPlatFilter(v || "")}
            options={platforms.map((p) => ({ label: p, value: p }))}
          />
          <Select
            allowClear
            placeholder="按转发号码分类"
            style={{ width: 170 }}
            value={phoneFilter || undefined}
            onChange={(v) => setPhoneFilter(v || "")}
            options={phones.map((p) => ({ label: p, value: p }))}
          />
          <Checkbox checked={onlyUnread} onChange={(e) => setOnlyUnread(e.target.checked)}>仅看未读</Checkbox>
          <Button onClick={() => oaApi.markAllSmsRead().then(() => { message.success("已全部标记已读"); load(); })}>全部已读</Button>
        </Space>
        {isAdmin && <Button type="primary" onClick={() => openFwdModal()}>转发器配置</Button>}
      </div>

      {/* 开放获取接口说明 */}
      <Collapse
        size="small"
        style={{ marginBottom: 12 }}
        items={[{
          key: "openapi",
          label: <span style={{ fontWeight: 600 }}>开放取码接口说明（RPA / 自动化脚本用）</span>,
          children: (
            <div style={{ fontSize: 12 }}>
              <div style={{ marginBottom: 8 }}>
                <Text type="secondary">
                  无需登录系统，凭转发器 token（与转发地址同一令牌）即可拉取本租户最新验证码。每个转发器对应一个独立接口地址：
                </Text>
              </div>
              {forwarders.length === 0 ? (
                <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="暂无转发器，先在「转发器配置」中添加" />
              ) : (
                <div style={{ display: "grid", gap: 6, marginBottom: 8 }}>
                  {forwarders.map((f) => (
                    <Space key={f.id} size={6} wrap>
                      <Tag color="blue">{f.name}</Tag>
                      <Text code style={{ fontSize: 12 }}>
                        {siteBase.replace(/\/+$/, "")}/api/oa/sms/open/latest?token={f.token}&platform=&limit=1
                      </Text>
                      <Button
                        size="small"
                        onClick={() => copyText(`${siteBase.replace(/\/+$/, "")}/api/oa/sms/open/latest?token=${f.token}&platform=&limit=1`)}
                      >复制</Button>
                    </Space>
                  ))}
                </div>
              )}
              <div><Text strong>参数：</Text><Text code>token</Text>（转发器令牌，必填）、<Text code>platform</Text>（平台名模糊过滤，如 amazon）、<Text code>limit</Text>（条数 1~20，默认 1）</div>
              <div style={{ marginTop: 4 }}><Text strong>示例返回：</Text></div>
              <pre style={{ margin: "4px 0 0", padding: 8, background: "rgba(0,0,0,0.04)", borderRadius: 6, fontSize: 12 }}>{`{
  "success": true,
  "data": [
    { "id": 12, "platform": "亚马逊", "code": "864210",
      "phone": "191****5155", "content": "【亚马逊】验证码864210...",
      "confirmed_by": null, "received_at": "2026-12-14 16:30:02", "expired": false }
  ]
}`}</pre>
              <div style={{ marginTop: 6 }}>
                <Text type="secondary">注意：token 即访问凭证，请勿外传；转发器停用或删除后接口立即失效；跨公网使用请走 HTTPS（cpolar/域名）。</Text>
              </div>
            </div>
          ),
        }]}
      />

      <div>
        {filtered.length === 0 && <Empty description="暂无短信记录（在 SmsForwarder 中配置转发后自动入库）" />}
        <div style={{ display: "grid", gap: 8 }}>
          {filtered.map((it) => {
            const isUnread = !it.is_read && !it.read_at;
            const phone = String(it.phone || "");
            const maskedPhone = phone.length >= 7 ? `${phone.slice(0, 3)}****${phone.slice(-4)}` : phone;
            return (
              <Card
                key={it.id}
                size="small"
                className={isUnread ? "oa-sms-unread" : undefined}
                style={isUnread ? { borderColor: "#faad14" } : undefined}
              >
                <div style={{ display: "flex", justifyContent: "space-between", flexWrap: "wrap", gap: 8 }}>
                  <Space wrap>
                    {isUnread && <Badge status="warning" />}
                    <Text strong>{it.platform || "验证码"}</Text>
                    {/* 通道名称（转发器名，按对应手机号反查） */}
                    {it.channel && <Tag color="geekblue">{it.channel}</Tag>}
                    {/* 手机号固定脱敏展示（对应手机号，接口返回完整号码，脱敏在展示层处理） */}
                    {maskedPhone && <Text type="secondary">{maskedPhone}</Text>}
                    <Text type="secondary" style={{ fontSize: 12 }}>{it.created_at ? dayjs(it.created_at).format("MM-DD HH:mm:ss") : ""}</Text>
                    {it.confirmed_by && (
                      <Tag color="green">已确认：{it.confirmed_by}{it.confirmed_at ? ` · ${dayjs(it.confirmed_at).format("MM-DD HH:mm")}` : ""}</Tag>
                    )}
                  </Space>
                  <Space>
                    {isUnread && !it.confirmed_by && (
                      <Button size="small" type="primary" onClick={async () => { await oaApi.confirmSms(it.id); message.success("已确认"); load(); }}>确认</Button>
                    )}
                    {isUnread && (
                      <Button size="small" onClick={async () => { await oaApi.markSmsRead(it.id); load(); }}>标为已读</Button>
                    )}
                    <Button size="small" onClick={() => copyText(it.code || it.content || "")}>复制</Button>
                    <Popconfirm title="确认删除该短信？" onConfirm={async () => { await oaApi.deleteSms(it.id); load(); }}>
                      <Button size="small" danger icon={<Trash2 size={13} />} />
                    </Popconfirm>
                  </Space>
                </div>
                <div style={{ marginTop: 6 }}>
                  <Text strong style={{ fontSize: 18, color: "#fa541c", marginRight: 12 }}>{it.code || "—"}</Text>
                  <Text type="secondary" style={{ fontSize: 13 }}>{it.content}</Text>
                </div>
              </Card>
            );
          })}
        </div>
      </div>

      <Modal
        title="短信转发器配置（多手机号）"
        open={fwdOpen}
        onCancel={() => { setFwdOpen(false); setLastCreatedToken(""); }}
        footer={null}
        width={760}
      >
        <Alert
          type="info"
          showIcon
          style={{ marginBottom: 12 }}
          message="每条配置生成一个独立转发地址，SmsForwarder 中分别配置即可接入多个手机号/多台设备"
        />
        <div style={{ marginBottom: 12, padding: 10, background: "rgba(22,119,255,0.06)", borderRadius: 8, fontSize: 12 }}>
          <Text strong>URL 编写规则：</Text>
          <div style={{ marginTop: 4 }}><Text code>{webhookUrl("<标识>")}</Text>（站点地址 + /api/oa/sms/webhook/ + 标识）</div>
          <div style={{ marginTop: 6, display: "flex", alignItems: "center", gap: 6, flexWrap: "wrap" }}>
            <span>站点地址：</span>
            <Input
              size="small"
              value={siteBaseDraft}
              onChange={(e) => setSiteBaseDraft(e.target.value)}
              placeholder="如 http://192.168.4.242:8002 或 https://oa.xxx.com"
              style={{ width: 300 }}
            />
            <Button
              size="small"
              type="primary"
              onClick={() => {
                const base = siteBaseDraft.trim().replace(/\/+$/, "") || window.location.origin;
                setSiteBase(base);
                setSiteBaseDraft(base);
                localStorage.setItem("oa_sms_site_base", base);
                message.success("站点地址已保存，转发地址已更新");
              }}
            >保存地址</Button>
            <Button size="small" onClick={() => { const base = window.location.origin; setSiteBase(base); setSiteBaseDraft(base); localStorage.removeItem("oa_sms_site_base"); }}>恢复默认</Button>
          </div>
          <div style={{ marginTop: 4 }}>
            · 手机端请填<b>电脑局域网 IP</b>（如 http://192.168.4.242:8002）或线上域名，<b>不要用 localhost</b>（localhost 只代表手机自己）
          </div>
          <div>· 标识仅限<b>字母、数字、连字符（-）</b>，建议 3~64 位，如 <Text code>fwd-front-desk-01</Text>；留空自动生成 32 位随机标识</div>
          <div>· 同一标识不可重复，修改标识后旧地址立即失效</div>
        </div>
        <Form form={fwdForm} layout="inline" style={{ marginBottom: 12 }} onFinish={saveFwd}>
          <Form.Item name="name" label="名称" rules={[{ required: true, message: "请输入名称" }]}>
            <Input placeholder="如 前台手机" style={{ width: 140 }} />
          </Form.Item>
          <Form.Item name="phone" label="手机号">
            <Input placeholder="转发手机号（可空）" style={{ width: 140 }} />
          </Form.Item>
          <Form.Item name="token" label="URL 标识" rules={[{ pattern: /^[A-Za-z0-9-]{3,64}$/, message: "仅限字母/数字/连字符，3~64 位" }]}>
            <Input placeholder="留空自动生成" style={{ width: 160 }} />
          </Form.Item>
          <Form.Item name="remark" label="备注">
            <Input placeholder="备注" style={{ width: 110 }} />
          </Form.Item>
          <Form.Item>
            <Button type="primary" htmlType="submit" loading={savingFwd}>{editingFwd ? "保存配置" : "保存"}</Button>
            {editingFwd && <Button style={{ marginLeft: 8 }} onClick={() => { setEditingFwd(null); fwdForm.resetFields(); }}>取消编辑</Button>}
          </Form.Item>
        </Form>
        {lastCreatedToken && (
          <Alert
            type="success"
            showIcon
            style={{ marginBottom: 12 }}
            message={
              <Space size={6} wrap>
                <span>已生成的转发地址：</span>
                <Text code style={{ fontSize: 12 }}>{webhookUrl(lastCreatedToken)}</Text>
                <Button size="small" onClick={() => copyText(webhookUrl(lastCreatedToken))}>复制地址</Button>
              </Space>
            }
          />
        )}
        {forwarders.length === 0 ? (
          <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="暂无转发器，添加后在 SmsForwarder 中配置对应地址" />
        ) : (
          <Table
            rowKey="id"
            size="small"
            dataSource={forwarders}
            pagination={false}
            columns={[
              { title: "名称", dataIndex: "name", width: 120 },
              { title: "手机号", dataIndex: "phone", width: 120, render: (v) => v || "—" },
              {
                title: "转发地址",
                dataIndex: "token",
                render: (token: string) => (
                  <Space size={4}>
                    <Text code style={{ fontSize: 12 }}>{webhookUrl(token)}</Text>
                    <Button size="small" onClick={() => copyText(webhookUrl(token))}>复制</Button>
                  </Space>
                ),
              },
              {
                title: "启用",
                dataIndex: "enabled",
                width: 70,
                render: (v: boolean, record) => (
                  <Switch
                    checked={v}
                    onChange={async (c) => {
                      await oaApi.updateSmsForwarder(record.id, { name: record.name, phone: record.phone, token: record.token, remark: record.remark, enabled: c });
                      load();
                    }}
                  />
                ),
              },
              {
                title: "操作",
                width: 110,
                render: (_, record) => (
                  <Space>
                    <Button size="small" onClick={() => openFwdModal(record)}>编辑</Button>
                    <Popconfirm title="删除后该地址立即失效，确认？" onConfirm={async () => { await oaApi.deleteSmsForwarder(record.id); message.success("已删除"); load(); }}>
                      <Button size="small" danger>删除</Button>
                    </Popconfirm>
                  </Space>
                ),
              },
            ]}
          />
        )}
        <div style={{ marginTop: 12, padding: 10, background: "rgba(0,0,0,0.03)", borderRadius: 8, fontSize: 12 }}>
          <Text strong>SmsForwarder 配置方法：</Text>
          <div>1. 转发方式选择「Webhook」，地址填上方复制的转发地址</div>
          <div>2. 请求体模板：{'{"phone":"[from]","content":"[msg]","timestamp":[ts]"}'}</div>
          <div>3. 建议开启过滤：只转发含「验证码」的短信</div>
        </div>
      </Modal>
    </div>
  );
}

// ==================== 请假 ====================

function LeaveModule() {
  const { isAdmin } = useAuth();
  const [items, setItems] = useState<any[]>([]);
  const [scope, setScope] = useState<"mine" | "all">(isAdmin ? "all" : "mine");
  const [loading, setLoading] = useState(false);
  const [modalOpen, setModalOpen] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [reviewingId, setReviewingId] = useState<number | null>(null);
  const [form] = Form.useForm();
  const [dates, setDates] = useState<[Dayjs | null, Dayjs | null] | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const res = await oaApi.listLeaves(scope);
      setItems(pickList(res));
    } finally {
      setLoading(false);
    }
  }, [scope]);

  useEffect(() => { load(); }, [load]);

  const submit = async () => {
    if (submitting) return;
    let v: any;
    try {
      v = await form.validateFields();
    } catch {
      return;
    }
    setSubmitting(true);
    try {
      await oaApi.createLeave({
        leave_type: v.leave_type,
        start_date: v.range[0].format("YYYY-MM-DD"),
        end_date: v.range[1].format("YYYY-MM-DD"),
        reason: v.reason,
      });
      message.success("请假申请已提交");
      setModalOpen(false);
      form.resetFields();
      load();
    } catch (e: any) {
      message.error(e?.response?.data?.detail || "提交失败，请稍后重试");
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <Spin spinning={loading}>
      <div style={{ marginBottom: 12, display: "flex", justifyContent: "space-between", flexWrap: "wrap", gap: 8 }}>
        <Space>
          {isAdmin && (
            <Segmented
              value={scope}
              onChange={(v) => setScope(v as "mine" | "all")}
              options={[{ value: "mine", label: "我的请假" }, { value: "all", label: "全部（管理员）" }]}
            />
          )}
        </Space>
        <Button type="primary" onClick={() => setModalOpen(true)}>发起请假</Button>
      </div>
      {items.length === 0 ? (
        <Empty description="暂无请假记录" />
      ) : (
        <Table
          rowKey="id"
          size="small"
          dataSource={items}
          pagination={{ defaultPageSize: 10 }}
          columns={[
            { title: "申请人", dataIndex: "username", width: 100, render: (v, r) => v || r.applicant || "—" },
            { title: "类型", dataIndex: "leave_type", width: 90 },
            { title: "开始", dataIndex: "start_date", width: 110 },
            { title: "结束", dataIndex: "end_date", width: 110 },
            { title: "事由", dataIndex: "reason", ellipsis: true },
            { title: "状态", dataIndex: "status", width: 90, render: (v) => statusTag(v) },
            { title: "审批备注", dataIndex: "approve_note", ellipsis: true, render: (v) => v || "—" },
            {
              title: "操作",
              width: isAdmin ? 150 : 80,
              render: (_, record) => (
                <Space>
                  {isAdmin && record.status === "待审批" && (
                    <>
                      <Button size="small" type="primary" loading={reviewingId === record.id} disabled={reviewingId !== null && reviewingId !== record.id} onClick={async () => {
                        if (reviewingId !== null) return;
                        setReviewingId(record.id);
                        try { await oaApi.reviewLeave(record.id, { status: "已通过" }); message.success("已通过"); load(); }
                        catch (e: any) { message.error(e?.response?.data?.detail || "审批失败"); }
                        finally { setReviewingId(null); }
                      }}>通过</Button>
                      <Button size="small" danger disabled={reviewingId !== null} onClick={async () => {
                        if (reviewingId !== null) return;
                        setReviewingId(record.id);
                        try { await oaApi.reviewLeave(record.id, { status: "已驳回" }); message.success("已驳回"); load(); }
                        catch (e: any) { message.error(e?.response?.data?.detail || "审批失败"); }
                        finally { setReviewingId(null); }
                      }}>驳回</Button>
                    </>
                  )}
                  <Popconfirm title="确认删除？" onConfirm={async () => { try { await oaApi.deleteLeave(record.id); message.success("已删除"); load(); } catch (e: any) { message.error(e?.response?.data?.detail || "删除失败"); } }}>
                    <Button size="small" danger icon={<Trash2 size={13} />} />
                  </Popconfirm>
                </Space>
              ),
            },
          ]}
        />
      )}
      <Modal title="发起请假" open={modalOpen} onOk={submit} confirmLoading={submitting} onCancel={() => { if (!submitting) setModalOpen(false); }} okText="提交" cancelText="取消">
        <Form form={form} layout="vertical">
          <Form.Item name="leave_type" label="请假类型" rules={[{ required: true, message: "请选择类型" }]}>
            <Select options={["事假", "病假", "年假", "调休", "婚假", "产假", "其他"].map((v) => ({ value: v, label: v }))} />
          </Form.Item>
          <Form.Item name="range" label="请假时间" rules={[{ required: true, message: "请选择时间范围" }]}>
            <DatePicker.RangePicker
              style={{ width: "100%" }}
              value={dates as any}
              onChange={(v) => setDates(v)}
            />
          </Form.Item>
          <Form.Item name="reason" label="事由"><TextArea rows={3} /></Form.Item>
        </Form>
      </Modal>
    </Spin>
  );
}

// ==================== 人事管理：社保公积金缴纳情况 ====================

function SocialSecurityModule() {
  const [month, setMonth] = useState<Dayjs>(dayjs());
  const [ssPage, setSsPage] = useState(1);
  const [ssPageSize, setSsPageSize] = useState(20);
  const [staff, setStaff] = useState<any[]>([]);
  const [loading, setLoading] = useState(false);
  const [saving, setSaving] = useState(false);
  const [savingAll, setSavingAll] = useState(false);
  const [inheritedFrom, setInheritedFrom] = useState<string>(""); // 当前月沿用数据来源月份
  // 筛选栏
  const [filterCompany, setFilterCompany] = useState<string>();
  const [filterRole, setFilterRole] = useState<string>();
  const [filterTier, setFilterTier] = useState<string>();
  const [filterSocialStatus, setFilterSocialStatus] = useState<"已缴纳" | "未缴纳">();
  const [filterFundStatus, setFilterFundStatus] = useState<"已缴纳" | "未缴纳">();
  const [roleNameMap, setRoleNameMap] = useState<Record<number, string>>({});
  const { user } = useAuth();
  const isAdmin = isAdminRole((user as any)?.role);

  // 角色分类：来自 roles 表（与花名册一致）
  useEffect(() => {
    permissionsApi.getRoles()
      .then((res: any) => {
        const m: Record<number, string> = {};
        (res?.data?.data || []).forEach((r: any) => { if (r?.id != null) m[r.id] = r.name; });
        setRoleNameMap(m);
      })
      .catch(() => setRoleNameMap({}));
  }, []);

  // 深圳社保价目（不预填写、不展示，仅供补交差额计算参考）
  const [prices, setPrices] = useState<Record<string, number>>({});

  const loadPrices = useCallback(async () => {
    try {
      const res: any = await socialPriceApi.get();
      const d = res?.data?.data || {};
      const map: Record<string, number> = {};
      for (const p of d.prices || []) map[p.item] = Number(p.amount);
      setPrices(map);
    } catch {
      /* 忽略 */
    }
  }, []);

  useEffect(() => { loadPrices(); }, [loadPrices]);

  const load = useCallback(async (m: Dayjs) => {
    setLoading(true);
    setSsPage(1);
    try {
      const key = m.format("YYYY-MM");
      const [usersRes, recRes]: any[] = await Promise.all([
        isAdmin ? departmentsApi.getAllUsers() : Promise.resolve(null),
        socialSecurityApi.list(key),
      ]);
      const recList0 = pickList(recRes);
      // 当前月无记录时自动沿用最近历史月份数据（向前找最多 12 个月），保存后写入本月
      let recList = recList0;
      let inheritedMonth = "";
      if (!recList.length) {
        for (let i = 1; i <= 12; i++) {
          const ym = m.subtract(i, "month").format("YYYY-MM");
          const r2: any = await socialSecurityApi.list(ym);
          const list2 = pickList(r2);
          if (list2.length) { recList = list2; inheritedMonth = ym; break; }
        }
      }
      setInheritedFrom(inheritedMonth);
      // 管理员/HR：名单来自组织全员；普通员工：仅展示本人一行（后端也仅返回本人记录）
      let users: any[];
      if (isAdmin) {
        users = (usersRes?.data?.data || []).filter(
          (u: any) => u.status === undefined || u.status === null || u.status === "active",
        );
      } else {
        const own = recList.find((r: any) => r.username === user?.username) || {};
        users = [{
          username: user?.username,
          nickname: own.name || user?.nickname || user?.username,
          department_names: own.department || (user as any)?.department_names || "未分配",
          role_id: (user as any)?.role_id,
          role_name: (user as any)?.role_name,
          role: (user as any)?.role,
        }];
      }
      const recMap: Record<string, any> = {};
      for (const r of recList) recMap[r.username] = r;
      // 名单 = 系统全员；已有当月记录的回填，新人生成空行
      const rows = users.map((u: any) => {
        const rec = recMap[u.username];
        return {
          username: u.username,
          name: u.nickname || u.username,
          department: u.department_names || "未分配",
          role_id: u.role_id,
          role_name: u.role_name,
          role: u.role,
          company: rec?.company || "",
          social_tier: rec?.social_tier || "",
          social_amount: rec?.social_amount != null ? Number(rec.social_amount) : null,
          social_unit_amount: rec?.social_unit_amount != null ? Number(rec.social_unit_amount) : null,
          social_person_amount: rec?.social_person_amount != null ? Number(rec.social_person_amount) : null,
          social_status: rec?.social_status || "未缴纳",
          fund_amount: rec?.fund_amount != null ? Number(rec.fund_amount) : null,
          fund_unit_amount: rec?.fund_unit_amount != null ? Number(rec.fund_unit_amount) : null,
          fund_person_amount: rec?.fund_person_amount != null ? Number(rec.fund_person_amount) : null,
          fund_status: rec?.fund_status || "未缴纳",
          note: rec?.note || "",
          hasRecord: !!rec,
        };
      });
      // 历史导入明细中可能包含非系统在职账号人员（离职/其他主体），保留展示以保证汇总与上传数据一致
      const knownUsernames = new Set(users.map((u: any) => u.username));
      const knownNames = new Set(users.flatMap((u: any) => [u.username, u.nickname].filter(Boolean)));
      const extraRows = recList
        .filter((r: any) => r.username && !knownUsernames.has(r.username) && !(r.name && knownNames.has(r.name)))
        .map((r: any) => ({
          username: r.username,
          name: r.name || r.username,
          department: r.department || "",
          role_id: null,
          role_name: null,
          role: null,
          company: r.company || "",
          social_tier: r.social_tier || "",
          social_amount: r.social_amount != null ? Number(r.social_amount) : null,
          social_unit_amount: r.social_unit_amount != null ? Number(r.social_unit_amount) : null,
          social_person_amount: r.social_person_amount != null ? Number(r.social_person_amount) : null,
          social_status: r.social_status || "未缴纳",
          fund_amount: r.fund_amount != null ? Number(r.fund_amount) : null,
          fund_unit_amount: r.fund_unit_amount != null ? Number(r.fund_unit_amount) : null,
          fund_person_amount: r.fund_person_amount != null ? Number(r.fund_person_amount) : null,
          fund_status: r.fund_status || "未缴纳",
          note: r.note || "",
          hasRecord: true,
          recordOnly: true,
        }));
      setStaff([...rows, ...extraRows]);
    } catch {
      setStaff([]);
    } finally {
      setLoading(false);
    }
  }, [isAdmin, user?.username]);

  useEffect(() => { load(month); }, [load, month]);

  const isPaid = (v?: string | null) => !!v && v !== "未缴纳";

  // 筛选栏选项（包含历史导入中可能出现的非标准值）
  const companyOptions = useMemo(() => {
    const base = (isDemoUser(user) ? DEMO_COMPANY_OPTIONS : COMPANY_OPTIONS) as string[];
    const extra = staff.map((r: any) => (r.company || "").trim()).filter(Boolean);
    return Array.from(new Set([...base, ...extra])).sort((a, b) => a.localeCompare(b, "zh-CN"));
  }, [staff, user]);
  // 角色分类：roles 表角色名（优先 role_id 映射，其次 role_name/role，兜底未分配角色）
  const roleCategoryOf = useCallback((r: any) => {
    const byId = r?.role_id != null ? roleNameMap[r.role_id] : "";
    return String(byId || r?.role_name || r?.role || "未分配角色").trim() || "未分配角色";
  }, [roleNameMap]);
  const roleOptions = useMemo(
    () => Array.from(new Set(staff.map((r: any) => roleCategoryOf(r)))).sort((a, b) => a.localeCompare(b, "zh-CN")),
    [staff, roleCategoryOf],
  );
  const tierOptions = useMemo(() => {
    const extra = staff.map((r: any) => (r.social_tier || "").trim()).filter(Boolean);
    return Array.from(new Set(["社保一档", "社保二档", ...extra])).sort((a, b) => a.localeCompare(b, "zh-CN"));
  }, [staff]);

  const filteredStaff = useMemo(() => {
    return staff.filter((r: any) => {
      if (filterCompany && (r.company || "").trim() !== filterCompany) return false;
      if (filterRole && roleCategoryOf(r) !== filterRole) return false;
      if (filterTier && (r.social_tier || "").trim() !== filterTier) return false;
      if (filterSocialStatus === "已缴纳" && !isPaid(r.social_status)) return false;
      if (filterSocialStatus === "未缴纳" && isPaid(r.social_status)) return false;
      if (filterFundStatus === "已缴纳" && !isPaid(r.fund_status)) return false;
      if (filterFundStatus === "未缴纳" && isPaid(r.fund_status)) return false;
      return true;
    });
  }, [staff, filterCompany, filterRole, filterTier, filterSocialStatus, filterFundStatus, roleCategoryOf]);

  // 筛选条件变化时回到第一页
  useEffect(() => { setSsPage(1); }, [filterCompany, filterRole, filterTier, filterSocialStatus, filterFundStatus]);

  // 补交规则：已缴纳但记录金额低于当前价目 → 补交差额
  const backPayOf = (r: any): number => {
    if (r.social_status !== "已缴纳" || !r.social_tier) return 0;
    const cur = prices[r.social_tier];
    if (cur == null) return 0;
    return Math.max(0, Number(cur) - Number(r.social_amount || 0));
  };

  const stats = useMemo(() => {
    const ss = staff.filter((r) => isPaid(r.social_status));
    const hf = staff.filter((r) => isPaid(r.fund_status));
    const ssSum = ss.reduce((s, r) => s + (Number(r.social_unit_amount) || 0) + (Number(r.social_person_amount) || 0), 0);
    const hfSum = hf.reduce((s, r) => s + (Number(r.fund_unit_amount) || 0) + (Number(r.fund_person_amount) || 0), 0);
    // 单位/个人按手动填写的金额合计
    const unitSum = staff.reduce(
      (s, r) => s + (isPaid(r.social_status) ? Number(r.social_unit_amount) || 0 : 0) + (isPaid(r.fund_status) ? Number(r.fund_unit_amount) || 0 : 0),
      0,
    );
    const personSum = staff.reduce(
      (s, r) => s + (isPaid(r.social_status) ? Number(r.social_person_amount) || 0 : 0) + (isPaid(r.fund_status) ? Number(r.fund_person_amount) || 0 : 0),
      0,
    );
    const backSum = staff.reduce((s, r) => s + backPayOf(r), 0);
    return { total: staff.length, ss: ss.length, hf: hf.length, ssSum, hfSum, allSum: ssSum + hfSum, backSum, unitSum, personSum };
  }, [staff, prices]);

  const updateRow = (username: string, patch: any) => {
    setStaff((prev) => prev.map((r) => (r.username === username ? { ...r, ...patch } : r)));
  };

  const onTierChange = (username: string, tier: string) => {
    // 仅选择档位，金额全部手动填写
    updateRow(username, { social_tier: tier });
  };

  const save = async (all: boolean) => {
    if (!isAdmin) {
      message.warning("仅管理员可修改缴纳明细");
      return;
    }
    (all ? setSavingAll : setSaving)(true);
    try {
      const items = (all ? staff : staff.filter((r) => r.hasRecord || isPaid(r.social_status) || isPaid(r.fund_status))).map((r) => ({
        username: r.username,
        name: r.name,
        department: r.department,
        company: r.company || null,
        social_tier: r.social_tier || null,
        social_amount: (Number(r.social_unit_amount) || 0) + (Number(r.social_person_amount) || 0),
        social_unit_amount: r.social_unit_amount,
        social_person_amount: r.social_person_amount,
        social_status: r.social_status,
        fund_amount: (Number(r.fund_unit_amount) || 0) + (Number(r.fund_person_amount) || 0),
        fund_unit_amount: r.fund_unit_amount,
        fund_person_amount: r.fund_person_amount,
        fund_status: r.fund_status,
        note: r.note || null,
      }));
      await socialSecurityApi.save({ month: month.format("YYYY-MM"), items, submit_approval: all });
      message.success(
        all
          ? `已保存 ${month.format("YYYY年MM月")} 缴纳明细（${items.length} 人），并生成社保公积金报销单提交报销审批`
          : `已保存 ${month.format("YYYY年MM月")} 缴纳明细（${items.length} 人）；如金额有变动将在工作台生成明细通知`,
      );
      load(month);
      loadPrices();
    } finally {
      (all ? setSavingAll : setSaving)(false);
    }
  };

  // 导出当月全员缴纳明细 CSV（含单位/个人拆分）
  const exportCsv = () => {
    const header = ["姓名", "用户名", "部门", "缴纳单位", "社保档位", "社保单位(元)", "社保个人(元)", "社保合计(元)", "社保状态", "公积金单位(元)", "公积金个人(元)", "公积金合计(元)", "公积金状态", "补交金额(元)", "备注"];
    const lines = staff.map((r) => {
      return [r.name, r.username, r.department, r.company || "", r.social_tier || "", r.social_unit_amount ?? "", r.social_person_amount ?? "", r.social_amount ?? "", r.social_status, r.fund_unit_amount ?? "", r.fund_person_amount ?? "", r.fund_amount ?? "", r.fund_status, backPayOf(r).toFixed(2), r.note || ""]
        .map((v) => `"${String(v).replace(/"/g, '""')}"`)
        .join(",");
    });
    const csv = "\uFEFF" + [header.join(","), ...lines].join("\n");
    const blob = new Blob([csv], { type: "text/csv;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `社保公积金缴纳明细_${month.format("YYYY-MM")}.csv`;
    a.click();
    URL.revokeObjectURL(url);
  };

  return (
    <Spin spinning={loading}>
      <div style={{ display: "flex", alignItems: "center", gap: 12, marginBottom: 16, flexWrap: "wrap" }}>
        <DatePicker picker="month" value={month} onChange={(v) => v && setMonth(v)} allowClear={false} />
        <Text type="secondary" style={{ fontSize: 12 }}>
          名单来自系统组织管理全员；本月无记录时自动沿用最近有数据月份的明细，修改后点「保存数据」即写入本月，之后月份继续沿用。
        </Text>
        {inheritedFrom && (
          <Tag color="orange">当前月暂无记录，沿用 {inheritedFrom} 数据；保存后写入本月</Tag>
        )}
        <div style={{ flex: 1 }} />
        <Button onClick={exportCsv} icon={<Download size={14} />}>导出明细</Button>
        <Button type="primary" onClick={() => save(false)} loading={saving} disabled={!isAdmin}>保存数据</Button>
        <Button type="primary" onClick={() => save(true)} loading={savingAll} disabled={!isAdmin}>生成全员明细并保存</Button>
      </div>

      {/* 筛选栏：单位 / 部门 / 社保档位 / 是否缴纳社保 / 是否缴纳公积金 */}
      <div style={{ display: "flex", alignItems: "center", gap: 10, flexWrap: "wrap", marginBottom: 16 }}>
        <Select
          allowClear
          showSearch
          optionFilterProp="label"
          placeholder="全部单位"
          style={{ width: 170 }}
          value={filterCompany}
          onChange={(v) => setFilterCompany(v)}
          options={companyOptions.map((c) => ({ value: c, label: c }))}
        />
        <Select
          allowClear
          showSearch
          optionFilterProp="label"
          placeholder="全部角色分类"
          style={{ width: 170 }}
          value={filterRole}
          onChange={(v) => setFilterRole(v)}
          options={roleOptions.map((r) => ({ value: r, label: r }))}
        />
        <Select
          allowClear
          placeholder="全部社保档位"
          style={{ width: 140 }}
          value={filterTier}
          onChange={(v) => setFilterTier(v)}
          options={tierOptions.map((t) => ({ value: t, label: t }))}
        />
        <Select
          allowClear
          placeholder="社保是否缴纳"
          style={{ width: 140 }}
          value={filterSocialStatus}
          onChange={(v) => setFilterSocialStatus(v)}
          options={[{ value: "已缴纳", label: "已缴纳社保" }, { value: "未缴纳", label: "未缴纳社保" }]}
        />
        <Select
          allowClear
          placeholder="公积金是否缴纳"
          style={{ width: 150 }}
          value={filterFundStatus}
          onChange={(v) => setFilterFundStatus(v)}
          options={[{ value: "已缴纳", label: "已缴纳公积金" }, { value: "未缴纳", label: "未缴纳公积金" }]}
        />
        <Button
          size="small"
          onClick={() => {
            setFilterCompany(undefined);
            setFilterRole(undefined);
            setFilterTier(undefined);
            setFilterSocialStatus(undefined);
            setFilterFundStatus(undefined);
          }}
        >
          重置筛选
        </Button>
        {(filterCompany || filterRole || filterTier || filterSocialStatus || filterFundStatus) && (
          <Text type="secondary" style={{ fontSize: 12 }}>筛选后 {filteredStaff.length} 人 / 全员 {staff.length} 人</Text>
        )}
      </div>

      <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fill, minmax(190px, 1fr))", gap: 16, marginBottom: 16 }}>
        <Card size="small"><div style={{ fontSize: 13, color: "#8c8c8c" }}>全员人数</div><div style={{ fontSize: 26, fontWeight: 600 }}>{stats.total}</div></Card>
        <Card size="small"><div style={{ fontSize: 13, color: "#8c8c8c" }}>已缴社保</div><div style={{ fontSize: 26, fontWeight: 600, color: "#3370ff" }}>{stats.ss}</div></Card>
        <Card size="small"><div style={{ fontSize: 13, color: "#8c8c8c" }}>社保合计（元）</div><div style={{ fontSize: 26, fontWeight: 600 }}>{stats.ssSum.toFixed(2)}</div></Card>
        <Card size="small"><div style={{ fontSize: 13, color: "#8c8c8c" }}>已缴公积金</div><div style={{ fontSize: 26, fontWeight: 600, color: "#3370ff" }}>{stats.hf}</div></Card>
        <Card size="small"><div style={{ fontSize: 13, color: "#8c8c8c" }}>公积金合计（元）</div><div style={{ fontSize: 26, fontWeight: 600 }}>{stats.hfSum.toFixed(2)}</div></Card>
        <Card size="small"><div style={{ fontSize: 13, color: "#8c8c8c" }}>当月合计（元）</div><div style={{ fontSize: 26, fontWeight: 600, color: "#fa8c16" }}>{stats.allSum.toFixed(2)}</div></Card>
        <Card size="small"><div style={{ fontSize: 13, color: "#8c8c8c" }}>单位缴纳合计（元）</div><div style={{ fontSize: 26, fontWeight: 600, color: "#3370ff" }}>{stats.unitSum.toFixed(2)}</div></Card>
        <Card size="small"><div style={{ fontSize: 13, color: "#8c8c8c" }}>个人缴纳合计（元）</div><div style={{ fontSize: 26, fontWeight: 600, color: "#722ed1" }}>{stats.personSum.toFixed(2)}</div></Card>
        <Card size="small"><div style={{ fontSize: 13, color: "#8c8c8c" }}>补交合计（元）</div><div style={{ fontSize: 26, fontWeight: 600, color: "#cf1322" }}>{stats.backSum.toFixed(2)}</div></Card>
      </div>

      {staff.length === 0 ? (
        <Empty description="暂无人员数据（来自系统组织管理）" />
      ) : filteredStaff.length === 0 ? (
        <Empty description="当前筛选条件下暂无人员数据" />
      ) : (
        <Table
          rowKey="username"
          size="small"
          dataSource={filteredStaff}
          pagination={{
            current: ssPage,
            pageSize: ssPageSize,
            pageSizeOptions: [20, 50, 100],
            showSizeChanger: true,
            showTotal: (t) => `共 ${t} 人`,
            onChange: (p, ps) => {
              setSsPage(ps !== ssPageSize ? 1 : p);
              setSsPageSize(ps);
            },
          }}
          columns={[
            { title: "姓名", dataIndex: "name", width: 100, render: (v) => <Text strong>{v}</Text> },
            { title: "角色分类", dataIndex: "role_category", width: 140, ellipsis: true, render: (_: any, r: any) => roleCategoryOf(r) },
            {
              title: "缴纳单位",
              dataIndex: "company",
              width: 140,
              render: (v, r) =>
                isAdmin ? (
                  <Select
                    size="small"
                    style={{ width: 125 }}
                    allowClear
                    placeholder="选择单位"
                    value={v || undefined}
                    options={(isDemoUser(user) ? DEMO_COMPANY_OPTIONS : COMPANY_OPTIONS).map((c) => ({ value: c, label: c }))}
                    onChange={(val) => updateRow(r.username, { company: val || "" })}
                  />
                ) : (
                  v || "—"
                ),
            },
            {
              title: "社保档位（深圳）",
              dataIndex: "social_tier",
              width: 150,
              render: (v, r) =>
                isAdmin ? (
                  <Select
                    size="small"
                    style={{ width: 120 }}
                    allowClear
                    placeholder="选择档位"
                    value={v || undefined}
                    options={["社保一档", "社保二档"].map((t) => ({ value: t, label: t }))}
                    onChange={(val) => val && onTierChange(r.username, val)}
                  />
                ) : (
                  v || "—"
                ),
            },
            {
              title: "社保（单位 / 个人 / 合计）",
              children: [
                {
                  title: "单位",
                  dataIndex: "social_unit_amount",
                  width: 100,
                  render: (v, r) =>
                    isAdmin ? (
                      <InputNumber
                        size="small"
                        style={{ width: 90 }}
                        min={0}
                        value={v ?? undefined}
                        placeholder="0"
                        onChange={(val) => updateRow(r.username, { social_unit_amount: val })}
                      />
                    ) : (
                      v ?? "—"
                    ),
                },
                {
                  title: "个人",
                  dataIndex: "social_person_amount",
                  width: 100,
                  render: (v, r) =>
                    isAdmin ? (
                      <InputNumber
                        size="small"
                        style={{ width: 90 }}
                        min={0}
                        value={v ?? undefined}
                        placeholder="0"
                        onChange={(val) => updateRow(r.username, { social_person_amount: val })}
                      />
                    ) : (
                      v ?? "—"
                    ),
                },
                {
                  title: "合计（自动）",
                  key: "social_sum",
                  width: 110,
                  render: (_, r) => {
                    const sum = (Number(r.social_unit_amount) || 0) + (Number(r.social_person_amount) || 0);
                    return sum > 0 ? <Text strong>{sum.toFixed(2)}</Text> : <Text type="secondary">—</Text>;
                  },
                },
              ],
            },
            {
              title: "社保状态",
              dataIndex: "social_status",
              width: 110,
              render: (v, r) =>
                isAdmin ? (
                  <Select
                    size="small"
                    style={{ width: 95 }}
                    value={v}
                    options={["未缴纳", "已缴纳", "已停缴"].map((s) => ({ value: s, label: s }))}
                    onChange={(val) => updateRow(r.username, { social_status: val })}
                  />
                ) : (
                  payStatusTag(v)
                ),
            },
            {
              title: "补交金额（元）",
              key: "backpay",
              width: 120,
              render: (_, r) => {
                const bp = backPayOf(r);
                return bp > 0 ? <Tag color="red">补交 {bp.toFixed(2)}</Tag> : <Text type="secondary">—</Text>;
              },
            },
            {
              title: "公积金（单位 / 个人 / 合计）",
              children: [
                {
                  title: "单位",
                  dataIndex: "fund_unit_amount",
                  width: 100,
                  render: (v, r) =>
                    isAdmin ? (
                      <InputNumber
                        size="small"
                        style={{ width: 90 }}
                        min={0}
                        value={v ?? undefined}
                        placeholder="0"
                        onChange={(val) => updateRow(r.username, { fund_unit_amount: val })}
                      />
                    ) : (
                      v ?? "—"
                    ),
                },
                {
                  title: "个人",
                  dataIndex: "fund_person_amount",
                  width: 100,
                  render: (v, r) =>
                    isAdmin ? (
                      <InputNumber
                        size="small"
                        style={{ width: 90 }}
                        min={0}
                        value={v ?? undefined}
                        placeholder="0"
                        onChange={(val) => updateRow(r.username, { fund_person_amount: val })}
                      />
                    ) : (
                      v ?? "—"
                    ),
                },
                {
                  title: "合计（自动）",
                  key: "fund_sum",
                  width: 110,
                  render: (_, r) => {
                    const sum = (Number(r.fund_unit_amount) || 0) + (Number(r.fund_person_amount) || 0);
                    return sum > 0 ? <Text strong>{sum.toFixed(2)}</Text> : <Text type="secondary">—</Text>;
                  },
                },
              ],
            },
            {
              title: "公积金状态",
              dataIndex: "fund_status",
              width: 110,
              render: (v, r) =>
                isAdmin ? (
                  <Select
                    size="small"
                    style={{ width: 95 }}
                    value={v}
                    options={["未缴纳", "已缴纳", "已停缴"].map((s) => ({ value: s, label: s }))}
                    onChange={(val) => updateRow(r.username, { fund_status: val })}
                  />
                ) : (
                  payStatusTag(v)
                ),
            },
            {
              title: "备注",
              dataIndex: "note",
              render: (v, r) =>
                isAdmin ? (
                  <Input
                    size="small"
                    value={v || ""}
                    placeholder="备注"
                    onChange={(e) => updateRow(r.username, { note: e.target.value })}
                  />
                ) : (
                  v || "—"
                ),
            },
          ]}
        />
      )}
    </Spin>
  );
}

// 缴纳状态标签
function payStatusTag(v?: string | null) {
  if (v === "已缴纳") return <Tag color="green">已缴纳</Tag>;
  if (v === "已停缴") return <Tag color="default">已停缴</Tag>;
  return <Tag color="orange">未缴纳</Tag>;
}

// ==================== 人事管理：人员信息（org 全员） ====================

function StaffModule() {
  const { user } = useAuth();
  const isAdmin = isAdminRole((user as any)?.role);
  const [users, setUsers] = useState<any[]>([]);
  const [loading, setLoading] = useState(false);
  const [viewing, setViewing] = useState<any>(null);
  const [profiles, setProfiles] = useState<Record<string, any>>({});
  const [roleNameMap, setRoleNameMap] = useState<Record<number, string>>({});
  const [offTarget, setOffTarget] = useState<any>(null);
  const [offConfirming, setOffConfirming] = useState(false);
  const [profForm] = Form.useForm();
  const [savingProfile, setSavingProfile] = useState(false);
  const [syncingFeishu, setSyncingFeishu] = useState(false);
  const [feishuReport, setFeishuReport] = useState<any>(null);

  const load = useCallback(() => {
    setLoading(true);
    departmentsApi.getAllUsers()
      .then((res: any) => setUsers(res?.data?.data || []))
      .catch(() => setUsers([]))
      .finally(() => setLoading(false));
    // 员工档案（职务、证件、银行等详细信息），按姓名/账号索引
    oaApi.staffProfiles()
      .then((res: any) => {
        const map: Record<string, any> = {};
        (res?.data?.data || []).forEach((p: any) => {
          if (p.nickname) map[p.nickname] = p;
          if (p.username) map[p.username] = p;
        });
        setProfiles(map);
      })
      .catch(() => setProfiles({}));
  }, []);

  useEffect(() => {
    if (!isAdmin) return;
    load();
    // 角色中文名映射（users.role 为英文 code，中文在 roles 表）
    permissionsApi.getRoles()
      .then((res: any) => {
        const m: Record<number, string> = {};
        (res?.data?.data || []).forEach((r: any) => { m[r.id] = r.name; });
        setRoleNameMap(m);
      })
      .catch(() => setRoleNameMap({}));
  }, [isAdmin, load]);

  // 确认离职：通知财务与人事部门并停用账号
  const confirmOffboard = async () => {
    if (!offTarget || offConfirming) return;
    setOffConfirming(true);
    try {
      await oaApi.offboardConfirm({ username: offTarget.username });
      message.success(`已确认 ${offTarget.nickname || offTarget.username} 离职，已通知财务部与人事部`);
      setOffTarget(null);
      load();
    } catch (e: any) {
      message.error(e?.response?.data?.detail || "离职确认失败");
    } finally {
      setOffConfirming(false);
    }
  };

  // 打开花名册详情（可编辑）
  const openProfile = (u: any) => {
    const p = u.profile || {};
    setViewing(u);
    const toDate = (s: string) => (s && dayjs(s).isValid() ? dayjs(s) : null);
    profForm.setFieldsValue({
      nickname: u.nickname || "", title: p.title || "", phone: p.phone || "",
      id_number: p.id_number || "", birthday: toDate(p.birthday),
      id_address: p.id_address || "", living_address: p.living_address || "",
      bank_card: p.bank_card || "", bank_name: p.bank_name || "", bank_branch: p.bank_branch || "",
      hire_date: toDate(p.hire_date), fund: p.fund || "", ethnicity: p.ethnicity || "",
      annual_note: p.annual_note || "", emergency_contact: p.emergency_contact || "",
      ziniao_terminal_code: p.ziniao_terminal_code || "", ziniao_accounts: p.ziniao_accounts || "",
      feishu_open_id: p.feishu_open_id || "",
    });
  };

  // 从紫鸟花名册多维表「填写人」同步飞书 ID 并回填
  const syncFeishuIds = async () => {
    if (syncingFeishu) return;
    setSyncingFeishu(true);
    try {
      const res: any = await oaApi.staffSyncFeishuId({ user_id_type: "open_id", dry_run: false });
      const d = res?.data?.data || {};
      setFeishuReport(d);
      message.success(res?.data?.message || "飞书 ID 同步完成");
      load();
    } catch (e: any) {
      message.error(e?.response?.data?.detail || e?.message || "飞书 ID 同步失败");
    } finally {
      setSyncingFeishu(false);
    }
  };

  // 保存档案修改
  const saveProfile = async () => {
    if (savingProfile) return;
    let v: any;
    try {
      v = await profForm.validateFields();
    } catch {
      return;
    }
    setSavingProfile(true);
    try {
      await oaApi.staffProfileUpdate({
        username: viewing?.username || "", nickname: v.nickname || viewing?.nickname || "",
        ...v,
        birthday: v.birthday ? v.birthday.format("YYYY-MM-DD") : "",
        hire_date: v.hire_date ? v.hire_date.format("YYYY-MM-DD") : "",
      });
      message.success("档案已保存");
      setViewing(null);
      load();
    } catch (e: any) {
      message.error(e?.response?.data?.detail || "保存失败");
    } finally {
      setSavingProfile(false);
    }
  };

  // 普通用户：仅看到自己
  const selfUser = useMemo(
    () => ({
      id: (user as any)?.id,
      username: user?.username,
      nickname: user?.nickname,
      email: (user as any)?.email,
      role: (user as any)?.role,
      department_names: (user as any)?.department_names,
      // /auth/me 不返回 status 字段，能登录即视为在职
      status: (user as any)?.status || "active",
    }),
    [user],
  );

  // 管理员按角色分类（role_id → roles 表中文名），无角色归入「未分配角色」
  const groups = useMemo(() => {
    const map = new Map<string, any[]>();
    for (const u of users) {
      const roleName = (u.role_id != null && roleNameMap[u.role_id]) || String(u.role_name || "").trim() || String(u.role || "").trim() || "未分配角色";
      if (!map.has(roleName)) map.set(roleName, []);
      map.get(roleName)!.push(u);
    }
    // 「管理员」「主管」固定置顶，其余按中文名排序
    const topOrder = ["管理员", "运营-主管"];
    return Array.from(map.entries()).sort((a, b) => {
      const ia = topOrder.indexOf(a[0]);
      const ib = topOrder.indexOf(b[0]);
      if (ia >= 0 || ib >= 0) return (ia < 0 ? 99 : ia) - (ib < 0 ? 99 : ib);
      return a[0].localeCompare(b[0], "zh-CN");
    });
  }, [users, roleNameMap]);

  // 员工档案详细信息弹窗内容（档案字段 + 系统字段）
  const renderProfileDetail = (v: any) => {
    const p = v?.profile || {};
    const rows: [string, any][] = [
      ["职务", p.title || "—"],
      ["姓名", v?.nickname || "—"],
      ["电话", p.phone || "—"],
      ["身份证号", p.id_number || "—"],
      ["生日", p.birthday || "—"],
      ["身份证地址", p.id_address || "—"],
      ["居住地址", p.living_address || "—"],
      ["银行卡号", p.bank_card || "—"],
      ["银行名称", p.bank_name || "—"],
      ["开户行名称", p.bank_branch || "—"],
      ["入职时间", p.hire_date || "—"],
      ["公积金", p.fund || "—"],
      ["民族", p.ethnicity || "—"],
      ["年假备注", p.annual_note || "—"],
      ["紧急联系人", p.emergency_contact || "—"],
      ["紫鸟终端码", p.ziniao_terminal_code || "—"],
      ["经常登录的紫鸟账号", p.ziniao_accounts || "—"],
      ["飞书ID", p.feishu_open_id ? <Text code style={{ fontSize: 12 }}>{p.feishu_open_id}</Text> : "—"],
      ["邮箱", v?.email || "—"],
      ["部门", v?.department_names || "未分配"],
      ["系统账号", v?.username || "未关联"],
    ];
    return (
      <Descriptions column={1} size="small" bordered>
        {rows.map(([k, val]) => (
          <Descriptions.Item key={k} label={k}>{val}</Descriptions.Item>
        ))}
      </Descriptions>
    );
  };

  const renderUserRow = (u: any) => {
    const p = profiles[u.username] || profiles[u.nickname] || {};
    return (
    <div
      key={`${u.id}-${u.username}`}
      style={{
        display: "flex",
        alignItems: "center",
        gap: 12,
        padding: "8px 12px",
        borderRadius: 8,
        cursor: "default",
      }}
      className="oa-staff-row"
    >
      <Avatar size={28} style={{ background: "#3370ff", fontSize: 13 }}>
        {(u.nickname || u.username || "?").slice(0, 1)}
      </Avatar>
      {p.title ? <Tag color="geekblue">{p.title}</Tag> : <Tag>未设职务</Tag>}
      <Text strong>{u.nickname || u.username}</Text>
      <Text type="secondary" style={{ fontSize: 12 }}>{u.department_names || "未分配部门"}</Text>
      {u.status === "active" ? <Tag color="green">在职</Tag> : <Tag color="red">已离职</Tag>}
      {(p.ziniao_terminal_code || p.ziniao_accounts) && (
        <Tooltip
          title={
            <div style={{ fontSize: 12 }}>
              <div>紫鸟终端码：{p.ziniao_terminal_code || "—"}</div>
              <div>经常登录的紫鸟账号：{p.ziniao_accounts || "—"}</div>
            </div>
          }
        >
          <span style={{ display: "inline-flex", alignItems: "center", gap: 6 }}>
            {p.ziniao_terminal_code && (
              <Tag color="cyan" style={{ margin: 0 }}>
                紫鸟终端 {String(p.ziniao_terminal_code).slice(0, 8)}…
              </Tag>
            )}
            {p.ziniao_accounts && (
              <Tag color="purple" style={{ margin: 0 }}>
                紫鸟账号 {String(p.ziniao_accounts).split("、").filter(Boolean).length} 个
              </Tag>
            )}
          </span>
        </Tooltip>
      )}
      <div style={{ flex: 1 }} />
      {isAdmin && u.status === "active" && (
        <Button size="small" danger style={{ marginRight: 6 }} onClick={() => setOffTarget(u)}>
          离职选项
        </Button>
      )}
      <Button size="small" onClick={() => openProfile({ ...u, profile: p })}>查看</Button>
    </div>
    );
  };

  if (!isAdmin) {
    return (
      <div style={{ maxWidth: 720 }}>
        <Text type="secondary" style={{ display: "block", marginBottom: 12 }}>
          花名册板块：普通用户仅可查看本人信息，管理员可查看并维护公司全员。
        </Text>
        <Card size="small" title="我的信息">
          {renderUserRow(selfUser)}
        </Card>
        <Modal
          title="个人信息"
          open={!!viewing}
          footer={null}
          onCancel={() => setViewing(null)}
        >
          {renderProfileDetail(viewing)}
        </Modal>
      </div>
    );
  }

  return (
    <Spin spinning={loading}>
      <div style={{ marginBottom: 12, display: "flex", alignItems: "center", gap: 8 }}>
        <Users size={16} color="#3370ff" />
        <Text strong>公司全员（{users.length} 人）</Text>
        <Text type="secondary" style={{ fontSize: 12 }}>按角色分类（roles 表），行内显示部门，数据来自系统组织管理</Text>
        <div style={{ flex: 1 }} />
        <Popconfirm
          title="同步飞书 ID"
          description="从紫鸟花名册多维表读取「填写人」的飞书 ID，并按姓名回填到花名册，是否继续？"
          okText="同步"
          cancelText="取消"
          onConfirm={syncFeishuIds}
        >
          <Button
            size="small"
            icon={<RefreshCw size={13} />}
            loading={syncingFeishu}
            style={{ marginRight: 8 }}
          >
            同步飞书ID
          </Button>
        </Popconfirm>
        <Button
          size="small"
          icon={<Download size={13} />}
          style={{ marginRight: 8 }}
          onClick={async () => {
            try {
              const r: any = await oaApi.staffExport();
              const url = URL.createObjectURL(new Blob([r.data], {
                type: "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
              }));
              const a = document.createElement("a");
              a.href = url;
              a.download = `员工信息表_${dayjs().format("YYYYMMDD")}.xlsx`;
              a.click();
              URL.revokeObjectURL(url);
            } catch {
              message.error("导出失败");
            }
          }}
        >
          导出员工信息表
        </Button>
        <Upload
          accept=".xlsx,.xls"
          showUploadList={false}
          customRequest={async (opts: any) => {
            try {
              const r: any = await oaApi.staffImport(opts.file as File);
              const d = r?.data?.data || {};
              message.success(`已导入 ${d.imported || 0} 条员工档案`, 4);
              const unk: string[] = d.unmatched || [];
              if (unk.length) message.warning(`未关联系统账号：${unk.join("、")}`, 6);
              opts.onSuccess?.({}, opts.file);
              load();
            } catch (e: any) {
              message.error(e?.response?.data?.detail || "导入失败");
              opts.onError?.(e, opts.file);
            }
          }}
        >
          <Button size="small" icon={<UploadIcon size={13} />}>导入员工信息表</Button>
        </Upload>
      </div>
      {/* 离职确认弹窗 */}
      <Modal
        open={!!offTarget}
        title="离职确认"
        onOk={confirmOffboard}
        confirmLoading={offConfirming}
        onCancel={() => setOffTarget(null)}
        okText="确认离职"
        okButtonProps={{ danger: true }}
        cancelText="取消"
      >
        <Text>
          该员工是否依旧离职？确认后 <b>{offTarget?.nickname || offTarget?.username}</b> 的系统账号将被停用，
          并自动通知<b>财务部</b>与<b>人事部</b>处理交接与结算事宜。
        </Text>
      </Modal>
      {/* 飞书 ID 同步结果弹窗 */}
      <Modal
        open={!!feishuReport}
        title="飞书 ID 同步结果"
        width={840}
        footer={null}
        onCancel={() => setFeishuReport(null)}
      >
        {feishuReport && (
          <div>
            <Space size={8} wrap style={{ marginBottom: 12 }}>
              <Tag color="blue">多维表填写人 {feishuReport.total_persons ?? 0} 人</Tag>
              <Tag color="geekblue">匹配花名册 {feishuReport.matched_persons ?? 0} 人</Tag>
              <Tag color="green">更新档案 {feishuReport.updated_rows ?? 0} 条</Tag>
              <Tag>已一致 {feishuReport.unchanged_rows ?? 0} 条</Tag>
            </Space>
            {(feishuReport.unmatched || []).length ? (
              <Alert
                type="warning"
                showIcon
                style={{ marginBottom: 12 }}
                message={`${feishuReport.unmatched.length} 人未匹配到花名册档案`}
                description={(feishuReport.unmatched || []).map((x: any) => x.name).join("、")}
              />
            ) : (
              <Alert type="success" showIcon style={{ marginBottom: 12 }} message="全部填写人均已匹配并回填" />
            )}
            <Table
              size="small"
              rowKey={(r: any, i) => `${r.profile_id || "x"}-${i}`}
              pagination={false}
              scroll={{ y: 320 }}
              dataSource={feishuReport.details || []}
              columns={[
                { title: "姓名", dataIndex: "name", width: 90 },
                { title: "系统账号", dataIndex: "username", width: 110, render: (v: string) => v || "—" },
                { title: "档案ID", dataIndex: "profile_id", width: 70 },
                {
                  title: "结果", dataIndex: "changed", width: 70,
                  render: (v: boolean) => v ? <Tag color="green">更新</Tag> : <Tag>一致</Tag>,
                },
                {
                  title: "原飞书ID", dataIndex: "old_value",
                  render: (v: string) => v ? <Text code style={{ fontSize: 11 }}>{v}</Text> : "—",
                },
                {
                  title: "同步飞书ID", dataIndex: "new_value",
                  render: (v: string) => v ? <Text code style={{ fontSize: 11 }}>{v}</Text> : "—",
                },
              ]}
            />
          </div>
        )}
      </Modal>
      {users.length === 0 ? (
        <Empty description="暂无人员数据" />
      ) : (
        <Collapse
          defaultActiveKey={groups.map(([dep]) => dep)}
          items={groups.map(([dep, list]) => ({
            key: dep,
            label: (
              <Space>
                <Text strong>{dep}</Text>
                <Tag>{list.length} 人</Tag>
              </Space>
            ),
            children: (
              <div style={{ paddingLeft: 20, display: "flex", flexDirection: "column", gap: 4 }}>
                {list.map(renderUserRow)}
              </div>
            ),
          }))}
        />
      )}
      <Modal
        title={`花名册 - ${viewing?.nickname || viewing?.username || ""}`}
        open={!!viewing}
        width={860}
        onOk={saveProfile}
        confirmLoading={savingProfile}
        okText="保存"
        cancelText="取消"
        onCancel={() => setViewing(null)}
      >
        <Form form={profForm} layout="vertical">
          <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", columnGap: 16 }}>
            <Form.Item name="nickname" label="姓名" rules={[{ required: true, message: "请输入姓名" }]}>
              <Input placeholder="姓名" />
            </Form.Item>
            <Form.Item name="title" label="职务">
              <Input placeholder="如：运营专员" />
            </Form.Item>
            <Form.Item name="phone" label="电话">
              <Input placeholder="手机号" />
            </Form.Item>
            <Form.Item name="birthday" label="生日">
              <DatePicker style={{ width: "100%" }} placeholder="选择生日" />
            </Form.Item>
            <Form.Item name="id_number" label="身份证号">
              <Input placeholder="身份证号" />
            </Form.Item>
            <Form.Item name="ethnicity" label="民族">
              <Input placeholder="民族" />
            </Form.Item>
            <Form.Item name="id_address" label="身份证地址" >
              <Input placeholder="身份证地址" />
            </Form.Item>
            <Form.Item name="living_address" label="居住地址">
              <Input placeholder="居住地址" />
            </Form.Item>
            <Form.Item name="bank_card" label="银行卡号">
              <Input placeholder="银行卡号" />
            </Form.Item>
            <Form.Item name="bank_name" label="银行名称">
              <Input placeholder="如：工商银行" />
            </Form.Item>
            <Form.Item name="bank_branch" label="开户行名称">
              <Input placeholder="如：北京分行营业部" />
            </Form.Item>
            <Form.Item name="hire_date" label="入职时间">
              <DatePicker style={{ width: "100%" }} placeholder="选择入职日期" />
            </Form.Item>
            <Form.Item name="fund" label="公积金">
              <Input placeholder="如：12%" />
            </Form.Item>
            <Form.Item name="annual_note" label="年假">
              <Input placeholder="如：5 天" />
            </Form.Item>
            <Form.Item name="emergency_contact" label="紧急联系人" >
              <Input placeholder="姓名 + 电话" />
            </Form.Item>
            <Form.Item name="ziniao_terminal_code" label="紫鸟终端码">
              <Input placeholder="紫鸟终端码（多个用顿号分隔）" />
            </Form.Item>
            <Form.Item name="ziniao_accounts" label="经常登录的紫鸟账号">
              <Input.TextArea rows={2} placeholder="经常登录的紫鸟账号（多个用顿号分隔）" />
            </Form.Item>
            <Form.Item name="feishu_open_id" label="飞书ID（由紫鸟多维表「填写人」自动同步，也可手动修正）">
              <Input placeholder="ou_ 开头的飞书 Open ID" />
            </Form.Item>
          </div>
          <Descriptions column={2} size="small" bordered style={{ marginTop: 4 }}>
            <Descriptions.Item label="部门">{viewing?.department_names || "未分配"}</Descriptions.Item>
            <Descriptions.Item label="系统账号">{viewing?.username || "未关联"}</Descriptions.Item>
            <Descriptions.Item label="邮箱">{viewing?.email || "—"}</Descriptions.Item>
            <Descriptions.Item label="在职状态">
              {viewing?.status === "active" ? <Tag color="green">在职</Tag> : <Tag color="red">已离职</Tag>}
            </Descriptions.Item>
          </Descriptions>
        </Form>
      </Modal>
    </Spin>
  );
}

// ==================== 人事管理：个人中心 ====================

function PersonalCenterModule() {
  const { user } = useAuth();
  const [bindings, setBindings] = useState<any[]>([]);
  const [bindForm] = Form.useForm();
  const [quota, setQuota] = useState<any>(null);
  const [profile, setProfile] = useState<any>(null);
  const [myResumeUrl, setMyResumeUrl] = useState<string | null>(null);
  const [resumeView, setResumeView] = useState<{ url: string | null }>({ url: null });
  const [quotaEditing, setQuotaEditing] = useState<number | null>(null);
  const [savingQuota, setSavingQuota] = useState(false);
  const isAdmin = isAdminRole((user as any)?.role);

  const load = useCallback(async () => {
    try {
      const res = await oaApi.listSmsBindings();
      const list = pickList(res);
      setBindings(list.filter((b) => !user?.username || !b.username || b.username === user.username));
    } catch {
      setBindings([]);
    }
    // 员工档案详细信息（员工信息表导入）
    oaApi.myStaffProfile()
      .then((r: any) => setProfile(r?.data?.data || null))
      .catch(() => setProfile(null));
    // 我的简历（招聘候选人档案按姓名匹配，入职后可查看下载）
    oaApi.myResume()
      .then((r: any) => setMyResumeUrl(r?.data?.data?.resume_url || null))
      .catch(() => setMyResumeUrl(null));
    // 年假额度（以个人中心为准）
    try {
      const r: any = await oaApi.getLeaveQuota();
      setQuota(r?.data?.data || null);
      setQuotaEditing(r?.data?.data?.annual_days ?? null);
    } catch {
      /* 忽略 */
    }
  }, [user?.username]);

  useEffect(() => { load(); }, [load]);

  const saveQuota = async () => {
    if (quotaEditing == null || !user?.username) return;
    setSavingQuota(true);
    try {
      await oaApi.setLeaveQuota({ username: user.username, annual_days: Number(quotaEditing) });
      message.success("年假额度已更新");
      load();
    } finally {
      setSavingQuota(false);
    }
  };

  return (
    <div style={{ maxWidth: 760 }}>
      <Card size="small" title="基本信息" style={{ marginBottom: 16 }}>
        <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(220px, 1fr))", gap: 12 }}>
          <div><Text type="secondary">用户名：</Text><Text strong>{user?.username || "—"}</Text></div>
          <div><Text type="secondary">昵称：</Text><Text strong>{user?.nickname || "—"}</Text></div>
          <div><Text type="secondary">邮箱：</Text><Text strong>{(user as any)?.email || "—"}</Text></div>
          <div><Text type="secondary">角色：</Text>{(user as any)?.role ? <Tag color="blue">{(user as any).role}</Tag> : <Tag>普通成员</Tag>}</div>
        </div>
      </Card>

      <Card size="small" title="我的简历" style={{ marginBottom: 16 }}>
        {myResumeUrl ? (
          <Space size={12}>
            <Text type="secondary">招聘时上传的简历附件：</Text>
            <Button size="small" type="primary" onClick={() => setResumeView({ url: myResumeUrl })}>在线查看</Button>
            <a href={myResumeUrl} download target="_blank" rel="noreferrer">
              <Button size="small">下载附件</Button>
            </a>
          </Space>
        ) : (
          <Text type="secondary">暂无简历记录（如已入职但未关联，请联系 HR 在招聘候选中补传简历）</Text>
        )}
        <ResumeModal url={resumeView.url} onClose={() => setResumeView({ url: null })} />
      </Card>

      <Card size="small" title="详细信息" style={{ marginBottom: 16 }}>
        {profile ? (
          <Descriptions column={1} size="small" bordered>
            <Descriptions.Item label="职务">{profile.title || "—"}</Descriptions.Item>
            <Descriptions.Item label="姓名">{profile.nickname || "—"}</Descriptions.Item>
            <Descriptions.Item label="电话">{profile.phone || "—"}</Descriptions.Item>
            <Descriptions.Item label="身份证号">{profile.id_number || "—"}</Descriptions.Item>
            <Descriptions.Item label="生日">{profile.birthday || "—"}</Descriptions.Item>
            <Descriptions.Item label="身份证地址">{profile.id_address || "—"}</Descriptions.Item>
            <Descriptions.Item label="居住地址">{profile.living_address || "—"}</Descriptions.Item>
            <Descriptions.Item label="银行卡号">{profile.bank_card || "—"}</Descriptions.Item>
            <Descriptions.Item label="银行名称">{profile.bank_name || "—"}</Descriptions.Item>
            <Descriptions.Item label="开户行名称">{profile.bank_branch || "—"}</Descriptions.Item>
            <Descriptions.Item label="入职时间">{profile.hire_date || "—"}</Descriptions.Item>
            <Descriptions.Item label="公积金">{profile.fund || "—"}</Descriptions.Item>
            <Descriptions.Item label="民族">{profile.ethnicity || "—"}</Descriptions.Item>
            <Descriptions.Item label="年假备注">{profile.annual_note || "—"}</Descriptions.Item>
            <Descriptions.Item label="紧急联系人">{profile.emergency_contact || "—"}</Descriptions.Item>
            <Descriptions.Item label="紫鸟终端码">{profile.ziniao_terminal_code || "—"}</Descriptions.Item>
            <Descriptions.Item label="经常登录的紫鸟账号">{profile.ziniao_accounts || "—"}</Descriptions.Item>
            <Descriptions.Item label="飞书ID">{profile.feishu_open_id ? <Text code style={{ fontSize: 12 }}>{profile.feishu_open_id}</Text> : "—"}</Descriptions.Item>
          </Descriptions>
        ) : (
          <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="暂无档案信息（管理员可在人事管理导入员工信息表）" />
        )}
      </Card>

      <Card size="small" title="年假额度" style={{ marginBottom: 16 }}>
        {quota ? (
          <div>
            <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(140px, 1fr))", gap: 12, marginBottom: quotaEditing != null && isAdmin ? 12 : 0 }}>
              <div><Text type="secondary">本年度：</Text><Text strong>{quota.year}</Text></div>
              <div><Text type="secondary">年假总额度：</Text><Text strong style={{ color: "#3370ff" }}>{quota.annual_days} 天</Text></div>
              <div><Text type="secondary">已休：</Text><Text strong>{quota.used_days} 天</Text></div>
              <div><Text type="secondary">剩余：</Text><Text strong style={{ color: quota.remaining_days > 0 ? "#52c41a" : "#ff4d4f" }}>{quota.remaining_days} 天</Text></div>
            </div>
            {isAdmin && (
              <Space size={8}>
                <Text type="secondary" style={{ fontSize: 12 }}>设置年假额度（天）：</Text>
                <InputNumber size="small" min={0} step={0.5} value={quotaEditing ?? undefined} onChange={(v) => setQuotaEditing(v)} />
                <Button size="small" type="primary" loading={savingQuota} onClick={saveQuota}>保存</Button>
                <Text type="secondary" style={{ fontSize: 12 }}>年假请假按小时扣减（8小时 = 1天）</Text>
              </Space>
            )}
          </div>
        ) : (
          <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="暂无年假额度数据" />
        )}
      </Card>

      <Card size="small" title="验证码手机号绑定" style={{ marginBottom: 16 }}>
        <Text type="secondary" style={{ display: "block", marginBottom: 12 }}>
          绑定手机号后，安卓机短信转发（SmsForwarder）推送的验证码才会关联到你的账号。
        </Text>
        <Form
          form={bindForm}
          layout="inline"
          style={{ marginBottom: 12 }}
          onFinish={async (v) => {
            await oaApi.bindPhone(v);
            message.success("绑定成功");
            bindForm.resetFields();
            load();
          }}
        >
          <Form.Item name="phone" rules={[{ required: true, message: "请输入手机号" }, { pattern: /^\d{11}$/, message: "请输入11位手机号" }]}>
            <Input placeholder="手机号" style={{ width: 160 }} />
          </Form.Item>
          <Form.Item>
            <Button type="primary" htmlType="submit">绑定</Button>
          </Form.Item>
        </Form>
        {bindings.length === 0 ? (
          <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="暂无绑定" />
        ) : (
          <Table
            rowKey="id"
            size="small"
            dataSource={bindings}
            pagination={false}
            columns={[
              { title: "手机号", dataIndex: "phone" },
              { title: "绑定人", dataIndex: "username", render: (v) => v || user?.username || "—" },
              {
                title: "操作",
                width: 80,
                render: (_, record) => (
                  <Popconfirm title="确认解绑？" onConfirm={async () => { await oaApi.unbindPhone(record.id); message.success("已解绑"); load(); }}>
                    <Button size="small" danger>解绑</Button>
                  </Popconfirm>
                ),
              },
            ]}
          />
        )}
      </Card>
    </div>
  );
}

// ==================== 通用清单（数据库分类的其他板块） ====================

// ==================== 加班申请 ====================

function OvertimeModule() {
  const [form] = Form.useForm();
  const [mine, setMine] = useState<any[]>([]);
  const [all, setAll] = useState<any[]>([]);
  const [submitting, setSubmitting] = useState(false);
  const [reviewingId, setReviewingId] = useState<number | null>(null);
  const { user } = useAuth();
  const isAdmin = isAdminRole(user?.role);

  const load = useCallback(async () => {
    try { const r: any = await oaApi.listOvertimes("mine"); setMine(r?.data?.data || []); } catch { setMine([]); }
    if (isAdmin) {
      try { const r: any = await oaApi.listOvertimes("all"); setAll(r?.data?.data || []); } catch { setAll([]); }
    }
  }, [isAdmin]);
  useEffect(() => { load(); }, [load]);

  const submit = async () => {
    if (submitting) return;
    let v: any;
    try {
      v = await form.validateFields();
    } catch {
      return;
    }
    setSubmitting(true);
    try {
      await oaApi.createOvertime({ ...v });
      message.success("加班申请已提交");
      form.resetFields();
      load();
    } catch (e: any) {
      message.error(e?.response?.data?.detail || "提交失败，请稍后重试");
    } finally {
      setSubmitting(false);
    }
  };

  const review = async (id: number, status: "已通过" | "已驳回") => {
    if (reviewingId !== null) return;
    let note = "";
    if (status === "已驳回") note = window.prompt("请输入驳回原因（可选）") || "";
    setReviewingId(id);
    try {
      await oaApi.reviewOvertime(id, { status, approve_note: note });
      message.success(status === "已通过" ? "已通过" : "已驳回");
      load();
    } catch (e: any) {
      message.error(e?.response?.data?.detail || "审批失败");
    } finally {
      setReviewingId(null);
    }
  };

  return (
    <div style={{ display: "grid", gap: 16 }}>
      <Card size="small" title="申请加班">
        <Form form={form} layout="vertical" style={{ maxWidth: 520 }}>
          <Form.Item name="start_at" label="开始时间" rules={[{ required: true, message: "请选择开始时间" }]}>
            <DatePicker showTime format="YYYY-MM-DD HH:mm" style={{ width: "100%" }} />
          </Form.Item>
          <Form.Item name="end_at" label="结束时间" rules={[{ required: true, message: "请选择结束时间" }]}>
            <DatePicker showTime format="YYYY-MM-DD HH:mm" style={{ width: "100%" }} />
          </Form.Item>
          <Form.Item name="duration" label="时长（小时）" rules={[{ required: true, message: "请填写时长" }]}>
            <InputNumber min={0.5} step={0.5} style={{ width: "100%" }} />
          </Form.Item>
          <Form.Item name="reason" label="加班事由" rules={[{ required: true, message: "请填写事由" }]}>
            <TextArea rows={3} placeholder="请填写加班原因" />
          </Form.Item>
          <Button type="primary" loading={submitting} onClick={submit}>提交申请</Button>
        </Form>
      </Card>
      <Card size="small" title="我的加班记录">
        <Table
          size="small"
          rowKey="id"
          dataSource={mine}
          pagination={{ pageSize: 8 }}
          columns={[
            { title: "开始", dataIndex: "start_at", width: 150 },
            { title: "结束", dataIndex: "end_at", width: 150 },
            { title: "时长(h)", dataIndex: "duration", width: 80 },
            { title: "事由", dataIndex: "reason", ellipsis: true },
            { title: "状态", dataIndex: "status", width: 90, render: (s: string) => statusTag(s) },
            { title: "备注", dataIndex: "approve_note", ellipsis: true },
          ]}
        />
      </Card>
      {isAdmin && (
        <Card size="small" title="全部加班申请（管理员）">
          <Table
            size="small"
            rowKey="id"
            dataSource={all}
            pagination={{ pageSize: 8 }}
            columns={[
              { title: "申请人", dataIndex: "username", width: 100 },
              { title: "开始", dataIndex: "start_at", width: 150 },
              { title: "结束", dataIndex: "end_at", width: 150 },
              { title: "时长(h)", dataIndex: "duration", width: 80 },
              { title: "事由", dataIndex: "reason", ellipsis: true },
              { title: "状态", dataIndex: "status", width: 90, render: (s: string) => statusTag(s) },
              {
                title: "操作", width: 130,
                render: (_: any, it: any) => it.status === "待审批" ? (
                  <Space size={4}>
                    <Button size="small" type="primary" loading={reviewingId === it.id} disabled={reviewingId !== null && reviewingId !== it.id} onClick={() => review(it.id, "已通过")}>通过</Button>
                    <Button size="small" danger disabled={reviewingId !== null} onClick={() => review(it.id, "已驳回")}>驳回</Button>
                  </Space>
                ) : <Text type="secondary" style={{ fontSize: 12 }}>{it.approve_note || "—"}</Text>,
              },
            ]}
          />
        </Card>
      )}
    </div>
  );
}

// ==================== 报销申请 ====================

/** 下载报销费用明细为 CSV（含申请人/类型/合计头部 + 逐条明细） */
function downloadReimbCsv(r: any) {
  const rows: (string | number)[][] = [
    ["申请人", r.username || "—"],
    ["报销类型", r.type || "—"],
    ["合计金额（元）", Number(r.total || 0).toFixed(2)],
    ["报销事由", r.reason || "—"],
    ["状态", r.status || "—"],
    [],
    ["日期", "内容", "金额（元）"],
  ];
  const details = Array.isArray(r.details) ? r.details : [];
  details.forEach((d: any) => rows.push([d.date || "—", String(d.content || d.name || "—"), Number(d.amount || 0).toFixed(2)]));
  const csv = "\uFEFF" + rows.map((line) => line.map((c) => `"${String(c).replace(/"/g, '""')}"`).join(",")).join("\r\n");
  const blob = new Blob([csv], { type: "text/csv;charset=utf-8" });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = `${r.created_at ? dayjs(r.created_at).format("YYYYMMDD") : dayjs().format("YYYYMMDD")}_${r.type || "报销"}_${r.nickname || r.username || "未知"}.csv`;
  a.click();
  URL.revokeObjectURL(url);
  message.success("明细已下载（CSV，可直接用 Excel 打开）");
}

/** 报销费用明细展开展示（含下午茶推送的账目明细；社保公积金报销按缴纳情况页面同款表格展示） */
function ReimbDetails({ details, detailTable }: { details?: any; detailTable?: any }) {
  if (detailTable?.kind === "social_security" && Array.isArray(detailTable.rows) && detailTable.rows.length > 0) {
    return (
      <div style={{ marginTop: 4 }}>
        {detailTable.month && (
          <div style={{ fontSize: 12, color: "#8c8c8c", marginBottom: 6 }}>
            缴纳月份：{detailTable.month}（共 {detailTable.rows.length} 人）
          </div>
        )}
        <Table
          rowKey="username"
          size="small"
          dataSource={detailTable.rows}
          pagination={{ pageSize: 10, showSizeChanger: true, pageSizeOptions: [10, 20, 50, 100], showTotal: (t) => `共 ${t} 人` }}
          scroll={{ x: 1050 }}
          columns={[
            { title: "姓名", dataIndex: "name", width: 90, fixed: "left", render: (v) => <Text strong>{v}</Text> },
            { title: "部门", dataIndex: "department", width: 110, ellipsis: true, render: (v) => v || "未分配" },
            { title: "缴纳单位", dataIndex: "company", width: 120, ellipsis: true, render: (v) => v || "—" },
            { title: "社保档位（深圳）", dataIndex: "social_tier", width: 120, render: (v) => v || "—" },
            {
              title: "社保（单位 / 个人 / 合计）",
              children: [
                { title: "单位", dataIndex: "social_unit_amount", width: 95, render: (v: any) => Number(v || 0).toFixed(2) },
                { title: "个人", dataIndex: "social_person_amount", width: 95, render: (v: any) => Number(v || 0).toFixed(2) },
                {
                  title: "合计（自动）",
                  key: "social_sum",
                  width: 100,
                  render: (_: any, r: any) => {
                    const sum = (Number(r.social_unit_amount) || 0) + (Number(r.social_person_amount) || 0);
                    return sum > 0 ? <Text strong>{sum.toFixed(2)}</Text> : <Text type="secondary">—</Text>;
                  },
                },
              ],
            },
            { title: "社保状态", dataIndex: "social_status", width: 90, render: (v: any) => payStatusTag(v) },
            {
              title: "公积金（单位 / 个人 / 合计）",
              children: [
                { title: "单位", dataIndex: "fund_unit_amount", width: 95, render: (v: any) => Number(v || 0).toFixed(2) },
                { title: "个人", dataIndex: "fund_person_amount", width: 95, render: (v: any) => Number(v || 0).toFixed(2) },
                {
                  title: "合计（自动）",
                  key: "fund_sum",
                  width: 100,
                  render: (_: any, r: any) => {
                    const sum = (Number(r.fund_unit_amount) || 0) + (Number(r.fund_person_amount) || 0);
                    return sum > 0 ? <Text strong>{sum.toFixed(2)}</Text> : <Text type="secondary">—</Text>;
                  },
                },
              ],
            },
            { title: "公积金状态", dataIndex: "fund_status", width: 90, render: (v: any) => payStatusTag(v) },
            { title: "备注", dataIndex: "note", width: 120, ellipsis: true, render: (v: any) => v || "—" },
          ]}
        />
      </div>
    );
  }
  if (!Array.isArray(details) || details.length === 0) return null;
  return (
    <div style={{ fontSize: 12, lineHeight: 1.9 }}>
      {details.map((d: any, i: number) => (
        <div key={i}>
          <Text type="secondary">{d.date || "—"}｜</Text>
          {d.content || d.name || "—"}
          <Text strong style={{ marginLeft: 8, color: "#fa541c" }}>¥{Number(d.amount || 0).toFixed(2)}</Text>
        </div>
      ))}
    </div>
  );
}

function ReimbursementModule() {
  const [form] = Form.useForm();
  const [mine, setMine] = useState<any[]>([]);
  const [all, setAll] = useState<any[]>([]);
  const [editItem, setEditItem] = useState<any>(null);
  const [viewItem, setViewItem] = useState<any>(null);
  const [submitting, setSubmitting] = useState(false);
  const [reviewingId, setReviewingId] = useState<number | null>(null);
  const [editSaving, setEditSaving] = useState(false);
  const { user } = useAuth();
  const isAdmin = isAdminRole(user?.role);

  const load = useCallback(async () => {
    try { const r: any = await oaApi.listReimbursements("mine"); setMine(r?.data?.data || []); } catch { setMine([]); }
    if (isAdmin) {
      try { const r: any = await oaApi.listReimbursements("all"); setAll(r?.data?.data || []); } catch { setAll([]); }
    }
  }, [isAdmin]);
  useEffect(() => { load(); }, [load]);

  const submit = async () => {
    if (submitting) return;
    let v: any;
    try {
      v = await form.validateFields();
    } catch {
      return;
    }
    const details = (v.details || []).filter((d: any) => d && d.content)
      .map((d: any) => ({ ...d, date: d.date ? dayjs(d.date).format("YYYY-MM-DD") : "" }));
    const total = details.reduce((s: number, d: any) => s + Number(d.amount || 0), 0);
    setSubmitting(true);
    try {
      await oaApi.createReimbursement({ ...v, details, total });
      message.success("报销申请已提交");
      form.resetFields();
      load();
    } catch (e: any) {
      message.error(e?.response?.data?.detail || "提交失败，请稍后重试");
    } finally {
      setSubmitting(false);
    }
  };

  const review = async (id: number, status: "已通过" | "已驳回") => {
    if (reviewingId !== null) return;
    let note = "";
    if (status === "已驳回") note = window.prompt("请输入驳回原因（可选）") || "";
    setReviewingId(id);
    try {
      await oaApi.reviewReimbursement(id, { status, approve_note: note });
      message.success(status === "已通过" ? "已通过" : "已驳回");
      load();
    } catch (e: any) {
      message.error(e?.response?.data?.detail || "审批失败");
    } finally {
      setReviewingId(null);
    }
  };

  return (
    <div style={{ display: "grid", gap: 16 }}>
      <Card size="small" title="发起报销">
        <Form form={form} layout="vertical" style={{ maxWidth: 640 }}>
          <Form.Item name="type" label="报销类型" rules={[{ required: true, message: "请选择类型" }]}>
            <Select options={["差旅报销", "办公用品", "招待费", "交通费", "其他"].map((t) => ({ value: t, label: t }))} placeholder="选择报销类型" />
          </Form.Item>
          <Form.Item name="details" label="费用明细" rules={[{ required: true, message: "请添加至少一条明细" }]}>
            <Form.List name="details">
              {(fields, { add, remove }) => (
                <div style={{ display: "grid", gap: 8 }}>
                  {fields.map((f) => (
                    <Space key={f.key} align="baseline" style={{ display: "flex" }}>
                      <Form.Item name={[f.name, "content"]} noStyle rules={[{ required: true, message: "必填" }]}>
                        <Input placeholder="费用名目" style={{ width: 160 }} />
                      </Form.Item>
                      <Form.Item name={[f.name, "date"]} noStyle rules={[{ required: true, message: "必填" }]}>
                        <DatePicker style={{ width: 130 }} />
                      </Form.Item>
                      <Form.Item name={[f.name, "amount"]} noStyle rules={[{ required: true, message: "必填" }]}>
                        <InputNumber min={0} placeholder="金额" style={{ width: 100 }} />
                      </Form.Item>
                      <Button size="small" type="text" danger onClick={() => remove(f.name)} icon={<Trash2 size={14} />} />
                    </Space>
                  ))}
                  <Button size="small" type="dashed" onClick={() => add()} icon={<Plus size={14} />} style={{ width: 120 }}>添加明细</Button>
                </div>
              )}
            </Form.List>
          </Form.Item>
          <Form.Item name="reason" label="报销事由" rules={[{ required: true, message: "请填写事由" }]}>
            <TextArea rows={3} placeholder="请填写报销原因" />
          </Form.Item>
          <Button type="primary" loading={submitting} onClick={submit}>提交报销申请</Button>
        </Form>
      </Card>
      <Card size="small" title="我的报销记录">
        <Table
          size="small"
          rowKey="id"
          dataSource={mine}
          pagination={{ pageSize: 8 }}
          expandable={{
            expandedRowRender: (r: any) => <ReimbDetails details={r.details} detailTable={r.detail_table} />,
            rowExpandable: (r: any) => Array.isArray(r.details) && r.details.length > 0,
          }}
          columns={[
            { title: "类型", dataIndex: "type", width: 100 },
            { title: "金额", dataIndex: "total", width: 100, render: (v: number) => `¥${v}` },
            { title: "事由", dataIndex: "reason", ellipsis: true },
            { title: "状态", dataIndex: "status", width: 90, render: (s: string) => statusTag(s) },
            { title: "备注", dataIndex: "approve_note", ellipsis: true },
            {
              title: "操作", width: 200,
              render: (_: any, it: any) => (
                <Space size={4}>
                  <Button size="small" onClick={() => setViewItem(it)}>明细</Button>
                  {Array.isArray(it.details) && it.details.length > 0 && (
                    <Button size="small" icon={<Download size={13} />} onClick={() => downloadReimbCsv(it)}>下载明细</Button>
                  )}
                  {it.status === "待审批" && <Button size="small" type="dashed" onClick={() => setEditItem(it)}>编辑</Button>}
                </Space>
              ),
            },
          ]}
        />
      </Card>
      {isAdmin && (
        <Card size="small" title="全部报销申请（管理员）">
          <Table
            size="small"
            rowKey="id"
            dataSource={all}
            pagination={{ pageSize: 8 }}
            expandable={{
              expandedRowRender: (r: any) => <ReimbDetails details={r.details} detailTable={r.detail_table} />,
              rowExpandable: (r: any) => Array.isArray(r.details) && r.details.length > 0,
            }}
            columns={[
              { title: "申请人", dataIndex: "username", width: 100 },
              { title: "类型", dataIndex: "type", width: 100 },
              { title: "金额", dataIndex: "total", width: 100, render: (v: number) => `¥${v}` },
              { title: "事由", dataIndex: "reason", ellipsis: true },
              { title: "状态", dataIndex: "status", width: 90, render: (s: string) => statusTag(s) },
              {
                title: "操作", width: 230,
                render: (_: any, it: any) => (
                  <Space size={4}>
                    <Button size="small" onClick={() => setViewItem(it)}>明细</Button>
                    {Array.isArray(it.details) && it.details.length > 0 && (
                      <Button size="small" icon={<Download size={13} />} onClick={() => downloadReimbCsv(it)}>下载明细</Button>
                    )}
                    {it.status === "待审批" && (
                      <>
                        <Button size="small" type="primary" loading={reviewingId === it.id} disabled={reviewingId !== null && reviewingId !== it.id} onClick={() => review(it.id, "已通过")}>通过</Button>
                        <Button size="small" danger disabled={reviewingId !== null} onClick={() => review(it.id, "已驳回")}>驳回</Button>
                      </>
                    )}
                  </Space>
                ),
              },
            ]}
          />
        </Card>
      )}
      <Modal
        title="编辑报销申请"
        open={!!editItem}
        confirmLoading={editSaving}
        onCancel={() => { if (!editSaving) setEditItem(null); }}
        onOk={async () => {
          if (editSaving) return;
          setEditSaving(true);
          try {
            await oaApi.updateReimbursement(editItem.id, {
              type: editItem.type, reason: editItem.reason, total: editItem.total, details: editItem.details,
            });
            message.success("已更新");
            setEditItem(null);
            load();
          } catch (e: any) {
            message.error(e?.response?.data?.detail || "保存失败");
          } finally {
            setEditSaving(false);
          }
        }}
      >
        {editItem && (
          <div style={{ display: "grid", gap: 12 }}>
            <Input value={editItem.type} onChange={(e) => setEditItem({ ...editItem, type: e.target.value })} placeholder="报销类型" />
            <TextArea value={editItem.reason} rows={3} onChange={(e) => setEditItem({ ...editItem, reason: e.target.value })} placeholder="报销事由" />
            <div>
              <Text type="secondary" style={{ fontSize: 12 }}>金额总额</Text>
              <InputNumber value={editItem.total} onChange={(v) => setEditItem({ ...editItem, total: v ?? 0 })} style={{ width: "100%", marginTop: 4 }} />
            </div>
          </div>
        )}
      </Modal>
      {/* 费用明细查看弹窗（我的/全部报销申请共用） */}
      <Modal
        title={viewItem ? `费用明细（${viewItem.username || "我"}｜${viewItem.type}｜合计 ¥${Number(viewItem.total || 0).toFixed(2)}）` : "费用明细"}
        open={!!viewItem}
        onCancel={() => setViewItem(null)}
        footer={[
          Array.isArray(viewItem?.details) && viewItem.details.length > 0 && (
            <Button key="dl" icon={<Download size={14} />} onClick={() => downloadReimbCsv(viewItem)}>下载明细</Button>
          ),
          <Button key="ok" type="primary" onClick={() => setViewItem(null)}>知道了</Button>,
        ].filter(Boolean)}
        width={viewItem?.detail_table?.kind === "social_security" ? 1120 : 620}
      >
        {viewItem && (
          <div style={{ lineHeight: 2 }}>
            <div><Text type="secondary">事由：</Text>{viewItem.reason || "—"}</div>
            <ReimbDetails details={viewItem.details} detailTable={viewItem.detail_table} />
            {viewItem.attachment_name && (
              <div style={{ marginTop: 8 }}>
                <Text type="secondary">附件：</Text>
                <a href={viewItem.attachment_url} target="_blank" rel="noreferrer">{viewItem.attachment_name}</a>
              </div>
            )}
          </div>
        )}
      </Modal>
    </div>
  );
}

// ==================== 岗位招新申请 ====================

function HiringRequestModule() {
  const [form] = Form.useForm();
  const [mine, setMine] = useState<any[]>([]);
  const [all, setAll] = useState<any[]>([]);
  const [submitting, setSubmitting] = useState(false);
  const [reviewingId, setReviewingId] = useState<number | null>(null);
  const { user } = useAuth();
  const isAdmin = isAdminRole(user?.role);

  const load = useCallback(async () => {
    try { const r: any = await oaApi.listHiringRequests("mine"); setMine(r?.data?.data || []); } catch { setMine([]); }
    if (isAdmin) {
      try { const r: any = await oaApi.listHiringRequests("all"); setAll(r?.data?.data || []); } catch { setAll([]); }
    }
  }, [isAdmin]);
  useEffect(() => { load(); }, [load]);

  const submit = async () => {
    if (submitting) return;
    let v: any;
    try {
      v = await form.validateFields();
    } catch {
      return;
    }
    setSubmitting(true);
    try {
      await oaApi.createHiringRequest({ ...v });
      message.success("招新申请已提交，已通知管理层");
      form.resetFields();
      load();
    } catch (e: any) {
      message.error(e?.response?.data?.detail || "提交失败，请稍后重试");
    } finally {
      setSubmitting(false);
    }
  };

  const review = async (id: number, status: "已通过" | "已驳回") => {
    if (reviewingId !== null) return;
    let note = "";
    if (status === "已驳回") note = window.prompt("请输入驳回原因（可选）") || "";
    setReviewingId(id);
    try {
      await oaApi.reviewHiringRequest(id, { status, approve_note: note });
      message.success(status === "已通过" ? "已通过，招聘任务已自动创建" : "已驳回");
      load();
    } catch (e: any) {
      message.error(e?.response?.data?.detail || "审批失败");
    } finally {
      setReviewingId(null);
    }
  };

  return (
    <div style={{ display: "grid", gap: 16 }}>
      <Card size="small" title="发起岗位招新申请">
        <Form form={form} layout="vertical" style={{ maxWidth: 520 }}>
          <Form.Item name="position_name" label="岗位名称" rules={[{ required: true, message: "请填写岗位名称" }]}>
            <Input placeholder="例如：RPA 实施工程师" />
          </Form.Item>
          <Form.Item name="department" label="所属部门">
            <Input placeholder="例如：交付部" />
          </Form.Item>
          <Form.Item name="headcount" label="需求人数" rules={[{ required: true, message: "请填写人数" }]}>
            <InputNumber min={1} style={{ width: "100%" }} />
          </Form.Item>
          <Form.Item name="expected_date" label="期望到岗日期">
            <DatePicker format="YYYY-MM-DD" style={{ width: "100%" }} />
          </Form.Item>
          <Form.Item name="requirement" label="岗位要求">
            <TextArea rows={3} placeholder="学历、经验、技能要求等" />
          </Form.Item>
          <Form.Item name="reason" label="申请原因">
            <TextArea rows={2} placeholder="为什么要新增/补充该岗位" />
          </Form.Item>
          <Button type="primary" loading={submitting} onClick={submit}>提交申请</Button>
        </Form>
      </Card>
      <Card size="small" title="我的招新申请">
        <Table
          size="small"
          rowKey="id"
          dataSource={mine}
          pagination={{ pageSize: 8 }}
          columns={[
            { title: "岗位", dataIndex: "position_name", width: 160 },
            { title: "部门", dataIndex: "department", width: 110 },
            { title: "人数", dataIndex: "headcount", width: 70 },
            { title: "期望到岗", dataIndex: "expected_date", width: 110 },
            { title: "状态", dataIndex: "status", width: 90, render: (s: string) => statusTag(s) },
            { title: "备注", dataIndex: "approve_note", ellipsis: true },
          ]}
        />
      </Card>
      {isAdmin && (
        <Card size="small" title="全部招新申请（管理员）">
          <Table
            size="small"
            rowKey="id"
            dataSource={all}
            pagination={{ pageSize: 8 }}
            columns={[
              { title: "申请人", dataIndex: "username", width: 100 },
              { title: "岗位", dataIndex: "position_name", width: 160 },
              { title: "部门", dataIndex: "department", width: 110 },
              { title: "人数", dataIndex: "headcount", width: 70 },
              { title: "要求", dataIndex: "requirement", ellipsis: true },
              { title: "状态", dataIndex: "status", width: 90, render: (s: string) => statusTag(s) },
              {
                title: "操作", width: 130,
                render: (_: any, it: any) => it.status === "待审批" ? (
                  <Space size={4}>
                    <Button size="small" type="primary" loading={reviewingId === it.id} disabled={reviewingId !== null && reviewingId !== it.id} onClick={() => review(it.id, "已通过")}>通过</Button>
                    <Button size="small" danger disabled={reviewingId !== null} onClick={() => review(it.id, "已驳回")}>驳回</Button>
                  </Space>
                ) : <Text type="secondary" style={{ fontSize: 12 }}>{it.approve_note || "—"}</Text>,
              },
            ]}
          />
        </Card>
      )}
    </div>
  );
}

// ==================== 下午茶点单 ====================

const TEA_BRANDS = ["喜茶", "霸王茶姬", "瑞幸咖啡", "古茗", "奈雪的茶", "蜜雪冰城"];

const TEA_FALLBACK: Record<string, { name: string; price: number; description?: string }[]> = {
  "喜茶": [
    { name: "多肉葡萄", price: 29, description: "芝士茶经典款" },
    { name: "芝芝莓莓", price: 29, description: "草莓芝士茶" },
    { name: "椰椰芒芒", price: 25, description: "椰乳芒果茶" },
    { name: "烤黑糖波波牛乳", price: 24, description: "波波牛乳系列" },
  ],
  "霸王茶姬": [
    { name: "伯牙绝弦", price: 17, description: "茉莉雪芽轻乳茶" },
    { name: "桂花乌龙", price: 16, description: "桂花香轻乳茶" },
    { name: "青青糯山", price: 16, description: "糯米香轻乳茶" },
    { name: "万里木兰", price: 17, description: "原叶鲜奶茶" },
  ],
  "瑞幸咖啡": [
    { name: "生椰拿铁", price: 13, description: "经典椰香拿铁" },
    { name: "丝绒拿铁", price: 15, description: "丝绒质感拿铁" },
    { name: "冰吸生椰拿铁", price: 13, description: "夏日限定" },
    { name: "美式", price: 10, description: "经典美式咖啡" },
  ],
  "古茗": [
    { name: "超A芝士葡萄", price: 16, description: "芝士果茶" },
    { name: "轻乳茶", price: 12, description: "清香轻乳茶" },
    { name: "珍珠奶茶", price: 12, description: "经典奶茶" },
    { name: "百香双响炮", price: 13, description: "水果茶" },
  ],
  "奈雪的茶": [
    { name: "霸气玉油柑", price: 19, description: "油柑鲜果茶" },
    { name: "霸气芝士草莓", price: 22, description: "芝士鲜果茶" },
    { name: "茉莉初雪", price: 15, description: "轻乳茶" },
  ],
  "蜜雪冰城": [
    { name: "冰鲜柠檬水", price: 4, description: "经典柠檬水" },
    { name: "珍珠奶茶", price: 6, description: "经典奶茶" },
    { name: "摩天轮脆脆冰淇淋", price: 3, description: "冰淇淋" },
  ],
};

// 通用规格选项（抓包数据未入库规格字段，先用通用选项兜底；菜单项若带 specs 字段则优先使用）
const TEA_SWEETNESS = ["正常糖", "九分糖", "七分糖", "五分糖", "三分糖", "无糖"];
const TEA_ICE = ["正常冰", "少冰", "去冰", "常温", "热饮"];
const TEA_SIZES = ["标准", "中杯", "大杯", "超大杯", "特大杯"];
/** 从商品名中解析杯型（如 流心芝士拿铁(超大杯) → 流心芝士拿铁 + 超大杯） */
function parseSize(name: string): { base: string; size: string } {
  const m = name.match(/^(.+?)[（(](特大杯|超大杯|大杯|中杯|小杯)[）)]$/);
  return m ? { base: m[1].trim(), size: m[2] } : { base: name, size: "标准" };
}

function TeaModule() {
  const [menus, setMenus] = useState<{ menus: Record<string, any[]>; sources: Record<string, string> }>({ menus: {}, sources: {} });
  const [selectedBrand, setSelectedBrand] = useState<string>("");
  const [cart, setCart] = useState<any[]>([]);
  const [orderSubmitting, setOrderSubmitting] = useState(false);
  const [orders, setOrders] = useState<any[]>([]);
  const [viewMode, setViewMode] = useState<"order" | "mine" | "all">("order");
  const [showMine, setShowMine] = useState(false);
  const [openDay, setOpenDay] = useState<string>(dayjs().format("YYYY-MM-DD"));
  const [loading, setLoading] = useState(false);
  const [importOpen, setImportOpen] = useState(false);
  const [importBrand, setImportBrand] = useState("");
  const [importLink, setImportLink] = useState("");
  const [importLoading, setImportLoading] = useState(false);
  const [shopBindings, setShopBindings] = useState<any[]>([]);
  const [aiLoading, setAiLoading] = useState(false);
  const [orderNote, setOrderNote] = useState("");
  const [customOpen, setCustomOpen] = useState(false);
  const [customItem, setCustomItem] = useState({ name: "", price: "", desc: "" });
  // 美团真实菜单：品牌→门店ID、规格选择弹窗、同步状态
  const [shopIds, setShopIds] = useState<Record<string, string>>({});
  const [specItem, setSpecItem] = useState<any>(null);
  const [specSel, setSpecSel] = useState<Record<string, string>>({});
  const [specQty, setSpecQty] = useState(1);
  const [syncMeituanLoading, setSyncMeituanLoading] = useState(false);
  // 美团账号设置（手机号来自验证码转发器，自动登录）
  const [acctOpen, setAcctOpen] = useState(false);
  const [acctLoading, setAcctLoading] = useState(false);
  const [acctSaving, setAcctSaving] = useState(false);
  const [acctLogging, setAcctLogging] = useState(false);
  const [acctCfg, setAcctCfg] = useState<any>(null);
  const [acctForwarders, setAcctForwarders] = useState<any[]>([]);
  const [acctSession, setAcctSession] = useState(false);
  const [acctPhone, setAcctPhone] = useState("");
  const [acctForwarderId, setAcctForwarderId] = useState<number | undefined>(undefined);
  const [acctPlatform, setAcctPlatform] = useState("美团");

  const { user } = useAuth();
  const isAdmin = isAdminRole(user?.role);

  const loadMenus = useCallback(async () => {
    setLoading(true);
    try {
      const r: any = await oaApi.loadTeaMenus();
      const d = r?.data?.data || {};
      setMenus({ menus: d.menus || {}, sources: d.sources || {} });
      setShopIds(d.shops || {});
    } catch {
      setMenus({ menus: {}, sources: {} });
      setShopIds({});
    } finally {
      setLoading(false);
    }
  }, []);

  const loadOrders = useCallback(async () => {
    const scope = viewMode === "all" && isAdmin ? "all" : "mine";
    try {
      const r: any = await oaApi.listTeaOrders(scope);
      setOrders(r?.data?.data || []);
    } catch {
      setOrders([]);
    }
  }, [viewMode, isAdmin]);

  // 管理员：加载各品牌当前绑定的美团门店与同步状态
  const loadShopBindings = useCallback(async () => {
    if (!isAdmin) { setShopBindings([]); return; }
    try {
      const r: any = await oaApi.listTeaBrandShops();
      setShopBindings(r?.data?.data || []);
    } catch {
      setShopBindings([]);
    }
  }, [isAdmin]);

  useEffect(() => { loadMenus(); loadShopBindings(); }, [loadMenus, loadShopBindings]);
  useEffect(() => { if (viewMode !== "order") { loadOrders(); setShowMine(true); } }, [viewMode, loadOrders]);

  // 品牌 → 菜单（数据库优先，缺失时兜底菜单）
  const brandMenus = useMemo(() => {
    const db = (menus.menus?.[selectedBrand] || []).map((m: any) => ({
      name: m.name, price: m.price, description: m.desc || m.description || "",
      source: menus.sources?.[selectedBrand] || "ai",
      groups: Array.isArray(m.groups) ? m.groups : [],
      picture: m.picture || "",
      sold_out: !!m.sold_out,
      app_only: !!m.app_only,
      category: m.category || "",
      sku_id: m.sku_id || "",
      spu_id: m.spu_id || "",
    }));
    if (db.length > 0) return db;
    return (TEA_FALLBACK[selectedBrand] || []).map((m, i) => ({
      ...m, id: `fb-${i}`, source: "ai", groups: [], picture: "", sold_out: false, app_only: false, category: "",
      sku_id: "", spu_id: "",
    }));
  }, [menus, selectedBrand]);

  const brandList = useMemo(() => {
    const dbBrands = Object.keys(menus.menus || {});
    return Array.from(new Set([...dbBrands, ...TEA_BRANDS]));
  }, [menus]);

  // 同款不同杯型的价差映射（来自菜单数据，如 瑞幸 流心芝士拿铁 超大杯+3元）
  const sizePriceMap = useMemo(() => {
    const map: Record<string, Record<string, number>> = {};
    (menus.menus?.[selectedBrand] || []).forEach((m: any) => {
      const { base, size } = parseSize(m.name || "");
      if (size !== "标准") {
        map[base] = map[base] || {};
        map[base][size] = Number(m.price) || 0;
      } else {
        map[base] = map[base] || {};
        map[base]["标准"] = Number(m.price) || 0;
      }
    });
    return map;
  }, [menus, selectedBrand]);

  const addToCart = (m: any) => {
    const { base, size } = parseSize(m.name || "");
    setCart((prev) => {
      const found = prev.find((c) => c.item === base && c.size === size && c.sweetness === (m.sweetnessOptions?.[0] || "七分糖") && c.ice === (m.iceOptions?.[0] || "正常冰"));
      if (found) return prev.map((c) => (c === found ? { ...c, qty: c.qty + 1 } : c));
      return [...prev, {
        item: base,
        description: m.description || "",
        size,
        sweetness: m.sweetnessOptions?.[0] || "七分糖",
        ice: m.iceOptions?.[0] || "正常冰",
        sweetnessOptions: m.sweetnessOptions || null,
        iceOptions: m.iceOptions || null,
        spec: "标准",
        qty: 1,
        unit_price: Number(m.price) || 0,
        custom: !!m.custom,
      }];
    });
    message.success(`已加入购物车：${base}`);
    setViewMode("order");
    setShowMine(true);
  };

  // 点击菜单商品：带真实规格组的打开规格弹窗；无规格组的沿用原有直接加购
  const openSpecModal = (m: any) => {
    if (m.sold_out) { message.warning(`${m.name} 已售罄`); return; }
    if (m.groups && m.groups.length > 0) {
      const init: Record<string, string> = {};
      m.groups.forEach((g: any) => { if (g.values && g.values.length > 0) init[g.name] = g.values[0].name; });
      setSpecSel(init);
      setSpecQty(1);
      setSpecItem(m);
      return;
    }
    addToCart(m);
  };

  // 规格弹窗确认：把选中的真实规格组拼成 spec 写入购物车
  const confirmSpecAdd = () => {
    if (!specItem) return;
    const parts = (specItem.groups || []).map((g: any) => specSel[g.name]).filter(Boolean);
    const specText = parts.join("·") || "标准";
    const specSelections = (specItem.groups || [])
      .map((g: any) => ({ group: g.name, value: specSel[g.name] || "" }))
      .filter((x: any) => x.value);
    const name = specItem.name;
    const price = Number(specItem.price) || 0;
    const qty = Math.max(1, specQty || 1);
    setCart((prev) => {
      const found = prev.find((c) => c.realSpec && c.item === name && c.spec === specText);
      if (found) return prev.map((c) => (c === found ? { ...c, qty: c.qty + qty } : c));
      return [...prev, {
        item: name,
        description: specItem.description || "",
        spec: specText,
        spec_json: JSON.stringify(specSelections),
        sku_id: specItem.sku_id || "",
        spu_id: specItem.spu_id || "",
        realSpec: true,
        qty,
        unit_price: price,
        custom: false,
      }];
    });
    message.success(`已加入购物车：${name}（${specText}）`);
    setSpecItem(null);
    setViewMode("order");
    setShowMine(true);
  };

  // 提交时把杯型/甜度/冰量组合进 spec（后端 TeaOrderItem.spec 为单字符串字段）
  const buildCartPayload = () =>
    cart.map((c) => {
      if (c.realSpec) {
        return {
          item: c.item, spec: c.spec || "标准", qty: c.qty, unit_price: c.unit_price,
          sku_id: c.sku_id || "", spu_id: c.spu_id || "", spec_json: c.spec_json || "",
        };
      }
      const parts = [c.size && c.size !== "标准" ? c.size : "", c.ice, c.sweetness].filter(Boolean);
      return {
        item: c.item,
        spec: parts.length ? parts.join("·") : "标准",
        qty: c.qty,
        unit_price: c.unit_price,
      };
    });

  const cartTotal = cart.reduce((s, c) => s + c.qty * c.unit_price, 0);

  const submitOrder = async () => {
    if (cart.length === 0 || orderSubmitting) return;
    setOrderSubmitting(true);
    try {
      await oaApi.submitTeaOrder({ brand: selectedBrand, note: orderNote || undefined, items: buildCartPayload() });
      message.success("点单提交成功，请等待统一下单");
      setCart([]);
      setOrderNote("");
      setShowMine(true);
      setViewMode("mine");
    } catch (e: any) {
      message.error(e?.response?.data?.detail || "提交失败，请稍后重试");
    } finally {
      setOrderSubmitting(false);
    }
  };

  // 自定义添加商品：员工手填名称/价格，直接加入购物车
  const addCustomItem = () => {
    const name = customItem.name.trim();
    const price = Number(customItem.price);
    if (!name) { message.warning("请填写商品名称"); return; }
    if (!price || price <= 0) { message.warning("请填写正确的单价"); return; }
    addToCart({ name, price, description: customItem.desc.trim() || "自定义添加", custom: true });
    setCustomItem({ name: "", price: "", desc: "" });
    setCustomOpen(false);
  };

  const cancelOrder = async (id: number) => {
    await oaApi.cancelTeaOrder(id);
    message.success("已删除该点单");
    loadOrders();
  };

  // 后端返回平铺行（同一 order_no 一行一个商品），聚合为单 + 按天分组，新→旧排序
  const groupedByDay = useMemo(() => {
    const orderMap = new Map<string, any>();
    (orders || []).forEach((o: any) => {
      let g = orderMap.get(o.order_no);
      if (!g) {
        g = {
          id: o.id,
          order_no: o.order_no,
          username: o.username,
          brand: o.brand,
          status: o.status,
          created_at: o.created_at,
          note: o.note,
          items: [],
          total: 0,
        };
        orderMap.set(o.order_no, g);
      }
      g.items.push(o);
      // 已取消的商品不计入合计
      g.total = g.items.filter((it: any) => it.status !== "已取消").reduce((s: number, it: any) => s + Number(it.total || 0), 0);
    });
    const dayMap = new Map<string, any[]>();
    Array.from(orderMap.values())
      .sort((a: any, b: any) => (b.created_at || "").localeCompare(a.created_at || ""))
      .forEach((g: any) => {
        const day = (g.created_at || "").slice(0, 10) || "未知日期";
        if (!dayMap.has(day)) dayMap.set(day, []);
        dayMap.get(day)!.push(g);
      });
    return Array.from(dayMap.entries());
  }, [orders]);

  const finishOrder = async (id: number) => {
    await oaApi.finishTeaOrder(id);
    message.success("已标记为已完成");
    loadOrders();
  };

  // 推送账目明细：只推送今天的、非已取消的点单，汇总生成报销申请，交财务管理员审批
  const pushToFinance = () => {
    const today = dayjs().format("YYYY-MM-DD");
    const todayOrders = groupedByDay
      .filter(([day]: any) => day === today)
      .flatMap(([, ds]: any) => ds)
      .map((o: any) => ({ ...o, items: o.items.filter((it: any) => it.status !== "已取消") }))
      .filter((o: any) => o.items.length > 0);
    if (todayOrders.length === 0) {
      message.warning("今天暂无点单记录，无法推送账目明细");
      return;
    }
    const total = todayOrders.reduce((s: number, o: any) => s + Number(o.total || 0), 0);
    const details = todayOrders.map((o: any) => {
      const items = (o.items || []).map((it: any) => `${it.qty}×${it.item}(${it.spec || "标准"})`).join("、");
      return {
        content: `${o.username || "—"}｜${o.brand}｜${items}`,
        date: today,
        amount: Number(o.total || 0),
      };
    });
    const detailText = details.map((d) => `${d.content}｜¥${d.amount.toFixed(2)}`).join("\n");
    Modal.confirm({
      title: "推送账目明细给财务管理员",
      width: 560,
      content: (
        <div style={{ fontSize: 13 }}>
          <div>今日共 {todayOrders.length} 单，合计 <Text type="danger" strong>¥{total.toFixed(2)}</Text></div>
          <div style={{ marginTop: 8, maxHeight: 220, overflow: "auto", whiteSpace: "pre-wrap", background: "#fafafa", padding: 8, borderRadius: 6, fontSize: 12, lineHeight: 1.8 }}>
            {detailText}
          </div>
          <div style={{ marginTop: 8, color: "#8c8c8c" }}>将以「下午茶点单」类型生成报销申请，进入报销审批流程。</div>
        </div>
      ),
      okText: "确认推送",
      onOk: async () => {
        try {
          await oaApi.createReimbursement({
            type: "下午茶点单",
            reason: `${dayjs().format("YYYY-MM-DD")} 下午茶点单账目（今日共 ${todayOrders.length} 单）`,
            details,
            total: Number(total.toFixed(2)),
          });
          message.success("已推送账目明细，等待财务管理员审批");
        } catch (e: any) {
          message.error(e?.response?.data?.detail || "推送失败，请稍后重试");
        }
      },
    });
  };

  // 美团账号设置弹窗
  const openAccountModal = async () => {
    setAcctOpen(true);
    setAcctLoading(true);
    try {
      const r: any = await oaApi.getMeituanAccount();
      const d = r?.data?.data || {};
      const cfg = d.config || {};
      const fws: any[] = d.forwarders || [];
      setAcctCfg(cfg);
      setAcctForwarders(fws);
      setAcctSession(!!d.session_exists);
      setAcctPhone(cfg.phone || "");
      setAcctForwarderId(cfg.forwarder_id || undefined);
      setAcctPlatform(cfg.platform_keyword || "美团");
      if (!cfg.forwarder_id && fws.length > 0) {
        const first = fws.find((f) => f.enabled) || fws[0];
        setAcctForwarderId(first.id);
        if (first.phone) setAcctPhone(first.phone);
      }
    } catch (e: any) {
      message.error(e?.response?.data?.detail || "加载美团账号设置失败");
    } finally {
      setAcctLoading(false);
    }
  };

  const onPickForwarder = (id: number) => {
    setAcctForwarderId(id);
    const f = acctForwarders.find((x) => x.id === id);
    if (f && f.phone) setAcctPhone(f.phone);
  };

  const saveMeituanAccount = async () => {
    if (!acctPhone.trim() && !acctForwarderId) { message.warning("请选择验证码转发器手机号或填写网页手机号"); return false; }
    setAcctSaving(true);
    try {
      const r: any = await oaApi.saveMeituanAccount({
        phone: acctPhone.trim(),
        forwarder_id: acctForwarderId || null,
        platform_keyword: acctPlatform.trim() || "美团",
      });
      const cfg = r?.data?.data?.config;
      if (cfg) setAcctCfg(cfg);
      message.success(r?.data?.message || "美团账号设置已保存");
      return true;
    } catch (e: any) {
      message.error(e?.response?.data?.detail || "保存失败");
      return false;
    } finally {
      setAcctSaving(false);
    }
  };

  const autoLoginMeituan = async () => {
    if (!acctPhone.trim()) { message.warning("请先选择验证码转发器中的手机号"); return; }
    const ok = await saveMeituanAccount();
    if (!ok) return;
    setAcctLogging(true);
    message.loading({ content: "正在自动登录美团（将打开浏览器并等待短信验证码，最长约 2 分钟）…", key: "meituanLogin", duration: 0 });
    try {
      const r: any = await oaApi.loginMeituanAccount();
      message.success({ content: r?.data?.message || "美团账号自动登录成功", key: "meituanLogin" });
      const d = r?.data?.data || {};
      if (d.config) setAcctCfg(d.config);
      setAcctSession(true);
    } catch (e: any) {
      message.error({ content: e?.response?.data?.detail || "自动登录失败", key: "meituanLogin", duration: 6 });
      try {
        const rr: any = await oaApi.getMeituanAccount();
        const dd = rr?.data?.data || {};
        setAcctCfg(dd.config || null);
        setAcctSession(!!dd.session_exists);
      } catch { /* ignore */ }
    } finally {
      setAcctLogging(false);
    }
  };

  // 打开「导入真实菜单」弹窗：按品牌粘贴美团门店分享链接/ID 导入并更新菜单
  const openImportModal = (brand?: string) => {
    setImportBrand((brand || selectedBrand || brandList[0] || "").trim());
    setImportLink("");
    setImportOpen(true);
    loadShopBindings();
  };

  // 导入弹窗确认：解析门店链接/短链 → 绑定并更新该品牌菜单（链接留空时按已绑定门店重新同步）
  const submitMeituanImport = async () => {
    const brand = importBrand.trim();
    if (!brand) { message.warning("请先选择品牌"); return; }
    setImportLoading(true);
    try {
      const r: any = await oaApi.syncMeituanTeaMenu({ brand, shop_id: importLink.trim() });
      message.success(r?.data?.message || "门店菜单已导入更新");
      setImportOpen(false);
      setImportLink("");
      await loadMenus();
      loadShopBindings();
    } catch (e: any) {
      message.error(e?.response?.data?.detail || "导入失败，请检查门店链接或稍后重试");
    } finally {
      setImportLoading(false);
    }
  };

  const refreshAI = async () => {
    setAiLoading(true);
    try {
      const r: any = await oaApi.refreshTeaMenus();
      const d = r?.data?.data || {};
      message.success(`AI 菜单更新完成：${d.updated ?? "—"}`);
      loadMenus();
    } catch (e: any) {
      message.error(e?.response?.data?.detail || "AI 更新失败");
    } finally {
      setAiLoading(false);
    }
  };

  // 管理员同步当前品牌美团菜单；未绑定门店时打开导入弹窗（按品牌粘贴门店链接）
  const syncMeituanMenu = async () => {
    const brand = selectedBrand || brandList[0] || "霸王茶姬";
    if (!shopIds[brand]) {
      openImportModal(brand);
      return;
    }
    setSyncMeituanLoading(true);
    try {
      const r: any = await oaApi.syncMeituanTeaMenu({ brand, shop_id: shopIds[brand] });
      message.success(r?.data?.message || "美团菜单已同步");
      await loadMenus();
      loadShopBindings();
    } catch (e: any) {
      message.error(e?.response?.data?.detail || "美团菜单同步失败");
    } finally {
      setSyncMeituanLoading(false);
    }
  };

  // 导入弹窗：按当前配送地址搜索品牌门店 → 绑定并更新菜单
  const discoverMeituanShop = async () => {
    const brand = importBrand.trim();
    if (!brand) { message.warning("请先选择品牌"); return; }
    setImportLoading(true);
    try {
      const r: any = await oaApi.discoverTeaBrandShop({ brand });
      message.success(r?.data?.message || "已按地址匹配门店并更新菜单");
      setImportOpen(false);
      await loadMenus();
      loadShopBindings();
    } catch (e: any) {
      message.error(e?.response?.data?.detail || "按地址匹配门店失败");
    } finally {
      setImportLoading(false);
    }
  };

  // 弹窗内当前选中品牌已绑定的美团门店信息
  const importBinding = useMemo(
    () => shopBindings.find((x: any) => x.brand === importBrand),
    [shopBindings, importBrand],
  );

  const teaStickyStyle: React.CSSProperties = {
    position: "sticky", top: 0, zIndex: 20,
    margin: "-20px 0 0",
    padding: "10px 20px 0",
    background: "rgba(255,255,255,0.96)",
    backdropFilter: "blur(8px)",
    borderBottom: "1px solid #f0f0f0",
  };

  // 管理员「全部点单」升级为全宽人员统计工作台（已点/未点/部门/明细）
  if (viewMode === "all" && isAdmin) {
    return <TeaAdminWorkspace onBack={() => setViewMode("order")} />;
  }

  return (
    <div style={{ display: "flex", gap: 12, alignItems: "flex-start" }}>
      <div style={{ flex: 1, minWidth: 0 }}>
        {/* 吸顶区：操作 + 品牌 */}
        <div style={teaStickyStyle}>
          <div style={{ display: "flex", alignItems: "center", gap: 10, flexWrap: "wrap" }}>
            <Text type="secondary" style={{ fontSize: 13 }}>
              选品牌 → 点饮品加入购物车 → 提交点单，统一汇总下单
            </Text>
            <Space size={8} style={{ marginLeft: "auto" }}>
              <Segmented
                value={viewMode}
                onChange={(v: any) => setViewMode(v)}
                options={[{ label: "点单", value: "order" }, { label: "我的点单", value: "mine" }, ...(isAdmin ? [{ label: "全部点单", value: "all" }] : [])]}
              />
              {isAdmin && (
                <>
                  <Button size="small" onClick={openAccountModal}>美团账号</Button>
                  <Button size="small" onClick={() => openImportModal()}>
                    导入真实菜单
                  </Button>
                  <Button size="small" loading={syncMeituanLoading} onClick={syncMeituanMenu}>同步美团菜单</Button>
                  <Button size="small" loading={aiLoading} onClick={refreshAI}>AI 更新菜单</Button>
                </>
              )}
              {viewMode === "order" && (
                <Button size="small" type="primary" onClick={() => setShowMine((s) => !s)} icon={<ClipboardList size={14} />}>
                  我的点单
                </Button>
              )}
            </Space>
          </div>
          <div style={{ display: "flex", gap: 6, flexWrap: "wrap", margin: "8px 0 10px" }}>
            {brandList.map((b) => {
              const isReal = menus.sources?.[b] === "real" || menus.sources?.[b] === "meituan";
              return (
                <div
                  key={b}
                  onClick={() => setSelectedBrand(b)}
                  style={{
                    padding: "5px 12px", borderRadius: 15, cursor: "pointer", fontSize: 12,
                    border: `1px solid ${selectedBrand === b ? "#3370ff" : "#e5e6eb"}`,
                    background: selectedBrand === b ? "#3370ff" : "#ffffff",
                    color: selectedBrand === b ? "#ffffff" : "#4e5969",
                    fontWeight: selectedBrand === b ? 600 : 400,
                  }}
                >
                  {b}
                  {isReal && <span style={{ marginLeft: 4, fontSize: 11 }}>✓</span>}
                </div>
              );
            })}
          </div>
        </div>

        {/* 菜单网格 */}
        <Spin spinning={loading}>
          {!selectedBrand && <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="请先在上方选择品牌" style={{ marginTop: 40 }} />}
          {selectedBrand && brandMenus.length === 0 && !loading && (
            <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="该品牌暂无菜单数据" style={{ marginTop: 40 }} />
          )}
          <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fill, minmax(165px, 1fr))", gap: 8, marginTop: 8 }}>
            {brandMenus.map((m: any, idx: number) => (
              <Card
                key={`${m.id}-${idx}`}
                size="small"
                hoverable
                onClick={() => openSpecModal(m)}
                styles={{ body: { padding: 10 } }}
                style={m.sold_out ? { opacity: 0.55 } : undefined}
              >
                {m.picture && (
                  <img
                    src={m.picture}
                    alt={m.name}
                    style={{ width: "100%", height: 84, objectFit: "cover", borderRadius: 6, marginBottom: 6, display: "block" }}
                  />
                )}
                <div style={{ display: "flex", justifyContent: "space-between", alignItems: "flex-start", gap: 4 }}>
                  <div style={{ fontWeight: 600, fontSize: 13, lineHeight: 1.4, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
                    {m.name}
                  </div>
                  {m.sold_out && <Tag style={{ fontSize: 11, marginRight: 0, flexShrink: 0 }}>售罄</Tag>}
                </div>
                <div style={{ color: "#fa541c", fontSize: 14, fontWeight: 600, marginTop: 2 }}>¥{Number(m.price) || 0}</div>
                {m.description && (
                  <div style={{ color: "#8c8c8c", fontSize: 12, marginTop: 2, height: 30, overflow: "hidden", textOverflow: "ellipsis", display: "-webkit-box", WebkitLineClamp: 2, WebkitBoxOrient: "vertical" }}>
                    {m.description}
                  </div>
                )}
                <div style={{ marginTop: 6, display: "flex", justifyContent: "space-between", alignItems: "center" }}>
                  <Tag color={m.source === "meituan" ? "volcano" : m.source === "real" ? "green" : "blue"} style={{ fontSize: 11, marginRight: 0 }}>
                    {m.source === "meituan" ? "美团实时" : m.source === "real" ? "已校准" : "AI 数据"}
                  </Tag>
                  <Plus size={15} color={m.sold_out ? "#bfbfbf" : "#3370ff"} />
                </div>
              </Card>
            ))}
            {/* 自定义添加商品入口 */}
            {selectedBrand && (
              <div
                onClick={() => setCustomOpen(true)}
                style={{
                  border: "1px dashed #d9d9d9", borderRadius: 8, minHeight: 104,
                  display: "flex", flexDirection: "column", alignItems: "center", justifyContent: "center",
                  gap: 4, cursor: "pointer", color: "#8c8c8c", background: "#fafafa",
                }}
                onMouseEnter={(e) => (e.currentTarget.style.borderColor = "#3370ff")}
                onMouseLeave={(e) => (e.currentTarget.style.borderColor = "#d9d9d9")}
              >
                <Plus size={20} color="#8c8c8c" />
                <div style={{ fontSize: 13 }}>自定义添加商品</div>
                <div style={{ fontSize: 11, color: "#bfbfbf" }}>菜单里没有？自己填</div>
              </div>
            )}
          </div>
          {/* 自定义商品填写弹窗 */}
          <Modal
            title={`自定义添加商品（${selectedBrand || "未选品牌"}）`}
            open={customOpen}
            onCancel={() => setCustomOpen(false)}
            onOk={addCustomItem}
            okText="加入购物车"
            cancelText="取消"
          >
            <div style={{ display: "grid", gap: 12 }}>
              <div>
                <div style={{ marginBottom: 4, fontSize: 13 }}>商品名称 *</div>
                <Input value={customItem.name} onChange={(e) => setCustomItem({ ...customItem, name: e.target.value })} placeholder="如：隐藏菜单·芒果糯米糍" />
              </div>
              <div>
                <div style={{ marginBottom: 4, fontSize: 13 }}>单价（元）*</div>
                <InputNumber min={0} style={{ width: "100%" }} value={customItem.price ? Number(customItem.price) : undefined} onChange={(v) => setCustomItem({ ...customItem, price: v != null ? String(v) : "" })} placeholder="按门店实际标价填写" />
              </div>
              <div>
                <div style={{ marginBottom: 4, fontSize: 13 }}>说明（选填）</div>
                <Input value={customItem.desc} onChange={(e) => setCustomItem({ ...customItem, desc: e.target.value })} placeholder="如：门店限定/同事推荐" />
              </div>
            </div>
          </Modal>
        </Spin>
      </div>

      {/* 右侧栏：购物车 / 点单记录（独立卡片，吸顶与品牌选择行齐高） */}
      {showMine && (
        <div style={{ width: 300, flexShrink: 0, position: "sticky", top: 42, zIndex: 5, maxHeight: "calc(100vh - 60px)", overflowY: "auto" }}>
          {viewMode === "order" ? (
            <Card size="small" title={<span>购物车（{selectedBrand || "未选品牌"}）</span>} extra={<a onClick={() => setShowMine(false)}>收起</a>} style={{ borderRadius: 10 }} styles={{ body: { padding: 12 } }}>
              {cart.length === 0 && <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="点击左侧饮品加入购物车" />}
              {cart.map((c, i) => {
                const sweetOpts = c.sweetnessOptions || TEA_SWEETNESS;
                const iceOpts = c.iceOptions || TEA_ICE;
                return (
                <div key={i} style={{ padding: "8px 0", borderBottom: "1px solid #f5f5f5" }}>
                  <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
                    <Text strong style={{ fontSize: 13 }}>{c.item}</Text>
                    {c.custom && <Tag color="purple" style={{ fontSize: 11 }}>自定义</Tag>}
                    <Text type="danger" strong style={{ fontSize: 13 }}>¥{(c.qty * c.unit_price).toFixed(2)}</Text>
                    <Button size="small" type="text" danger icon={<Trash2 size={13} />} onClick={() => setCart(cart.filter((_, j) => j !== i))} />
                  </div>
                  {c.description && (
                    <div style={{
                      color: "#8c8c8c", fontSize: 12, marginTop: 2, lineHeight: 1.5,
                      ...(c.realSpec ? { overflow: "hidden", textOverflow: "ellipsis", display: "-webkit-box", WebkitLineClamp: 2, WebkitBoxOrient: "vertical" } : {}),
                    }}>{c.description}</div>
                  )}
                  {c.realSpec ? (
                    <div style={{ marginTop: 6 }}>
                      <Tag color="orange" style={{ fontSize: 11, whiteSpace: "normal", lineHeight: 1.6, marginRight: 0 }}>
                        {c.spec || "标准"}
                      </Tag>
                    </div>
                  ) : (
                    <>
                      <div style={{ display: "flex", gap: 6, marginTop: 6, alignItems: "center" }}>
                        <Text type="secondary" style={{ fontSize: 12 }}>杯型</Text>
                        <Select
                          size="small"
                          value={c.size || "标准"}
                          onChange={(v) => setCart(cart.map((x, j) => {
                            if (j !== i) return x;
                            const np = sizePriceMap[x.item]?.[v];
                            return { ...x, size: v, unit_price: np != null ? np : x.unit_price };
                          }))}
                          options={Array.from(new Set(["标准", ...TEA_SIZES.filter((s) => s !== "标准" && sizePriceMap[c.item]?.[s] != null), c.size || "标准"]))
                            .map((s: string) => ({ label: sizePriceMap[c.item]?.[s] != null && s !== "标准" ? `${s} ¥${sizePriceMap[c.item][s]}` : s, value: s }))}
                          style={{ width: 110 }}
                        />
                        {c.size && c.size !== "标准" && sizePriceMap[c.item]?.[c.size] == null && (
                          <Text type="secondary" style={{ fontSize: 11 }}>（价格以门店为准）</Text>
                        )}
                      </div>
                      <div style={{ display: "flex", gap: 6, marginTop: 6 }}>
                        <Select
                          size="small"
                          value={c.ice}
                          onChange={(v) => setCart(cart.map((x, j) => (j === i ? { ...x, ice: v } : x)))}
                          options={iceOpts.map((s: string) => ({ label: s, value: s }))}
                          style={{ flex: 1 }}
                        />
                        <Select
                          size="small"
                          value={c.sweetness}
                          onChange={(v) => setCart(cart.map((x, j) => (j === i ? { ...x, sweetness: v } : x)))}
                          options={sweetOpts.map((s: string) => ({ label: s, value: s }))}
                          style={{ flex: 1 }}
                        />
                      </div>
                    </>
                  )}
                  <div style={{ display: "flex", gap: 6, marginTop: 6, alignItems: "center" }}>
                    <Button size="small" onClick={() => setCart(cart.map((x, j) => (j === i ? { ...x, qty: Math.max(1, x.qty - 1) } : x)))}>-</Button>
                    <span style={{ minWidth: 20, textAlign: "center" }}>{c.qty}</span>
                    <Button size="small" onClick={() => setCart(cart.map((x, j) => (j === i ? { ...x, qty: x.qty + 1 } : x)))}>+</Button>
                    <Text type="secondary" style={{ fontSize: 12, marginLeft: "auto" }}>¥{c.unit_price} × {c.qty}</Text>
                  </div>
                </div>
                );
              })}
              {cart.length > 0 && (
                <div style={{ marginTop: 12 }}>
                  <Input
                    value={orderNote}
                    onChange={(e) => setOrderNote(e.target.value)}
                    placeholder="备注（选填）：如不要吸管、多要杯盖、放前台等"
                    style={{ marginBottom: 10 }}
                  />
                  <div style={{ display: "flex", justifyContent: "space-between", fontSize: 15, fontWeight: 600 }}>
                    <span>合计</span><span style={{ color: "#fa541c" }}>¥{cartTotal}</span>
                  </div>
                  <Button type="primary" block style={{ marginTop: 10 }} loading={orderSubmitting} disabled={!selectedBrand || orderSubmitting} onClick={submitOrder}>
                    提交点单
                  </Button>
                </div>
              )}
            </Card>
          ) : (
            <Card
              size="small"
              title={viewMode === "all" ? "全部点单（管理员）" : "我的点单"}
              style={{ borderRadius: 10 }} styles={{ body: { padding: 12 } }}
              extra={
                <Space size={8}>
                  {viewMode === "all" && (
                    <Button size="small" type="primary" disabled={orders.length === 0} onClick={pushToFinance}>
                      推送账目明细
                    </Button>
                  )}
                  <a onClick={() => setShowMine(false)}>收起</a>
                </Space>
              }
            >
              {orders.length === 0 && <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="暂无点单记录" />}
              {groupedByDay.length > 0 && (
                <Collapse
                  size="small"
                  activeKey={openDay}
                  onChange={(keys) => setOpenDay(Array.isArray(keys) ? keys[keys.length - 1] || "" : keys)}
                  items={groupedByDay.map(([day, dayOrders]: any) => ({
                    key: day,
                    label: (
                      <Space size={8}>
                        <span style={{ fontWeight: 600, fontSize: 12 }}>{day === dayjs().format("YYYY-MM-DD") ? `${day}（今天）` : day}</span>
                        <Text type="secondary" style={{ fontSize: 12 }}>{dayOrders.length} 单</Text>
                        <Text strong style={{ fontSize: 12, color: "#fa541c" }}>
                          ¥{dayOrders.reduce((s: number, o: any) => s + Number(o.total || 0), 0).toFixed(1)}
                        </Text>
                      </Space>
                    ),
                    children: dayOrders.map((o: any) => {
                      // 我的点单 = 全部是自己的单；全部点单 = 管理员可管理所有单
                      const canManage = viewMode === "mine" || isAdmin;
                      return (
                      <div key={o.order_no} style={{ padding: "8px 0", borderBottom: "1px solid #f5f5f5" }}>
                        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
                          <Space wrap size={6}>
                            <Tag color="geekblue">{o.brand}</Tag>
                            <Text type="secondary" style={{ fontSize: 12 }}>{o.username || ""}</Text>
                            <Text type="secondary" style={{ fontSize: 12 }}>{(o.created_at || "").slice(11, 16)}</Text>
                            {statusTag(o.status)}
                          </Space>
                        </div>
                        {o.note && (
                          <div style={{ fontSize: 12, marginTop: 2, color: "#d46b08", background: "#fff7e6", borderRadius: 4, padding: "2px 8px", display: "inline-block" }}>
                            备注：{o.note}
                          </div>
                        )}
                        <div style={{ fontSize: 13, marginTop: 4 }}>
                          {(o.items || []).map((it: any, i: number) => {
                            const itemManageable = canManage && (it.status === "已下单" || it.status === "待下单");
                            return (
                              <div key={i} style={{ display: "flex", alignItems: "center", gap: 6 }}>
                                <span style={{ flex: 1, textDecoration: it.status === "已取消" ? "line-through" : "none", color: it.status === "已取消" ? "#bfbfbf" : undefined }}>
                                  {it.qty} × {it.item}（{it.spec}） <Text type="secondary">¥{(it.qty * it.unit_price).toFixed(1)}</Text>
                                  {it.status === "已取消" && <Tag color="red" style={{ fontSize: 11, marginLeft: 6 }}>已取消</Tag>}
                                  {it.status === "已完成" && <Tag color="green" style={{ fontSize: 11, marginLeft: 6 }}>已完成</Tag>}
                                </span>
                                {itemManageable && (
                                  <>
                                    <Button size="small" type="text" style={{ padding: "0 4px" }} onClick={() => finishOrder(it.id)}>完成</Button>
                                    <Popconfirm title={`确定删除「${it.item}」？`} onConfirm={() => cancelOrder(it.id)}>
                                      <Button size="small" type="text" danger style={{ padding: "0 4px" }}>删除</Button>
                                    </Popconfirm>
                                  </>
                                )}
                              </div>
                            );
                          })}
                        </div>
                        {o.note && <div style={{ fontSize: 12, color: "#8c8c8c", marginTop: 4 }}>备注：{o.note}</div>}
                        <div style={{ fontSize: 13, fontWeight: 600, marginTop: 4, color: "#fa541c" }}>合计 ¥{Number(o.total || 0).toFixed(1)}</div>
                      </div>
                      );
                    }),
                  }))}
                />
              )}
            </Card>
          )}
        </div>
      )}

      {/* 美团真实规格选择弹窗 */}
      <Modal
        title={specItem ? `${specItem.name} · 选择规格` : "选择规格"}
        open={!!specItem}
        onCancel={() => setSpecItem(null)}
        onOk={confirmSpecAdd}
        okText="加入购物车"
        cancelText="取消"
        width={480}
      >
        {specItem && (
          <div style={{ display: "grid", gap: 12 }}>
            <div style={{ display: "flex", gap: 10, alignItems: "center" }}>
              {specItem.picture && (
                <img src={specItem.picture} alt={specItem.name} style={{ width: 64, height: 64, objectFit: "cover", borderRadius: 8, flexShrink: 0 }} />
              )}
              <div>
                <div style={{ fontWeight: 600, fontSize: 14 }}>{specItem.name}</div>
                <div style={{ color: "#fa541c", fontWeight: 600, marginTop: 2 }}>¥{Number(specItem.price) || 0}</div>
                {specItem.category && <Tag color="volcano" style={{ fontSize: 11, marginTop: 4 }}>{specItem.category}</Tag>}
              </div>
            </div>
            {(specItem.groups || []).map((g: any) => (
              <div key={g.name}>
                <div style={{ fontSize: 13, marginBottom: 6 }}>{g.name}</div>
                <Space wrap size={6}>
                  {(g.values || []).map((v: any) => (
                    <Button
                      key={v.name}
                      size="small"
                      type={specSel[g.name] === v.name ? "primary" : "default"}
                      onClick={() => setSpecSel((s) => ({ ...s, [g.name]: v.name }))}
                    >
                      {v.name}
                    </Button>
                  ))}
                </Space>
              </div>
            ))}
            <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
              <span style={{ fontSize: 13 }}>数量</span>
              <Button size="small" onClick={() => setSpecQty((q) => Math.max(1, q - 1))}>-</Button>
              <span style={{ minWidth: 20, textAlign: "center" }}>{specQty}</span>
              <Button size="small" onClick={() => setSpecQty((q) => q + 1)}>+</Button>
              <Text type="danger" strong style={{ marginLeft: "auto" }}>
                ¥{((Number(specItem.price) || 0) * specQty).toFixed(2)}
              </Text>
            </div>
          </div>
        )}
      </Modal>

      {/* 美团门店导入弹窗：选择品牌 → 粘贴美团分享短链/门店链接 → 解析并更新菜单 */}
      <Modal
        title="导入真实菜单（美团门店链接）"
        open={importOpen}
        onCancel={() => setImportOpen(false)}
        width={560}
        footer={[
          <Button key="cancel" onClick={() => setImportOpen(false)}>取消</Button>,
          <Button key="discover" loading={importLoading} onClick={discoverMeituanShop}>按地址自动查找并同步</Button>,
          <Button key="ok" type="primary" loading={importLoading} onClick={submitMeituanImport}>解析链接并更新菜单</Button>,
        ]}
      >
        <div style={{ display: "grid", gap: 12 }}>
          <div>
            <div style={{ fontSize: 13, marginBottom: 4 }}>品牌</div>
            <Select
              showSearch
              value={importBrand || undefined}
              onChange={(v: string) => { setImportBrand(v); setImportLink(""); }}
              options={brandList.map((b) => ({ value: b, label: b }))}
              placeholder="选择要导入菜单的品牌"
              optionFilterProp="label"
              style={{ width: "100%" }}
            />
          </div>
          {importBrand && (
            <div style={{ fontSize: 12, lineHeight: 1.8 }}>
              {importBinding ? (
                <Space size={6} wrap>
                  <Tag color="green">已绑定门店</Tag>
                  <span>{importBinding.shop_name || importBinding.shop_id}</span>
                  {importBinding.last_sync_status === "failed"
                    ? <Tag color="red">最近同步失败</Tag>
                    : importBinding.last_sync_at && (
                      <Text type="secondary">
                        最近同步：{String(importBinding.last_sync_at).slice(5, 16)}
                        {importBinding.last_sync_message ? `（${importBinding.last_sync_message}）` : ""}
                      </Text>
                    )}
                </Space>
              ) : (
                <Text type="secondary">该品牌尚未绑定美团门店，请粘贴门店分享链接后导入。</Text>
              )}
            </div>
          )}
          <div>
            <div style={{ fontSize: 13, marginBottom: 4 }}>美团门店链接 / 分享短链 / 门店 ID</div>
            <TextArea
              rows={3}
              value={importLink}
              onChange={(e) => setImportLink(e.target.value)}
              placeholder="把美团 App 门店页「分享→复制链接」得到的短链（如 http://dpurl.cn/xxxx）粘贴到这里，自动解析门店 ID；留空则按当前已绑定门店重新同步"
            />
          </div>
          <Text type="secondary" style={{ fontSize: 12, lineHeight: 1.8 }}>
            粘贴链接后点「解析链接并更新菜单」：后端自动解析门店 ID → 绑定该品牌 → 拉取美团真实菜单（菜品 / 规格组 / 图片 / 售罄 / 价格）。
            「按地址自动查找」会用当前美团账号的配送地址调用 search 接口，受美团风控影响可能返回 403，失败时请改用分享链接。
            导入成功后纳入每天 09:05 的自动同步（需正式环境开启定时任务调度器）。
          </Text>
        </div>
      </Modal>

      {/* 美团账号设置弹窗：选择验证码转发器手机号 + 自动登录 */}
      <Modal
        title="美团账号（自动登录）"
        open={acctOpen}
        onCancel={() => setAcctOpen(false)}
        width={560}
        footer={[
          <Button key="cancel" onClick={() => setAcctOpen(false)}>关闭</Button>,
          <Button key="save" loading={acctSaving && !acctLogging} onClick={saveMeituanAccount}>保存设置</Button>,
          <Button key="login" type="primary" loading={acctLogging} onClick={autoLoginMeituan}>保存并自动登录</Button>,
        ]}
      >
        <Spin spinning={acctLoading}>
          <div style={{ display: "grid", gap: 12 }}>
            <div>
              <div style={{ fontSize: 13, marginBottom: 4 }}>选择验证码转发器手机号</div>
              <Select
                showSearch
                value={acctForwarderId}
                onChange={onPickForwarder}
                options={acctForwarders.map((f: any) => ({
                  value: f.id,
                  label: `${f.name}${f.phone ? `（${f.phone}）` : "（未填手机号）"}${f.enabled ? "" : " · 已停用"}`,
                  disabled: !f.enabled,
                }))}
                placeholder={acctForwarders.length ? "选择短信验证码转发器" : "暂无转发器，请先在验证码中心配置"}
                optionFilterProp="label"
                style={{ width: "100%" }}
              />
            </div>
            <div>
              <div style={{ fontSize: 13, marginBottom: 4 }}>美团登录手机号</div>
              <Input value={acctPhone} onChange={(e) => setAcctPhone(e.target.value)} placeholder="选择转发器后自动填充，也可手动修改" />
            </div>
            <div>
              <div style={{ fontSize: 13, marginBottom: 4 }}>短信平台过滤关键词</div>
              <Input value={acctPlatform} onChange={(e) => setAcctPlatform(e.target.value)} placeholder="默认「美团」，用于从转发短信中筛选美团验证码" />
            </div>
            <div style={{ fontSize: 12, color: "#86909c", lineHeight: 1.8 }}>
              当前会话：{acctSession ? <Tag color="green" style={{ margin: 0 }}>已存在登录会话</Tag> : <Tag color="red" style={{ margin: 0 }}>未登录/会话缺失</Tag>}
              {acctCfg?.last_status && (
                <>
                  {" "}· 最近登录：{acctCfg.last_status === "success" ? <Tag color="green" style={{ margin: 0 }}>成功</Tag> : <Tag color="red" style={{ margin: 0 }}>失败</Tag>}
                  {acctCfg.last_login_at ? `（${String(acctCfg.last_login_at).slice(0, 16)}）` : ""}
                </>
              )}
              {acctCfg?.last_message && <div style={{ marginTop: 4, color: acctCfg.last_status === "failed" ? "#cf1322" : "#86909c" }}>最近信息：{acctCfg.last_message}</div>}
            </div>
            <Text type="secondary" style={{ fontSize: 12, lineHeight: 1.8 }}>
              自动登录会打开 Chrome 访问美团外卖登录页：自动填写手机号 → 点击获取验证码 → 轮询验证码转发器获取最新短信 → 自动填写并登录，成功后写入 meituan-cli 会话（session.json）。若出现滑块/安全验证，需人工在弹出的浏览器窗口完成。
            </Text>
          </div>
        </Spin>
      </Modal>
    </div>
  );
}

// ==================== 下午茶·全部点单管理员工作台 ====================

const TEA_AVATAR_COLORS = ["#f56a00", "#7265e6", "#00a2ae", "#eb2f96", "#1677ff", "#52c41a", "#fa8c16", "#0fc6c2"];

function teaAvatarColor(name: string) {
  let h = 0;
  const s = String(name || "?");
  for (let i = 0; i < s.length; i++) h = (h * 31 + s.charCodeAt(i)) >>> 0;
  return TEA_AVATAR_COLORS[h % TEA_AVATAR_COLORS.length];
}

function TeaPersonAvatar({ name, size = 38 }: { name: string; size?: number }) {
  return (
    <Avatar
      size={size}
      style={{ backgroundColor: teaAvatarColor(name), flexShrink: 0, fontSize: Math.round(size * 0.38), fontWeight: 600 }}
    >
      {(name || "?").slice(-2)}
    </Avatar>
  );
}

function TeaKpiCard({ label, value, suffix, color, sub, percent }: {
  label: string;
  value: React.ReactNode;
  suffix?: string;
  color: string;
  sub?: string;
  percent?: number;
}) {
  return (
    <Card size="small" style={{ borderRadius: 10 }} styles={{ body: { padding: "14px 16px" } }}>
      <div style={{ fontSize: 12, color: "#86909c" }}>{label}</div>
      <div style={{ marginTop: 4, display: "flex", alignItems: "baseline", gap: 4 }}>
        <span style={{ fontSize: 26, fontWeight: 700, color, lineHeight: 1.15 }}>{value}</span>
        {suffix ? <span style={{ fontSize: 13, color: "#86909c" }}>{suffix}</span> : null}
      </div>
      {percent !== undefined && (
        <Progress percent={percent} size="small" strokeColor="#00b42a" style={{ margin: "6px 0 0" }} />
      )}
      {sub ? <div style={{ fontSize: 11, color: "#a9aeb8", marginTop: 4, lineHeight: 1.4 }}>{sub}</div> : null}
    </Card>
  );
}

function TeaAdminWorkspace({ onBack }: { onBack: () => void }) {
  const [date, setDate] = useState<Dayjs>(dayjs());
  const [data, setData] = useState<any>(null);
  const [loading, setLoading] = useState(false);
  const [tab, setTab] = useState<string>("ordered");
  const [kw, setKw] = useState("");
  // 下午茶人员只做「仓库 / 办公室」两类粗筛选（办公室=非仓库角色）
  const [grp, setGrp] = useState<string | undefined>(undefined);
  const [busyId, setBusyId] = useState<number | null>(null);
  const [includeSystem, setIncludeSystem] = useState<boolean>(
    () => localStorage.getItem("tea_include_system") === "1",
  );

  const dateStr = date.format("YYYY-MM-DD");
  // 批次下单（财务审批后推送美团）
  const [batches, setBatches] = useState<any[]>([]);
  const [batchBrand, setBatchBrand] = useState<string>("");
  const [batchBusy, setBatchBusy] = useState<string>("");
  const [batchPay, setBatchPay] = useState<{ open: boolean; url: string; orderId: string; total: number }>({ open: false, url: "", orderId: "", total: 0 });
  const [batchReject, setBatchReject] = useState<{ open: boolean; id: number; note: string }>({ open: false, id: 0, note: "" });
  const [batchPaid, setBatchPaid] = useState<{ open: boolean; id: number; amount: number }>({ open: false, id: 0, amount: 0 });

  const load = useCallback(async (d: string, inc: boolean) => {
    setLoading(true);
    try {
      const r: any = await oaApi.getTeaOverview(d, inc);
      setData(r?.data?.data || null);
    } catch (e: any) {
      message.error(e?.response?.data?.detail || "加载点单统计失败");
      setData(null);
    } finally {
      setLoading(false);
    }
  }, []);

  const loadBatches = useCallback(async (d: string) => {
    try {
      const r: any = await oaApi.listTeaOrderBatches(d);
      setBatches(r?.data?.data || []);
    } catch {
      setBatches([]);
    }
  }, []);

  useEffect(() => {
    load(dateStr, includeSystem);
    loadBatches(dateStr);
  }, [dateStr, includeSystem, load, loadBatches]);

  const toggleSystem = (v: boolean) => {
    setIncludeSystem(v);
    localStorage.setItem("tea_include_system", v ? "1" : "0");
  };

  const reload = () => {
    load(dateStr, includeSystem);
    loadBatches(dateStr);
  };

  const handleFinish = async (id: number) => {
    setBusyId(id);
    try {
      await oaApi.finishTeaOrder(id);
      message.success("已标记为已完成");
      reload();
    } catch (e: any) {
      message.error(e?.response?.data?.detail || "操作失败");
    } finally {
      setBusyId(null);
    }
  };

  const handleCancel = async (id: number) => {
    setBusyId(id);
    try {
      await oaApi.cancelTeaOrder(id);
      message.success("已取消该商品");
      reload();
    } catch (e: any) {
      message.error(e?.response?.data?.detail || "操作失败");
    } finally {
      setBusyId(null);
    }
  };

  const runBatchAction = async (key: string, fn: () => Promise<any>) => {
    if (batchBusy) return null;
    setBatchBusy(key);
    try {
      const r: any = await fn();
      message.success(r?.data?.message || "操作成功");
      await Promise.all([loadBatches(dateStr), load(dateStr, includeSystem)]);
      return r;
    } catch (e: any) {
      message.error(e?.response?.data?.detail || "操作失败，请稍后重试");
      loadBatches(dateStr);
      return null;
    } finally {
      setBatchBusy("");
    }
  };

  const previewBatch = (brand?: string) => {
    const b = (brand || batchBrand || "").trim();
    if (!b) { message.warning("请先选择品牌"); return; }
    runBatchAction(`preview-${b}`, () => oaApi.previewTeaOrderBatch({ date: dateStr, brand: b }));
  };

  const submitBatchApproval = (b: any) => runBatchAction(`submit-${b.id}`, () => oaApi.submitTeaBatchApproval(b.id));
  const withdrawBatchApproval = (b: any) => runBatchAction(`withdraw-${b.id}`, () => oaApi.withdrawTeaBatchApproval(b.id));
  const reviewBatch = (b: any, status: "已通过" | "已驳回", note = "") =>
    runBatchAction(`review-${b.id}`, () => oaApi.reviewTeaBatch(b.id, { status, note }));
  const pushBatch = (b: any) => {
    Modal.confirm({
      title: `推送美团订单（${b.brand} ¥${Number(b.pay_total || 0).toFixed(2)}）`,
      content: "财务审批已通过。确认后将调用美团外卖创建真实未支付订单，请确认金额无误。",
      okText: "确认推送",
      onOk: async () => { await runBatchAction(`push-${b.id}`, () => oaApi.pushTeaBatchMeituan(b.id)); },
    });
  };
  const getBatchPayLink = async (b: any) => {
    const r = await runBatchAction(`pay-${b.id}`, () => oaApi.getTeaBatchPayLink(b.id));
    if (r) {
      const d = r?.data?.data || {};
      setBatchPay({ open: true, url: d.pay_url || "", orderId: d.order_id || b.order_id || "", total: Number(d.pay_total || b.pay_total || 0) });
    }
  };
  const doConfirmBatchPaid = async () => {
    const id = batchPaid.id;
    const amount = batchPaid.amount;
    setBatchPaid({ open: false, id: 0, amount: 0 });
    await runBatchAction(`paid-${id}`, () => oaApi.confirmTeaBatchPaid(id, { paid_amount: amount }));
  };
  const cancelBatch = (b: any) =>
    Modal.confirm({
      title: `取消批次（${b.brand}）`,
      content: b.order_id ? "将同时尝试取消美团未支付订单并释放员工订单，确定继续？" : "确定取消该批次并释放员工订单？",
      okText: "确认取消",
      okButtonProps: { danger: true },
      onOk: async () => { await runBatchAction(`cancel-${b.id}`, () => oaApi.cancelTeaBatch(b.id)); },
    });

  const summary = data?.summary || {};
  const orderedAll: any[] = data?.ordered || [];
  const unorderedAll: any[] = data?.unordered || [];
  const roles: any[] = data?.roles || [];

  const batchBrandOptions = useMemo(() => {
    const set = new Set<string>();
    orderedAll.forEach((p: any) => (p.items || []).forEach((it: any) => {
      if (it.status !== "已取消" && it.brand) set.add(it.brand);
    }));
    batches.forEach((b: any) => { if (b.brand) set.add(b.brand); });
    return Array.from(set).map((b) => ({ label: b, value: b }));
  }, [orderedAll, batches]);

  useEffect(() => {
    if (batchBrandOptions.length === 0) return;
    if (!batchBrand || !batchBrandOptions.some((o) => o.value === batchBrand)) {
      setBatchBrand(batchBrandOptions[0].value);
    }
  }, [batchBrand, batchBrandOptions]);

  const batchStatusColor = (s: string) =>
    s === "已报价" ? "blue"
      : s === "审批中" ? "gold"
        : s === "已通过待推单" ? "cyan"
          : s === "已下单待支付" ? "orange"
            : s === "已完成" ? "green"
              : s === "已驳回" ? "red" : "default";

  const kwNorm = kw.trim().toLowerCase();
  const matchKw = useCallback(
    (...fields: any[]) => !kwNorm || fields.some((f) => String(f ?? "").toLowerCase().includes(kwNorm)),
    [kwNorm],
  );
  const inGroup = useCallback(
    (g?: string | null) => !grp || (g || "office") === grp,
    [grp],
  );
  // 姓名按拼音首字母 A→Z 排序（后端已排，前端用 ICU 拼音排序兜底，保证复制/渲染顺序一致）
  const byName = useCallback(
    (a: any, b: any) =>
      String(a?.nickname || a?.username || "").localeCompare(
        String(b?.nickname || b?.username || ""), "zh-Hans-CN", { sensitivity: "base", numeric: true }),
    [],
  );

  const ordered = orderedAll.filter(
    (p) => inGroup(p.group)
      && matchKw(p.nickname, p.username, p.role_name,
        ...(p.items || []).flatMap((it: any) => [it.brand, it.item, it.spec])),
  ).sort(byName);
  const absent = unorderedAll.filter(
    (u) => inGroup(u.group) && matchKw(u.nickname, u.username, u.role_name),
  ).sort(byName);

  // 未点名单固定按「仓库 / 办公室」两组展示，组内保持拼音序；空组不渲染
  const absentGroups = useMemo(() => ([
    { key: "warehouse", label: "仓库", color: "#ff7d00", bg: "#fff7e8", border: "#ffe4ba" },
    { key: "office", label: "办公室", color: "#3370ff", bg: "#f2f6ff", border: "#d4e0ff" },
  ].map((g) => ({
    ...g,
    list: absent.filter((u) => (u.group || "office") === g.key),
  })).filter((g) => g.list.length > 0)), [absent]);

  const groupOptions = [
    { label: "仓库", value: "warehouse" },
    { label: "办公室（非仓库）", value: "office" },
  ];

  const copyAbsent = () => {
    if (absent.length === 0) {
      message.info(kw || grp ? "当前筛选下没有未点人员" : "当天全员都已点单");
      return;
    }
    const names = absent.map((u) => u.nickname || u.username).join("、");
    copyText(`【${dateStr} 下午茶】以下 ${absent.length} 位同事尚未点单：\n${names}`);
  };

  const pushFinance = () => {
    const persons = orderedAll.filter((p) => !p.excluded);
    const validItems = (p: any) => (p.items || []).filter((it: any) => it.status !== "已取消");
    const details = persons
      .map((p) => {
        const items = validItems(p);
        if (!items.length) return null;
        const brands = Array.from(new Set(items.map((it: any) => it.brand).filter(Boolean))).join("/");
        const content = `${p.nickname || p.username}｜${brands || "下午茶"}｜`
          + items.map((it: any) => `${it.qty}×${it.item}(${it.spec || "标准"})`).join("、");
        return { content, date: dateStr, amount: Number(p.amount || 0) };
      })
      .filter(Boolean) as { content: string; date: string; amount: number }[];
    if (details.length === 0) {
      message.warning(`${dateStr} 暂无有效点单，无法推送账目明细`);
      return;
    }
    const total = Number((summary.total_amount ?? details.reduce((s, d) => s + d.amount, 0)).toFixed(2));
    const detailText = details.map((d) => `${d.content}｜¥${d.amount.toFixed(2)}`).join("\n");
    Modal.confirm({
      title: `推送 ${dateStr} 账目明细给财务管理员`,
      width: 580,
      content: (
        <div style={{ fontSize: 13 }}>
          <div>当日共 <Text strong>{summary.order_count ?? 0} 个批次 / {details.length} 人</Text>，合计 <Text type="danger" strong>¥{total.toFixed(2)}</Text></div>
          <div style={{ marginTop: 8, maxHeight: 240, overflow: "auto", whiteSpace: "pre-wrap", background: "#fafafa", padding: 8, borderRadius: 6, fontSize: 12, lineHeight: 1.8 }}>
            {detailText}
          </div>
          <div style={{ marginTop: 8, color: "#8c8c8c" }}>将以「下午茶点单」类型生成报销申请，进入报销审批流程；测试/管理员账号订单与已取消商品不计入。</div>
        </div>
      ),
      okText: "确认推送",
      onOk: async () => {
        try {
          await oaApi.createReimbursement({
            type: "下午茶点单",
            reason: `${dateStr} 下午茶点单账目（共 ${summary.order_count ?? details.length} 单 / ${details.length} 人）`,
            details,
            total,
          });
          message.success("已推送账目明细，等待财务管理员审批");
        } catch (e: any) {
          message.error(e?.response?.data?.detail || "推送失败，请稍后重试");
        }
      },
    });
  };

  const detailRows = useMemo(() => orderedAll.flatMap((p) =>
    (p.items || []).map((it: any) => ({
      ...it,
      person_name: p.nickname || p.username,
      person_excluded: p.excluded,
    })),
  ).sort((a, b) => String(a.created_at || "").localeCompare(String(b.created_at || ""))), [orderedAll]);

  const detailColumns = [
    { title: "时间", dataIndex: "created_at", width: 64, render: (v: string) => (v || "").slice(11, 16) },
    {
      title: "人员", dataIndex: "person_name", width: 150,
      render: (v: string, r: any) => (
        <Space size={6}>
          <TeaPersonAvatar name={v} size={24} />
          <span style={{ fontWeight: 600, color: "#1f2329" }}>{v}</span>
          {r.person_excluded && <Tag style={{ margin: 0, fontSize: 10 }}>测试</Tag>}
        </Space>
      ),
    },
    { title: "品牌", dataIndex: "brand", width: 100, render: (v: string) => <Tag color="geekblue" style={{ margin: 0 }}>{v}</Tag> },
    {
      title: "饮品", dataIndex: "item",
      render: (v: string, r: any) => (
        <span style={{ color: r.status === "已取消" ? "#b0b6bf" : "#1f2329", textDecoration: r.status === "已取消" ? "line-through" : "none" }}>
          {r.qty}× {v}
          <span style={{ color: "#86909c", fontSize: 12 }}>（{r.spec || "标准"}）</span>
        </span>
      ),
    },
    { title: "金额", dataIndex: "total", width: 80, render: (v: any) => `¥${Number(v || 0).toFixed(1)}` },
    {
      title: "状态", dataIndex: "status", width: 86,
      render: (s: string) => s === "已取消"
        ? <Tag color="red" style={{ margin: 0 }}>已取消</Tag>
        : s === "已完成" ? <Tag color="green" style={{ margin: 0 }}>已完成</Tag>
        : <Tag color="blue" style={{ margin: 0 }}>{s}</Tag>,
    },
    {
      title: "操作", key: "op", width: 120,
      render: (_: any, r: any) => r.status === "已下单" ? (
        <Space size={2}>
          <Button size="small" type="link" style={{ padding: "0 4px" }} loading={busyId === r.id} onClick={() => handleFinish(r.id)}>完成</Button>
          <Popconfirm title={`确定取消「${r.item}」这杯吗？`} onConfirm={() => handleCancel(r.id)}>
            <Button size="small" type="link" danger style={{ padding: "0 4px" }}>取消</Button>
          </Popconfirm>
        </Space>
      ) : null,
    },
  ];

  const totalPeople = Number(summary.total_people || 0);
  const orderedCount = Number(summary.ordered_count || 0);
  const orderedPct = totalPeople ? Math.round((orderedCount / totalPeople) * 100) : 0;

  const filterBar = (
    <div style={{ display: "flex", gap: 8, marginBottom: 12, flexWrap: "wrap" }}>
      <Input
        allowClear
        prefix={<Search size={14} color="#86909c" />}
        placeholder="搜索姓名 / 角色 / 饮品 / 品牌"
        value={kw}
        onChange={(e) => setKw(e.target.value)}
        style={{ width: 260 }}
      />
      <Select
        allowClear
        placeholder="全部（仓库 / 办公室）"
        value={grp}
        onChange={(v) => setGrp(v)}
        options={groupOptions}
        style={{ width: 200 }}
      />
      {(kw || grp) && (
        <Button type="text" size="small" onClick={() => { setKw(""); setGrp(undefined); }}>清除筛选</Button>
      )}
    </div>
  );

  return (
    <div style={{ padding: "4px 0 40px" }}>
      {/* 顶部工具条 */}
      <Card size="small" style={{ borderRadius: 10, marginBottom: 12 }} styles={{ body: { padding: "10px 16px" } }}>
        <div style={{ display: "flex", alignItems: "center", gap: 10, flexWrap: "wrap" }}>
          <Button type="text" size="small" icon={<ArrowLeft size={15} />} onClick={onBack}>返回点单</Button>
          <Text strong style={{ fontSize: 16 }}>全部点单 · 人员统计</Text>
          <DatePicker
            value={date}
            onChange={(d) => d && setDate(d)}
            allowClear={false}
            disabledDate={(c) => (c ? c > dayjs().endOf("day") : false)}
          />
          <Tooltip title="开启后，k、test 等管理员/测试账号也纳入应点人数与统计口径（默认排除）">
            <Space size={6}>
              <Switch size="small" checked={includeSystem} onChange={toggleSystem} />
              <Text type="secondary" style={{ fontSize: 12 }}>含测试/管理员账号</Text>
            </Space>
          </Tooltip>
          <Space size={8} style={{ marginLeft: "auto" }} wrap>
            <Button size="small" icon={<RefreshCw size={14} />} loading={loading} onClick={reload}>刷新</Button>
            <Button size="small" icon={<Copy size={14} />} onClick={copyAbsent}>
              复制未点名单（{absent.length}）
            </Button>
            <Button size="small" type="primary" icon={<CircleDollarSign size={14} />} onClick={pushFinance}>
              推送账目明细
            </Button>
          </Space>
        </div>
      </Card>

      <Spin spinning={loading}>
        {/* KPI 卡片 */}
        <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(170px, 1fr))", gap: 10, marginBottom: 12 }}>
          <TeaKpiCard label="应点人数" value={totalPeople} suffix="人" color="#3370ff"
            sub={includeSystem ? "全体在职（含测试/管理员）" : "在职员工，已排除 k/test"} />
          <TeaKpiCard label="已点人数" value={orderedCount} suffix="人" color="#00b42a" percent={orderedPct}
            sub={`${summary.order_count || 0} 个批次 · 已点率 ${orderedPct}%`} />
          <TeaKpiCard label="未点人数" value={summary.absent_count || 0} suffix="人" color="#f53f3f"
            sub="当日无有效订单（整单取消算未点）" />
          <TeaKpiCard label="总杯数" value={summary.cup_count || 0} suffix="杯" color="#ff7d00"
            sub={summary.canceled_cup_count ? `另有 ${summary.canceled_cup_count} 杯已取消` : "有效订单杯数"} />
          <TeaKpiCard label="有效金额" value={`¥${Number(summary.total_amount || 0).toFixed(2)}`} color="#722ed1"
            sub={summary.canceled_amount ? `取消金额 ¥${Number(summary.canceled_amount).toFixed(2)}` : "有效订单合计"} />
        </div>

        {!!data?.excluded_ordered?.length && (
          <Alert
            type="warning"
            showIcon
            style={{ marginBottom: 12, borderRadius: 8 }}
            message={(
              <span style={{ fontSize: 13 }}>
                测试/管理员账号当日有 {data.excluded_ordered.length} 个有效订单（
                {data.excluded_ordered.map((x: any) =>
                  `${x.nickname || x.username} ${x.cup_count}杯/¥${Number(x.amount).toFixed(2)}`).join("，")}
                ），不计入上方人数、金额与财务推送；如需清理可在「已点」或「订单明细」中取消。
              </span>
            )}
          />
        )}

        {/* 批次下单：汇总 → 美团报价 → 提交财务审批 → 审批通过后推送美团订单 → 支付码 */}
        <Card
          size="small"
          style={{ borderRadius: 10, marginBottom: 12 }}
          styles={{ body: { padding: "12px 16px" } }}
          title={(
            <Space size={8} wrap>
              <span style={{ fontWeight: 600 }}>批次下单（财务审批后推送美团）</span>
              <Text type="secondary" style={{ fontSize: 12 }}>
                汇总当日品牌点单 → 美团报价 → 提交财务审批 → 审批通过后推送美团订单 → 人工支付
              </Text>
            </Space>
          )}
          extra={(
            <Space size={8}>
              <Select
                size="small"
                value={batchBrand || undefined}
                onChange={(v) => setBatchBrand(v)}
                options={batchBrandOptions}
                placeholder="选择品牌"
                style={{ width: 140 }}
              />
              <Button
                size="small"
                type="primary"
                loading={batchBusy === `preview-${batchBrand}`}
                disabled={!batchBrand}
                onClick={() => previewBatch()}
              >
                生成报价预览
              </Button>
            </Space>
          )}
        >
          {batches.length === 0 ? (
            <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="暂无批次：先选择品牌点「生成报价预览」，预览通过后提交财务审批" />
          ) : (
            <div style={{ display: "grid", gap: 10 }}>
              {batches.map((b: any) => {
                const quote = b.quote || {};
                const rawQ = quote.raw || {};
                const items = b.items || {};
                const lines = items.lines || [];
                const anomalies = items.anomalies || [];
                const cups = lines.reduce((s: number, l: any) => s + Number(l.qty || 0), 0);
                return (
                  <Card key={b.id} size="small" style={{ borderRadius: 8, border: "1px solid #f0f0f0" }} styles={{ body: { padding: 12 } }}>
                    <div style={{ display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
                      <Tag color="geekblue" style={{ margin: 0 }}>{b.brand}</Tag>
                      <span style={{ fontSize: 12, color: "#86909c" }}>{b.biz_date} · {b.batch_no}</span>
                      <Tag color={batchStatusColor(b.status)} style={{ margin: 0 }}>{b.status}</Tag>
                      {b.approval_status && <Tag style={{ margin: 0 }}>审批：{b.approval_status}</Tag>}
                      <span style={{ fontSize: 12, color: "#86909c" }}>{items.shop_name || b.shop_id}</span>
                      <Space size={6} style={{ marginLeft: "auto" }} wrap>
                        {b.status === "已报价" && (
                          <>
                            <Button size="small" type="primary" loading={batchBusy === `submit-${b.id}`} disabled={!!quote.error} onClick={() => submitBatchApproval(b)}>
                              提交财务审批
                            </Button>
                            <Button size="small" loading={batchBusy === `preview-${b.brand}`} onClick={() => previewBatch(b.brand)}>重新报价</Button>
                            <Button size="small" danger onClick={() => cancelBatch(b)}>取消批次</Button>
                          </>
                        )}
                        {b.status === "审批中" && (
                          <>
                            <Button size="small" type="primary" loading={batchBusy === `review-${b.id}`} onClick={() => reviewBatch(b, "已通过")}>财务通过</Button>
                            <Button size="small" danger disabled={batchBusy === `review-${b.id}`} onClick={() => setBatchReject({ open: true, id: b.id, note: "" })}>驳回</Button>
                            <Button size="small" loading={batchBusy === `withdraw-${b.id}`} onClick={() => withdrawBatchApproval(b)}>撤回审批</Button>
                          </>
                        )}
                        {b.status === "已通过待推单" && (
                          <>
                            <Button size="small" type="primary" loading={batchBusy === `push-${b.id}`} onClick={() => pushBatch(b)}>推送美团订单</Button>
                            <Button size="small" danger onClick={() => cancelBatch(b)}>取消批次</Button>
                          </>
                        )}
                        {b.status === "已下单待支付" && (
                          <>
                            <Button size="small" type="primary" loading={batchBusy === `pay-${b.id}`} onClick={() => getBatchPayLink(b)}>获取支付码</Button>
                            <Button size="small" loading={batchBusy === `paid-${b.id}`} onClick={() => setBatchPaid({ open: true, id: b.id, amount: Number(b.pay_total || 0) })}>确认已支付</Button>
                            <Button size="small" danger onClick={() => cancelBatch(b)}>取消订单</Button>
                          </>
                        )}
                        {b.status === "已驳回" && (
                          <>
                            <Button size="small" loading={batchBusy === `preview-${b.brand}`} onClick={() => previewBatch(b.brand)}>重新报价</Button>
                            <Button size="small" danger onClick={() => cancelBatch(b)}>取消批次</Button>
                          </>
                        )}
                      </Space>
                    </div>
                    <div style={{ display: "flex", gap: 14, flexWrap: "wrap", fontSize: 12, marginTop: 8 }}>
                      <span>OA 预估：<b>¥{Number(b.oa_total || 0).toFixed(2)}</b></span>
                      <span>美团预估实付：<b style={{ color: "#fa541c" }}>¥{Number(b.pay_total || 0).toFixed(2)}</b></span>
                      {rawQ.delivery != null && <span>配送 ¥{Number(rawQ.delivery).toFixed(2)}</span>}
                      {rawQ.packaging != null && <span>包装 ¥{Number(rawQ.packaging).toFixed(2)}</span>}
                      {rawQ.discount != null && <span>优惠 -¥{Number(rawQ.discount).toFixed(2)}</span>}
                      {rawQ.eta && <span>预计送达 {rawQ.eta}</span>}
                      <span>合并 {lines.length} 项 / {cups} 杯</span>
                    </div>
                    {quote.error && <Alert type="warning" showIcon style={{ marginTop: 8 }} message={`美团报价异常：${quote.error}`} />}
                    {b.approve_note && (
                      <div style={{ fontSize: 12, color: b.status === "已驳回" ? "#cf1322" : "#86909c", marginTop: 6 }}>
                        审批意见：{b.approve_note}{b.approver ? `（${b.approver}）` : ""}
                      </div>
                    )}
                    {b.order_id && (
                      <div style={{ fontSize: 12, marginTop: 6 }}>
                        美团订单号：<b>{b.order_id}</b>
                        {b.status === "已完成" && b.paid_at ? ` · 已支付 ¥${Number(b.paid_amount || b.pay_total || 0).toFixed(2)}（${String(b.paid_at).slice(0, 16)}）` : ""}
                      </div>
                    )}
                    {b.error && <Alert type="error" showIcon style={{ marginTop: 8 }} message={`最近错误：${b.error}`} />}
                    {lines.length > 0 && (
                      <div style={{ marginTop: 8, fontSize: 12, color: "#4e5969", display: "grid", gap: 2 }}>
                        {lines.map((l: any, i: number) => (
                          <div key={i}>
                            {l.qty}× {l.item}（{l.spec}）¥{Number(l.oa_total || 0).toFixed(2)}｜
                            {(l.options || []).join("、") || "标准"}｜{(l.employees || []).join("、")}
                          </div>
                        ))}
                      </div>
                    )}
                    {anomalies.length > 0 && (
                      <Alert
                        type="warning"
                        showIcon
                        style={{ marginTop: 8 }}
                        message={`${anomalies.length} 行异常未纳入本次美团下单（请取消批次/调整后重试或人工在美团 App 下单）`}
                        description={(
                          <div style={{ fontSize: 12, lineHeight: 1.8 }}>
                            {anomalies.map((a: any, i: number) => (
                              <div key={i}>{a.nickname}｜{a.qty}× {a.item}（{a.spec}）— {a.reason}</div>
                            ))}
                          </div>
                        )}
                      />
                    )}
                  </Card>
                );
              })}
            </div>
          )}
        </Card>

        <Card style={{ borderRadius: 10 }} styles={{ body: { padding: "14px 16px 18px" } }}>
          <Tabs
            activeKey={tab}
            onChange={setTab}
            items={[
              {
                key: "ordered",
                label: <span>已点 <Badge count={ordered.length} showZero color="#00b42a" overflowCount={999} style={{ marginLeft: 4 }} /></span>,
                children: (
                  <>
                    {filterBar}
                    {ordered.length === 0 ? (
                      <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description={kw || grp ? "没有符合筛选的已点人员" : "当天还没有人点单"} style={{ margin: "30px 0" }} />
                    ) : (
                      <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fill, minmax(300px, 1fr))", gap: 10 }}>
                        {ordered.map((p) => (
                          <Card key={p.username} size="small" hoverable style={{ borderRadius: 10 }} styles={{ body: { padding: 12 } }}>
                            <div style={{ display: "flex", alignItems: "center", gap: 10 }}>
                              <TeaPersonAvatar name={p.nickname || p.username} size={40} />
                              <div style={{ minWidth: 0, flex: 1 }}>
                                <div style={{ display: "flex", alignItems: "center", gap: 6 }}>
                                  <span style={{ fontSize: 16, fontWeight: 700, color: "#1f2329", lineHeight: 1.3 }}>
                                    {p.nickname || p.username}
                                  </span>
                                  {p.excluded && <Tag style={{ margin: 0, fontSize: 10 }}>测试账号</Tag>}
                                  {!p.in_directory && <Tag color="orange" style={{ margin: 0, fontSize: 10 }}>账号缺失</Tag>}
                                </div>
                                <div style={{ fontSize: 12, color: "#86909c", marginTop: 2, display: "flex", alignItems: "center", gap: 4, minWidth: 0 }}>
                                  <ShieldCheck size={12} style={{ flexShrink: 0, color: "#3370ff" }} />
                                  <span style={{ overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
                                    {p.in_directory ? (p.role_name || "未分配角色") : "账号缺失"}
                                  </span>
                                </div>
                              </div>
                              <div style={{ textAlign: "right", flexShrink: 0 }}>
                                <div style={{ fontSize: 17, fontWeight: 700, color: "#f53f3f", lineHeight: 1.2 }}>
                                  ¥{Number(p.amount || 0).toFixed(1)}
                                </div>
                                <div style={{ fontSize: 11, color: "#86909c", marginTop: 2 }}>{p.order_count} 单 · {p.cup_count} 杯</div>
                              </div>
                            </div>
                            {p.brands?.length > 0 && (
                              <div style={{ display: "flex", gap: 4, flexWrap: "wrap", marginTop: 8 }}>
                                {p.brands.map((b: string) => <Tag key={b} color="geekblue" style={{ margin: 0, fontSize: 11 }}>{b}</Tag>)}
                              </div>
                            )}
                            <div style={{ display: "flex", flexDirection: "column", gap: 4, borderTop: "1px dashed #f0f0f0", paddingTop: 8, marginTop: 8 }}>
                              {(p.items || []).map((it: any) => (
                                <div key={it.id} style={{ display: "flex", alignItems: "center", gap: 6, fontSize: 13 }}>
                                  <span style={{
                                    flex: 1, minWidth: 0,
                                    color: it.status === "已取消" ? "#b0b6bf" : "#1f2329",
                                    textDecoration: it.status === "已取消" ? "line-through" : "none",
                                  }}>
                                    <b>{it.qty}</b>× {it.item}
                                    <span style={{ color: "#86909c", fontSize: 12 }}>（{it.spec || "标准"}）</span>
                                    <span style={{ color: "#86909c", fontSize: 12, marginLeft: 6 }}>¥{Number(it.total || 0).toFixed(1)}</span>
                                  </span>
                                  {it.status === "已取消" ? (
                                    <Tag color="red" style={{ margin: 0, fontSize: 11 }}>已取消</Tag>
                                  ) : it.status === "已完成" ? (
                                    <Tag color="green" style={{ margin: 0, fontSize: 11 }}>已完成</Tag>
                                  ) : (
                                    <Space size={0}>
                                      <Button size="small" type="link" style={{ padding: "0 4px", height: 22 }} loading={busyId === it.id} onClick={() => handleFinish(it.id)}>完成</Button>
                                      <Popconfirm title={`确定取消「${it.item}」这杯吗？`} onConfirm={() => handleCancel(it.id)}>
                                        <Button size="small" type="link" danger style={{ padding: "0 4px", height: 22 }}>取消</Button>
                                      </Popconfirm>
                                    </Space>
                                  )}
                                </div>
                              ))}
                            </div>
                            <div style={{ fontSize: 11, color: "#b0b6bf", marginTop: 6 }}>
                              下单时段 {(p.first_at || "").slice(11, 16)} ~ {(p.last_at || "").slice(11, 16)}
                            </div>
                          </Card>
                        ))}
                      </div>
                    )}
                  </>
                ),
              },
              {
                key: "absent",
                label: <span>未点 <Badge count={absent.length} showZero color="#f53f3f" overflowCount={999} style={{ marginLeft: 4 }} /></span>,
                children: (
                  <>
                    {filterBar}
                    {absent.length === 0 ? (
                      <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description={kw || grp ? "没有符合筛选的未点人员" : "当天全员都已点单"} style={{ margin: "30px 0" }} />
                    ) : (
                      <>
                        <div style={{
                          display: "flex", alignItems: "center", gap: 10, marginBottom: 14,
                          padding: "10px 14px", borderRadius: 8, background: "#fff2f0", border: "1px solid #ffccc7",
                        }}>
                          <Users size={18} color="#cf1322" />
                          <span style={{ fontSize: 14, fontWeight: 600, color: "#cf1322" }}>
                            {dateStr} 共 {absent.length} 人尚未点单（按仓库 / 办公室分组，组内按姓名首字母排序）
                          </span>
                          <Button size="small" danger style={{ marginLeft: "auto" }} icon={<Copy size={13} />} onClick={copyAbsent}>
                            复制名单
                          </Button>
                        </div>
                        {absentGroups.map((g) => (
                          <div key={g.key} style={{ marginBottom: 16 }}>
                            <div style={{
                              fontSize: 13, fontWeight: 600, color: "#4e5969", marginBottom: 8,
                              display: "flex", alignItems: "center", gap: 8,
                            }}>
                              {g.key === "warehouse"
                                ? <Warehouse size={15} color={g.color} />
                                : <Building2 size={15} color={g.color} />}
                              {g.label}
                              <Tag color={g.key === "warehouse" ? "orange" : "blue"} style={{ margin: 0 }}>
                                {g.list.length} 人未点
                              </Tag>
                            </div>
                            <div style={{ display: "flex", flexWrap: "wrap", gap: 8 }}>
                              {g.list.map((u) => (
                                <Tooltip key={u.username} title={u.role_name ? `角色：${u.role_name}` : u.username}>
                                  <div
                                    style={{
                                      display: "flex", alignItems: "center", gap: 8,
                                      padding: "5px 14px 5px 5px", borderRadius: 20,
                                      background: "#fff7f6", border: "1px solid #ffd8d4",
                                    }}
                                  >
                                    <TeaPersonAvatar name={u.nickname || u.username} size={26} />
                                    <span style={{ fontSize: 14, fontWeight: 700, color: "#cb2634" }}>{u.nickname || u.username}</span>
                                    {u.role_name && (
                                      <span style={{
                                        fontSize: 11, color: "#86909c", fontWeight: 400,
                                        paddingLeft: 8, marginLeft: 0, borderLeft: "1px solid #ffd8d4",
                                      }}>
                                        {u.role_name}
                                      </span>
                                    )}
                                  </div>
                                </Tooltip>
                              ))}
                            </div>
                          </div>
                        ))}
                      </>
                    )}
                  </>
                ),
              },
              {
                key: "role",
                label: "按角色",
                children: roles.length === 0 ? (
                  <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="暂无角色与人员数据" style={{ margin: "30px 0" }} />
                ) : (
                  <>
                    <div style={{ fontSize: 12, color: "#86909c", marginBottom: 10 }}>
                      按员工在「角色管理」中分配的主角色（角色表 roles）区分，成员按姓名首字母排序；角色与人员归属请在系统的角色/员工管理中维护。
                    </div>
                    <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fill, minmax(300px, 1fr))", gap: 12 }}>
                      {roles.map((rl) => {
                        const pct = rl.total ? Math.round((rl.ordered / rl.total) * 100) : 0;
                        return (
                          <Card key={rl.name} size="small" style={{ borderRadius: 10 }} styles={{ body: { padding: 14 } }}>
                            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 4 }}>
                              <Space size={6}>
                                <ShieldCheck size={15} color="#3370ff" />
                                <Text strong style={{ fontSize: 14 }}>{rl.name}</Text>
                              </Space>
                              <Text type="secondary" style={{ fontSize: 12 }}>{rl.ordered}/{rl.total} 已点</Text>
                            </div>
                            <Progress percent={pct} size="small" strokeColor={pct === 100 ? "#00b42a" : "#3370ff"} style={{ marginBottom: 10 }} />
                            <div style={{ display: "flex", flexDirection: "column", gap: 6 }}>
                              {[...rl.members].sort(byName).map((m: any) => (
                                <div key={m.username} style={{ display: "flex", alignItems: "center", gap: 8, fontSize: 13 }}>
                                  <span style={{ width: 8, height: 8, borderRadius: "50%", background: m.ordered ? "#00b42a" : "#c9cdd4", flexShrink: 0 }} />
                                  <span style={{ flex: 1, fontWeight: m.ordered ? 600 : 500, color: m.ordered ? "#1f2329" : "#86909c" }}>
                                    {m.nickname}
                                  </span>
                                  {m.ordered
                                    ? <Tag color="green" style={{ margin: 0, fontSize: 11 }}>{m.cup_count} 杯</Tag>
                                    : <Tag style={{ margin: 0, fontSize: 11, color: "#86909c" }}>未点</Tag>}
                                </div>
                              ))}
                            </div>
                          </Card>
                        );
                      })}
                    </div>
                  </>
                ),
              },
              {
                key: "detail",
                label: "订单明细",
                children: (
                  <Table
                    size="small"
                    rowKey="id"
                    columns={detailColumns as any}
                    dataSource={detailRows}
                    pagination={{ pageSize: 20, showSizeChanger: false, size: "small" }}
                    scroll={{ x: 820 }}
                  />
                ),
              },
            ]}
          />
        </Card>
      </Spin>

      {/* 美团支付码弹窗 */}
      <Modal
        title="美团订单支付"
        open={batchPay.open}
        onCancel={() => setBatchPay({ open: false, url: "", orderId: "", total: 0 })}
        footer={[
          <Button
            key="copy"
            disabled={!batchPay.url}
            onClick={() => { copyText(batchPay.url); message.success("支付链接已复制"); }}
          >
            复制支付链接
          </Button>,
          <Button key="close" type="primary" onClick={() => setBatchPay({ open: false, url: "", orderId: "", total: 0 })}>
            我已支付
          </Button>,
        ]}
      >
        <div style={{ display: "grid", gap: 8 }}>
          <div style={{ fontSize: 13 }}>美团订单号：<b>{batchPay.orderId}</b></div>
          <div style={{ fontSize: 13 }}>应付金额：<b style={{ color: "#fa541c" }}>¥{batchPay.total.toFixed(2)}</b></div>
          <div style={{ fontSize: 12, color: "#86909c", lineHeight: 1.8 }}>
            请用手机打开下方支付链接，或用同一美团账号在美团 App「我的订单 → 待支付」中完成支付；
            支付完成后回到本页点击「确认已支付」。
          </div>
          <TextArea rows={3} value={batchPay.url} readOnly />
        </div>
      </Modal>

      {/* 驳回下午茶下单申请弹窗 */}
      <Modal
        title="驳回下午茶下单申请"
        open={batchReject.open}
        onCancel={() => setBatchReject({ open: false, id: 0, note: "" })}
        onOk={async () => {
          if (!batchReject.note.trim()) { message.warning("请填写驳回原因"); return; }
          const id = batchReject.id;
          const note = batchReject.note.trim();
          setBatchReject({ open: false, id: 0, note: "" });
          const b = batches.find((x: any) => x.id === id);
          if (b) await reviewBatch(b, "已驳回", note);
        }}
        okText="确认驳回"
        okButtonProps={{ danger: true }}
      >
        <TextArea
          rows={3}
          value={batchReject.note}
          onChange={(e) => setBatchReject({ ...batchReject, note: e.target.value })}
          placeholder="请填写驳回原因（必填）"
        />
      </Modal>

      {/* 确认已支付弹窗 */}
      <Modal
        title="确认已支付"
        open={batchPaid.open}
        onCancel={() => setBatchPaid({ open: false, id: 0, amount: 0 })}
        onOk={doConfirmBatchPaid}
        okText="确认已支付"
      >
        <div style={{ display: "grid", gap: 10 }}>
          <div style={{ fontSize: 13 }}>请确认已在美团完成支付，并填写实际支付金额（元）：</div>
          <InputNumber
            min={0}
            precision={2}
            style={{ width: "100%" }}
            value={batchPaid.amount}
            onChange={(v) => setBatchPaid({ ...batchPaid, amount: Number(v) || 0 })}
          />
        </div>
      </Modal>
    </div>
  );
}

// ==================== 外出申请（仿飞书审批样式） ====================

const OUTING_TYPES = ["客户拜访", "商务洽谈", "外勤办事", "上门服务", "市场调研", "参加培训", "团建活动", "其他事由"];

/** 外出申请审批状态解析：后端事项接口不开放 status 写入，状态编码在 note 尾部标记【状态:xx】 */
function outingStatusOf(it: any): string {
  if (it?.status) return it.status;
  const m = String(it?.note || "").match(/【状态[：:]([^】]*)】/);
  return m && m[1] ? m[1] : "待审批";
}

/** 外出申请 note 结构化解析：时间/地址/附件/审批意见 */
function parseOutingNote(note?: string) {
  const n = String(note || "").replace(/【状态[：:][^】]*】/, "");
  return {
    time: n.match(/时间：([^；]+?)\s*~\s*([^；]+)/),
    addr: n.match(/地址：([^；]+)/),
    att: n.match(/附件：([^；]+)/),
    appr: n.match(/审批意见：([^；]+)/),
    raw: n,
  };
}

function OutingModule() {
  const { user } = useAuth();
  const isAdmin = isAdminRole((user as any)?.role);
  const [form] = Form.useForm();
  const [records, setRecords] = useState<any[]>([]);
  const [loading, setLoading] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [reviewingId, setReviewingId] = useState<number | null>(null);
  const [fileList, setFileList] = useState<any[]>([]);
  const [recFilter, setRecFilter] = useState("全部");
  const [scopeFilter, setScopeFilter] = useState("我的");
  const myName = user?.nickname || user?.username || "";
  const visibleRecords = scopeFilter === "全部" ? records : records.filter((x) => x.assignee === myName);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const res: any = await outingApi.list(isAdmin ? "all" : "mine");
      setRecords(res?.data?.data || []);
    } finally {
      setLoading(false);
    }
  }, [isAdmin]);
  useEffect(() => { load(); }, [load]);

  const submit = async () => {
    const v = await form.validateFields();
    setSubmitting(true);
    try {
      // 外出拍照上传（可选，最多 9 张）
      const urls: string[] = [];
      for (const f of fileList.slice(0, 9)) {
        if (f.originFileObj) {
          try {
            const r: any = await oaApi.uploadResume(f.originFileObj);
            const u = r?.data?.data?.url || r?.data?.url || "";
            if (u) urls.push(`${f.name}: ${u}`);
          } catch {
            /* 单张失败忽略 */
          }
        }
      }
      await outingApi.create({
        outing_type: v.type,
        reason: v.reason,
        start_at: v.time ? v.time[0].format("YYYY-MM-DD HH:00") : "",
        end_at: v.time ? v.time[1].format("YYYY-MM-DD HH:00") : "",
        address: v.address || "",
        attachments: urls,
      });
      message.success("外出申请已提交，已进入管理员审批流程");
      form.resetFields();
      setFileList([]);
      load();
    } catch (e: any) {
      message.error(e?.response?.data?.detail || "提交失败，请稍后重试");
    } finally {
      setSubmitting(false);
    }
  };

  // 审批：走统一审批引擎（支持多级流程、会签/或签、转交、加签等）
  const review = async (it: any, status: "已通过" | "已驳回") => {
    if (reviewingId !== null) return;
    let note = "";
    if (status === "已驳回") note = window.prompt("请输入驳回原因") || "";
    if (status === "已驳回" && !note.trim()) {
      message.warning("驳回必须填写审批意见");
      return;
    }
    setReviewingId(it.id);
    try {
      await outingApi.review(it.id, { status, approve_note: status === "已驳回" ? note.trim() : "" });
      message.success(status === "已通过" ? "已通过该外出申请" : "已驳回该外出申请");
      load();
    } catch (e: any) {
      message.error(e?.response?.data?.detail || "审批失败");
    } finally {
      setReviewingId(null);
    }
  };

  return (
    <Spin spinning={loading}>
      <div style={{ marginBottom: 4 }}>
        <span style={{ fontSize: 16, fontWeight: 600 }}>外出</span>
        <div style={{ fontSize: 12, color: "#8c8c8c" }}>发起外出申请</div>
      </div>
      <div className="oa-approval-form" style={{ border: "1px solid #e5e6eb", borderRadius: 8, padding: "16px 20px", maxWidth: 640, background: "#fff" }}>
        <div style={{ fontWeight: 600, marginBottom: 14 }}>申请详情</div>
        <Form form={form} layout="vertical" style={{ maxWidth: 560 }}>
          <Form.Item
            label={<span><span style={{ color: "#ff4d4f" }}>*</span> 外出类型</span>}
            name="type"
            rules={[{ required: true, message: "外出类型为必填项" }]}
          >
            <Select placeholder="请选择" options={OUTING_TYPES.map((t) => ({ value: t, label: t }))} />
          </Form.Item>
          <Form.Item
            label={<span><span style={{ color: "#ff4d4f" }}>*</span> 外出事由</span>}
            name="reason"
            rules={[{ required: true, message: "外出事由为必填项" }]}
          >
            <TextArea rows={4} placeholder="请输入" />
          </Form.Item>
          <Form.Item label="外出时间" name="time">
            <DatePicker.RangePicker
              showTime={{ minuteStep: 60 as any }}
              format="YYYY-MM-DD HH:00"
              style={{ width: "100%" }}
              placeholder={["开始时间", "结束时间"]}
            />
          </Form.Item>
          <Form.Item label="外出地址" name="address">
            <Input placeholder="如：深圳市南山区 xx 大厦 3F（选填）" allowClear />
          </Form.Item>
          <Form.Item label="外出拍照">
            <Upload
              listType="picture-card"
              fileList={fileList}
              multiple
              beforeUpload={() => false}
              onChange={({ fileList: fl }) => setFileList(fl.slice(0, 9))}
              accept="image/*"
            >
              {fileList.length < 9 && <Plus size={20} color="#8c8c8c" />}
            </Upload>
            <div style={{ fontSize: 12, color: "#8c8c8c" }}>上传 9 个文件，最大 50 MB/个</div>
          </Form.Item>
          <div style={{ fontWeight: 600, marginTop: 4, marginBottom: 4 }}>
            审批流程 <span style={{ fontSize: 11, color: "#8c8c8c", fontWeight: 400 }}>▲</span>
          </div>
          <div style={{ fontSize: 12, color: "#8c8c8c", marginBottom: 16 }}>必填信息填写完整后，将显示审批流程；提交后通知管理员审批</div>
          <Space>
            <Button type="primary" loading={submitting} onClick={submit}>提交</Button>
            <Button onClick={() => { form.resetFields(); setFileList([]); }}>取消</Button>
          </Space>
        </Form>
      </div>

      <Card
        size="small"
        title={
          <Space wrap>
            <span>申请记录</span>
            <Segmented
              size="small"
              value={scopeFilter}
              onChange={(v) => setScopeFilter(v as string)}
              options={isAdmin ? [{ value: "我的", label: "我的" }, { value: "全部", label: `全部 ${records.length}` }] : [{ value: "我的", label: "我的申请" }]}
            />
            {scopeFilter === "全部" && (
              <Segmented
                size="small"
                value={recFilter}
                onChange={(v) => setRecFilter(v as string)}
                options={[
                  { value: "全部", label: "全部" },
                  { value: "待审批", label: `待审批 ${records.filter((x) => outingStatusOf(x) === "待审批").length}` },
                  { value: "已通过", label: "已通过" },
                  { value: "已驳回", label: "已驳回" },
                ]}
              />
            )}
          </Space>
        }
        style={{ marginTop: 16, maxWidth: 640 }}
        styles={{ body: { padding: "4px 16px" } }}
      >
        {visibleRecords.filter((x) => scopeFilter === "我的" || recFilter === "全部" || outingStatusOf(x) === recFilter).length === 0 && (
          <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="暂无申请记录" />
        )}
        {visibleRecords
          .filter((x) => scopeFilter === "我的" || recFilter === "全部" || outingStatusOf(x) === recFilter)
          .map((it) => {
            const on = parseOutingNote(it.note);
            const st = outingStatusOf(it);
            return (
          <div key={it.id} style={{ padding: "10px 0", borderBottom: "1px dashed #f0f0f0", display: "flex", justifyContent: "space-between", gap: 8, alignItems: "flex-start" }}>
            <div style={{ flex: 1 }}>
              <Space wrap size={6}>
                {it.group && <Tag color="blue">{it.group}</Tag>}
                <Text strong>{it.title}</Text>
                {it.assignee && <Tag>{it.assignee}</Tag>}
                <Tag color={st === "已通过" ? "green" : st === "已驳回" ? "red" : "orange"}>{st}</Tag>
              </Space>
              <div style={{ fontSize: 13, marginTop: 4, lineHeight: 1.9 }}>
                <div><Text type="secondary" style={{ fontSize: 12 }}>外出事由：</Text>{it.title}</div>
                {on.time && (
                  <div><Text type="secondary" style={{ fontSize: 12 }}>外出时间：</Text>{on.time[1]} ~ {on.time[2]}</div>
                )}
                {on.addr && (
                  <div><Text type="secondary" style={{ fontSize: 12 }}>外出地址：</Text>{on.addr[1]}</div>
                )}
                {on.att && (
                  <div><Text type="secondary" style={{ fontSize: 12 }}>拍照附件：</Text>{on.att[1]}</div>
                )}
                {!on.time && !on.addr && !on.att && on.raw && <div style={{ color: "#8c8c8c" }}>{on.raw}</div>}
              </div>
              {on.appr && (
                <div style={{ fontSize: 12, marginTop: 2 }}>
                  <Text type="secondary">审批意见：</Text>
                  <Text style={{ color: st === "已通过" ? "#52c41a" : st === "已驳回" ? "#ff4d4f" : undefined }}>{on.appr[1]}</Text>
                </div>
              )}
              {it.username === user?.username && st === "待审批" && (
                <div style={{ marginTop: 6 }}>
                  <Button size="small" onClick={async () => { try { await outingApi.remove(it.id); message.success("已撤回申请"); load(); } catch (e: any) { message.error(e?.response?.data?.detail || "撤回失败"); } }}>撤回</Button>
                </div>
              )}
              {isAdmin && st === "待审批" && (
                <div style={{ marginTop: 6 }}>
                  <Space size={4}>
                    <Button size="small" type="primary" loading={reviewingId === it.id} disabled={reviewingId !== null && reviewingId !== it.id} onClick={() => review(it, "已通过")}>通过</Button>
                    <Button size="small" danger disabled={reviewingId !== null} onClick={() => review(it, "已驳回")}>驳回</Button>
                  </Space>
                </div>
              )}
            </div>
            {(isAdmin || it.assignee === (user?.nickname || user?.username)) && (
              <Popconfirm title="确认删除该申请？" onConfirm={async () => { try { await adminRobotApi.deleteItem(it.id); message.success("已删除"); load(); } catch (e: any) { message.error(e?.response?.data?.detail || "删除失败"); } }}>
                <Button size="small" danger icon={<Trash2 size={13} />} />
              </Popconfirm>
            )}
          </div>
            );
          })}
      </Card>
    </Spin>
  );
}

function GenericChecklistModule({ category }: { category: string }) {
  const [groups, setGroups] = useState<{ group: string; items: any[] }[]>([]);
  const [loading, setLoading] = useState(false);
  const [modalOpen, setModalOpen] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [form] = Form.useForm();

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const res = await adminRobotApi.getTree();
      const cats: any[] = res?.data?.data?.categories || [];
      const cat = cats.find((c) => c.category === category);
      const g = Object.values(cat?.groups || {}).map((x: any) => ({ group: x.group || "", items: x.items || [] }));
      setGroups(g);
    } finally {
      setLoading(false);
    }
  }, [category]);

  useEffect(() => { load(); }, [load]);

  const submit = async () => {
    if (submitting) return;
    let v: any;
    try {
      v = await form.validateFields();
    } catch {
      return;
    }
    setSubmitting(true);
    try {
      await adminRobotApi.createItem({
        category,
        item_group: v.item_group || "",
        title: v.title,
        note: v.note,
        assignee: v.assignee,
      });
      message.success("事项已添加");
      setModalOpen(false);
      form.resetFields();
      load();
    } catch (e: any) {
      message.error(e?.response?.data?.detail || "添加失败");
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <Spin spinning={loading}>
      <div style={{ marginBottom: 12, display: "flex", justifyContent: "space-between" }}>
        <Text type="secondary">{category} · 事项清单</Text>
        <Button type="primary" onClick={() => setModalOpen(true)}>添加事项</Button>
      </div>
      {groups.length === 0 && <Empty description="暂无事项" />}
      {groups.map((g) => (
        <Card key={g.group || "default"} size="small" title={g.group || "事项"} style={{ marginBottom: 12 }}>
          {g.items.map((it) => (
            <div key={it.id} style={{ padding: "8px 0", borderBottom: "1px dashed #f0f0f0", display: "flex", justifyContent: "space-between", gap: 8 }}>
              <Space wrap>
                <Text strong>{it.title}</Text>
                {it.assignee && <Tag color="blue">{it.assignee}</Tag>}
                {it.status && statusTag(it.status)}
                {it.note && <Text type="secondary" style={{ fontSize: 12 }}>{it.note}</Text>}
              </Space>
              <Popconfirm title="确认删除该事项？" onConfirm={async () => { try { await adminRobotApi.deleteItem(it.id); message.success("已删除"); load(); } catch (e: any) { message.error(e?.response?.data?.detail || "删除失败"); } }}>
                <Button size="small" danger icon={<Trash2 size={13} />} />
              </Popconfirm>
            </div>
          ))}
        </Card>
      ))}
      <Modal title="添加事项" open={modalOpen} onOk={submit} confirmLoading={submitting} onCancel={() => { if (!submitting) setModalOpen(false); }} okText="添加" cancelText="取消">
        <Form form={form} layout="vertical">
          <Form.Item name="title" label="事项" rules={[{ required: true, message: "请输入事项" }]}><Input /></Form.Item>
          <Form.Item name="item_group" label="分组（可选）"><Input /></Form.Item>
          <Form.Item name="assignee" label="负责人（可选）"><Input /></Form.Item>
          <Form.Item name="note" label="备注（可选）"><TextArea rows={2} /></Form.Item>
        </Form>
      </Modal>
    </Spin>
  );
}

// ==================== 离职申请（审批板块） ====================
function OffboardApplyModule() {
  const [askOpen, setAskOpen] = useState(false);
  const [formOpen, setFormOpen] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [fileList, setFileList] = useState<any[]>([]);
  const [uploading, setUploading] = useState(false);
  const [form] = Form.useForm();

  const submit = async () => {
    const v = await form.validateFields();
    setSubmitting(true);
    try {
      // 上传离职申请附件（可选）
      let attUrl = "";
      let attName = "";
      if (fileList.length > 0 && fileList[0].originFileObj) {
        setUploading(true);
        try {
          const res = await oaApi.uploadResume(fileList[0].originFileObj);
          attUrl = res?.data?.data?.url || res?.data?.url || "";
          attName = fileList[0].name;
        } finally {
          setUploading(false);
        }
      }
      // 按层级通知：主管层→管理员层，基层→主管层（附件随通知传递）
      let notified = "";
      try {
        const r: any = await oaApi.offboardApply({
          reason: v.title,
          assignee: v.assignee,
          note: v.note,
          attachment_url: attUrl,
          attachment_name: attName,
        });
        notified = r?.data?.data?.notified || "";
      } catch {
        /* 通知失败不影响申请提交 */
      }
      message.success(notified ? `离职申请已提交，附件已随申请送达${notified}` : "离职申请已提交，请等待管理员审批");
      setFormOpen(false);
      setAskOpen(false);
      form.resetFields();
      setFileList([]);
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <Spin spinning={uploading} tip="附件上传中...">
      <Card style={{ marginBottom: 16 }}>
        <div style={{ textAlign: "center", padding: "12px 0 16px" }}>
          <Text strong style={{ fontSize: 16 }}>离职申请</Text>
          <div style={{ margin: "8px auto 0", maxWidth: 560 }}>
            <Text type="secondary" style={{ fontSize: 13 }}>
              感谢您一直以来对团队的辛勤付出与陪伴。如果经过慎重考虑，您决定开启新的旅程，
              我们完全理解并尊重您的选择。点击下方按钮提交离职申请（可上传离职申请附件），
              我们会尽快安排专人跟进您的交接与离职事宜。
            </Text>
          </div>
          <Button type="primary" style={{ marginTop: 14 }} onClick={() => setAskOpen(true)}>
            申请离职
          </Button>
        </div>
      </Card>
      {/* 亲切语气的确认弹窗 */}
      <Modal
        open={askOpen}
        onCancel={() => setAskOpen(false)}
        footer={[
          <Button key="no" onClick={() => setAskOpen(false)}>再想想</Button>,
          <Button key="yes" type="primary" danger onClick={() => { setAskOpen(false); setFormOpen(true); }}>
            填写离职申请
          </Button>,
        ]}
      >
        <div style={{ textAlign: "center", padding: "10px 0" }}>
          <div style={{ fontSize: 40 }}>🤝</div>
          <Text strong style={{ fontSize: 15, display: "block", marginTop: 8 }}>真的决定要离开我们了吗？</Text>
          <Text type="secondary" style={{ fontSize: 13, display: "block", marginTop: 10 }}>
            这段时间谢谢您的努力与陪伴，团队真的非常舍不得您。
            如果您已经做好了决定，我们会尊重并祝福您的选择；
            如果只是一时困扰，也欢迎随时和上级或人事聊聊，也许事情并没有那么糟。
          </Text>
        </div>
      </Modal>
      {/* 离职申请表单 */}
      <Modal title="填写离职申请" open={formOpen} onOk={submit} confirmLoading={submitting || uploading} onCancel={() => setFormOpen(false)} okText="提交申请" cancelText="取消">
        <Form form={form} layout="vertical">
          <Form.Item name="title" label="离职原因" rules={[{ required: true, message: "请填写离职原因" }]}>
            <TextArea rows={2} placeholder="请简单说明离职原因" />
          </Form.Item>
          <Form.Item name="assignee" label="交接负责人（可选）"><Input placeholder="请填写交接负责人姓名" /></Form.Item>
          <Form.Item name="note" label="备注（可选）"><TextArea rows={2} placeholder="期望离职日期或其他需要说明的事项" /></Form.Item>
          <Form.Item label="离职申请附件（可选）" extra="支持 PDF/图片/Word 等常见格式，附件将随申请一并送达主管或管理员">
            <Upload
              maxCount={1}
              fileList={fileList}
              beforeUpload={() => false}
              onRemove={() => setFileList([])}
              onChange={({ fileList: fl }: { fileList: any[] }) => setFileList(fl)}
            >
              <Button icon={<UploadIcon size={14} />}>选择附件</Button>
            </Upload>
          </Form.Item>
        </Form>
      </Modal>
    </Spin>
  );
}

// ==================== 请假申请（审批板块，飞书式时长） ====================

// 请假类型 → 时长单位（仿飞书：事假/年假按小时，病假按天）
const LEAVE_UNITS: Record<string, "小时" | "天"> = {
  事假: "小时",
  病假: "天",
  年假: "小时",
  调休: "小时",
  婚假: "天",
  产假: "天",
  丧假: "天",
  其他: "天",
};

function LeaveRequestModule() {
  const [rows, setRows] = useState<any[]>([]);
  const [extMap, setExtMap] = useState<Record<number, string>>({});
  const [timeAtMap, setTimeAtMap] = useState<Record<number, { start: string; end: string }>>({});
  const [quota, setQuota] = useState<any>(null);
  const [compDays, setCompDays] = useState<number | null>(null);
  const [loading, setLoading] = useState(false);
  const [open, setOpen] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [reviewingId, setReviewingId] = useState<number | null>(null);
  // 多选与批量操作
  const [selectedRowKeys, setSelectedRowKeys] = useState<React.Key[]>([]);
  // 月份筛选
  const [monthFilter, setMonthFilter] = useState<Dayjs | null>(null);
  const [form] = Form.useForm();
  const { user } = useAuth();
  const isAdmin = isAdminRole(user?.role);
  // 事假截图附件
  const [attFiles, setAttFiles] = useState<any[]>([]);
  const [attMap, setAttMap] = useState<Record<number, string[]>>({});
  const [shotOpen, setShotOpen] = useState(false);
  const [shotUrls, setShotUrls] = useState<string[]>([]);
  // 主管代请
  const [proxyItems, setProxyItems] = useState<{ key: number; name: string; leaveType: string; reason: string; start: Dayjs | null; end: Dayjs | null }[]>([]);
  const [empOptions, setEmpOptions] = useState<{ value: string; label: string }[]>([]);
  const [empLoading, setEmpLoading] = useState(false);
  const proxyKeyRef = useRef(1);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const res: any = await oaApi.listLeaves(isAdmin ? "all" : "mine");
      setRows(res?.data?.data || res?.data || []);
      const extRes: any = await oaApi.listLeaveExt();
      const m: Record<number, string> = {};
      const tm: Record<number, { start: string; end: string }> = {};
      for (const e of extRes?.data?.data || []) {
        m[e.leave_id] = `${e.duration}${e.unit}`;
        if (e.start_at || e.end_at) tm[e.leave_id] = { start: e.start_at || "", end: e.end_at || "" };
      }
      // 主管代请：时段存在 attachments 的 proxy_start_at/proxy_end_at，作为时间兜底（兼容 JSON 字符串）
      for (const r of res?.data?.data || res?.data || []) {
        let att = r.attachments;
        if (typeof att === "string") { try { att = JSON.parse(att); } catch { att = {}; } }
        if (!tm[r.id] && att?.proxy_start_at) {
          tm[r.id] = { start: att.proxy_start_at, end: att.proxy_end_at || att.proxy_start_at };
        }
      }
      setExtMap(m);
      setTimeAtMap(tm);
      // 附件（事假截图 / 主管代请凭证）
      try {
        const ids = (res?.data?.data || res?.data || []).map((r: any) => r.id).filter(Boolean);
        if (ids.length) {
          const am: any = await oaApi.leaveAttachmentsMap(ids);
          setAttMap(am?.data?.data || {});
        } else setAttMap({});
      } catch {
        setAttMap({});
      }
    } finally {
      setLoading(false);
    }
  }, [isAdmin]);

  useEffect(() => { load(); }, [load]);
  useEffect(() => {
    oaApi.getLeaveQuota().then((r: any) => setQuota(r?.data?.data || null)).catch(() => {});
    oaApi.compDays().then((r: any) => setCompDays(r?.data?.data?.days ?? null)).catch(() => {});
  }, []);

  // 所选类型的时长单位
  const watchType = Form.useWatch("leave_type", form);
  const watchStart = Form.useWatch("startTime", form);
  const watchEnd = Form.useWatch("endTime", form);
  const unit = watchType ? LEAVE_UNITS[watchType] || "天" : "小时";
  // 自动计算时长（飞书式）：按每天工作时段 09:00~18:00 的重叠折算，单日封顶 8 小时（跨 N 天最多 8N 小时）
  const autoDuration = useMemo(() => {
    if (!watchStart || !watchEnd) return null;
    const minutes = watchEnd.diff(watchStart, "minute");
    if (minutes <= 0) return null;
    if (unit === "天") {
      return Math.min(Math.max(1, Math.ceil(minutes / 480)), watchEnd.diff(watchStart, "day") + 1);
    }
    // 逐日只计工作时段 09:00~12:30 与 14:00~18:30 的重叠（合计 8 小时/天）
    let total = 0;
    const dayMs = 24 * 60 * 60 * 1000;
    const firstDay = watchStart.startOf("day");
    const dayCount = Math.floor((watchEnd.startOf("day").valueOf() - firstDay.valueOf()) / dayMs);
    for (let i = 0; i <= dayCount; i++) {
      const base = firstDay.add(i, "day");
      for (const [sh, sm, eh, em] of [[9, 0, 12, 30], [14, 0, 18, 30]] as const) {
        const ws = base.hour(sh).minute(sm);
        const we = base.hour(eh).minute(em);
        const s = watchStart.isAfter(ws) ? watchStart : ws;
        const e = watchEnd.isBefore(we) ? watchEnd : we;
        if (e.isAfter(s)) total += e.diff(s, "minute");
      }
    }
    const hours = Math.round((total / 60) * 2) / 2;
    return Math.max(0.5, hours);
  }, [watchStart, watchEnd, unit]);

  // 选好日期后自动带出时长（可手动修改）
  useEffect(() => {
    if (autoDuration != null) form.setFieldValue("duration", autoDuration);
  }, [autoDuration, form]);

  const submit = async () => {
    const v = await form.validateFields();
    setSubmitting(true);
    try {
      // 主管代请：循环提交每条代请记录
      if (v.leave_type === "主管代请") {
        if (!proxyItems.length) { message.error("请先点击「新增员工」添加代请记录"); return; }
        for (const it of proxyItems) {
          if (!it.name) { message.error("存在未选择员工的代请记录"); return; }
          if (!it.start || !it.end) { message.error(`请补全「${it.name}」的开始/结束时间`); return; }
          if (it.end.isBefore(it.start)) { message.error(`「${it.name}」的结束时间不能早于开始时间`); return; }
        }
        const r: any = await oaApi.proxyCreateLeave({
          items: proxyItems.map((it) => ({
            username: it.name,
            nickname: it.name,
            leave_type: it.leaveType || "事假",
            reason: it.reason || "",
            start_at: it.start!.format("YYYY-MM-DD HH:mm"),
            end_at: it.end!.format("YYYY-MM-DD HH:mm"),
          })),
        });
        message.success(`主管代请已提交（${r?.data?.data?.created ?? proxyItems.length} 条），等待审批`);
        setProxyItems([]);
        setOpen(false);
        form.resetFields();
        load();
        return;
      }

      const start: string = v.startTime.format("YYYY-MM-DD");
      const end: string = v.endTime.format("YYYY-MM-DD");
      const startAt: string = v.startTime.format("YYYY-MM-DD HH:mm");
      const endAt: string = v.endTime.format("YYYY-MM-DD HH:mm");
      const duration = v.duration ?? autoDuration ?? 1;
      const leaveUnit = LEAVE_UNITS[v.leave_type] || "天";
      // 时长/时段随假单一起提交，后端同事务写 oa_leave_ext（导出请假时长以此为准）
      const created: any = await oaApi.createLeave({
        leave_type: v.leave_type,
        start_date: start,
        end_date: end,
        reason: v.reason,
        duration: Number(duration),
        unit: leaveUnit,
        start_at: startAt,
        end_at: endAt,
      });
      // 附件关联（优先用接口返回的新假单 id；旧后端不返回 id 时回退到列表匹配）
      try {
        let leaveId: number | undefined = created?.data?.data?.id;
        if (!leaveId) {
          const list: any = await oaApi.listLeaves("mine");
          const mine = list?.data?.data || list?.data || [];
          // 日期可能带时间后缀（序列化差异），统一取前 10 位比较；列表按 id 倒序，find 命中最新一条
          const latest = mine.find((r: any) => r.leave_type === v.leave_type && String(r.start_date || "").slice(0, 10) === start && String(r.end_date || "").slice(0, 10) === end);
          leaveId = latest?.id;
          if (leaveId) {
            await oaApi.saveLeaveExt({ leave_id: leaveId, duration: Number(duration), unit: leaveUnit, start_at: startAt, end_at: endAt });
          }
        }
        // 事假：保存通知部门主管截图
        if (leaveId && v.leave_type === "事假") {
          const urls = attFiles.map((f: any) => f.url).filter(Boolean);
          if (urls.length) await oaApi.saveLeaveAttachments({ leave_id: leaveId, attachments: urls });
        }
      } catch {
        /* 附件关联失败不影响申请（时长已随主单保存） */
      }
      message.success("请假申请已提交，等待审批");
      setOpen(false);
      form.resetFields();
      setAttFiles([]);
      load();
      oaApi.getLeaveQuota().then((r: any) => setQuota(r?.data?.data || null)).catch(() => {});
    } finally {
      setSubmitting(false);
    }
  };

  // 主管代请：拉取员工列表
  const loadEmployees = useCallback(async () => {
    if (empOptions.length) return;
    setEmpLoading(true);
    try {
      const r: any = await departmentsApi.getAllUsers();
      const list: any[] = r?.data?.data || r?.data || [];
      setEmpOptions(list.filter((u: any) => u.username !== user?.username).map((u: any) => ({ value: u.username, label: u.nickname ? `${u.nickname}（${u.username}）` : u.username })));
    } catch {
      setEmpOptions([]);
    } finally {
      setEmpLoading(false);
    }
  }, [empOptions.length, user?.username]);

  useEffect(() => {
    if (watchType === "主管代请") loadEmployees();
  }, [watchType, loadEmployees]);

  const addProxyItem = () => {
    setProxyItems((prev) => [...prev, { key: proxyKeyRef.current++, name: "", leaveType: "事假", reason: "", start: null, end: null }]);
  };

  const updateProxyItem = (key: number, patch: Partial<{ name: string; leaveType: string; reason: string; start: Dayjs | null; end: Dayjs | null }>) => {
    setProxyItems((prev) => prev.map((it) => (it.key === key ? { ...it, ...patch } : it)));
  };

  // 事假截图上传
  const uploadShot = async (opts: any) => {
    const fd = new FormData();
    fd.append("file", opts.file as File);
    try {
      const r: any = await apiClient.post("/upload/image", fd, { headers: { "Content-Type": "multipart/form-data" } });
      const url = pickUrl(r);
      if (!url) throw new Error("no url");
      opts.onSuccess?.(url, opts.file);
    } catch {
      opts.onError?.(new Error("上传失败"), opts.file);
      message.error("截图上传失败");
    }
  };

  // 调休请假联动：通过扣调休、驳回/删除恢复（时长文本折算天数，8小时=1天）
  // 无 ext 时长的请假单（如主管代请）：按开始/结束时段现算工作时长（每天只计 09:00~12:30 与 14:00~18:30，合计 8 小时）
  const workDurOf = (tm?: { start: string; end: string }): string | null => {
    if (!tm?.start || !tm?.end) return null;
    const s = dayjs(tm.start.slice(0, 16));
    const e = dayjs(tm.end.slice(0, 16));
    if (!s.isValid() || !e.isValid() || !e.isAfter(s)) return null;
    let total = 0;
    const dayCount = e.startOf("day").diff(s.startOf("day"), "day");
    for (let i = 0; i <= dayCount; i++) {
      const base = s.startOf("day").add(i, "day");
      for (const [sh, sm, eh, em] of [[9, 0, 12, 30], [14, 0, 18, 30]] as const) {
        const ws = base.hour(sh).minute(sm);
        const we = base.hour(eh).minute(em);
        const os = s.isAfter(ws) ? s : ws;
        const oe = e.isBefore(we) ? e : we;
        if (oe.isAfter(os)) total += oe.diff(os, "minute");
      }
    }
    return `${Math.max(0.5, Math.round((total / 60) * 2) / 2)}小时`;
  };
  const review = async (id: number, status: "已通过" | "已驳回") => {
    if (reviewingId !== null) return;
    let note: string | undefined;
    if (status === "已驳回") {
      note = window.prompt("请输入驳回原因（可选）") || undefined;
    }
    setReviewingId(id);
    try {
      // 考勤联动、调休扣减/恢复已由后端审批接口在同一事务内完成
      await oaApi.reviewLeave(id, { status, approve_note: note });
      oaApi.compDays().then((r: any) => setCompDays(r?.data?.data?.days ?? null)).catch(() => {});
      message.success(status === "已通过" ? "已通过该请假申请" : "已驳回该请假申请");
      load();
    } catch (e: any) {
      message.error(e?.response?.data?.detail || "审批失败");
    } finally {
      setReviewingId(null);
    }
  };

  // 批量审批（仅管理员，只处理选中的「待审批」记录）
  const batchReview = (status: "已通过" | "已驳回") => {
    const ids = rows
      .filter((r: any) => selectedRowKeys.includes(r.id) && r.status === "待审批")
      .map((r: any) => r.id);
    if (!ids.length) {
      message.warning("请先勾选待审批的请假单");
      return;
    }
    let note: string | undefined;
    if (status === "已驳回") {
      const input = window.prompt(`批量驳回 ${ids.length} 条请假申请，请输入驳回原因（可选）`);
      if (input === null) return;
      note = input || undefined;
    }
    Modal.confirm({
      title: `确认批量${status === "已通过" ? "通过" : "驳回"} ${ids.length} 条请假申请？`,
      content: status === "已驳回" && note ? `驳回原因：${note}` : undefined,
      okText: "确认",
      cancelText: "取消",
      onOk: async () => {
        setReviewingId(-1);
        let ok = 0;
        const failed: string[] = [];
        for (const id of ids) {
          try {
            await oaApi.reviewLeave(id, { status, approve_note: note });
            ok += 1;
          } catch (e: any) {
            const r = rows.find((x: any) => x.id === id);
            failed.push(`${r?.nickname || r?.username || id}：${e?.response?.data?.detail || "失败"}`);
          }
        }
        setReviewingId(null);
        oaApi.compDays().then((r: any) => setCompDays(r?.data?.data?.days ?? null)).catch(() => {});
        setSelectedRowKeys([]);
        await load();
        if (failed.length) {
          message.warning(`成功 ${ok} 条，失败 ${failed.length} 条：${failed.slice(0, 3).join("；")}`, 6);
        } else {
          message.success(`已批量${status === "已通过" ? "通过" : "驳回"} ${ok} 条请假申请`);
        }
      },
    });
  };

  // 批量删除（管理员删除任意记录；普通用户撤销自己的待审批记录）
  const batchDelete = () => {
    const ids = rows
      .filter((r: any) => selectedRowKeys.includes(r.id) && (isAdmin || r.status === "待审批"))
      .map((r: any) => r.id);
    if (!ids.length) {
      message.warning(isAdmin ? "请先勾选要删除的请假单" : "请先勾选待审批的请假单（已审批的不可撤销）");
      return;
    }
    Modal.confirm({
      title: isAdmin ? `确认删除选中的 ${ids.length} 条请假单？` : `确认撤销选中的 ${ids.length} 条请假单？`,
      content: "删除/撤销后将同步处理关联审批流程与考勤/调休数据，请谨慎操作。",
      okText: isAdmin ? "确认删除" : "确认撤销",
      okButtonProps: { danger: true },
      cancelText: "取消",
      onOk: async () => {
        let ok = 0;
        const failed: string[] = [];
        for (const id of ids) {
          try {
            await oaApi.deleteLeave(id);
            ok += 1;
          } catch (e: any) {
            const r = rows.find((x: any) => x.id === id);
            failed.push(`${r?.nickname || r?.username || id}：${e?.response?.data?.detail || "失败"}`);
          }
        }
        setSelectedRowKeys([]);
        await load();
        if (failed.length) {
          message.warning(`成功 ${ok} 条，失败 ${failed.length} 条：${failed.slice(0, 3).join("；")}`, 6);
        } else {
          message.success(`已${isAdmin ? "删除" : "撤销"} ${ok} 条请假单`);
        }
      },
    });
  };

  // 按月份筛选（请假时间段与所选月份有交集即展示）
  const filteredRows = useMemo(() => {
    if (!monthFilter) return rows;
    const mStart = monthFilter.startOf("month");
    const mEnd = monthFilter.endOf("month");
    return rows.filter((r: any) => {
      const s = dayjs(timeAtMap[r.id]?.start || r.start_date);
      if (!s.isValid()) return false;
      const eRaw = dayjs(timeAtMap[r.id]?.end || r.end_date || r.start_date);
      const e = eRaw.isValid() ? eRaw : s;
      return !s.isAfter(mEnd, "day") && !e.isBefore(mStart, "day");
    });
  }, [rows, monthFilter, timeAtMap]);

  const leaveStatusTag = (s: string) => {
    const map: Record<string, { c: string; t: string }> = {
      待审批: { c: "orange", t: "待审批" },
      已通过: { c: "green", t: "已通过" },
      已驳回: { c: "red", t: "已驳回" },
    };
    const m = map[s] || { c: "default", t: s };
    return <Tag color={m.c}>{m.t}</Tag>;
  };

  const typeColor: Record<string, string> = { 事假: "blue", 病假: "red", 年假: "green", 调休: "cyan", 婚假: "purple", 产假: "magenta", 丧假: "gray", 其他: "default", 主管代请: "geekblue" };

  // 额度统计芯片：左侧色条 + 大数字（等宽数字字体特性，避免跳动）
  const statChip = (label: string, value: React.ReactNode, color: string, suffix = "天", extra?: React.ReactNode) => (
    <div
      style={{
        display: "flex", alignItems: "baseline", gap: 7,
        background: "linear-gradient(180deg, #ffffff 0%, #fbfcfe 100%)",
        border: "1px solid #eef0f4", borderLeft: `3px solid ${color}`,
        borderRadius: 10, padding: "9px 16px 9px 13px",
        boxShadow: "0 1px 3px rgba(31,35,41,0.05)",
      }}
    >
      <span style={{ fontSize: 12, color: "#8f959e", letterSpacing: "0.03em", whiteSpace: "nowrap" }}>{label}</span>
      <span
        style={{
          fontSize: 24, fontWeight: 700, color, lineHeight: 1,
          fontVariantNumeric: "tabular-nums", letterSpacing: "-0.02em",
          fontFamily: '"Helvetica Neue", "DIN Alternate", Arial, sans-serif',
        }}
      >
        {value}
      </span>
      <span style={{ fontSize: 12, color: "#a8adb5", whiteSpace: "nowrap" }}>{suffix}</span>
      {extra}
    </div>
  );

  return (
    <Spin spinning={loading}>
      {/* 飞书式额度概览（统计芯片风格） */}
      <div style={{ marginBottom: 14, display: "flex", justifyContent: "space-between", alignItems: "center", gap: 12, flexWrap: "wrap" }}>
        <div style={{ display: "flex", gap: 10, flexWrap: "wrap", alignItems: "stretch" }}>
          {quota && (
            <>
              {statChip("年假总额度", quota.annual_days, "#3370ff")}
              {statChip("已休", quota.used_days, "#646a73")}
              {statChip("年假剩余", quota.remaining_days, quota.remaining_days > 0 ? "#16a34a" : "#e5484d")}
            </>
          )}
          {compDays != null && (
            <Tooltip title="休息日/放假节点上班（考勤记录正常）每天自动累计 1 天调休；调休请假审批通过后自动扣除">
              <div style={{ cursor: "help" }}>
                {statChip("调休余额", compDays, "#f59e0b", "天",
                  <span style={{ fontSize: 11, color: "#c4c9d0", alignSelf: "center", marginLeft: 2 }}>ⓘ</span>)}
              </div>
            </Tooltip>
          )}
        </div>
        <Space wrap>
          <DatePicker
            picker="month"
            allowClear
            placeholder="选择月份"
            format="YYYY年MM月"
            value={monthFilter}
            onChange={(v) => { setMonthFilter(v); setSelectedRowKeys([]); }}
            style={{ width: 150 }}
          />
          {selectedRowKeys.length > 0 && (
            <>
              <Text type="secondary" style={{ fontSize: 12 }}>已选 {selectedRowKeys.length} 条</Text>
              {isAdmin && (
                <>
                  <Button size="small" type="primary" disabled={reviewingId !== null} onClick={() => batchReview("已通过")}>批量通过</Button>
                  <Button size="small" danger disabled={reviewingId !== null} onClick={() => batchReview("已驳回")}>批量驳回</Button>
                </>
              )}
              <Button size="small" danger icon={<Trash2 size={13} />} onClick={batchDelete}>{isAdmin ? "批量删除" : "批量撤销"}</Button>
              <Button size="small" onClick={() => setSelectedRowKeys([])}>取消选择</Button>
            </>
          )}
          <Button type="primary" onClick={() => setOpen(true)}>申请请假</Button>
        </Space>
      </div>
      <Table
        rowKey="id"
        size="small"
        dataSource={filteredRows}
        rowSelection={{
          selectedRowKeys,
          onChange: (keys) => setSelectedRowKeys(keys),
          preserveSelectedRowKeys: true,
        }}
        pagination={{
          defaultPageSize: 10,
          showSizeChanger: true,
          pageSizeOptions: [10, 20, 50, 100],
          showTotal: (t) => `共 ${t} 条`,
        }}
        columns={[
          ...(isAdmin ? [{ title: "申请人", dataIndex: "nickname", width: 100, render: (v: string, r: any) => v || r.username }] : []),
          { title: "请假类型", dataIndex: "leave_type", width: 100, render: (v: string) => <Tag color={typeColor[v] || "default"}>{v}</Tag> },
          { title: "时长", width: 90, render: (_: any, r: any) => extMap[r.id] || workDurOf(timeAtMap[r.id]) || "—" },
          { title: "开始时间", dataIndex: "start_date", width: 150, render: (v: string, r: any) => timeAtMap[r.id]?.start || v },
          { title: "结束时间", dataIndex: "end_date", width: 150, render: (v: string, r: any) => timeAtMap[r.id]?.end || v },
          { title: "事由", dataIndex: "reason", ellipsis: true, render: (v: string) => v || "—" },
          {
            title: "附件",
            width: 90,
            render: (_: any, r: any) =>
              (attMap[r.id] || []).length ? (
                <Button size="small" onClick={() => { setShotUrls(attMap[r.id]); setShotOpen(true); }}>查看</Button>
              ) : (
                "—"
              ),
          },
          { title: "状态", dataIndex: "status", width: 90, render: (v: string) => leaveStatusTag(v) },
          { title: "审批人", dataIndex: "approver", width: 90, render: (v: string) => v || "—" },
          ...(isAdmin
            ? [
                {
                  title: "操作",
                  width: 130,
                  render: (_: any, r: any) =>
                    r.status === "待审批" ? (
                      <Space size={4}>
                        <Button size="small" type="primary" loading={reviewingId === r.id} disabled={reviewingId !== null && reviewingId !== r.id} onClick={() => review(r.id, "已通过")}>通过</Button>
                        <Button size="small" danger disabled={reviewingId !== null} onClick={() => review(r.id, "已驳回")}>驳回</Button>
                      </Space>
                    ) : (
                      <Button size="small" danger icon={<Trash2 size={13} />} onClick={async () => { await oaApi.deleteLeave(r.id); message.success("已删除"); load(); }} />
                    ),
                },
              ]
            : []),
        ]}
      />
      <Modal title="申请请假" open={open} onOk={submit} confirmLoading={submitting} onCancel={() => { setOpen(false); setAttFiles([]); setProxyItems([]); }} okText="提交申请" cancelText="取消" width={680}>
        <Form form={form} layout="vertical" initialValues={{ leave_type: "事假" }}>
          <Form.Item name="leave_type" label="请假类型" rules={[{ required: true, message: "请选择请假类型" }]}>
            <Select
              options={[...Object.keys(LEAVE_UNITS).map((t) => ({ value: t, label: t })), { value: "主管代请", label: "主管代请（主管代员工提交）" }]}
              placeholder="请选择"
            />
          </Form.Item>

          {watchType === "主管代请" ? (
            <>
              <Alert type="info" showIcon style={{ marginBottom: 12 }} message="主管代请：为每名员工选择并填写一条代请记录，可点击「新增员工」添加更多记录" />
              <div style={{ display: "flex", justifyContent: "flex-end", marginBottom: 4 }}>
                <Button icon={<Plus size={14} />} onClick={() => { loadEmployees(); addProxyItem(); }}>新增员工</Button>
              </div>
              {proxyItems.map((it, idx) => (
                <Card key={it.key} size="small" style={{ marginTop: 8 }} title={<Text strong>代请记录 {idx + 1}</Text>} extra={<Button size="small" danger icon={<Trash2 size={13} />} onClick={() => setProxyItems((prev) => prev.filter((p) => p.key !== it.key))} />}>
                  <Select
                    showSearch
                    optionFilterProp="label"
                    loading={empLoading}
                    options={empOptions}
                    placeholder="选择员工"
                    style={{ width: "100%", marginBottom: 8 }}
                    value={it.name || undefined}
                    onSelect={(v: any) => updateProxyItem(it.key, { name: v })}
                  />
                  <Select
                    options={Object.keys(LEAVE_UNITS).map((t) => ({ value: t, label: t }))}
                    placeholder="请假类型"
                    style={{ width: "100%", marginBottom: 8 }}
                    value={it.leaveType || "事假"}
                    onChange={(v: string) => updateProxyItem(it.key, { leaveType: v })}
                  />
                  <Input placeholder="请假事由" value={it.reason} onChange={(e) => updateProxyItem(it.key, { reason: e.target.value })} style={{ marginBottom: 8 }} />
                  <Space wrap>
                    <DatePicker
                      showTime={{ format: "HH:mm" }}
                      format="YYYY-MM-DD HH:mm"
                      minuteStep={30}
                      placeholder="开始时间"
                      value={it.start}
                      onChange={(d) => updateProxyItem(it.key, { start: d })}
                    />
                    <DatePicker
                      showTime={{ format: "HH:mm" }}
                      format="YYYY-MM-DD HH:mm"
                      minuteStep={30}
                      placeholder="结束时间"
                      value={it.end}
                      onChange={(d) => updateProxyItem(it.key, { end: d })}
                    />
                  </Space>
                </Card>
              ))}
            </>
          ) : (
            <>
              {watchType === "年假" && quota && (
                <Alert
                  type={quota.remaining_days * 8 >= (autoDuration || 0) ? "info" : "warning"}
                  showIcon
                  style={{ marginBottom: 12 }}
                  message={`本年度年假剩余 ${quota.remaining_days} 天（${quota.annual_days} 天额度，已休 ${quota.used_days} 天），时长以小时折算（8小时 = 1天）`}
                />
              )}
              <Form.Item name="startTime" label="开始时间" rules={[{ required: true, message: "请选择开始时间" }]}>
                <DatePicker showTime={{ format: "HH:mm" }} format="YYYY-MM-DD HH:mm" minuteStep={30} style={{ width: "100%" }} placeholder="请选择开始时间" />
              </Form.Item>
              <Form.Item name="endTime" label="结束时间" rules={[{ required: true, message: "请选择结束时间" }]}>
                <DatePicker showTime={{ format: "HH:mm" }} format="YYYY-MM-DD HH:mm" minuteStep={30} style={{ width: "100%" }} placeholder="请选择结束时间" />
              </Form.Item>
              <Form.Item name="duration" label="请假时长（自动计算可修改）" rules={[{ required: true, message: "请填写请假时长" }]}>
                <InputNumber style={{ width: 160 }} min={0.5} step={unit === "天" ? 1 : 0.5} addonAfter={unit} />
              </Form.Item>
              <Form.Item
                name="reason"
                label="请假事由"
                rules={[
                  {
                    validator: (_: any, v: string) => {
                      if (watchType === "事假" && (!v || v.trim().length < 10)) {
                        return Promise.reject("事假请假事由不得少于10个字，请详细说明");
                      }
                      return Promise.resolve();
                    },
                  },
                ]}
              >
                <TextArea rows={2} placeholder={watchType === "事假" ? "请填写请假事由（不少于10个字）" : "请填写请假事由（可选）"} />
              </Form.Item>
              {watchType === "事假" && (
                <Form.Item label="通知部门主管截图" tooltip="上传与部门主管沟通请假的聊天截图，供管理层审批时查看">
                  <Upload
                    listType="picture-card"
                    multiple
                    fileList={attFiles}
                    customRequest={uploadShot}
                    onChange={({ fileList: fl }) =>
                      setAttFiles(fl.map((f: any) => (f.response && typeof f.response === "string" ? { ...f, url: f.response, status: "done", response: undefined } : f)))
                    }
                    onRemove={(f: any) => setAttFiles((prev) => prev.filter((p) => p.uid !== f.uid))}
                    accept="image/*"
                  >
                    {attFiles.length < 6 && (
                      <div>
                        <UploadIcon size={20} />
                        <div style={{ marginTop: 6, fontSize: 12 }}>上传截图</div>
                      </div>
                    )}
                  </Upload>
                </Form.Item>
              )}
            </>
          )}
        </Form>
      </Modal>

      {/* 截图查看弹窗 */}
      <Modal title="请假截图" open={shotOpen} onCancel={() => setShotOpen(false)} footer={null} width={720}>
        <Image.PreviewGroup>
          <div style={{ display: "flex", flexWrap: "wrap", gap: 12 }}>
            {shotUrls.map((u, i) => (
              <Image key={i} src={u} width={200} style={{ borderRadius: 6 }} />
            ))}
          </div>
        </Image.PreviewGroup>
      </Modal>
    </Spin>
  );
}

// ==================== 绩效板块 ====================

/** 轻量富文本编辑器（汇报章节用）：加粗/斜体/下划线/标题/列表/引用/撤销重做/清除格式，输出 HTML */
function RichTextEditor({ value = "", onChange }: { value?: string; onChange?: (v: string) => void }) {
  const emit = (v: string) => onChange?.(v);
  const ref = useRef<HTMLDivElement>(null);
  const imgInputRef = useRef<HTMLInputElement>(null);
  const [imgUploading, setImgUploading] = useState(false);
  useEffect(() => {
    if (ref.current && ref.current.innerHTML !== (value || "")) ref.current.innerHTML = value || "";
  }, [value]);
  const insertImgUrl = (url: string) => {
    ref.current?.focus();
    document.execCommand("insertImage", false, url);
    emit(ref.current?.innerHTML || "");
  };
  const exec = (cmd: string, arg?: string) => {
    if (cmd === "__img__") {
      // 本地上传图片（附件方式）：选择文件 → 上传服务器 → 插入图片
      imgInputRef.current?.click();
      return;
    }
    ref.current?.focus();
    document.execCommand(cmd, false, arg);
    emit(ref.current?.innerHTML || "");
  };
  const uploadImg = async (file: File) => {
    if (!file.type.startsWith("image/")) { message.warning("请选择图片文件"); return; }
    if (file.size > 10 * 1024 * 1024) { message.warning("图片大小不能超过 10MB"); return; }
    setImgUploading(true);
    try {
      const fd = new FormData();
      fd.append("file", file);
      const r: any = await apiClient.post("/upload/image", fd, { headers: { "Content-Type": "multipart/form-data" } });
      const url = pickUrl(r);
      if (url) {
        insertImgUrl(url);
        message.success("图片已上传并插入");
      } else {
        message.error("上传失败");
      }
    } catch (e: any) {
      message.error(e?.response?.data?.detail || "图片上传失败");
    } finally {
      setImgUploading(false);
    }
  };
  const btn = (label: React.ReactNode, cmd: string, arg?: string, title?: string) => (
    <Button
      size="small"
      type="text"
      title={title}
      onMouseDown={(e) => e.preventDefault()}
      onClick={() => exec(cmd, arg)}
      style={{ minWidth: 26, padding: "0 6px" }}
    >
      {label}
    </Button>
  );
  return (
    <div style={{ border: "1px solid #d9d9d9", borderRadius: 8, overflow: "hidden" }}>
      <div style={{ borderBottom: "1px solid #f0f0f0", padding: 2, background: "#fafafa", display: "flex", flexWrap: "wrap", gap: 2 }}>
        {btn(<b>B</b>, "bold", undefined, "加粗")}
        {btn(<i style={{ fontFamily: "Georgia, serif" }}>I</i>, "italic", undefined, "斜体")}
        {btn(<u>U</u>, "underline", undefined, "下划线")}
        {btn(<b style={{ color: "#3370ff" }}>H</b>, "formatBlock", "<h2>", "小标题")}
        {btn("¶", "formatBlock", "<p>", "正文")}
        {btn("•", "insertUnorderedList", undefined, "无序列表")}
        {btn("1.", "insertOrderedList", undefined, "有序列表")}
        {btn("❝", "formatBlock", "<blockquote>", "引用")}
        {btn(imgUploading ? "⏳" : "🖼", "__img__", undefined, "上传图片（本地选择，≤10MB）")}
        {btn("↺", "undo", undefined, "撤销")}
        {btn("↻", "redo", undefined, "重做")}
        {btn(<span style={{ color: "#d03a3f" }}>✕</span>, "removeFormat", undefined, "清除格式")}
      </div>
      <div
        ref={ref}
        contentEditable
        suppressContentEditableWarning
        style={{ minHeight: 96, padding: "8px 12px", fontSize: 13, outline: "none", lineHeight: 1.7 }}
        onInput={() => emit(ref.current?.innerHTML || "")}
        onBlur={() => emit(ref.current?.innerHTML || "")}
      />
      <input
        ref={imgInputRef}
        type="file"
        accept="image/*"
        style={{ display: "none" }}
        onChange={(e) => {
          const f = e.target.files?.[0];
          if (f) uploadImg(f);
          e.target.value = "";
        }}
      />
    </div>
  );
}

function PerformanceModule({ panel }: { panel: "att" | "biz" | "report" }) {
  const { user } = useAuth();
  const isAdmin = isAdminRole(user?.role);
  const category = panel === "att" ? "考勤绩效" : "业绩绩效";
  const [month, setMonth] = useState(dayjs().format("YYYY-MM"));
  // 导出考勤加班表的日期区间（默认当前考勤月整月；切换月份时同步重置为该月）
  const [exportRange, setExportRange] = useState<[Dayjs, Dayjs]>([
    dayjs().startOf("month"), dayjs().endOf("month"),
  ]);
  useEffect(() => {
    setExportRange([dayjs(month).startOf("month"), dayjs(month).endOf("month")]);
  }, [month]);
  const [loading, setLoading] = useState(false);
  const [grouped, setGrouped] = useState<any[]>([]);
  const [mine, setMine] = useState<any>(null);
  // 打分弹窗
  const [scoreModal, setScoreModal] = useState<{ open: boolean; userId?: number; userName?: string }>({ open: false });
  const [reportSubmitting, setReportSubmitting] = useState<string | null>(null);
  const [scoreSaving, setScoreSaving] = useState(false);
  const [deletingId, setDeletingId] = useState<string | null>(null);
  const [scoreForm] = Form.useForm();
  // 汇报（飞书汇报风格）
  const [reportEditor, setReportEditor] = useState<{
    open: boolean; rid?: number; userId?: number; userName?: string;
    rtype: string; title: string; sections: { name: string; text: string }[];
    allowAtt: boolean; attachments: { name: string; url: string }[]; status: string; rich?: boolean;
  }>({ open: false, rtype: "月报", title: "", sections: [{ name: "汇报内容", text: "" }], allowAtt: true, attachments: [], status: "已提交", rich: false });
  // 汇报种类（可设置，含章节模板/附件栏）
  const [reportTypes, setReportTypes] = useState<any[]>([]);
  const [typeModal, setTypeModal] = useState(false);
  const [newTypeName, setNewTypeName] = useState("");
  // 种类章节编辑（设置弹窗内）
  const [typeEdit, setTypeEdit] = useState<Record<number, { sections: { name: string; text?: string }[]; allow: boolean; rich: boolean; due?: number | null }>>({});
  // 管理员视图：左侧员工列表（搜索/排序/部门分组）+ 右侧内容看板
  const [selId, setSelId] = useState<number | null>(null);
  const [keyword, setKeyword] = useState("");
  const [sortMode, setSortMode] = useState<"alpha" | "dept">("alpha");

  const loadTypes = useCallback(async () => {
    try {
      const r: any = await perfApi.reportTypes();
      setReportTypes(r?.data?.data || []);
    } catch {
      setReportTypes([]);
    }
  }, []);
  useEffect(() => { if (panel === "report") loadTypes(); }, [panel, loadTypes]);

  const tplSectionsOf = (rtype: string) => {
    const t = reportTypes.find((x) => x.name === rtype);
    const names: string[] = t?.sections?.length ? t.sections.map((s: any) => s.name) : ["汇报内容", "其他"];
    return { sections: names.map((n) => ({ name: n, text: "" })), allow: !!t?.allow_attachment, rich: !!t?.rich_text };
  };

  const openNewReport = (userId?: number, userName?: string, rtype?: string) => {
    const typeName = rtype || reportTypes[0]?.name || "月报";
    const tpl = tplSectionsOf(typeName);
    setReportEditor({ open: true, userId, userName, rtype: typeName, title: "", sections: tpl.sections, allowAtt: tpl.allow, attachments: [], status: "已提交", rich: tpl.rich });
  };
  const submitReport = async (status: string) => {
    if (reportSubmitting) return;
    if (!reportEditor.title.trim()) { message.warning("请填写汇报标题"); return; }
    setReportSubmitting(status);
    try {
      await perfApi.saveReport({
        month, rtype: reportEditor.rtype, title: reportEditor.title,
        content: reportEditor.sections.map((s) => `【${s.name}】${s.text}`).join("\n"),
        sections: reportEditor.sections, status,
        attachments: reportEditor.attachments,
        ...(reportEditor.userId ? { user_id: reportEditor.userId } : {}),
        ...(reportEditor.rid ? {} : {}),
      });
      message.success(status === "已提交" ? "汇报已提交" : "草稿已保存");
      setReportEditor({ ...reportEditor, open: false });
      load();
    } catch (e: any) {
      message.error(e?.response?.data?.detail || "保存失败，请稍后重试");
    } finally {
      setReportSubmitting(null);
    }
  };
  const delReport = async (id: number) => {
    if (deletingId !== null) return;
    setDeletingId(`report-${id}`);
    try {
      await perfApi.deleteReport(id);
      message.success("已删除");
      load();
    } catch (e: any) {
      message.error(e?.response?.data?.detail || "删除失败");
    } finally {
      setDeletingId(null);
    }
  };

  const reportDetailBody = (r: any) => (
    <div style={{ display: "grid", gap: 12 }}>
      {(r.sections || []).filter((s: any) => s.text).map((s: any) => (
        <div key={s.name}>
          <Text strong style={{ fontSize: 13, color: "#3370ff" }}>{s.name}</Text>
          {String(s.text).trimStart().startsWith("<") ? (
            <div
              style={{ fontSize: 13, marginTop: 4, background: "#f7f8fa", borderRadius: 8, padding: "8px 12px", lineHeight: 1.7 }}
              dangerouslySetInnerHTML={{ __html: s.text }}
            />
          ) : (
            <div style={{ whiteSpace: "pre-wrap", fontSize: 13, marginTop: 4, background: "#f7f8fa", borderRadius: 8, padding: "8px 12px" }}>{s.text}</div>
          )}
        </div>
      ))}
      {(!r.sections || r.sections.filter((s: any) => s.text).length === 0) && (
        <Text style={{ whiteSpace: "pre-wrap", fontSize: 13 }}>{r.content}</Text>
      )}
      {(r.attachments || []).length > 0 && (
        <div>
          <Text strong style={{ fontSize: 13, color: "#3370ff" }}>附件</Text>
          <div style={{ display: "flex", flexWrap: "wrap", gap: 8, marginTop: 6 }}>
            {r.attachments.map((a: any, i: number) => (
              <a key={i} href={a.url} target="_blank" rel="noreferrer">
                <Tag color="blue" style={{ cursor: "pointer" }}>{a.name} ↗</Tag>
              </a>
            ))}
          </div>
        </div>
      )}
    </div>
  );

  // 汇报详情弹窗评论区（管理员可输入评论）
  const [commentDrafts, setCommentDrafts] = useState<Record<number, string>>({});
  const [commentSending, setCommentSending] = useState<Record<number, boolean>>({});

  const submitComment = async (rid: number) => {
    const text = (commentDrafts[rid] || "").trim();
    if (!text) { message.warning("请输入评论内容"); return; }
    setCommentSending((p) => ({ ...p, [rid]: true }));
    try {
      await perfApi.addComment(rid, text);
      message.success("评论已发送");
      setCommentDrafts((p) => ({ ...p, [rid]: "" }));
      load();
    } finally {
      setCommentSending((p) => ({ ...p, [rid]: false }));
    }
  };

  // ===== 飞书风格汇报视图（汇总看/按人看 + 统计看板 + 周分组表格 + 统计/模板页签） =====
  const [rTab, setRTab] = useState("report");
  const [rMode, setRMode] = useState<"summary" | "person">("summary");
  const [rPerson, setRPerson] = useState<number | "all">("all");
  const [rRange, setRRange] = useState<[Dayjs | null, Dayjs | null] | null>(null);
  const [rDensity, setRDensity] = useState("适中");
  const [dashOpen, setDashOpen] = useState(true);
  const [rDetail, setRDetail] = useState<any | null>(null);
  const [writeModal, setWriteModal] = useState(false);
  const [rKeyword, setRKeyword] = useState("");
  const [rTitleSel, setRTitleSel] = useState<string | null>(null);

  const plainText = (s?: string) =>
    String(s || "").replace(/<[^>]*>/g, " ").replace(/&nbsp;/g, " ").replace(/\s+/g, " ").trim();

  const rPeople: any[] = isAdmin
    ? grouped
    : [{ user_id: user?.id, username: user?.username, nickname: user?.nickname, department: "", reports: mine?.reports || [] }];

  const rAll = useMemo(() => {
    const list = rPeople.flatMap((p) =>
      (p.reports || []).map((r: any) => ({ ...r, user_id: p.user_id, nickname: p.nickname, department: p.department }))
    );
    return list.sort((a: any, b: any) => dayjs(b.created_at || `${b.month}-01`).valueOf() - dayjs(a.created_at || `${a.month}-01`).valueOf());
  }, [rPeople]);

  const rFiltered = useMemo(() => {
    return rAll.filter((r: any) => {
      const d = dayjs(r.created_at || `${r.month}-01`);
      if (rRange?.[0] && d.isBefore(rRange[0].startOf("day"))) return false;
      if (rRange?.[1] && d.isAfter(rRange[1].endOf("day"))) return false;
      if (rPerson !== "all" && r.user_id !== rPerson) return false;
      if (rMode === "summary" && rTitleSel && (r.title || "未命名汇报") !== rTitleSel) return false;
      return true;
    });
  }, [rAll, rRange, rPerson, rTitleSel]);

  // 本月收到的汇报名称（同名去重，按份数排序）
  const rMonthNames = useMemo(() => {
    const cur = dayjs().format("YYYY-MM");
    const map: Record<string, number> = {};
    rAll.forEach((r: any) => {
      const m = dayjs(r.created_at || `${r.month}-01`).format("YYYY-MM");
      if (m !== cur) return;
      const t = r.title || "未命名汇报";
      map[t] = (map[t] || 0) + 1;
    });
    return Object.entries(map)
      .map(([title, count]) => ({ title, count }))
      .sort((a, b) => b.count - a.count);
  }, [rAll]);

  const weekOf = (d: Dayjs) => d.subtract((d.day() + 6) % 7, "day").startOf("day");

  const rWeekGroups = useMemo(() => {
    const groups: { key: string; start: Dayjs; items: any[] }[] = [];
    rFiltered.forEach((r: any) => {
      const monday = weekOf(dayjs(r.created_at || `${r.month}-01`));
      let g = groups.find((x) => x.start.isSame(monday, "day"));
      if (!g) {
        g = { key: `${monday.format("M月D日")} ~ ${monday.add(6, "day").format("M月D日")}`, start: monday, items: [] };
        groups.push(g);
      }
      g.items.push(r);
    });
    return groups.sort((a, b) => b.start.valueOf() - a.start.valueOf());
  }, [rFiltered]);

  const rStats = useMemo(() => {
    const n = rAll.length;
    const submitted = rAll.filter((r: any) => r.status !== "草稿").length;
    const comments = rAll.reduce((s: number, r: any) => s + (r.comments || []).length, 0);
    const likes = rAll.reduce((s: number, r: any) => s + (r.likes || 0), 0);
    const reads = rAll.reduce((s: number, r: any) => s + (r.reads || 0), 0);
    const weeks: { label: string; count: number }[] = [];
    for (let i = 5; i >= 0; i--) {
      const monday = weekOf(dayjs()).subtract(i * 7, "day");
      const cnt = rAll.filter((r: any) => {
        if (r.status === "草稿") return false;
        return weekOf(dayjs(r.created_at || `${r.month}-01`)).isSame(monday, "day");
      }).length;
      weeks.push({ label: monday.format("M/D"), count: cnt });
    }
    return { n, submitted, drafts: n - submitted, comments, likes, reads, weeks };
  }, [rAll]);

  const lineMax = Math.max(1, ...rStats.weeks.map((w) => w.count));
  const interMax = Math.max(1, rStats.reads, rStats.likes, rStats.comments);

  const groupSections = (items: any[]) => {
    const names: string[] = [];
    items.forEach((r) => (r.sections || []).forEach((s: any) => { if (s.name && !names.includes(s.name)) names.push(s.name); }));
    return names;
  };

  const exportReportCsv = () => {
    const rows: string[][] = [["周期", "人员", "类型", "标题", "内容"]];
    rWeekGroups.forEach((g) =>
      g.items.forEach((r: any) => {
        rows.push([
          g.key, r.nickname || "", r.rtype || "", r.title || "",
          (r.sections || []).map((s: any) => `【${s.name}】${plainText(s.text)}`).join(" ") || plainText(r.content),
        ]);
      })
    );
    const csv = "\uFEFF" + rows.map((r) => r.map((c) => `"${String(c).replace(/"/g, '""')}"`).join(",")).join("\n");
    const blob = new Blob([csv], { type: "text/csv" });
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = `汇报汇总_${dayjs().format("YYYYMMDD")}.csv`;
    a.click();
    URL.revokeObjectURL(a.href);
    message.success("已导出 CSV");
  };

  const statCard: React.CSSProperties = { background: "#fff", border: "1px solid #e5e6eb", borderRadius: 10, padding: "12px 16px", flex: 1, minWidth: 220 };
  const dotStyle: React.CSSProperties = { width: 6, height: 6, borderRadius: "50%", display: "inline-block", marginRight: 6 };
  const thStyle: React.CSSProperties = { textAlign: "left", fontWeight: 500, fontSize: 13, color: "#646a73", padding: "8px 14px", borderBottom: "1px solid #e5e6eb" };
  const tdStyle: React.CSSProperties = { padding: "10px 14px", borderBottom: "1px solid #f0f1f2", verticalAlign: "top" };

  const reportDashboard = (
    <div style={{ display: "flex", gap: 12, flexWrap: "wrap" }}>
      {/* 卡1：汇报总数环形图 */}
      <div style={statCard}>
        <div style={{ fontSize: 12, color: "#646a73", marginBottom: 8 }}><span style={{ ...dotStyle, background: "#3370ff" }} />汇报总数</div>
        <svg width="130" height="130" viewBox="0 0 120 120" style={{ display: "block", margin: "0 auto" }}>
          <circle cx="60" cy="60" r="46" fill="none" stroke="#eef0f3" strokeWidth="13" />
          <circle
            cx="60" cy="60" r="46" fill="none" stroke="#3370ff" strokeWidth="13" strokeLinecap="round"
            strokeDasharray={`${2 * Math.PI * 46 * (rStats.n ? rStats.submitted / rStats.n : 0)} ${2 * Math.PI * 46}`}
            transform="rotate(-90 60 60)"
          />
          <text x="60" y="57" textAnchor="middle" fontSize="20" fontWeight="600" fill="#1f2329">{rStats.n}</text>
          <text x="60" y="75" textAnchor="middle" fontSize="10" fill="#8f959e">总数</text>
        </svg>
      </div>
      {/* 卡2：按时提交折线（近6周） */}
      <div style={statCard}>
        <div style={{ fontSize: 12, color: "#646a73", marginBottom: 8 }}><span style={{ ...dotStyle, background: "#3370ff" }} />按时提交（近6周）</div>
        <svg width="100%" height="122" viewBox="0 0 260 122" preserveAspectRatio="none">
          {[0, 0.5, 1].map((t) => <line key={t} x1="6" x2="254" y1={14 + t * 84} y2={14 + t * 84} stroke="#eef0f3" />)}
          <polyline
            points={rStats.weeks.map((w, i) => `${6 + i * (248 / 5)},${98 - (w.count / lineMax) * 84}`).join(" ")}
            fill="none" stroke="#3370ff" strokeWidth="2"
          />
          {rStats.weeks.map((w, i) => (
            <g key={i}>
              <circle cx={6 + i * (248 / 5)} cy={98 - (w.count / lineMax) * 84} r="3" fill="#3370ff" />
              <text x={6 + i * (248 / 5)} y={114} textAnchor="middle" fontSize="9" fill="#8f959e">{w.label}</text>
              {w.count > 0 && (
                <text x={6 + i * (248 / 5)} y={90 - (w.count / lineMax) * 84} textAnchor="middle" fontSize="10" fill="#3370ff">{w.count}</text>
              )}
            </g>
          ))}
        </svg>
      </div>
      {/* 卡3：已读数/点赞数/评论数 */}
      <div style={statCard}>
        <div style={{ fontSize: 12, color: "#646a73", marginBottom: 8, display: "flex", gap: 12, flexWrap: "wrap" }}>
          <span><span style={{ ...dotStyle, background: "#3370ff" }} />已读数 {rStats.reads}</span>
          <span><span style={{ ...dotStyle, background: "#00b42a" }} />点赞数 {rStats.likes}</span>
          <span><span style={{ ...dotStyle, background: "#f7ba1e" }} />评论数 {rStats.comments}</span>
        </div>
        <svg width="100%" height="122" viewBox="0 0 260 122">
          {[0, 0.5, 1].map((t) => <line key={t} x1="6" x2="254" y1={14 + t * 84} y2={14 + t * 84} stroke="#eef0f3" />)}
          {[
            { v: rStats.reads, c: "#3370ff", x: 60 },
            { v: rStats.likes, c: "#00b42a", x: 130 },
            { v: rStats.comments, c: "#f7ba1e", x: 200 },
          ].map((b, i) => {
            const h = (b.v / interMax) * 84;
            return (
              <g key={i}>
                <rect x={b.x - 16} y={98 - h} width="32" height={Math.max(h, 2)} rx="4" fill={b.c} opacity="0.85" />
                <text x={b.x} y={92 - h} textAnchor="middle" fontSize="11" fill="#1f2329">{b.v}</text>
                <text x={b.x} y={114} textAnchor="middle" fontSize="9" fill="#8f959e">{["已读", "点赞", "评论"][i]}</text>
              </g>
            );
          })}
        </svg>
      </div>
    </div>
  );

  const feishuReportView = (
    <div style={{ display: "flex", gap: 16, alignItems: "flex-start" }}>
      {/* 左侧栏：汇总看/按人看 + 员工列表（飞书样式） */}
      <div style={{ width: 232, flexShrink: 0, background: "#fff", border: "1px solid #e5e6eb", borderRadius: 10, padding: 12 }}>
        <Segmented
          block
          value={rMode}
          onChange={(v) => {
            setRMode(v as "summary" | "person");
            if (v === "summary") setRPerson("all");
            else setRTitleSel(null);
          }}
          options={[
            { value: "summary", label: <span><LayoutGrid size={12} style={{ verticalAlign: -2, marginRight: 4 }} />汇总看</span> },
            { value: "person", label: <span><Users size={12} style={{ verticalAlign: -2, marginRight: 4 }} />按人看</span> },
          ]}
        />
        {rMode === "summary" ? (
          <>
            {/* 我收到的：本月汇报名称（同名去重），点击查看所有人的该名称汇报 */}
            <div style={{ fontSize: 12, color: "#8f959e", margin: "12px 4px 6px" }}>我收到的</div>
            <div style={{ maxHeight: 480, overflowY: "auto", display: "grid", gap: 2 }}>
              {rMonthNames.length === 0 && <Text type="secondary" style={{ fontSize: 12, padding: "4px 6px" }}>本月暂无汇报</Text>}
              {rMonthNames.map((n) => (
                <div
                  key={n.title}
                  onClick={() => setRTitleSel(n.title)}
                  style={{
                    padding: "6px 8px", borderRadius: 8, cursor: "pointer", fontSize: 13,
                    background: rTitleSel === n.title ? "#e8f1ff" : "transparent",
                    overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap",
                  }}
                >
                  <FileText size={12} style={{ verticalAlign: -2, marginRight: 6, color: "#3370ff" }} />
                  {n.title}
                  <span style={{ fontSize: 11, color: "#3370ff", background: "#e8f1ff", borderRadius: 8, padding: "0 7px", marginLeft: 6 }}>{n.count}</span>
                </div>
              ))}
            </div>
          </>
        ) : (
          <>
            <Input
              size="small"
              placeholder="搜索人员"
              allowClear
              prefix={<Search size={12} style={{ color: "#8f959e" }} />}
              value={rKeyword}
              onChange={(e) => setRKeyword(e.target.value)}
              style={{ margin: "10px 0 8px" }}
            />
            <div style={{ maxHeight: 480, overflowY: "auto", display: "grid", gap: 2 }}>
              {rPeople.filter((p) => {
                const kw = rKeyword.trim().toLowerCase();
                return !kw || (p.nickname || "").toLowerCase().includes(kw) || (p.username || "").toLowerCase().includes(kw);
              }).length === 0 && <Text type="secondary" style={{ fontSize: 12, padding: "4px 6px" }}>没有匹配的人员</Text>}
              {rPeople.filter((p) => {
                const kw = rKeyword.trim().toLowerCase();
                return !kw || (p.nickname || "").toLowerCase().includes(kw) || (p.username || "").toLowerCase().includes(kw);
              }).map((p: any) => {
                const active = rMode === "person" && rPerson === p.user_id;
                const cnt = (p.reports || []).length;
                return (
                  <div
                    key={p.user_id}
                    onClick={() => { setRMode("person"); setRPerson(p.user_id); }}
                    style={{
                      display: "flex", alignItems: "center", gap: 8, padding: "7px 10px", borderRadius: 8, cursor: "pointer",
                      background: active ? "#e8f1ff" : "transparent",
                    }}
                  >
                    <div style={{ width: 26, height: 26, borderRadius: "50%", background: active ? "#3370ff" : "#dfe3eb", color: active ? "#fff" : "#646a73", fontSize: 12, display: "flex", alignItems: "center", justifyContent: "center", flexShrink: 0 }}>
                      {(p.nickname || p.username || "?").slice(0, 1)}
                    </div>
                    <div style={{ flex: 1, minWidth: 0 }}>
                      <div style={{ fontSize: 13, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>{p.nickname}</div>
                      {p.department ? <Text type="secondary" style={{ fontSize: 11 }}>{p.department}</Text> : null}
                    </div>
                    {cnt > 0 && (
                      <span style={{ fontSize: 11, color: "#8f959e", background: "#f2f3f5", borderRadius: 8, padding: "0 7px", lineHeight: "18px", flexShrink: 0 }}>{cnt}</span>
                    )}
                  </div>
                );
              })}
            </div>
          </>
        )}
      </div>
      {/* 主内容区 */}
      <div style={{ flex: 1, minWidth: 0, background: "#fff", border: "1px solid #e5e6eb", borderRadius: 10, padding: "8px 20px 20px" }}>
        <Tabs
          activeKey={rTab}
          onChange={setRTab}
          items={[
            {
              key: "report",
              label: "汇报",
              children: (
                <div>
                  {(() => {
                    const selP = rPeople.find((p: any) => p.user_id === rPerson);
                    return (
                      <div style={{ display: "flex", alignItems: "center", gap: 10, marginBottom: 12 }}>
                        {rMode === "person" ? (
                          <>
                            <div style={{ width: 32, height: 32, borderRadius: "50%", background: "#3370ff", color: "#fff", fontSize: 14, display: "flex", alignItems: "center", justifyContent: "center" }}>
                              {(selP?.nickname || "?").slice(0, 1)}
                            </div>
                            <span style={{ fontSize: 17, fontWeight: 600 }}>{selP ? `${selP.nickname} 的汇报` : "请选择员工"}</span>
                            {selP?.department && <Text type="secondary" style={{ fontSize: 13 }}>{selP.department}</Text>}
                          </>
                        ) : (
                          <div style={{ display: "flex", alignItems: "center", gap: 10 }}>
                            <span style={{ fontSize: 17, fontWeight: 600 }}>
                              {rTitleSel ? `${rTitleSel}（${rAll.filter((r: any) => (r.title || "未命名汇报") === rTitleSel).length} 份）` : "汇总看"}
                            </span>
                            {!rTitleSel && <Text type="secondary" style={{ fontSize: 13, fontWeight: 400 }}>请在左侧选择汇报名称，查看所有人该名称的汇报</Text>}
                          </div>
                        )}
                      </div>
                    );
                  })()}
                  {/* 统计看板 */}
                  <div style={{ background: "#f7f8fa", borderRadius: 10, padding: "10px 14px", marginBottom: 14 }}>
                    <div style={{ display: "flex", alignItems: "center", gap: 10, flexWrap: "wrap" }}>
                      <span
                        style={{ fontSize: 14, fontWeight: 600, flex: 1, cursor: "pointer", display: "flex", alignItems: "center", gap: 4, minWidth: 120 }}
                        onClick={() => setDashOpen(!dashOpen)}
                      >
                        汇报统计看板
                        <ChevronDown size={14} style={{ color: "#8f959e", transform: dashOpen ? "none" : "rotate(-90deg)", transition: "transform .2s" }} />
                      </span>
                      <Text type="secondary" style={{ fontSize: 12 }}>更新于：{dayjs().format("M月D日 HH:mm")}</Text>
                      <Button size="small" icon={<Clock size={12} />} onClick={() => load()}>更新数据</Button>
                      <Button size="small" type="primary" icon={<Plus size={12} />} onClick={() => setWriteModal(true)}>
                        {isAdmin && rMode === "person" && rPerson !== "all" ? "代填汇报" : "写汇报"}
                      </Button>
                    </div>
                    {dashOpen && <div style={{ marginTop: 12 }}>{reportDashboard}</div>}
                  </div>
                  {/* 筛选行 */}
                  <div style={{ display: "flex", gap: 10, flexWrap: "wrap", marginBottom: 12 }}>
                    <DatePicker.RangePicker
                      size="small"
                      value={rRange as any}
                      onChange={(v) => setRRange(v as any)}
                      placeholder={["开始日期", "结束日期"]}
                    />
                    <Select
                      size="small"
                      style={{ width: 160 }}
                      allowClear
                      placeholder="请选择人员"
                      value={rPerson === "all" ? undefined : rPerson}
                      onChange={(v) => { setRPerson(v ?? "all"); if (v) setRMode("person"); else setRMode("summary"); }}
                      options={rPeople.map((p) => ({ value: p.user_id, label: p.nickname }))}
                    />
                    <Select
                      size="small"
                      style={{ width: 150 }}
                      value={rDensity}
                      onChange={setRDensity}
                      options={[
                        { value: "紧凑", label: "查看模式：紧凑" },
                        { value: "适中", label: "查看模式：行高适中" },
                        { value: "宽松", label: "查看模式：宽松" },
                      ]}
                    />
                    <Button size="small" icon={<Download size={12} />} onClick={exportReportCsv}>导出</Button>
                  </div>
                  {/* 周分组表格 */}
                  {rWeekGroups.length === 0 && (
                    <Empty
                      description={rMode === "person" && rPerson === "all" ? "请在左侧选择员工" : "暂无汇报数据"}
                      style={{ padding: "40px 0" }}
                    />
                  )}
                  {rWeekGroups.map((g) => {
                    const names = groupSections(g.items);
                    const clamp = rDensity === "紧凑" ? 1 : rDensity === "适中" ? 2 : 6;
                    return (
                      <div key={g.key} style={{ border: "1px solid #e5e6eb", borderRadius: 10, overflow: "hidden", marginBottom: 14 }}>
                        <div style={{ background: "#f7f8fa", padding: "8px 14px", fontSize: 13, fontWeight: 600 }}>{g.key}</div>
                        <div style={{ overflowX: "auto" }}>
                          <table style={{ width: "100%", borderCollapse: "collapse", tableLayout: "fixed", minWidth: 560 }}>
                            <colgroup><col style={{ width: 140 }} /></colgroup>
                            <thead>
                              <tr>
                                <th style={thStyle}>人员</th>
                                {names.map((n) => <th key={n} style={thStyle}>{n}</th>)}
                              </tr>
                            </thead>
                            <tbody>
                              {g.items.map((r: any) => (
                                <tr key={r.id} onClick={() => setRDetail(r)} style={{ cursor: "pointer" }}>
                                  <td style={tdStyle}>
                                    <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
                                      <div style={{ width: 26, height: 26, borderRadius: "50%", background: "#3370ff", color: "#fff", fontSize: 12, display: "flex", alignItems: "center", justifyContent: "center", flexShrink: 0 }}>
                                        {(r.nickname || "?").slice(0, 1)}
                                      </div>
                                      <div style={{ minWidth: 0 }}>
                                        <div style={{ fontSize: 13, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>{r.nickname}</div>
                                        <Text type="secondary" style={{ fontSize: 11 }}>
                                          {(r.comments || []).length > 0 ? `评论 ${(r.comments as any[]).length}　` : ""}赞 {r.likes || 0}
                                        </Text>
                                      </div>
                                    </div>
                                  </td>
                                  {names.map((n) => {
                                    const s = (r.sections || []).find((x: any) => x.name === n);
                                    const txt = s ? plainText(s.text) : plainText(r.content);
                                    return (
                                      <td key={n} style={tdStyle}>
                                        <div
                                          style={{
                                            display: "-webkit-box", WebkitBoxOrient: "vertical", WebkitLineClamp: clamp,
                                            overflow: "hidden", fontSize: 13, lineHeight: 1.6, color: "#1f2329",
                                          }}
                                        >
                                          {txt || "—"}
                                        </div>
                                      </td>
                                    );
                                  })}
                                </tr>
                              ))}
                            </tbody>
                          </table>
                        </div>
                      </div>
                    );
                  })}
                </div>
              ),
            },
            {
              key: "stats",
              label: "统计",
              children: (
                <div>
                  <div style={{ margin: "8px 0 14px", fontSize: 15, fontWeight: 600 }}>汇报统计</div>
                  {reportDashboard}
                  <div style={{ marginTop: 14, border: "1px solid #e5e6eb", borderRadius: 10, overflow: "hidden" }}>
                    <table style={{ width: "100%", borderCollapse: "collapse" }}>
                      <thead>
                        <tr>
                          <th style={thStyle}>人员</th>
                          <th style={thStyle}>部门</th>
                          <th style={thStyle}>提交数</th>
                          <th style={thStyle}>最近提交</th>
                        </tr>
                      </thead>
                      <tbody>
                        {rPeople.map((p) => {
                          const rs = (p.reports || []).slice().sort((a: any, b: any) => dayjs(b.created_at || `${b.month}-01`).valueOf() - dayjs(a.created_at || `${a.month}-01`).valueOf());
                          return (
                            <tr key={p.user_id}>
                              <td style={tdStyle}>
                                <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
                                  <div style={{ width: 24, height: 24, borderRadius: "50%", background: "#dfe3eb", color: "#646a73", fontSize: 12, display: "flex", alignItems: "center", justifyContent: "center" }}>
                                    {(p.nickname || "?").slice(0, 1)}
                                  </div>
                                  {p.nickname}
                                </div>
                              </td>
                              <td style={tdStyle}>{p.department || "—"}</td>
                              <td style={tdStyle}>{rs.length}</td>
                              <td style={tdStyle}>{rs[0] ? dayjs(rs[0].created_at || `${rs[0].month}-01`).format("YYYY-MM-DD HH:mm") : "—"}</td>
                            </tr>
                          );
                        })}
                      </tbody>
                    </table>
                  </div>
                </div>
              ),
            },
            ...(isAdmin
              ? [{
                  key: "tpl",
                  label: "模板",
                  children: (
                    <div>
                      <div style={{ margin: "8px 0 14px", fontSize: 15, fontWeight: 600 }}>汇报种类与模板设置</div>
                      {reportTypesPanel()}
                    </div>
                  ),
                }]
              : []),
          ]}
        />
      </div>
    </div>
  );

  const load = useCallback(async () => {
    setLoading(true);
    try {
      if (isAdmin) {
        const r: any = await perfApi.all(month);
        setGrouped(r?.data?.data || []);
      } else {
        const r: any = await perfApi.my(month);
        setMine(r?.data?.data ?? null);
      }
    } catch {
      message.error("绩效数据加载失败");
    } finally {
      setLoading(false);
    }
  }, [isAdmin, month]);

  useEffect(() => { load(); }, [load]);

  // 管理员视图：默认选中第一个员工（数据加载后或所选人员不在列表时）
  useEffect(() => {
    if (grouped.length && (!selId || !grouped.some((g) => g.user_id === selId))) {
      setSelId(grouped[0].user_id);
    }
  }, [grouped, selId]);

  // 左侧员工列表：搜索过滤 + 排序/分组（首字符 / 部门）
  const staffList = useMemo(() => {
    const kw = keyword.trim().toLowerCase();
    const list = grouped
      .filter((g) => !kw || (g.nickname || "").toLowerCase().includes(kw) || (g.username || "").toLowerCase().includes(kw))
      .sort((a, b) => (a.nickname || "").localeCompare(b.nickname || "", "zh"));
    const groups: Record<string, any[]> = {};
    if (sortMode === "dept") {
      list.forEach((g) => {
        const k = g.department || "未分配部门";
        (groups[k] = groups[k] || []).push(g);
      });
    } else {
      list.forEach((g) => {
        const k = (g.nickname || g.username || "#").slice(0, 1).toUpperCase();
        (groups[k] = groups[k] || []).push(g);
      });
    }
    return groups;
  }, [grouped, keyword, sortMode]);

  const staffRow = (g: any) => (
    <div
      key={g.user_id}
      onClick={() => setSelId(g.user_id)}
      style={{
        display: "flex", alignItems: "center", gap: 8, padding: "7px 10px", borderRadius: 8,
        cursor: "pointer", background: selId === g.user_id ? "#e8f1ff" : "transparent",
      }}
    >
      <div style={{ width: 26, height: 26, borderRadius: "50%", background: selId === g.user_id ? "#3370ff" : "#dfe3eb", color: selId === g.user_id ? "#fff" : "#646a73", display: "flex", alignItems: "center", justifyContent: "center", fontSize: 12, flexShrink: 0 }}>
        {(g.nickname || g.username || "?").slice(0, 1)}
      </div>
      <div style={{ minWidth: 0 }}>
        <div style={{ fontSize: 13, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>{g.nickname}</div>
        {sortMode === "alpha" && g.department ? <Text type="secondary" style={{ fontSize: 11 }}>{g.department}</Text> : null}
      </div>
    </div>
  );

  // 管理员：左侧选中员工；普通员工：固定为本人（只读查看个人考勤与绩效）
  const selUser = useMemo(() => {
    if (isAdmin) return grouped.find((g) => g.user_id === selId) || null;
    if (!user?.id) return null;
    return {
      user_id: user.id,
      username: user.username,
      nickname: user.nickname || user.username,
      department: (user as any)?.department_names || "",
      "考勤绩效": mine?.["考勤绩效"] || [],
      "业绩绩效": mine?.["业绩绩效"] || [],
    };
  }, [isAdmin, grouped, selId, user?.id, user?.username, user?.nickname, (user as any)?.department_names, mine]);

  // 考勤记录（日历）：panel === "att" 时内容看板下半部分展示，可录入 正常/异常
  const [attRecords, setAttRecords] = useState<Record<string, { status: string; remark?: string; check_in?: string | null; check_out?: string | null; late_count?: number; missing_punch?: number }>>({});
  const [importing, setImporting] = useState(false);
  const [attHolidays, setAttHolidays] = useState<{ name: string; start_date: string; end_date: string }[]>([]);
  const [attModal, setAttModal] = useState<{ open: boolean; date?: string; status?: string; remark?: string }>({ open: false });
  const [attLoading, setAttLoading] = useState(false);

  // 加班与加班费设置（按签退时间算加班 + 按角色配单价）与加班考勤表导出
  const [otSettingOpen, setOtSettingOpen] = useState(false);
  const [otSettingLoading, setOtSettingLoading] = useState(false);
  const [otSaving, setOtSaving] = useState(false);
  const [otExporting, setOtExporting] = useState<"" | "one" | "all">("");
  const [otForm, setOtForm] = useState<{
    off_work_time: string;
    grace_minutes: number;
    rounding: string;
    count_rest_day: boolean;
    ot_offset_leave: boolean;
    ot_offset_leave_types: string[];
    rules: { role_id: number; name: string; eligible: boolean; hourly_rate: number | null }[];
  }>({
    off_work_time: "18:30", grace_minutes: 0, rounding: "minute", count_rest_day: false,
    ot_offset_leave: false, ot_offset_leave_types: ["事假", "病假"], rules: [],
  });

  const openOtSettings = async () => {
    setOtSettingOpen(true);
    setOtSettingLoading(true);
    try {
      const r: any = await oaApi.getOvertimeSettings();
      const d = r?.data?.data || {};
      const s = d.setting || {};
      setOtForm({
        off_work_time: s.off_work_time || "18:30",
        grace_minutes: s.grace_minutes ?? 0,
        rounding: s.rounding || "minute",
        count_rest_day: !!s.count_rest_day,
        ot_offset_leave: !!s.ot_offset_leave,
        ot_offset_leave_types: Array.isArray(s.ot_offset_leave_types) && s.ot_offset_leave_types.length
          ? s.ot_offset_leave_types
          : ["事假", "病假"],
        rules: (d.roles || []).map((x: any) => ({
          role_id: x.role_id,
          name: x.name,
          eligible: !!x.eligible,
          hourly_rate: x.hourly_rate ?? null,
        })),
      });
    } catch (e: any) {
      message.error(e?.response?.data?.detail || "加载加班设置失败");
    } finally {
      setOtSettingLoading(false);
    }
  };

  const saveOtSettings = async () => {
    if (!/^\d{1,2}:\d{2}$/.test(otForm.off_work_time.trim())) {
      message.warning("下班时间格式应为 HH:MM，如 18:30");
      return;
    }
    const bad = otForm.rules.find(
      (r) => r.eligible && (r.hourly_rate == null || Number.isNaN(Number(r.hourly_rate)) || Number(r.hourly_rate) < 0),
    );
    if (bad) {
      message.warning(`角色「${bad.name}」已开启加班费，请填写单价（元/小时，可为 0）`);
      return;
    }
    if (otForm.ot_offset_leave && otForm.ot_offset_leave_types.length === 0) {
      message.warning("已开启加班抵扣请假，请至少选择一种参与抵扣的请假类型");
      return;
    }
    setOtSaving(true);
    try {
      await oaApi.saveOvertimeSettings({
        off_work_time: otForm.off_work_time.trim(),
        grace_minutes: Number(otForm.grace_minutes) || 0,
        rounding: otForm.rounding,
        count_rest_day: otForm.count_rest_day,
        ot_offset_leave: otForm.ot_offset_leave,
        ot_offset_leave_types: otForm.ot_offset_leave_types,
        rules: otForm.rules.map((r) => ({
          role_id: r.role_id,
          eligible: r.eligible,
          hourly_rate: r.eligible ? Number(r.hourly_rate) : null,
        })),
      });
      message.success("加班与加班费设置已保存");
      setOtSettingOpen(false);
    } catch (e: any) {
      message.error(e?.response?.data?.detail || "保存失败，请稍后重试");
    } finally {
      setOtSaving(false);
    }
  };

  const exportOt = async (scope: "one" | "all") => {
    if (scope === "one" && !selUser?.user_id) {
      message.warning("请先在左侧选择员工，或使用「导出全部」");
      return;
    }
    if (!exportRange?.[0] || !exportRange?.[1]) {
      message.warning("请先选择导出的起止日期");
      return;
    }
    const rs = exportRange[0].startOf("day");
    const re = exportRange[1].startOf("day");
    if (rs.isAfter(re)) {
      message.warning("导出开始日期不能晚于结束日期");
      return;
    }
    const start_date = rs.format("YYYY-MM-DD");
    const end_date = re.format("YYYY-MM-DD");
    // 整月区间文件名沿用 YYYY-MM，自定义区间用 start_end
    const isWholeMonth = rs.date() === 1
      && re.date() === re.daysInMonth()
      && rs.format("YYYY-MM") === re.format("YYYY-MM");
    const stem = isWholeMonth ? rs.format("YYYY-MM") : `${start_date}_${end_date}`;
    setOtExporting(scope);
    try {
      const r: any = await oaApi.exportOvertimeAttendance({
        start_date,
        end_date,
        ...(scope === "one" && selUser?.user_id ? { user_id: selUser.user_id } : {}),
      });
      const blob = r?.data instanceof Blob ? r.data : new Blob([r?.data ?? r]);
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      const who = scope === "one" ? `_${selUser?.nickname || selUser?.username || ""}` : "_全部";
      a.download = `${stem}_考勤加班表${who}.xlsx`;
      a.click();
      URL.revokeObjectURL(url);
      message.success("已导出考勤加班表");
    } catch (e: any) {
      const data = e?.response?.data;
      if (data instanceof Blob) {
        try {
          const j = JSON.parse(await data.text());
          message.error(j?.detail || "导出失败");
          return;
        } catch { /* fallthrough */ }
      }
      message.error(e?.response?.data?.detail || e?.message || "导出失败");
    } finally {
      setOtExporting("");
    }
  };

  const loadAttendance = useCallback(async () => {
    if (!selUser) { setAttRecords({}); setAttHolidays([]); return; }
    setAttLoading(true);
    try {
      const r: any = await perfApi.getAttendance(month, selUser.user_id);
      const d = r?.data?.data || {};
      const recs: Record<string, { status: string; remark?: string; check_in?: string | null; check_out?: string | null; late_count?: number; missing_punch?: number }> = {};
      (d.records || []).forEach((x: any) => {
        recs[x.date] = {
          status: x.status, remark: x.remark,
          check_in: x.check_in ?? null, check_out: x.check_out ?? null,
          late_count: x.late_count || 0, missing_punch: x.missing_punch || 0,
        };
      });
      setAttRecords(recs);
      setAttHolidays(d.holidays || []);
    } catch { /* ignore */ } finally {
      setAttLoading(false);
    }
  }, [month, selUser]);
  useEffect(() => { if (panel === "att") loadAttendance(); }, [panel, loadAttendance]);

  // 个人假期概况：年假 / 调休 / 迟到 / 请假（考勤绩效面板按选中人员展示）
  const [attStat, setAttStat] = useState<{
    annual: number | null; usedAnnual: number | null; comp: number | null;
    late: number; abnormal: number; leaves: { type: string; count: number; days: number }[];
  }>({ annual: null, usedAnnual: null, comp: null, late: 0, abnormal: 0, leaves: [] });
  useEffect(() => {
    if (panel !== "att" || !selUser) return;
    const uname = selUser.username;
    // 年假额度（尽量带 username 查询，接口仅支持本人时回退显示 —）
    apiClient.get("/oa/leave-quota", { params: { username: uname } })
      .then((r: any) => {
        const d = r?.data?.data ?? r?.data;
        if (d && typeof d === "object" && d.remaining_days != null) {
          setAttStat((p) => ({ ...p, annual: d.remaining_days, usedAnnual: d.used_days }));
        } else setAttStat((p) => ({ ...p, annual: null, usedAnnual: null }));
      })
      .catch(() => setAttStat((p) => ({ ...p, annual: null, usedAnnual: null })));
    // 调休余额
    oaApi.compDays(uname)
      .then((r: any) => setAttStat((p) => ({ ...p, comp: r?.data?.data?.days ?? null })))
      .catch(() => setAttStat((p) => ({ ...p, comp: null })));
    // 当月请假记录
    oaApi.listLeaves("all")
      .then((r: any) => {
        const rows: any[] = r?.data?.data || r?.data || [];
        const mine = rows.filter((x) => x.username === uname && (x.start_date || "").startsWith(month));
        const byType: Record<string, { count: number; days: number }> = {};
        mine.forEach((x) => {
          const t = byType[x.leave_type] || { count: 0, days: 0 };
          t.count += 1;
          const s = dayjs(x.start_date || month);
          const e = dayjs(x.end_date || month);
          t.days += Math.max(1, e.diff(s, "day") + 1);
          byType[x.leave_type] = t;
        });
        setAttStat((p) => ({ ...p, leaves: Object.entries(byType).map(([type, v]) => ({ type, ...v })) }));
      })
      .catch(() => {});
  }, [panel, selUser, month]);
  // 迟到/异常从考勤记录统计（备注含「迟到」计迟到，异常状态计异常）
  useEffect(() => {
    let late = 0, abnormal = 0;
    Object.values(attRecords).forEach((r) => {
      if ((r.remark || "").includes("迟到")) late += 1;
      if (r.status === "异常") abnormal += 1;
    });
    setAttStat((p) => ({ ...p, late, abnormal }));
  }, [attRecords]);

  // 当月日历格子（周一开头）
  const calCells = useMemo(() => {
    const m = dayjs(month);
    const cells: (string | null)[] = Array((m.date(1).day() + 6) % 7).fill(null);
    for (let d = 1; d <= m.daysInMonth(); d++) cells.push(m.date(d).format("YYYY-MM-DD"));
    return cells;
  }, [month]);

  const holidayOf = (dateStr: string) => attHolidays.find((h) => dateStr >= h.start_date && dateStr <= h.end_date);

  const saveAtt = async (status: string) => {
    if (!selUser || !attModal.date) return;
    await perfApi.saveAttendance({ user_id: selUser.user_id, date: attModal.date, status, remark: attModal.remark || undefined });
    message.success(status === "清除" ? "已清除该日考勤记录" : `已记录 ${attModal.date} 考勤：${status}`);
    setAttModal({ open: false });
    loadAttendance();
  };

  // 考勤异常详情（展示在绩效记录区上方）
  const attAbnormalList = (() => {
    const items = Object.entries(attRecords).filter(([, r]) => r.status === "异常").sort();
    if (!items.length) return null;
    return (
      <div style={{ marginBottom: 12, padding: "10px 14px", background: "#fff7f7", border: "1px solid #ffdada", borderRadius: 10 }}>
        <Text strong style={{ fontSize: 13, color: "#d03a3f" }}>考勤异常详情（{items.length} 天）</Text>
        <div style={{ marginTop: 6, display: "grid", gap: 4 }}>
          {items.map(([d, r]) => (
            <div key={d} style={{ fontSize: 12, display: "flex", gap: 8 }}>
              <Tag color="red" style={{ marginInlineEnd: 0 }}>{d.slice(5).replace("-", "/")} 异常</Tag>
              <span style={{ color: "#646a73", lineHeight: "22px" }}>{r.remark || "无签到/签退记录"}</span>
            </div>
          ))}
        </div>
      </div>
    );
  })();

  const attCalendar = (
    <Spin spinning={attLoading} tip="考勤加载中…">
    <div style={{ marginTop: 20, paddingTop: 14, borderTop: "1px solid #f0f0f0" }}>
      <Space size={10} wrap style={{ marginBottom: 10 }}>
        <Text strong style={{ fontSize: 14 }}>考勤记录</Text>
        <Text type="secondary" style={{ fontSize: 12 }}>
          {isAdmin ? "点击日期录入考勤：" : ""}正常=绿色｜异常=红色｜未到日期/未记录=白色｜仅「假·正常放假通知」节点日期为放假，无节点的周末（大小周上班周六）按正常考勤｜请假日期显示请假类型
        </Text>
        {isAdmin && (
          <Upload
            accept=".xlsx,.xls"
            showUploadList={false}
            customRequest={async (opts: any) => {
              setImporting(true);
              try {
                const r: any = await oaApi.attendanceImport(opts.file as File);
                const d = r?.data?.data || {};
                const unk: string[] = Object.keys(d.unknown_names || {});
                message.success(d.message || "导入完成", 5);
                if (unk.length) message.warning(`未匹配到账号：${unk.join("、")}`, 6);
                opts.onSuccess?.({}, opts.file);
                loadAttendance();
              } catch (e: any) {
                message.error(e?.response?.data?.detail || "导入失败");
                opts.onError?.(e, opts.file);
              } finally {
                setImporting(false);
              }
            }}
          >
            <Button size="small" icon={<UploadIcon size={13} />} loading={importing}>导入考勤Excel</Button>
          </Upload>
        )}
        {isAdmin && (
          <>
            <Button size="small" icon={<Settings2 size={13} />} onClick={openOtSettings}>
              加班与加班费设置
            </Button>
            <span style={{ fontSize: 12, color: "#6b7280", whiteSpace: "nowrap" }}>导出区间</span>
            <DatePicker.RangePicker
              size="small"
              format="YYYY-MM-DD"
              allowClear={false}
              value={exportRange as any}
              onChange={(vals) => {
                if (vals && vals[0] && vals[1]) setExportRange([vals[0], vals[1]]);
              }}
            />
            <Button
              size="small"
              type="primary"
              ghost
              icon={<Download size={13} />}
              loading={otExporting === "one"}
              onClick={() => exportOt("one")}
            >
              导出当前员工加班表
            </Button>
            <Tooltip title="按所选区间导出全部员工：首页「月度汇总」含办公区域（仓库/办公室，已排序）、请假时长、加班与加班费（开启抵扣时另列抵扣与抵扣后请假）；其后每位员工一个独立明细 sheet，逐日列出打卡、加班分钟与请假时长，表尾附请假/抵扣计算过程。">
              <Button
                size="small"
                icon={<Download size={13} />}
                loading={otExporting === "all"}
                onClick={() => exportOt("all")}
              >
                导出全部（一人一表）
              </Button>
            </Tooltip>
          </>
        )}
      </Space>
      {/* 个人假期概况：年假 / 调休 / 迟到 / 异常 / 请假 */}
      <div style={{ display: "flex", gap: 10, flexWrap: "wrap", marginBottom: 14 }}>
        {[
          { label: "年假剩余", value: attStat.annual == null ? "—" : attStat.annual, color: "#3370ff", suffix: "天", tip: attStat.usedAnnual != null ? `已休 ${attStat.usedAnnual} 天` : undefined },
          { label: "调休余额", value: attStat.comp == null ? "—" : attStat.comp, color: "#f59e0b", suffix: "天", tip: "休息日/放假节点上班自动累计" },
          { label: "迟到", value: attStat.late, color: attStat.late > 0 ? "#e5484d" : "#646a73", suffix: "次", tip: "考勤备注含「迟到」" },
          { label: "考勤异常", value: attStat.abnormal, color: attStat.abnormal > 0 ? "#e5484d" : "#646a73", suffix: "次", tip: "当月异常记录数" },
          ...attStat.leaves.map((l) => ({
            label: `请假·${l.type}`, value: l.count, color: "#16a34a", suffix: `次 / ${l.days}天`, tip: `${month} ${l.type}请假`,
          })),
        ].map((c, i) => (
          <Tooltip key={i} title={c.tip}>
            <div
              style={{
                display: "flex", alignItems: "baseline", gap: 7, cursor: "default",
                background: "linear-gradient(180deg, #ffffff 0%, #fbfcfe 100%)",
                border: "1px solid #eef0f4", borderLeft: `3px solid ${c.color}`,
                borderRadius: 10, padding: "8px 14px 8px 11px",
                boxShadow: "0 1px 3px rgba(31,35,41,0.05)",
              }}
            >
              <span style={{ fontSize: 12, color: "#8f959e", letterSpacing: "0.03em", whiteSpace: "nowrap" }}>{c.label}</span>
              <span
                style={{
                  fontSize: 20, fontWeight: 700, color: c.color, lineHeight: 1,
                  fontVariantNumeric: "tabular-nums", letterSpacing: "-0.02em",
                  fontFamily: '"Helvetica Neue", "DIN Alternate", Arial, sans-serif',
                }}
              >
                {c.value}
              </span>
              <span style={{ fontSize: 11, color: "#a8adb5", whiteSpace: "nowrap" }}>{c.suffix}</span>
            </div>
          </Tooltip>
        ))}
      </div>
      <div style={{ display: "grid", gridTemplateColumns: "repeat(7, 1fr)", gap: 6 }}>
        {["一", "二", "三", "四", "五", "六", "日"].map((w) => (
          <div key={w} style={{ textAlign: "center", fontSize: 12, color: "#8f959e", padding: "4px 0" }}>{w}</div>
        ))}
        {calCells.map((d, i) => {
          if (d === null) return <div key={`e${i}`} />;
          const rec = attRecords[d];
          const hol = holidayOf(d);
          const future = dayjs(d).isAfter(dayjs(), "day");
          let bg = "#ffffff", border = "#e5e6eb", label = "", labelColor = "#646a73";
          if (rec?.remark?.startsWith("请假·")) { bg = "#f4f1ff"; border = "#a18cf5"; label = rec.remark; labelColor = "#6e5ae0"; }
          else if (rec?.remark?.startsWith("迟到")) { bg = "#fff8e6"; border = "#f0c14b"; label = rec.remark; labelColor = "#d48806"; }
          else if (rec?.status === "异常") { bg = "#fdeaea"; border = "#e5545b"; label = "异常"; labelColor = "#d03a3f"; }
          else if (rec?.status === "正常") { bg = "#e8f7ec"; border = "#6fbf85"; label = "正常"; labelColor = "#3a9a5c"; }
          else if (hol) { bg = "#e8f7ec"; border = "#b7dfc2"; label = `假·${hol.name}`; labelColor = "#3a9a5c"; }
          // 注：周末不默认放假；仅命中放假通知节点（hol）才显示「假·节点名」。
          // 历史遗留的 remark==="放假" 记录按其状态（正常）渲染，后缀处忽略该误导性备注。
          if (future && !rec && !hol) { bg = "#ffffff"; border = "#f2f3f5"; label = ""; }
          return (
            <div
              key={d}
              title={rec ? `${d}${rec.check_in ? ` 签到 ${rec.check_in}` : ""}${rec.check_out ? ` 签退 ${rec.check_out}` : ""}${rec.remark ? `\n${rec.remark}` : ""}` : undefined}
              onClick={() => isAdmin && setAttModal({ open: true, date: d, status: rec?.status || "正常", remark: rec?.remark || "" })}
              style={{ border: `1px solid ${border}`, background: bg, borderRadius: 8, padding: "7px 8px", minHeight: 64, cursor: isAdmin ? "pointer" : "default" }}
            >
              <div style={{ fontSize: 13, color: future && !rec ? "#bbbfc4" : "#1f2329" }}>{dayjs(d).date()}</div>
              {label && <div style={{ fontSize: 11, color: labelColor, marginTop: 2, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>{label}{rec?.remark && rec.remark !== "放假" && !label.includes(rec.remark) && rec.status !== "异常" ? `·${rec.remark}` : ""}</div>}
              {(rec?.check_in || rec?.check_out) && (
                <div style={{ fontSize: 10, color: "#8f959e", marginTop: 1, fontVariantNumeric: "tabular-nums", whiteSpace: "nowrap", overflow: "hidden", textOverflow: "ellipsis" }}>
                  {rec.check_in || "--"}~{rec.check_out || "--"}
                </div>
              )}
            </div>
          );
        })}
      </div>
      <div style={{ marginTop: 10 }}>
        <Space size={8} wrap>
          <Tag color="green">正常</Tag>
          <Tag color="red">异常</Tag>
          <Tag color="purple">请假</Tag>
          <Tag color="gold">迟到（9:01-9:30 签到）</Tag>
          <Tag>未到日期/未记录</Tag>
          <Tag color="green">放假节点（绿色）</Tag>
        </Space>
      </div>
    </div>
    </Spin>
  );

  const saveScore = async () => {
    if (scoreSaving) return;
    let v: any;
    try {
      v = await scoreForm.validateFields();
    } catch {
      return;
    }
    const items = (v.items || []).filter((x: any) => x && (x.name || x.value)).map((x: any) => ({ name: x.name, value: x.value }));
    setScoreSaving(true);
    try {
      await perfApi.addScore({ user_id: scoreModal.userId!, month, category: panel === "report" ? "考勤绩效" : category, score: v.score, items, remark: v.remark });
      message.success("已保存");
      setScoreModal({ open: false });
      scoreForm.resetFields();
      load();
    } catch (e: any) {
      message.error(e?.response?.data?.detail || "保存失败，请稍后重试");
    } finally {
      setScoreSaving(false);
    }
  };

  const delScore = async (id: number) => {
    if (deletingId !== null) return;
    setDeletingId(`score-${id}`);
    try {
      await perfApi.deleteScore(id);
      message.success("已删除");
      load();
    } catch (e: any) {
      message.error(e?.response?.data?.detail || "删除失败");
    } finally {
      setDeletingId(null);
    }
  };

  // 导出当月该类绩效明细 Excel（考勤绩效附带考勤记录表）
  const exportPerf = async () => {
    const r: any = await perfApi.exportExcel(month, category);
    const blob = r?.data instanceof Blob ? r.data : new Blob([r?.data ?? r]);
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `${month}_${category}_明细.xlsx`;
    a.click();
    URL.revokeObjectURL(url);
    message.success("已导出 Excel 明细");
  };

  const scoreCard = (rec: any) => (
    <div key={rec.id} style={{ display: "flex", alignItems: "center", gap: 10, padding: "10px 12px", background: "#f7f8fa", borderRadius: 10 }}>
      <Tag color={rec.score >= 90 ? "green" : rec.score >= 70 ? "orange" : "red"}>{rec.score ?? "—"} 分</Tag>
      <Text style={{ fontSize: 13 }}>
        {(rec.items || []).map((i: any) => `${i.name}:${i.value}`).join("　") || "无细项"}
        {rec.remark ? `（${rec.remark}）` : ""}
      </Text>
      {isAdmin && (
        <Button size="small" type="text" danger icon={<Trash2 size={13} />} onClick={() => delScore(rec.id)} />
      )}
    </div>
  );

  // 汇报相关弹窗（个人/管理员视图共用）
  // 种类模板面板（模板页签与设置弹窗共用；函数声明提升，供上方模板页签引用）
  function reportTypesPanel() {
    return (
    <div>
      <Space.Compact style={{ width: "100%", marginBottom: 12 }}>
        <Input placeholder="新种类名称（如：周报）" value={newTypeName} onChange={(e) => setNewTypeName(e.target.value)} onPressEnter={async () => {
          if (!newTypeName.trim()) return;
          await perfApi.addReportType(newTypeName.trim(), reportTypes.length, [{ name: "汇报内容" }, { name: "其他" }], true);
          setNewTypeName("");
          loadTypes();
        }} />
        <Button type="primary" onClick={async () => {
          if (!newTypeName.trim()) return;
          await perfApi.addReportType(newTypeName.trim(), reportTypes.length, [{ name: "汇报内容" }, { name: "其他" }], true);
          setNewTypeName("");
          loadTypes();
        }}>添加</Button>
      </Space.Compact>
      <div style={{ display: "grid", gap: 8 }}>
        {reportTypes.map((t) => {
          const edit = typeEdit[t.id] || { sections: (t.sections || []).map((s: any) => ({ name: s.name })), allow: !!t.allow_attachment, rich: !!t.rich_text, due: t.due_day ?? null };
          const setEdit = (v: typeof edit) => setTypeEdit({ ...typeEdit, [t.id]: v });
          return (
            <div key={t.id} style={{ padding: "10px 12px", background: "#f7f8fa", borderRadius: 8 }}>
              <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", marginBottom: 6 }}>
                <Text strong>{t.name}</Text>
                <Space size={4}>
                  <Button size="small" type="primary" onClick={async () => {
                    await perfApi.updateReportType(t.id, { sections: edit.sections.map((s) => ({ name: s.name })), allow_attachment: edit.allow, rich_text: edit.rich, due_day: edit.due ?? null });
                    message.success("已保存");
                    loadTypes();
                  }}>保存模板</Button>
                  <Button size="small" type="text" danger icon={<Trash2 size={13} />} onClick={async () => {
                    if (!t.id) { message.warning("内置种类需连接后端后修改"); return; }
                    await perfApi.deleteReportType(t.id);
                    loadTypes();
                  }} />
                </Space>
              </div>
              <div style={{ display: "grid", gap: 4 }}>
                {edit.sections.map((s, i) => (
                  <Space key={i} style={{ display: "flex" }}>
                    <Input size="small" value={s.name} style={{ width: 220 }} onChange={(e) => {
                      const sections = [...edit.sections];
                      sections[i] = { name: e.target.value };
                      setEdit({ ...edit, sections });
                    }} />
                    <Button size="small" type="text" danger icon={<Trash2 size={12} />} onClick={() => setEdit({ ...edit, sections: edit.sections.filter((_, j) => j !== i) })} />
                  </Space>
                ))}
              </div>
              <Space style={{ marginTop: 6 }} wrap>
                <Button size="small" type="dashed" icon={<Plus size={11} />} onClick={() => setEdit({ ...edit, sections: [...edit.sections, { name: "" }] })}>添加章节</Button>
                <Checkbox checked={edit.allow} onChange={(e) => setEdit({ ...edit, allow: e.target.checked })}>启用附件栏</Checkbox>
                <Checkbox checked={edit.rich} onChange={(e) => setEdit({ ...edit, rich: e.target.checked })}>富文本填写</Checkbox>
                <Space size={4}>
                  <Text type="secondary" style={{ fontSize: 12 }}>每月截止日</Text>
                  <InputNumber
                    size="small"
                    min={1}
                    max={31}
                    value={edit.due ?? undefined}
                    onChange={(v) => setEdit({ ...edit, due: (v as number) ?? null })}
                    placeholder="不设置"
                    style={{ width: 76 }}
                  />
                  <Text type="secondary" style={{ fontSize: 12 }}>号</Text>
                </Space>
              </Space>
            </div>
          );
        })}
      </div>
    </div>
    );
  }

  // 写汇报模板选择弹窗（飞书风格卡片）
  const writeUser = isAdmin && rPerson !== "all" ? rPeople.find((p) => p.user_id === rPerson) : rPeople[0];
  const writeSubmitted = new Set(
    ((writeUser?.reports || []) as any[]).filter((r) => r.status !== "草稿").map((r) => r.rtype)
  );
  const writeReportModal = (
    <Modal
      title="写汇报"
      open={writeModal}
      onCancel={() => setWriteModal(false)}
      footer={null}
      width={760}
    >
      <div style={{ textAlign: "right", marginBottom: 10 }}>
        <Button type="link" size="small" onClick={() => message.info("选择对应汇报卡片填写即可，已提交的卡片可再次填写进行补交")}>
          补交汇报
        </Button>
      </div>
      <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fill,minmax(190px,1fr))", gap: 14, maxHeight: 420, overflowY: "auto" }}>
        {reportTypes.length === 0 && <Text type="secondary" style={{ fontSize: 13 }}>暂无汇报模板，请先在「模板」页签添加</Text>}
        {reportTypes.map((t) => {
          const submitted = writeSubmitted.has(t.name);
          return (
            <div
              key={t.id}
              onClick={() => {
                setWriteModal(false);
                openNewReport(writeUser?.user_id, writeUser?.nickname, t.name);
              }}
              style={{
                border: "1px solid #e5e6eb", borderRadius: 10, padding: "12px 14px", cursor: "pointer",
                background: "#fff", transition: "box-shadow .2s", minHeight: 150,
                display: "flex", flexDirection: "column", gap: 8,
              }}
              onMouseEnter={(e) => (e.currentTarget.style.boxShadow = "0 4px 12px rgba(31,35,41,.12)")}
              onMouseLeave={(e) => (e.currentTarget.style.boxShadow = "none")}
            >
              <Text type="secondary" style={{ fontSize: 11 }}>
                {submitted ? `${dayjs().format("MM-DD")} 已提交` : "本月未提交"}
              </Text>
              <div style={{ fontSize: 14, fontWeight: 600, color: "#1f2329", lineHeight: 1.4 }}>
                {t.name === "月报" ? "宝鑫华盛科技有限公司工作月报" : t.name}
              </div>
              <div style={{ display: "grid", gap: 6 }}>
                {(t.sections || []).map((s: any, i: number) => (
                  <div key={i} style={{ borderTop: "1px solid #f0f1f2", paddingTop: 5 }}>
                    <div style={{ fontSize: 12, color: "#1f2329" }}>{s.name}</div>
                    <div style={{ fontSize: 11, color: "#8f959e" }}>请填写</div>
                  </div>
                ))}
              </div>
            </div>
          );
        })}
      </div>
    </Modal>
  );

  const reportModals = (
    <>
      {writeReportModal}
      <Modal
        title="汇报种类设置"
        open={typeModal}
        onCancel={() => setTypeModal(false)}
        footer={null}
        width={520}
      >
        {reportTypesPanel()}
      </Modal>
      {/* 汇报详情弹窗（飞书视图点击列表/表格行打开） */}
      <Modal
        title={rDetail ? `${rDetail.rtype || ""} · ${rDetail.title || "未命名汇报"}` : ""}
        open={!!rDetail}
        onCancel={() => setRDetail(null)}
        footer={null}
        width={640}
      >
        {rDetail && (
          <div style={{ display: "grid", gap: 12 }}>
            <Text type="secondary" style={{ fontSize: 12 }}>
              {rDetail.nickname || user?.nickname || ""} · {rDetail.created_at || rDetail.month} 提交
            </Text>
            {reportDetailBody(rDetail)}
            {(rDetail.comments || []).length > 0 && (
              <div style={{ borderTop: "1px dashed #e5e6eb", paddingTop: 10, display: "grid", gap: 8 }}>
                <Text strong style={{ fontSize: 12, color: "#646a73" }}>评论（{(rDetail.comments as any[]).length}）</Text>
                {(rDetail.comments as any[]).map((c, ci) => (
                  <div key={ci} style={{ fontSize: 12, background: "#f7f8fa", borderRadius: 8, padding: "8px 10px" }}>
                    <Space size={8}>
                      <Text strong style={{ fontSize: 12 }}>{c.nickname || c.username}</Text>
                      <Text type="secondary" style={{ fontSize: 11 }}>{c.created_at}</Text>
                    </Space>
                    <div style={{ marginTop: 2, whiteSpace: "pre-wrap", fontSize: 12 }}>{c.text}</div>
                  </div>
                ))}
              </div>
            )}
            {isAdmin && (
              <div style={{ display: "flex", gap: 8 }}>
                <Input
                  size="small"
                  placeholder="输入评论，回车发送…"
                  value={commentDrafts[rDetail.id] || ""}
                  onChange={(e) => setCommentDrafts((p) => ({ ...p, [rDetail.id]: e.target.value }))}
                  onPressEnter={() => submitComment(rDetail.id)}
                />
                <Button size="small" type="primary" loading={!!commentSending[rDetail.id]} onClick={() => submitComment(rDetail.id)}>评论</Button>
              </div>
            )}
            {isAdmin && (
              <Popconfirm title="确认删除该汇报？" onConfirm={() => { delReport(rDetail.id); setRDetail(null); }}>
                <Button size="small" danger icon={<Trash2 size={12} />}>删除汇报</Button>
              </Popconfirm>
            )}
          </div>
        )}
      </Modal>
      <Modal
        title={reportEditor.rid ? `编辑汇报 — ${reportEditor.userName || ""}` : `新建汇报${reportEditor.userName ? ` — ${reportEditor.userName}` : ""}（${month}）`}
        open={reportEditor.open}
        onCancel={() => setReportEditor({ ...reportEditor, open: false })}
        width={640}
        footer={[
          <Button key="cancel" onClick={() => setReportEditor({ ...reportEditor, open: false })}>取消</Button>,
          <Button key="draft" loading={reportSubmitting === "草稿"} disabled={!!reportSubmitting && reportSubmitting !== "草稿"} onClick={() => submitReport("草稿")}>存草稿</Button>,
          <Button key="submit" type="primary" loading={reportSubmitting === "已提交"} disabled={!!reportSubmitting && reportSubmitting !== "已提交"} onClick={() => submitReport("已提交")}>提交</Button>,
        ]}
      >
        <Space style={{ marginBottom: 12 }} wrap>
          <Text type="secondary" style={{ fontSize: 13 }}>类型：</Text>
          <Segmented
            value={reportEditor.rtype}
            onChange={(v) => {
              const tpl = tplSectionsOf(v as string);
              setReportEditor({ ...reportEditor, rtype: v as string, sections: tpl.sections, allowAtt: tpl.allow, attachments: [], rich: tpl.rich });
            }}
            options={(reportTypes.length ? reportTypes.map((t) => t.name) : ["月报", "年报", "自由汇报"])}
          />
        </Space>
        <Input
          style={{ marginBottom: 16 }}
          placeholder="汇报标题（如：12月工作汇报）"
          value={reportEditor.title}
          onChange={(e) => setReportEditor({ ...reportEditor, title: e.target.value })}
        />
        {reportEditor.sections.map((s, i) => (
          <div key={`${s.name}-${i}`} style={{ marginBottom: 16 }}>
            <Text strong style={{ fontSize: 13, color: "#3370ff" }}>{s.name}</Text>
            {reportEditor.rich ? (
              <div style={{ marginTop: 6 }}>
                <RichTextEditor
                  value={s.text}
                  onChange={(html) => {
                    const sections = [...reportEditor.sections];
                    sections[i] = { name: s.name, text: html };
                    setReportEditor({ ...reportEditor, sections });
                  }}
                />
              </div>
            ) : (
              <TextArea
                rows={3}
                style={{ marginTop: 6 }}
                value={s.text}
                onChange={(e) => {
                  const sections = [...reportEditor.sections];
                  sections[i] = { name: s.name, text: e.target.value };
                  setReportEditor({ ...reportEditor, sections });
                }}
                placeholder={`填写${s.name}……`}
              />
            )}
          </div>
        ))}
        {reportEditor.allowAtt && (
          <div style={{ marginBottom: 12 }}>
            <Text strong style={{ fontSize: 13, color: "#3370ff" }}>附件</Text>
            <Upload
              multiple
              showUploadList={false}
              customRequest={async (opt: any) => {
                const fd = new FormData();
                fd.append("file", opt.file);
                try {
                  const r: any = await apiClient.post("/upload/image", fd, { headers: { "Content-Type": "multipart/form-data" } });
                  const url = pickUrl(r);
                  if (url) {
                    setReportEditor((pe) => ({ ...pe, attachments: [...pe.attachments, { name: opt.file.name, url }] }));
                    opt.onSuccess?.({}, opt.file);
                  } else { opt.onError?.(new Error("上传失败")); }
                } catch (e: any) {
                  message.error(e?.response?.data?.detail || "附件上传失败");
                  opt.onError?.(e);
                }
              }}
            >
              <Button size="small" icon={<Plus size={12} />}>添加附件（图片，≤10MB）</Button>
            </Upload>
            {reportEditor.attachments.length > 0 && (
              <div style={{ display: "flex", flexWrap: "wrap", gap: 8, marginTop: 8 }}>
                {reportEditor.attachments.map((a, i) => (
                  <a key={i} href={a.url} target="_blank" rel="noreferrer" style={{ fontSize: 12 }}>
                    <Tag color="blue" style={{ cursor: "pointer" }}>{a.name} ↗</Tag>
                  </a>
                ))}
              </div>
            )}
          </div>
        )}
      </Modal>
    </>
  );

  // ---- 个人视图 ----
  if (!isAdmin) {
    if (panel === "report") {
      return (
        <Spin spinning={loading}>
          {feishuReportView}
          {reportModals}
        </Spin>
      );
    }
    const attList = mine?.["考勤绩效"] || [];
    const bizList = mine?.["业绩绩效"] || [];
    const list = panel === "att" ? attList : bizList;
    return (
      <Spin spinning={loading}>
        <div style={{ marginBottom: 16 }}>
          <Text strong style={{ fontSize: 16, display: "block", marginBottom: 10 }}>
            {category}
          </Text>
          <Space size={10}>
            <DatePicker picker="month" value={dayjs(month)} onChange={(d) => d && setMonth(d.format("YYYY-MM"))} allowClear={false} />
            <Text type="secondary" style={{ fontSize: 13 }}>
              我的{category}记录{panel === "att" ? "（含个人考勤日历，只读）" : ""}
            </Text>
          </Space>
        </div>
        {panel === "att" && attAbnormalList}
        <Card title={`${month} ${category}`} styles={{ body: { padding: "16px 20px" } }}>
          {list.length === 0 ? (
            <Empty description="本月暂无该类绩效记录" style={{ padding: "24px 0" }} />
          ) : (
            <div style={{ display: "grid", gap: 10 }}>{list.map(scoreCard)}</div>
          )}
        </Card>
        {panel === "att" && attCalendar}
      </Spin>
    );
  }

  // ---- 管理员/汇报视图 ----
  if (panel === "report") {
    return (
      <Spin spinning={loading}>
        {feishuReportView}
        {reportModals}
      </Spin>
    );
  }

  // ---- 管理员视图：左侧员工列表（搜索/排序/部门分组） + 右侧内容看板 ----
  return (
    <Spin spinning={loading || importing} tip={importing ? "正在导入考勤 Excel，请稍候…" : "数据加载中，请稍候…"} size="large">
      <div style={{ marginBottom: 16 }}>
        <Text strong style={{ fontSize: 16, display: "block", marginBottom: 10 }}>
          {category}
        </Text>
        <Space size={10} wrap>
          <DatePicker picker="month" value={dayjs(month)} onChange={(d) => d && setMonth(d.format("YYYY-MM"))} allowClear={false} />
          <Text type="secondary" style={{ fontSize: 13 }}>
            左侧选择员工查看{category}明细
          </Text>
        </Space>
      </div>
      <div style={{ display: "flex", gap: 16, alignItems: "flex-start" }}>
        {/* 左侧员工列表 */}
        <Card
          size="small"
          styles={{ body: { padding: 12 } }}
          style={{ width: 268, flexShrink: 0 }}
          title={<span><Users size={14} style={{ marginRight: 6, verticalAlign: -2 }} />员工列表</span>}
        >
          <Input
            size="small"
            placeholder="搜索员工"
            allowClear
            prefix={<Search size={13} style={{ color: "#8f959e" }} />}
            value={keyword}
            onChange={(e) => setKeyword(e.target.value)}
            style={{ marginBottom: 8 }}
          />
          <Select
            size="small"
            style={{ width: "100%", marginBottom: 8 }}
            value={sortMode}
            onChange={(v) => setSortMode(v)}
            options={[
              { value: "alpha", label: "按首字符排序" },
              { value: "dept", label: "按部门分组" },
            ]}
          />
          <div style={{ maxHeight: 600, overflowY: "auto", minHeight: 120 }}>
            {grouped.length === 0 && <Text type="secondary" style={{ fontSize: 13 }}>暂无人员数据</Text>}
            {grouped.length > 0 && Object.keys(staffList).length === 0 && (
              <Text type="secondary" style={{ fontSize: 13 }}>没有匹配「{keyword}」的员工</Text>
            )}
            {Object.entries(staffList).map(([grp, list]) => (
              <div key={grp} style={{ marginBottom: 8 }}>
                <div style={{ fontSize: 12, color: "#8f959e", padding: "4px 10px 2px" }}>
                  {grp}（{(list as any[]).length}）
                </div>
                {(list as any[]).map(staffRow)}
              </div>
            ))}
          </div>
        </Card>

        {/* 右侧内容看板 */}
        <Card
          style={{ flex: 1, minWidth: 0 }}
          styles={{ body: { padding: "16px 20px" } }}
          title={
            selUser ? (
              <Space size={8}>
                <div style={{ width: 30, height: 30, borderRadius: "50%", background: "#3370ff", color: "#fff", display: "flex", alignItems: "center", justifyContent: "center", fontSize: 13 }}>
                  {(selUser.nickname || "?").slice(0, 1)}
                </div>
                <span style={{ fontSize: 15 }}>{selUser.nickname}</span>
                <Text type="secondary" style={{ fontSize: 12, fontWeight: 400 }}>
                  {month}｜{selUser.department || "未分配部门"}
                </Text>
              </Space>
            ) : (
              "内容看板"
            )
          }
          extra={
            selUser && (
              <Space size={8}>
                <Button icon={<Download size={13} />} onClick={exportPerf}>导出明细</Button>
                <Button type="primary" icon={<Plus size={13} />} onClick={() => { scoreForm.resetFields(); setScoreModal({ open: true, userId: selUser.user_id, userName: selUser.nickname }); }}>
                  记分
                </Button>
              </Space>
            )
          }
        >
          {!selUser ? (
            <Empty description={grouped.length ? "请在左侧选择员工" : "暂无人员数据"} style={{ padding: "40px 0" }} />
          ) : (
            <>
              {panel === "att" && attAbnormalList}
              {(selUser[category] || []).length === 0 ? (
                <Empty description={`本月暂无${category}记录`} style={{ padding: "24px 0" }} />
              ) : (
                <div style={{ display: "grid", gap: 10 }}>{(selUser[category] || []).map(scoreCard)}</div>
              )}
              {category === "业绩绩效" && (selUser[category] || []).length > 0 && (
                <div style={{ marginTop: 14, paddingTop: 12, borderTop: "1px solid #f0f0f0" }}>
                  <Space size={8} wrap>
                    <Tag color="purple">考勤合计 {(selUser["考勤绩效"] || []).reduce((s: number, x: any) => s + (x.score || 0), 0)}</Tag>
                    <Tag color="geekblue">业绩合计 {(selUser["业绩绩效"] || []).reduce((s: number, x: any) => s + (x.score || 0), 0)}</Tag>
                    <Tag color="magenta">总计 {(selUser["考勤绩效"] || []).reduce((s: number, x: any) => s + (x.score || 0), 0) + (selUser["业绩绩效"] || []).reduce((s: number, x: any) => s + (x.score || 0), 0)}</Tag>
                  </Space>
                </div>
              )}
              {panel === "att" && attCalendar}
            </>
          )}
        </Card>
      </div>
      <Modal
        title={`记${category} — ${scoreModal.userName || ""}（${month}）`}
        open={scoreModal.open}
        onOk={saveScore}
        confirmLoading={scoreSaving}
        onCancel={() => setScoreModal({ open: false })}
        destroyOnClose
        width={520}
      >
        <Form form={scoreForm} layout="vertical">
          <Form.Item name="score" label="总分" rules={[{ required: true, message: "请输入总分" }]}>
            <InputNumber min={0} max={1000} style={{ width: "100%" }} />
          </Form.Item>
          <Form.Item label="评分细项（可留空）" style={{ marginBottom: 0 }}>
            <Form.List name="items" initialValue={[{}]}>
              {(fields, { add, remove }) => (
                <>
                  {fields.map((f) => (
                    <Space key={f.key} style={{ display: "flex", marginBottom: 4 }} align="baseline">
                      <Form.Item name={[f.name, "name"]} noStyle>
                        <Input placeholder="细项名（如出勤率）" style={{ width: 160 }} />
                      </Form.Item>
                      <Form.Item name={[f.name, "value"]} noStyle>
                        <Input placeholder="内容（如 95%）" style={{ width: 160 }} />
                      </Form.Item>
                      <Button type="text" danger icon={<Trash2 size={13} />} onClick={() => remove(f.name)} />
                    </Space>
                  ))}
                  <Button size="small" type="dashed" icon={<Plus size={12} />} onClick={() => add()}>添加细项</Button>
                </>
              )}
            </Form.List>
          </Form.Item>
          <Form.Item name="remark" label="备注" style={{ marginTop: 12 }}>
            <Input placeholder="备注（可选）" />
          </Form.Item>
        </Form>
      </Modal>
      <Modal
        title={`考勤录入 — ${selUser?.nickname || ""}（${attModal.date || ""}）`}
        open={attModal.open}
        onCancel={() => setAttModal({ open: false })}
        footer={[
          <Button key="cancel" onClick={() => setAttModal({ open: false })}>取消</Button>,
          <Button key="del" danger onClick={() => saveAtt("清除")}>清除记录</Button>,
          <Button key="ok" type="primary" onClick={() => saveAtt(attModal.status || "正常")}>保存</Button>,
        ]}
        width={420}
      >
        <div style={{ marginBottom: 12 }}>
          <Text type="secondary" style={{ fontSize: 12, display: "block", marginBottom: 6 }}>考勤状态</Text>
          <Segmented
            value={attModal.status || "正常"}
            onChange={(v) => setAttModal((p) => ({ ...p, status: v as string }))}
            options={[
              { value: "正常", label: <span style={{ color: "#3a9a5c" }}>正常（绿）</span> },
              { value: "异常", label: <span style={{ color: "#d03a3f" }}>异常（红）</span> },
            ]}
          />
        </div>
        <div>
          <Text type="secondary" style={{ fontSize: 12, display: "block", marginBottom: 6 }}>备注（可选）</Text>
          <Input
            value={attModal.remark || ""}
            placeholder="如：病假、迟到原因等"
            onChange={(e) => setAttModal((p) => ({ ...p, remark: e.target.value }))}
          />
        </div>
      </Modal>

      {/* 加班与加班费设置：签退起算口径 + 角色单价 */}
      <Modal
        title="加班与加班费设置"
        open={otSettingOpen}
        onCancel={() => setOtSettingOpen(false)}
        onOk={saveOtSettings}
        confirmLoading={otSaving}
        okText="保存设置"
        cancelText="取消"
        width={680}
        destroyOnClose
      >
        <Spin spinning={otSettingLoading}>
          <Alert
            type="info"
            showIcon
            style={{ marginBottom: 16 }}
            message="加班分钟按每日「最后签退时间 − 下班起算时间」计算，精确到分钟（如 18:32 计 2 分钟，18:30 计 0）。数据来自导入的飞书考勤 Excel，重新导入会覆盖当日打卡数据；休息日/节假日加班一期暂不计入。"
          />
          <div style={{ display: "flex", gap: 16, flexWrap: "wrap", marginBottom: 18, alignItems: "flex-end" }}>
            <div>
              <Text type="secondary" style={{ fontSize: 12, display: "block", marginBottom: 6 }}>下班起算时间</Text>
              <Input
                value={otForm.off_work_time}
                style={{ width: 110 }}
                placeholder="18:30"
                maxLength={5}
                onChange={(e) => setOtForm((p) => ({ ...p, off_work_time: e.target.value }))}
              />
            </div>
            <div>
              <Text type="secondary" style={{ fontSize: 12, display: "block", marginBottom: 6 }}>签退宽限（分钟）</Text>
              <InputNumber
                min={0}
                max={120}
                value={otForm.grace_minutes}
                style={{ width: 120 }}
                onChange={(v) => setOtForm((p) => ({ ...p, grace_minutes: Number(v) || 0 }))}
              />
            </div>
            <div>
              <Text type="secondary" style={{ fontSize: 12, display: "block", marginBottom: 6 }}>取整方式</Text>
              <Select
                value={otForm.rounding}
                style={{ width: 160 }}
                onChange={(v) => setOtForm((p) => ({ ...p, rounding: v }))}
                options={[
                  { value: "minute", label: "精确到分钟" },
                  { value: "floor30", label: "满 30 分钟取整" },
                ]}
              />
            </div>
            <Tooltip title="一期暂未启用：休息日/节假日加班仍走调休体系，避免重复计算">
              <div style={{ display: "flex", alignItems: "center", gap: 8, paddingBottom: 4, cursor: "not-allowed" }}>
                <Switch checked={false} disabled size="small" />
                <Text type="secondary" style={{ fontSize: 12 }}>休息日加班也计算（暂未启用）</Text>
              </div>
            </Tooltip>
          </div>

          {/* 加班抵扣请假时长开关 + 参与抵扣假别 */}
          <div style={{ border: "1px solid #e5e7eb", borderRadius: 8, padding: "10px 12px", marginBottom: 12 }}>
            <div style={{ display: "flex", alignItems: "flex-start", justifyContent: "space-between", gap: 12 }}>
              <div style={{ flex: 1 }}>
                <Text strong style={{ fontSize: 13 }}>加班抵扣请假时长</Text>
                <div>
                  <Text type="secondary" style={{ fontSize: 12 }}>
                    开启后导出的月度汇总与个人表按「加班小时 1:1 抵扣所选假别请假时长」计算抵扣后请假，并在个人 sheet 表尾写出明细过程。请假时长联动已通过请假申请（单位小时，最小 0.5 小时，整天按 8 小时）。
                  </Text>
                </div>
              </div>
              <Switch
                checked={otForm.ot_offset_leave}
                onChange={(v) => setOtForm((p) => ({ ...p, ot_offset_leave: v }))}
              />
            </div>
            {otForm.ot_offset_leave && (
              <div style={{ marginTop: 8, display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
                <Text style={{ fontSize: 12, whiteSpace: "nowrap" }}>参与抵扣假别</Text>
                <Select
                  mode="multiple"
                  size="small"
                  style={{ minWidth: 320, maxWidth: "100%", flex: 1 }}
                  placeholder="选择参与加班抵扣的请假类型"
                  value={otForm.ot_offset_leave_types}
                  onChange={(v: string[]) => setOtForm((p) => ({ ...p, ot_offset_leave_types: v }))}
                  options={["事假", "病假", "年假", "调休", "婚假", "产假", "其他"].map((v) => ({ value: v, label: v }))}
                />
              </div>
            )}
          </div>

          <div style={{ marginBottom: 8, display: "flex", alignItems: "center", justifyContent: "space-between" }}>
            <Text strong style={{ fontSize: 14 }}>角色加班费</Text>
            <Text type="secondary" style={{ fontSize: 12 }}>开启后，该角色员工的月度汇总自动按「加班小时 × 单价」计算加班费</Text>
          </div>
          <Table
            size="small"
            rowKey="role_id"
            pagination={false}
            dataSource={otForm.rules}
            columns={[
              { title: "角色", dataIndex: "name", width: 200 },
              {
                title: "享有加班费",
                dataIndex: "eligible",
                width: 110,
                align: "center" as const,
                render: (v: boolean, row: any) => (
                  <Switch
                    size="small"
                    checked={v}
                    onChange={(checked) => setOtForm((p) => ({
                      ...p,
                      rules: p.rules.map((r) => r.role_id === row.role_id
                        ? { ...r, eligible: checked, hourly_rate: checked ? (r.hourly_rate ?? 22) : r.hourly_rate }
                        : r),
                    }))}
                  />
                ),
              },
              {
                title: "加班费单价（元/小时）",
                dataIndex: "hourly_rate",
                render: (v: number | null, row: any) => (
                  <InputNumber
                    min={0}
                    step={0.5}
                    precision={2}
                    disabled={!row.eligible}
                    value={v}
                    placeholder={row.eligible ? "如 22" : "先开启开关"}
                    style={{ width: 180 }}
                    onChange={(nv) => setOtForm((p) => ({
                      ...p,
                      rules: p.rules.map((r) => r.role_id === row.role_id ? { ...r, hourly_rate: nv } : r),
                    }))}
                  />
                ),
              },
            ]}
          />
        </Spin>
      </Modal>
      {reportModals}
    </Spin>
  );
}

// ==================== 通知中心 ====================

const NOTIF_KINDS: Record<string, { category: string; title: string; types: string[]; freeType?: boolean; desc: string }> = {
  call: {
    category: "来电通知",
    title: "来电通知",
    types: ["未接来电", "客户来电", "合作方来电", "面试邀约来电", "快递/外卖", "推销骚扰", "其他来电"],
    desc: "记录公司固定电话/手机来电情况，未接来电及时回访。",
  },
  holiday: {
    category: "放假通知",
    title: "放假通知",
    types: ["法定节假日", "公司放假", "调休安排", "临时放假"],
    desc: "发布放假与调休安排，全员周知。",
  },
  custom: {
    category: "自定义通知",
    title: "自定义通知",
    types: ["一般通知", "重要公告", "例行提醒"],
    freeType: true,
    desc: "自由发布各类通知、公告与提醒。",
  },
  ziniao: {
    category: "紫鸟IP监控",
    title: "紫鸟IP监控",
    types: ["IP变更", "登录异常", "环境告警", "门店IP巡检"],
    desc: "记录紫鸟浏览器店铺 IP 变动与登录异常监控情况。",
  },
};

/** 放假通知：QQ/飞书群机器人 + 模板 + 日期节点前一天自动发送 + 各群独立内容 + 后三次预发送 */
function HolidayNotifyModule() {
  const { user } = useAuth();
  const isAdmin = isAdminRole(user?.role);
  const [tab, setTab] = useState("bots");
  const [bots, setBots] = useState<any[]>([]);
  const [templates, setTemplates] = useState<any[]>([]);
  const [nodes, setNodes] = useState<any[]>([]);
  const [preview, setPreview] = useState<any[]>([]);
  const [logs, setLogs] = useState<any[]>([]);
  const [loading, setLoading] = useState(true);
  // 机器人弹窗
  const [botModal, setBotModal] = useState(false);
  const [editingBot, setEditingBot] = useState<any>(null);
  const [botForm] = Form.useForm();
  // 模板弹窗
  const [tplModal, setTplModal] = useState(false);
  const [editingTpl, setEditingTpl] = useState<any>(null);
  const [tplForm] = Form.useForm();
  const [tplNodeSel, setTplNodeSel] = useState<string>("");
  const tplContentRef = useRef<any>(null);
  const WEEK_CN = ["周日", "周一", "周二", "周三", "周四", "周五", "周六"];
  const fmtRangeCn = (s: string, e: string) => {
    const ds = dayjs(s), de = dayjs(e);
    if (!ds.isValid() || !de.isValid()) return `${s} ~ ${e}`;
    if (ds.isSame(de, "day")) {
      // 单休：周日休息，前一天周六上班
      if (ds.day() === 0) {
        const sat = ds.subtract(1, "day");
        return `${sat.month() + 1}月${sat.date()}日（${WEEK_CN[sat.day()]}）上班，${ds.month() + 1}月${ds.date()}日（${WEEK_CN[ds.day()]}）休息`;
      }
      return `${ds.month() + 1}月${ds.date()}日（${WEEK_CN[ds.day()]}）`;
    }
    return `${ds.month() + 1}月${ds.date()}日（${WEEK_CN[ds.day()]}）到 ${de.month() + 1}月${de.date()}日（${WEEK_CN[de.day()]}）`;
  };
  /** 日期节点下拉选项：每个节点一组，含「最近第 N 个时段」（带具体日期，发送时自动替补）和各具体时段 */
  const nodeRangeOptions = useMemo(() => {
    const groups: Record<string, any[]> = {};
    nodes.forEach((n) => { (groups[n.name] = groups[n.name] || []).push(n); });
    const today = dayjs().startOf("day");
    return Object.entries(groups).map(([name, list]) => {
      const sorted = [...list].sort((a: any, b: any) => (a.start_date < b.start_date ? -1 : 1));
      const upcoming = sorted.filter((r: any) => !dayjs(r.end_date).isBefore(today));
      return {
        label: name,
        title: name,
        options: [
          ...upcoming.map((r: any, i: number) => ({
            label: `最近第${i + 1}个时段：${fmtRangeCn(r.start_date, r.end_date)}`,
            value: `${name}#${i + 1}`,
          })),
          ...sorted.map((r: any) => ({
            label: `指定时段 ${r.start_date} ~ ${r.end_date}${r.last_sent_cycle === r.start_date ? "（已发送）" : ""}`,
            value: `${name}@${r.start_date}`,
          })),
        ],
      };
    });
  }, [nodes]);
  /** 把内容中的日期时段标记解析为自然中文日期文本（仅用于展示；存储仍保留标记以便发送时动态滚动替补）
   *  refDate：参照日期（预览时传各节点自己的开始日期，使每条预览内容各自后移替补） */
  const resolveWindowText = useCallback((content: string, refDate?: string) => {
    if (!content || !content.includes("日期时段")) return content;
    const ref = refDate && dayjs(refDate).isValid() ? dayjs(refDate).startOf("day") : dayjs().startOf("day");
    const EMPTY = "\x00";
    let out = content.replace(/【日期时段[:：]([^】@#]+?)(?:@([\d-]+)|#(\d+))?】/g, (_m, name: string, from: string, nth: string) => {
      const rows = nodes.filter((n: any) => n.name === name.trim())
        .sort((a: any, b: any) => (a.start_date < b.start_date ? -1 : 1));
      let up = rows.filter((r: any) => !dayjs(r.end_date).isBefore(ref));
      if (nth) {
        const idx = parseInt(nth, 10) - 1;
        // nth 超出未来时段数量时显示为空（占位符），不回退到最后时段（避免"下周"重复"本周"内容）
        const one = up[idx];
        return one ? fmtRangeCn(one.start_date, one.end_date) : EMPTY;
      }
      if (from) {
        const f = up.filter((r: any) => r.start_date >= from);
        if (f.length) up = f;
        else {
          const all = rows.filter((r: any) => r.start_date >= from);
          up = all.length ? all : rows.slice(-1);
        }
      }
      if (!up.length) up = rows.slice(-1);
      // 手动选了具体时间段只取所选那一段；自动模式取最近 2 段（滚动替补）
      const one = from ? up[0] : null;
      if (one) return fmtRangeCn(one.start_date, one.end_date);
      return up.slice(0, 2).map((r: any) => fmtRangeCn(r.start_date, r.end_date)).join("，");
    });
    // 空时段行处理：整行不含日期数字 → 整行隐藏（如「【下周周末安排】休息」），避免孤立文案
    out = out.split("\n").filter((line) => {
      if (!line.includes(EMPTY)) return true;
      const rest = line.split(EMPTY).join("");
      return /\d/.test(rest); // 含数字（日期）则保留该行文字，否则整行隐藏
    }).map((line) => line.split(EMPTY).join("").replace(/^[,，、;；\s]+/, ""))
      .join("\n").replace(/\n{3,}/g, "\n\n");
    return out;
  }, [nodes]);
  /** 显示文本光标位置 → 存储串（含标记）位置映射。
   *  输入框展示的是解析后的中文日期文本，长度与存储的标记串不同，需按标记逐段换算。 */
  const dispToStoredIdx = useCallback((stored: string, dispIdx: number, refDate?: string) => {
    const re = /【日期时段[:：][^】]*】/g;
    let sIdx = 0, dIdx = 0;
    let m: RegExpExecArray | null;
    while ((m = re.exec(stored))) {
      const before = m.index - sIdx; // 标记前的普通字符两边长度一致
      if (dispIdx <= dIdx + before) return sIdx + (dispIdx - dIdx);
      dIdx += before;
      const resolvedLen = resolveWindowText(m[0], refDate).length;
      dIdx += resolvedLen;
      sIdx = m.index + m[0].length;
      if (dispIdx <= dIdx) return m.index; // 光标落在标记对应区域 → 插到标记前
    }
    return sIdx + (dispIdx - dIdx);
  }, [resolveWindowText]);
  /** 向模板内容光标处插入任意文本（标记/(@所有人)等） */
  const insertTplText = (txt: string) => {
    const cur = tplForm.getFieldValue("content") || "";
    const el: any = tplContentRef.current?.resizableTextArea?.textArea;
    if (el && typeof el.selectionStart === "number") {
      const s = dispToStoredIdx(cur, el.selectionStart);
      const e2 = el.selectionEnd > el.selectionStart ? dispToStoredIdx(cur, el.selectionEnd) : s;
      tplForm.setFieldsValue({ content: cur.slice(0, s) + txt + cur.slice(e2) });
      setTimeout(() => { el.focus(); }, 0);
    } else {
      tplForm.setFieldsValue({ content: cur + txt });
    }
  };
  /** 向模板内容光标处插入时间段标记（发送时自动替换为滚动时间窗口中文日期文本） */
  const insertTplRange = () => {
    if (!tplNodeSel) { message.warning("请先选择日期节点/时间段"); return; }
    insertTplText(`【日期时段:${tplNodeSel}】`);
  };
  // 节点弹窗
  const [nodeModal, setNodeModal] = useState(false);
  const [editingNode, setEditingNode] = useState<any>(null);
  const [nodeForm] = Form.useForm();
  // 模板级各群独立内容编辑状态（各群内容在模板里维护，日期节点不再处理）
  const [tplOvValues, setTplOvValues] = useState<Record<string, string>>({});
  const [tplOvEnabled, setTplOvEnabled] = useState<Record<string, boolean>>({});
  const [tplOvNodeSel, setTplOvNodeSel] = useState<string>("");
  const tplOvFocusRef = useRef<string>(""); // 最近聚焦的群 textarea（bot_id）
  const tplOvTaRefs = useRef<Record<string, any>>({});
  /** 初始化模板各群独立内容编辑状态 */
  const initTplOv = (ov: Record<string, any> | null | undefined) => {
    const vals: Record<string, string> = {};
    const enas: Record<string, boolean> = {};
    bots.forEach((b: any) => {
      const sv = (ov || {})[String(b.id)];
      vals[String(b.id)] = typeof sv === "string" ? sv : (sv?.content ?? "");
      enas[String(b.id)] = typeof sv === "object" && sv !== null ? sv.enabled !== false : true;
    });
    setTplOvValues(vals);
    setTplOvEnabled(enas);
    setTplOvNodeSel("");
    tplOvFocusRef.current = "";
  };
  /** 向最近聚焦的群内容 textarea 光标处插入时间段标记（发送时自动替换为滚动时间窗口文本） */
  const insertTplOvRange = () => {
    const botId = tplOvFocusRef.current;
    if (!botId) { message.warning("请先点击要编辑的群内容输入框"); return; }
    if (!tplOvNodeSel) { message.warning("请先选择日期节点/时间段"); return; }
    const mark = `【日期时段:${tplOvNodeSel}】`;
    const cur = tplOvValues[botId] ?? "";
    const el: any = tplOvTaRefs.current[botId]?.resizableTextArea?.textArea;
    if (el && typeof el.selectionStart === "number") {
      // 显示文本 → 存储串位置换算（展示为解析后的中文日期，长度与标记串不同）
      const s = dispToStoredIdx(cur, el.selectionStart);
      const e2 = el.selectionEnd > el.selectionStart ? dispToStoredIdx(cur, el.selectionEnd) : s;
      setTplOvValues((prev) => ({ ...prev, [botId]: cur.slice(0, s) + mark + cur.slice(e2) }));
      setTimeout(() => { el.focus(); }, 0);
    } else {
      setTplOvValues((prev) => ({ ...prev, [botId]: cur + mark }));
    }
  };
  // 自定义消息
  const [customForm] = Form.useForm();

  const loadAll = useCallback(async () => {
    setLoading(true);
    try {
      const [b, t, n, p, l] = await Promise.all([
        notifyApi.listBots(), notifyApi.listTemplates(), notifyApi.listNodes(),
        notifyApi.preview().catch(() => null), notifyApi.listLogs(),
      ]);
      setBots(b?.data?.data || []);
      setTemplates(t?.data?.data || []);
      setNodes(n?.data?.data || []);
      setPreview(p?.data?.data || []);
      setLogs(l?.data?.data || []);
    } finally {
      setLoading(false);
    }
  }, []);
  useEffect(() => { loadAll(); }, [loadAll]);
  // 预发送内容实时刷新：每 60 秒 + 页面重新可见时重新拉取（已发送的自动移出列表、内容随模板更新）
  useEffect(() => {
    const timer = setInterval(loadAll, 60000);
    const onVis = () => { if (document.visibilityState === "visible") loadAll(); };
    document.addEventListener("visibilitychange", onVis);
    return () => { clearInterval(timer); document.removeEventListener("visibilitychange", onVis); };
  }, [loadAll]);
  // 后三次预发送实时刷新：每 60 秒 + 页面重新可见时重新拉取，
  // 保证时段发送完成后窗口自动前移（如“时段1、时段2”→“时段2、时段3”）
  useEffect(() => {
    const refreshPreview = async () => {
      try {
        const p: any = await notifyApi.preview();
        setPreview(p?.data?.data || []);
      } catch { /* ignore */ }
    };
    const timer = setInterval(refreshPreview, 60000);
    const onVisible = () => { if (document.visibilityState === "visible") refreshPreview(); };
    document.addEventListener("visibilitychange", onVisible);
    window.addEventListener("focus", onVisible);
    return () => {
      clearInterval(timer);
      document.removeEventListener("visibilitychange", onVisible);
      window.removeEventListener("focus", onVisible);
    };
  }, []);

  const PLATFORM_TAG: Record<string, { color: string; label: string }> = {
    feishu: { color: "blue", label: "飞书群机器人" },
    qq: { color: "geekblue", label: "QQ群机器人" },
    wecom: { color: "green", label: "企业微信群机器人" },
  };

  const saveBot = async () => {
    const v = await botForm.validateFields();
    if (editingBot) await notifyApi.updateBot(editingBot.id, v);
    else await notifyApi.createBot(v);
    message.success(editingBot ? "机器人已更新" : "机器人已添加");
    setBotModal(false);
    loadAll();
  };
  const saveTpl = async () => {
    const v = await tplForm.validateFields();
    // 组装各群独立内容：取消勾选→不发送；有内容→该群单独内容；留空→按模板默认发送
    const ov: Record<string, any> = {};
    Object.keys(tplOvValues).forEach((key) => {
      if (tplOvEnabled[key] === false) ov[key] = { enabled: false };
      else if ((tplOvValues[key] ?? "").trim()) ov[key] = { enabled: true, content: tplOvValues[key] };
    });
    const payload = { ...v, overrides: ov };
    if (editingTpl) await notifyApi.updateTemplate(editingTpl.id, payload);
    else await notifyApi.createTemplate(payload);
    message.success(editingTpl ? "模板已更新" : "模板已创建");
    setTplModal(false);
    loadAll();
  };
  const saveNode = async () => {
    const v = await nodeForm.validateFields();
    const ranges: any[] = (v.ranges || []).map((x: any) => x.range).filter(Boolean);
    const sendDay: string | null = v.send_day ? v.send_day.format("YYYY-MM-DD") : null;
    if (editingNode?.groupEdit) {
      // 整组编辑：按新时段列表逐段更新（多退少补），各段保留自身独立内容
      const list: any[] = editingNode.list || [];
      const n = Math.max(list.length, ranges.length);
      for (let i = 0; i < n; i++) {
        const [s, e] = ranges[i] || [];
        if (i < list.length && s) {
          await notifyApi.updateNode(list[i].id, {
            name: v.name, start_date: s.format("YYYY-MM-DD"), end_date: e.format("YYYY-MM-DD"),
            template_id: v.template_id ?? null, enabled: v.enabled ?? true,
            overrides: list[i]?.overrides || {}, send_day: sendDay,
          });
        } else if (i >= list.length && s) {
          await notifyApi.createNode({
            name: v.name, start_date: s.format("YYYY-MM-DD"), end_date: e.format("YYYY-MM-DD"),
            template_id: v.template_id ?? null, enabled: v.enabled ?? true, overrides: {}, send_day: sendDay,
          });
        } else if (i < list.length && !s) {
          await notifyApi.deleteNode(list[i].id);
        }
      }
      message.success("整组节点已更新");
      setNodeModal(false);
      loadAll();
      return;
    }
    if (editingNode) {
      const [s, e] = ranges[0] || [];
      if (!s) { message.error("请选择日期时段"); return; }
      await notifyApi.updateNode(editingNode.id, {
        name: v.name, start_date: s.format("YYYY-MM-DD"), end_date: e.format("YYYY-MM-DD"),
        template_id: v.template_id ?? null, enabled: v.enabled ?? true,
        overrides: editingNode?.overrides || {}, send_day: sendDay,
      });
      message.success("节点已更新；修改时段后需在预发送内容中确认，确认后于发送日 18:00 自动发送");
    } else {
      for (const r of ranges) {
        await notifyApi.createNode({
          name: v.name, start_date: r[0].format("YYYY-MM-DD"), end_date: r[1].format("YYYY-MM-DD"),
          template_id: v.template_id ?? null, enabled: v.enabled ?? true, overrides: {}, send_day: sendDay,
        });
      }
      message.success(`已创建 ${ranges.length} 个日期时段节点；常规安排每周五 18:00 自动发送，人工调整的时段需确认后发送`);
    }
    setNodeModal(false);
    loadAll();
  };
  // 自定义消息：机器人选中与 @所有人 独立 state（避免 Checkbox 嵌套 Group 状态串扰）
  const [customSel, setCustomSel] = useState<number[]>([]);
  const [customAtAll, setCustomAtAll] = useState<Record<number, boolean>>({});
  const sendCustom = async () => {
    if (!customSel.length) { message.warning("请选择要发送的群机器人"); return; }
    if (!customForm.getFieldValue("content")) { message.warning("请输入消息内容"); return; }
    const v = await customForm.validateFields(["title", "content"]);
    const atMap: Record<string, boolean> = {};
    customSel.forEach((id) => { if (customAtAll[id]) atMap[String(id)] = true; });
    const r: any = await notifyApi.customSend({ bot_ids: customSel, title: v.title, content: v.content, content_type: "html", at_all: atMap });
    message.success(r?.data?.message || "已发送");
    customForm.resetFields();
    setCustomSel([]);
    setCustomAtAll({});
    loadAll();
  };

  return (
    <Spin spinning={loading}>
      <Card size="small" title={<span style={{ fontWeight: 600 }}>放假通知 · 群机器人</span>} extra={<Badge count={preview.filter((x) => !x.sent).length} color="#faad14" overflowCount={99} />}>
        <Tabs
          activeKey={tab}
          onChange={setTab}
          items={[
            {
              key: "bots", label: "机器人管理",
              children: (
                <>
                  {isAdmin && (
                    <Button type="primary" icon={<Plus size={14} />} style={{ marginBottom: 12 }}
                      onClick={() => { setEditingBot(null); botForm.resetFields(); botForm.setFieldsValue({ platform: "feishu", enabled: true }); setBotModal(true); }}>
                      添加消息机器人
                    </Button>
                  )}
                  <Table
                    size="small"
                    rowKey="id"
                    dataSource={bots}
                    pagination={false}
                    columns={[
                      { title: "名称", dataIndex: "name", width: 140 },
                      { title: "平台", dataIndex: "platform", width: 130, render: (p: string) => <Tag color={PLATFORM_TAG[p]?.color || "default"}>{PLATFORM_TAG[p]?.label || p}</Tag> },
                      { title: "Webhook", dataIndex: "webhook_url", ellipsis: true },
                      { title: "备注", dataIndex: "remark", width: 160, ellipsis: true },
                      { title: "启用", dataIndex: "enabled", width: 70, render: (v: boolean) => <Tag color={v ? "green" : "default"}>{v ? "启用" : "停用"}</Tag> },
                      ...(isAdmin ? [{
                        title: "操作", width: 200,
                        render: (_: any, r: any) => (
                          <Space size={4}>
                            <Button size="small" onClick={async () => {
                              try { const tr: any = await notifyApi.testBot(r.id); message.success(tr?.data?.message || `已向「${r.name}」发送测试消息`); loadAll(); }
                              catch (e: any) { message.error(e?.response?.data?.detail || "发送失败"); }
                            }}>测试</Button>
                            <Button size="small" onClick={() => { setEditingBot(r); botForm.setFieldsValue(r); setBotModal(true); }}>编辑</Button>
                            <Popconfirm title="确认删除该机器人？" onConfirm={async () => { await notifyApi.deleteBot(r.id); message.success("已删除"); loadAll(); }}>
                              <Button size="small" danger>删除</Button>
                            </Popconfirm>
                          </Space>
                        ),
                      }] : []),
                    ]}
                  />
                  {!isAdmin && <Alert type="warning" showIcon style={{ marginTop: 12 }} message="机器人由管理员维护，如需添加请联系管理员。" />}
                </>
              ),
            },
            {
              key: "holiday", label: "休假通知",
              children: (
                <>
                  {/* 模板管理 */}
                  <Card size="small" title={
                    <Space wrap>
                      <span>通知模板</span>
                      {isAdmin && <Button size="small" icon={<Plus size={12} />} onClick={() => { setEditingTpl(null); tplForm.resetFields(); initTplOv(null); setTplModal(true); }}>新增模板</Button>}
                    </Space>
                  } style={{ marginBottom: 12 }}>
                    {templates.length === 0 && <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="暂无模板（不用模板时按默认格式发送）" />}
                    {templates.map((t) => (
                      <div key={t.id} style={{ padding: "8px 0", borderBottom: "1px dashed #f0f0f0", display: "flex", justifyContent: "space-between", alignItems: "flex-start", gap: 8 }}>
                        <div style={{ flex: 1 }}>
                          <Space><Tag color="purple">{t.name}</Tag><Text type="secondary" style={{ fontSize: 12 }}>占位符：{"{node} 节点名 / {start} 开始 / {end} 结束 / {days} 天数"}</Text></Space>
                          <div style={{ fontSize: 13, marginTop: 4, whiteSpace: "pre-wrap" }}>{t.content}</div>
                        </div>
                        {isAdmin && (
                          <Space size={4}>
                            <Button size="small" onClick={() => { setEditingTpl(t); tplForm.setFieldsValue(t); initTplOv(t.overrides); setTplModal(true); }}>编辑</Button>
                            <Popconfirm title="确认删除该模板？" onConfirm={async () => { await notifyApi.deleteTemplate(t.id); message.success("已删除"); loadAll(); }}>
                              <Button size="small" danger>删除</Button>
                            </Popconfirm>
                          </Space>
                        )}
                      </div>
                    ))}
                  </Card>

                  {/* 日期节点 */}
                  <Card size="small" title={
                    <Space wrap>
                      <span>日期节点</span>
                      <Text type="secondary" style={{ fontSize: 12 }}>常规安排每周五 18:00 自动发送；修改过的时段确认后于发送日 18:00 发送</Text>
                      {isAdmin && <Button size="small" type="primary" icon={<Plus size={12} />} onClick={() => { setEditingNode(null); nodeForm.resetFields(); nodeForm.setFieldsValue({ enabled: true, ranges: [{ range: null }] }); setNodeModal(true); }}>新增节点</Button>}
                    </Space>
                  } style={{ marginBottom: 12 }}>
                    {(() => {
                      const groups: Record<string, any[]> = {};
                      // 已发送的时段不再显示；已结束超过一个月的时段自动不显示
                      const monthAgo = dayjs().subtract(1, "month");
                      nodes.filter((n) => n.last_sent_cycle !== n.start_date && dayjs(n.end_date).isAfter(monthAgo))
                        .forEach((n) => { (groups[n.name] = groups[n.name] || []).push(n); });
                      const segTag = (r: any) => r.need_confirm
                        ? (r.confirmed ? <Tag color="green">已确认</Tag> : <Tag color="red">待确认</Tag>)
                        : dayjs(r.start_date).isBefore(dayjs(), "day") ? <Tag>已过期</Tag>
                        : <Tag color="orange">待发送</Tag>;
                      return Object.entries(groups).map(([name, list]) => (
                        <div key={name} style={{ padding: "10px 0", borderBottom: "1px dashed #f0f0f0" }}>
                          <Space wrap size={6} style={{ marginBottom: 6 }}>
                            <Tag color="purple">{name}</Tag>
                            <Tag>{list.length} 个时段</Tag>
                            {list.some((r) => r.source === "auto") && <Tag color="cyan">大小周自动</Tag>}
                            <Text type="secondary" style={{ fontSize: 12 }}>
                              模板：{templates.find((t) => t.id === list[0]?.template_id)?.name || "默认格式"}｜自动发送：{list[0]?.enabled ? "开启" : "关闭"}
                            </Text>
                            {isAdmin && (
                              <Button size="small" onClick={() => {
                                setEditingNode({ groupEdit: true, list });
                                nodeForm.setFieldsValue({
                                  name, enabled: list[0]?.enabled ?? true, template_id: list[0]?.template_id ?? null,
                                  ranges: list.map((r) => ({ range: [dayjs(r.start_date), dayjs(r.end_date)] })),
                                });
                                setNodeModal(true);
                              }}>编辑整组</Button>
                            )}
                          </Space>
                          {list.map((r) => (
                            <div key={r.id} style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 8, padding: "4px 0" }}>
                              <Space wrap size={6}>
                                <Tag color="blue">{r.start_date} ~ {r.end_date}</Tag>
                                {r.week_type === "single" ? <Tag>单休（周日）</Tag> : r.week_type === "double" ? <Tag color="geekblue">双休（周六日）</Tag> : null}
                                {Object.keys(r.overrides || {}).length > 0 ? <Tag color="orange">独立内容</Tag> : null}
                                {segTag(r)}
                              </Space>
                              {isAdmin && (
                                <Space size={4}>
                                  <Popconfirm title={`立即向所有启用的群发送「${r.start_date} ~ ${r.end_date}」通知？`} onConfirm={async () => {
                                    const resp: any = await notifyApi.sendNodeNow(r.id);
                                    message.success(resp?.data?.message || "已发送");
                                    loadAll();
                                  }}>立即发送</Popconfirm>
                                  <Button size="small" onClick={() => { setEditingNode(r); nodeForm.setFieldsValue({ name: r.name, enabled: r.enabled, template_id: r.template_id, send_day: r.send_day ? dayjs(r.send_day) : null, ranges: [{ range: [dayjs(r.start_date), dayjs(r.end_date)] }] }); setNodeModal(true); }}>编辑</Button>
                                  <Popconfirm title="确认删除该时段？" onConfirm={async () => { await notifyApi.deleteNode(r.id); message.success("已删除"); loadAll(); }}>
                                    <Button size="small" danger>删除</Button>
                                  </Popconfirm>
                                </Space>
                              )}
                            </div>
                          ))}
                        </div>
                      ));
                    })()}
                  </Card>

                  {/* 未来四周预发送 */}
                  <Card size="small" title={<Space><span>未来四周预发送内容</span><Text type="secondary" style={{ fontSize: 12 }}>显示发送日（周几/几点）；修改过的时段需管理员确认后才发送</Text></Space>}>
                    {preview.length === 0 && <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="暂无未来节点" />}
                    {preview.map((p) => (
                      <div key={p.node_id} style={{ padding: "10px 0", borderBottom: "1px dashed #f0f0f0" }}>
                        <Space wrap size={6}>
                          <Tag color="purple">{p.name}</Tag>
                          <Tag color="blue">{p.start_date} ~ {p.end_date}</Tag>
                          <Tag color={p.mode === "confirm" ? (p.confirmed ? "green" : "red") : "orange"}>
                            {p.send_label}{p.mode === "confirm" ? (p.confirmed ? "（已确认）" : "（待确认）") : "（常规）"}
                          </Tag>
                          {isAdmin && p.mode === "confirm" && !p.confirmed && !p.sent && (
                            <Popconfirm title={`确认后将于 ${p.send_label} 自动发送到各群，确认发送内容？`} onConfirm={async () => {
                              try {
                                const resp: any = await notifyApi.confirmNode(p.node_id);
                                message.success(resp?.data?.message || "已确认");
                                loadAll();
                              } catch (e: any) { message.error(e?.response?.data?.detail || "确认失败"); }
                            }}>
                              <Button size="small" type="primary">确认发送</Button>
                            </Popconfirm>
                          )}
                        </Space>
                        {(p.per_bot || []).map((b: any) => (
                          <div key={b.bot_id} style={{ fontSize: 13, marginTop: 6, background: "#fafafa", borderRadius: 6, padding: "6px 10px" }}>
                            <Tag color={PLATFORM_TAG[bots.find((x) => x.id === b.bot_id)?.platform]?.color || "blue"} style={{ marginBottom: 2 }}>{b.bot_name}</Tag>
                            <div style={{ whiteSpace: "pre-wrap" }}>{resolveWindowText(b.content, p.start_date)}</div>
                          </div>
                        ))}
                      </div>
                    ))}
                  </Card>
                </>
              ),
            },
            {
              key: "custom", label: "自定义消息",
              children: (
                <Card size="small" style={{ maxWidth: 640 }}>
                  <Form form={customForm} layout="vertical" onFinish={sendCustom}>
                    <Form.Item label="发送到群机器人（可按机器人选择 @所有人）" required>
                      <div style={{ display: "grid", gap: 6 }}>
                        {bots.map((b) => {
                          const plat = PLATFORM_TAG[b.platform];
                          const sel = customSel.includes(b.id);
                          return (
                            <div
                              key={b.id}
                              style={{
                                display: "flex", alignItems: "center", justifyContent: "space-between", gap: 10,
                                padding: "6px 10px", borderRadius: 8, flexWrap: "wrap",
                                background: sel ? "#f0f5ff" : "#fafafa",
                                border: `1px solid ${sel ? "#adc6ff" : "#f0f0f0"}`,
                              }}
                            >
                              <Checkbox checked={sel} onChange={(e) => setCustomSel((p) => (e.target.checked ? [...p, b.id] : p.filter((x) => x !== b.id)))}>
                                <Space size={8}>
                                  <span>{b.name}</span>
                                  <Tag color={plat?.color} style={{ marginRight: 0 }}>{plat?.label || b.platform}</Tag>
                                </Space>
                              </Checkbox>
                              {b.platform === "qq_official" ? (
                                <Tooltip title="QQ 官方机器人暂不支持 @所有人">
                                  <Checkbox disabled checked={false}>@所有人</Checkbox>
                                </Tooltip>
                              ) : (
                                <Checkbox checked={!!customAtAll[b.id]} onChange={(e) => setCustomAtAll((p) => ({ ...p, [b.id]: e.target.checked }))}>
                                  @所有人
                                </Checkbox>
                              )}
                            </div>
                          );
                        })}
                        {bots.length === 0 && <Text type="secondary" style={{ fontSize: 12 }}>暂无可用机器人</Text>}
                      </div>
                    </Form.Item>
                    <Form.Item name="title" label="标题（可选）"><Input placeholder="消息标题" /></Form.Item>
                    <Form.Item name="content" label="消息内容（支持富文本：加粗/列表/引用/图片）" rules={[{ required: true, message: "请输入内容" }]}>
                      <RichTextEditor />
                    </Form.Item>
                    <Text type="secondary" style={{ fontSize: 12, display: "block", marginBottom: 12 }}>
                      发送时按平台自动转换：飞书→富文本消息（图片不支持）；企微→文本+图片拆条；QQ(OneBot)→文本+图片；QQ官方→纯文本+图片拆条发送（图片需公网链接）
                    </Text>
                    <Button type="primary" htmlType="submit">发送</Button>
                  </Form>
                </Card>
              ),
            },
            {
              key: "logs", label: "发送记录",
              children: (
                <Table
                  size="small"
                  rowKey="id"
                  dataSource={logs}
                  pagination={{ pageSize: 10, showSizeChanger: false }}
                  columns={[
                    { title: "时间", dataIndex: "sent_at", width: 150 },
                    { title: "机器人", dataIndex: "bot_name", width: 130 },
                    { title: "标题", dataIndex: "title", width: 160, ellipsis: true },
                    { title: "内容", dataIndex: "content", ellipsis: true },
                    { title: "方式", dataIndex: "trigger", width: 80, render: (v: string) => v === "auto" ? <Tag color="blue">自动</Tag> : v === "test" ? <Tag>测试</Tag> : <Tag color="orange">手动</Tag> },
                    { title: "结果", dataIndex: "status", width: 90, render: (v: string, r: any) => v === "success" ? <Tag color="green">成功</Tag> : <Popconfirm title={r.error || "发送失败"}><Tag color="red">失败</Tag></Popconfirm> },
                  ]}
                />
              ),
            },
          ]}
        />
      </Card>

      {/* 机器人弹窗 */}
      <Modal
        open={botModal}
        title={editingBot ? "编辑消息机器人" : "添加消息机器人"}
        onOk={saveBot}
        onCancel={() => setBotModal(false)}
        destroyOnClose
      >
        <Form form={botForm} layout="vertical">
          <Form.Item name="name" label="机器人名称" rules={[{ required: true, message: "请输入名称" }]}>
            <Input placeholder="如：行政大群-飞书机器人" />
          </Form.Item>
          <Form.Item name="platform" label="平台" rules={[{ required: true }]}>
            <Select options={[
              { value: "feishu", label: "飞书群机器人（自定义机器人 webhook）" },
              { value: "qq", label: "QQ群机器人（OneBot/NapCat，可主动发）" },
              { value: "qq_official", label: "QQ群机器人（官方 API：AppID/AppSecret）" },
              { value: "wecom", label: "企业微信群机器人" },
            ]} />
          </Form.Item>
          <Form.Item noStyle shouldUpdate={(a, b) => a.platform !== b.platform}>
            {({ getFieldValue }) => {
              const pf = getFieldValue("platform");
              if (pf === "qq_official") {
                return (
                  <>
                    <Form.Item name="app_id" label="AppID" rules={[{ required: true, message: "请输入 AppID" }]}>
                      <Input placeholder="QQ 开放平台机器人的 AppID" />
                    </Form.Item>
                    <Form.Item
                      name="webhook_url"
                      label="群 openid（可选，测试时自动收集）"
                      extra="留空即可：添加后点击「测试」，先验证 AppID/AppSecret，然后在目标群 @机器人 发一条消息，系统会在 60 秒内自动收集并记录群 openid"
                      rules={[{ required: false }]}
                    >
                      <Input placeholder="留空则测试时自动收集；也可手动填写 C4D2F5C0-xxxxxxxx" />
                    </Form.Item>
                    <Alert
                      type="info"
                      showIcon
                      style={{ marginBottom: 12 }}
                      message="官方 API 规则：优先走被动回复（不耗额度），否则消耗主动消息日额度；需在 QQ 开放平台完成 IP 白名单（本机出口 IP）与事件回调配置。"
                    />
                  </>
                );
              }
              return (
                <>
                  <Form.Item
                    name="webhook_url"
                    label="Webhook / 接口地址"
                    extra={pf === "qq"
                      ? "QQ 机器人走 OneBot/NapCat/LLBot HTTP 服务，地址需携带群号：http://127.0.0.1:5700/send_group_msg?group_id=群号"
                      : undefined}
                    rules={[{ required: true, message: "请输入 webhook 地址" }]}
                  >
                    <Input
                      placeholder={
                        pf === "qq"
                          ? "http://127.0.0.1:5700/send_group_msg?group_id=123456"
                          : pf === "wecom"
                            ? "https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=xxx"
                            : "https://open.feishu.cn/open-apis/bot/v2/hook/xxx"
                      }
                    />
                  </Form.Item>
                  {pf === "qq" && (
                    <Alert
                      type="info"
                      showIcon
                      style={{ marginBottom: 12 }}
                      message="QQ 群机器人需本地/服务器部署 OneBot 协议服务（如 NapCat、LLoneBot、go-cqhttp），并开启 HTTP 服务端口；加签密钥填其 access_token（未启用留空）。"
                    />
                  )}
                </>
              );
            }}
          </Form.Item>
          <Form.Item noStyle shouldUpdate={(a, b) => a.platform !== b.platform}>
            {({ getFieldValue }) => (
              <Form.Item
                name="secret"
                label="密钥"
                rules={getFieldValue("platform") === "qq_official" ? [{ required: true, message: "请输入 AppSecret" }] : [{ required: false }]}
                extra={getFieldValue("platform") === "qq_official" ? "QQ 官方机器人的 AppSecret（开发设置中获取，签名与验证必需）" : "飞书：加签密钥；QQ OneBot：access_token；QQ 官方：AppSecret"}
              >
                <Input.Password placeholder={getFieldValue("platform") === "qq_official" ? "QQ 开放平台 AppSecret（必填）" : "按平台填写对应密钥，未启用可留空"} />
              </Form.Item>
            )}
          </Form.Item>
          <Form.Item name="remark" label="备注"><Input placeholder="所属群聊说明（可选）" /></Form.Item>
          <Form.Item name="enabled" label="启用" valuePropName="checked"><Checkbox /></Form.Item>
        </Form>
      </Modal>

      {/* 模板弹窗 */}
      <Modal open={tplModal} title={editingTpl ? "编辑模板" : "新增模板"} onOk={saveTpl} onCancel={() => setTplModal(false)} destroyOnClose>
        <Form form={tplForm} layout="vertical">
          <Form.Item name="name" label="模板名称" rules={[{ required: true, message: "请输入模板名称" }]}>
            <Input placeholder="如：标准放假通知" />
          </Form.Item>
          <div style={{ marginBottom: 4 }}>
            <Space wrap size={4}>
              <span>模板内容</span>
              <Select
                size="small"
                showSearch
                optionFilterProp="label"
                style={{ minWidth: 220 }}
                placeholder="选择时间段（节点下可选具体时段）"
                value={tplNodeSel || undefined}
                onChange={(v: string) => setTplNodeSel(v)}
                options={nodeRangeOptions}
                notFoundContent="暂无日期节点"
              />
              <Button size="small" type="dashed" onClick={insertTplRange}>插入时间段</Button>
              <span style={{ color: "#999" }}>｜</span>
              <Button size="small" type="dashed" style={{ color: "#1677ff" }} title="飞书群 @全体成员语法" onClick={() => insertTplText('<at user_id="all"></at>')}>飞书@所有人</Button>
              <Button size="small" type="dashed" style={{ color: "#389e0d" }} title="企业微信群 @全体成员" onClick={() => insertTplText("@所有人")}>企微@所有人</Button>
              <Button size="small" type="dashed" title="QQ 群文本 @所有人" onClick={() => insertTplText("@所有人")}>QQ@所有人</Button>
            </Space>
            <div>
              <Text type="secondary" style={{ fontSize: 12 }}>发送时自动替换为最近时段（如：11月28日（周六）~ 11月29日（周日）），已过期自动替补</Text>
            </div>
          </div>
          <Form.Item
            name="content"
            label="模板内容"
            getValueProps={(v) => ({ value: resolveWindowText(v || "") })}
            getValueFromEvent={(e: any) => {
              const cur = tplForm.getFieldValue("content") || "";
              // 未修改（与解析后的展示文本一致）→ 保留原标记；手动编辑 → 保存为静态文本
              return e?.target?.value === resolveWindowText(cur) ? cur : e?.target?.value;
            }}
            rules={[{ required: true, message: "请输入模板内容" }]}
          >
            <TextArea
              ref={tplContentRef}
              rows={5}
              placeholder={"示例：【放假通知】{node} 放假时间：{start} ~ {end}，共 {days} 天。放假安排：11月28日（周六）~ 11月29日（周日）。\n\n可通过上方「插入时间段」在光标处插入日期节点的时间段，发送时自动按日期排序取最近的时段（最多 2 个），已过期的自动剔除、后面的往前替补。"}
            />
          </Form.Item>
        </Form>
        <div style={{ borderTop: "1px solid #f0f0f0", marginTop: 8, paddingTop: 8 }}>
          <Alert type="info" showIcon style={{ marginBottom: 8 }} message="各群独立内容（可选）：某群填写内容后该群发送此内容（支持 {node}/{start}/{end}/{days} 与时间段插入）；留空则按模板默认内容发送；取消勾选则该群不接收此模板的通知。" />
          <Space size={6} style={{ marginBottom: 8 }}>
            <Select
              size="small"
              showSearch
              optionFilterProp="label"
              style={{ minWidth: 220 }}
              placeholder="选择时间段（节点下可选具体时段）"
              value={tplOvNodeSel || undefined}
              onChange={(v: string) => setTplOvNodeSel(v)}
              options={nodeRangeOptions}
              notFoundContent="暂无日期节点"
            />
            <Button size="small" type="dashed" onClick={insertTplOvRange}>插入时间段</Button>
            <Text type="secondary" style={{ fontSize: 12 }}>插入到最近点击的群内容输入框光标处</Text>
          </Space>
          {bots.map((b: any) => (
            <div key={b.id} style={{ marginBottom: 10 }}>
              <Space size={6} style={{ marginBottom: 4 }}>
                <Checkbox
                  checked={tplOvEnabled[String(b.id)] !== false}
                  onChange={(e) => setTplOvEnabled((prev) => ({ ...prev, [String(b.id)]: e.target.checked }))}
                >
                  <Tag color={PLATFORM_TAG[b.platform]?.color || "blue"} style={{ marginRight: 0 }}>{b.name}</Tag>
                </Checkbox>
                <Text type="secondary" style={{ fontSize: 12 }}>勾选=发送到该群；取消勾选则此模板不发送到此群</Text>
              </Space>
              <TextArea
                rows={2}
                disabled={tplOvEnabled[String(b.id)] === false}
                ref={(el: any) => { tplOvTaRefs.current[String(b.id)] = el; }}
                onFocus={() => { tplOvFocusRef.current = String(b.id); }}
                value={resolveWindowText(tplOvValues[String(b.id)] ?? "")}
                onChange={(e) => setTplOvValues((prev) => {
                  const key = String(b.id);
                  const cur = prev[key] ?? "";
                  // 未修改（与解析后的展示文本一致）→ 保留原标记；手动编辑 → 保存为静态文本
                  return e.target.value === resolveWindowText(cur) ? prev : { ...prev, [key]: e.target.value };
                })}
                placeholder="该群独立内容，留空则按模板默认内容发送"
              />
            </div>
          ))}
        </div>
      </Modal>

      {/* 节点弹窗 */}
      <Modal open={nodeModal} title={editingNode?.groupEdit ? "编辑整组日期节点" : editingNode ? "编辑日期节点" : "新增日期节点"} onOk={saveNode} onCancel={() => setNodeModal(false)} destroyOnClose>
        <Form form={nodeForm} layout="vertical">
          <Form.Item name="name" label="节点名称" rules={[{ required: true, message: "请输入节点名称" }]}>
            <Input placeholder="如：元旦、春节、国庆" />
          </Form.Item>
          <Form.List name="ranges">
            {(fields, { add, remove }) => (
              <>
                {fields.map((f) => (
                  <Space key={f.key} align="baseline" style={{ display: "flex", marginBottom: 4 }}>
                    <Form.Item
                      name={[f.name, "range"]}
                      rules={[{ required: true, message: "请选择日期时段" }]}
                      style={{ marginBottom: 4, minWidth: 380 }}
                    >
                      <DatePicker.RangePicker style={{ width: "100%" }} />
                    </Form.Item>
                    {fields.length > 1 && <Button size="small" type="text" danger icon={<Trash2 size={13} />} onClick={() => remove(f.name)} />}
                  </Space>
                ))}
                <Button size="small" type="dashed" icon={<Plus size={12} />} onClick={() => add()} style={{ width: "100%", marginTop: 4 }}>
                  添加日期时段（可多段，如春节法定假 + 调休段）
                </Button>
              </>
            )}
          </Form.List>
          <Form.Item name="template_id" label="使用模板">
            <Select allowClear placeholder="不选则按默认格式发送" options={templates.map((t) => ({ value: t.id, label: t.name }))} />
          </Form.Item>
          <Form.Item name="send_day" label="发送日期（默认开始日期前一天；仅周日休息默认周五，18:00 发送）">
            <DatePicker style={{ width: "100%" }} placeholder="默认：开始日期前一天（仅周日休息为周五）" />
          </Form.Item>
          <Form.Item name="enabled" label="自动发送（周五 18:00 / 确认后发送日 18:00）" valuePropName="checked"><Checkbox /></Form.Item>
        </Form>
      </Modal>

      {/* 各群内容已迁移到模板：不再提供节点级各群内容编辑（后端兼容旧 node.overrides） */}
    </Spin>
  );
}

/**
 * 通知中心 → 机器人飞书通知中心（原「自定义」菜单替换）
 * 飞书自建应用机器人私发：手动发消息 / 联系人簿 / 发送记录。
 * 其他业务板块的自动私发走后端 feishu_dm_service 或 /notify-bots/feishu-dm/send，记录同样展示在这里。
 */
function FeishuDmCenter() {
  const { user } = useAuth();
  const isAdmin = isAdminRole(user?.role);
  const { Text } = Typography;
  const [tab, setTab] = useState("apps");

  const [cfg, setCfg] = useState<any>(null);
  const [testing, setTesting] = useState(false);

  const [apps, setApps] = useState<any[]>([]);
  const [contacts, setContacts] = useState<any[]>([]);
  const [oaUsers, setOaUsers] = useState<any[]>([]);
  const [logs, setLogs] = useState<any[]>([]);
  const [loadingApps, setLoadingApps] = useState(false);
  const [loadingContacts, setLoadingContacts] = useState(false);
  const [loadingLogs, setLoadingLogs] = useState(false);

  // 发消息表单状态
  const [targetMode, setTargetMode] = useState<"contacts" | "oa">("contacts");
  const [selectedContacts, setSelectedContacts] = useState<number[]>([]);
  const [selectedOaUsers, setSelectedOaUsers] = useState<number[]>([]);
  const [sendAppId, setSendAppId] = useState<number | undefined>(undefined);
  const [sendTitle, setSendTitle] = useState("");
  const [sendText, setSendText] = useState("");
  const [sending, setSending] = useState(false);

  // 飞书应用配置弹窗
  const [appModalOpen, setAppModalOpen] = useState(false);
  const [editingAppId, setEditingAppId] = useState<number | null>(null);
  const [savingApp, setSavingApp] = useState(false);
  const [testingAppId, setTestingAppId] = useState<number | null>(null);
  const [importingEnv, setImportingEnv] = useState(false);
  const [appForm] = Form.useForm();

  // 联系人弹窗
  const [modalOpen, setModalOpen] = useState(false);
  const [editingId, setEditingId] = useState<number | null>(null);
  const [savingContact, setSavingContact] = useState(false);
  const [resolving, setResolving] = useState(false);
  const [contactForm] = Form.useForm();

  const loadCfg = useCallback(async () => {
    try {
      const res: any = await notifyApi.dmConfig();
      setCfg(res?.data?.data || null);
    } catch { /* 配置拉取失败时页面仍可尝试操作，由接口报错提示 */ }
  }, []);

  const loadApps = useCallback(async () => {
    setLoadingApps(true);
    try {
      const res: any = await notifyApi.dmApps();
      setApps(res?.data?.data || []);
    } catch { /* 非管理员或接口异常时列表为空，不阻塞其他页签 */ } finally {
      setLoadingApps(false);
    }
  }, []);

  const loadContacts = useCallback(async () => {
    setLoadingContacts(true);
    try {
      const res: any = await notifyApi.dmContacts();
      setContacts(res?.data?.data || []);
    } finally {
      setLoadingContacts(false);
    }
  }, []);

  const loadOaUsers = useCallback(async () => {
    try {
      const res: any = await notifyApi.dmOaUsers();
      setOaUsers(res?.data?.data || []);
    } catch { /* 非管理员或接口异常时忽略，OA 员工选择器为空 */ }
  }, []);

  const loadLogs = useCallback(async () => {
    setLoadingLogs(true);
    try {
      const res: any = await notifyApi.dmLogs();
      setLogs(res?.data?.data || []);
    } finally {
      setLoadingLogs(false);
    }
  }, []);

  useEffect(() => {
    loadCfg();
    loadApps();
    loadContacts();
    loadOaUsers();
    loadLogs();
  }, [loadCfg, loadApps, loadContacts, loadOaUsers, loadLogs]);

  const testConnection = async () => {
    setTesting(true);
    try {
      const res: any = await notifyApi.dmTest();
      message.success(res?.data?.message || "连接正常");
      loadCfg();
    } catch (e: any) {
      message.error(e?.response?.data?.detail || e?.message || "连接检测失败");
    } finally {
      setTesting(false);
    }
  };

  const doSend = async () => {
    const text = sendText.trim();
    const cids = targetMode === "contacts" ? selectedContacts : [];
    const uids = targetMode === "oa" ? selectedOaUsers : [];
    if (!text) { message.warning("请填写消息内容"); return; }
    if (!cids.length && !uids.length) { message.warning("请选择至少一个收件人"); return; }
    setSending(true);
    try {
      const res: any = await notifyApi.dmSend({
        contact_ids: cids, oa_user_ids: uids, text,
        title: sendTitle.trim() || undefined, scene: "manual",
        app_config_id: sendAppId || undefined,
      });
      message.success(res?.data?.message || "发送完成");
      setSendText("");
      setSendTitle("");
      setSelectedContacts([]);
      setSelectedOaUsers([]);
      loadLogs();
    } catch (e: any) {
      message.error(e?.response?.data?.detail || e?.message || "发送失败");
      loadLogs();
    } finally {
      setSending(false);
    }
  };

  const openCreate = () => {
    setEditingId(null);
    contactForm.resetFields();
    contactForm.setFieldsValue({ receive_id_type: "open_id", enabled: true });
    setModalOpen(true);
  };

  const openEdit = (r: any) => {
    setEditingId(r.id);
    contactForm.resetFields();
    contactForm.setFieldsValue({
      name: r.name, oa_user_id: r.oa_user_id,
      receive_id_type: r.receive_id_type || "open_id", receive_id: r.receive_id,
      open_id: r.open_id, email: r.email, mobile: r.mobile,
      remark: r.remark, enabled: !!r.enabled,
    });
    setModalOpen(true);
  };

  const saveContact = async () => {
    const v = await contactForm.validateFields();
    const payload = {
      ...v,
      name: String(v.name || "").trim(),
      receive_id: String(v.receive_id || "").trim(),
      open_id: String(v.open_id || "").trim(),
      email: String(v.email || "").trim(),
      mobile: String(v.mobile || "").trim(),
      remark: v.remark ? String(v.remark).trim() : undefined,
    };
    setSavingContact(true);
    try {
      if (editingId) {
        await notifyApi.dmUpdateContact(editingId, payload);
        message.success("联系人已更新");
      } else {
        await notifyApi.dmCreateContact(payload);
        message.success("联系人已新增");
      }
      setModalOpen(false);
      loadContacts();
    } catch (e: any) {
      if (e?.errorFields) return; // 表单校验错误由 Form 展示
      message.error(e?.response?.data?.detail || e?.message || "保存失败");
    } finally {
      setSavingContact(false);
    }
  };

  const removeContact = async (id: number) => {
    try {
      await notifyApi.dmDeleteContact(id);
      message.success("已删除");
      setSelectedContacts((prev) => prev.filter((x) => x !== id));
      loadContacts();
    } catch (e: any) {
      message.error(e?.response?.data?.detail || e?.message || "删除失败");
    }
  };

  const resolveOpenId = async () => {
    const mobile = contactForm.getFieldValue("mobile");
    const email = contactForm.getFieldValue("email");
    if (!mobile && !email) { message.warning("请先填写手机号或邮箱"); return; }
    setResolving(true);
    try {
      const res: any = await notifyApi.dmResolve({ mobile: mobile || undefined, email: email || undefined });
      const matched: any[] = res?.data?.data || [];
      if (!matched.length) {
        message.info(res?.data?.message || "未匹配到飞书账号");
        return;
      }
      const m = matched[0];
      contactForm.setFieldsValue({
        open_id: m.open_id, receive_id_type: "open_id", receive_id: m.open_id,
        mobile: m.mobile || mobile, email: m.email || email,
      });
      message.success(`已解析 open_id：${m.open_id}`);
      if (matched.length > 1) message.info(`共匹配 ${matched.length} 个账号，已填入第一个，可手动更换`);
    } catch (e: any) {
      message.error(e?.response?.data?.detail || e?.message || "解析失败");
    } finally {
      setResolving(false);
    }
  };

  // ---------- 飞书应用配置（类似放假通知的群机器人管理） ----------

  const openCreateApp = () => {
    setEditingAppId(null);
    appForm.resetFields();
    appForm.setFieldsValue({ enabled: true, is_default: apps.length === 0 });
    setAppModalOpen(true);
  };

  const openEditApp = (r: any) => {
    setEditingAppId(r.id);
    appForm.resetFields();
    appForm.setFieldsValue({
      name: r.name, app_id: r.app_id, app_secret: "",
      enabled: !!r.enabled, is_default: !!r.is_default, remark: r.remark || "",
    });
    setAppModalOpen(true);
  };

  const saveApp = async () => {
    const v = await appForm.validateFields();
    const payload = {
      name: String(v.name || "").trim(),
      app_id: String(v.app_id || "").trim(),
      app_secret: v.app_secret ? String(v.app_secret).trim() : undefined,
      enabled: !!v.enabled,
      is_default: !!v.is_default,
      remark: v.remark ? String(v.remark).trim() : undefined,
    };
    setSavingApp(true);
    try {
      if (editingAppId) {
        await notifyApi.dmUpdateApp(editingAppId, payload);
        message.success("应用配置已更新");
      } else {
        await notifyApi.dmCreateApp(payload);
        message.success("应用已添加");
      }
      setAppModalOpen(false);
      await Promise.all([loadApps(), loadCfg()]);
    } catch (e: any) {
      if (e?.errorFields) return; // 表单校验错误由 Form 展示
      message.error(e?.response?.data?.detail || e?.message || "保存失败");
    } finally {
      setSavingApp(false);
    }
  };

  const removeApp = async (id: number) => {
    try {
      await notifyApi.dmDeleteApp(id);
      message.success("已删除");
      if (sendAppId === id) setSendAppId(undefined);
      await Promise.all([loadApps(), loadCfg()]);
    } catch (e: any) {
      message.error(e?.response?.data?.detail || e?.message || "删除失败");
    }
  };

  const testApp = async (r: any) => {
    setTestingAppId(r.id);
    try {
      const res: any = await notifyApi.dmTestApp(r.id);
      message.success(res?.data?.message || `「${r.name}」连接正常`);
    } catch (e: any) {
      message.error(e?.response?.data?.detail || e?.message || "连接检测失败");
    } finally {
      setTestingAppId(null);
    }
  };

  const setDefaultApp = async (r: any) => {
    try {
      await notifyApi.dmUpdateApp(r.id, {
        name: r.name, app_id: r.app_id, enabled: !!r.enabled, is_default: true, remark: r.remark,
      });
      message.success(`已将「${r.name}」设为默认应用`);
      await Promise.all([loadApps(), loadCfg()]);
    } catch (e: any) {
      message.error(e?.response?.data?.detail || e?.message || "设置失败");
    }
  };

  const importEnvApp = async () => {
    setImportingEnv(true);
    try {
      const res: any = await notifyApi.dmImportEnvApp();
      message.success(res?.data?.message || "已导入服务器配置");
      await Promise.all([loadApps(), loadCfg()]);
    } catch (e: any) {
      message.error(e?.response?.data?.detail || e?.message || "导入失败");
    } finally {
      setImportingEnv(false);
    }
  };

  const appColumns: any[] = [
    {
      title: "应用名称", dataIndex: "name", width: 220,
      render: (v: string, r: any) => (
        <Space size={6} wrap>
          <span style={{ fontWeight: 600 }}>{v}</span>
          {r.is_default && <Tag color="blue">默认</Tag>}
          {!r.enabled && <Tag>停用</Tag>}
        </Space>
      ),
    },
    { title: "App ID", dataIndex: "app_id", width: 210, render: (v: string) => <Text code style={{ fontSize: 12 }}>{v}</Text> },
    {
      title: "App Secret", width: 150,
      render: (_: any, r: any) => r.has_secret
        ? <Tag color="green">{r.secret_masked || "已保存"}</Tag>
        : <Tag color="red">未设置</Tag>,
    },
    { title: "备注", dataIndex: "remark", ellipsis: true, render: (v: string) => v || "—" },
  ];
  if (isAdmin) {
    appColumns.push({
      title: "操作", key: "op", width: 230, fixed: "right" as const,
      render: (_: any, r: any) => (
        <Space size={4} wrap>
          <Button size="small" loading={testingAppId === r.id} onClick={() => testApp(r)}>测试</Button>
          {!r.is_default && <Button size="small" onClick={() => setDefaultApp(r)}>设为默认</Button>}
          <a onClick={() => openEditApp(r)}>编辑</a>
          <Popconfirm title="确认删除该应用配置？" onConfirm={() => removeApp(r.id)}>
            <a style={{ color: "#ff4d4f" }}>删除</a>
          </Popconfirm>
        </Space>
      ),
    });
  }

  const contactColumns: any[] = [
    {
      title: "姓名/备注", dataIndex: "name", width: 190,
      render: (v: string, r: any) => (
        <Space direction="vertical" size={0}>
          <span style={{ fontWeight: 600 }}>{v}</span>
          {r.oa_name && <Text type="secondary" style={{ fontSize: 12 }}>OA：{r.oa_name}</Text>}
        </Space>
      ),
    },
    { title: "接收方式", dataIndex: "receive_id_type", width: 100, render: (v: string) => <Tag>{v}</Tag> },
    {
      title: "接收目标", width: 230,
      render: (_: any, r: any) => <Text code style={{ fontSize: 12 }}>{r.receive_id || r.open_id || "-"}</Text>,
    },
    {
      title: "手机/邮箱", width: 200,
      render: (_: any, r: any) => (
        <Space direction="vertical" size={0}>
          <span style={{ fontSize: 12 }}>{r.mobile || "—"}</span>
          <Text type="secondary" style={{ fontSize: 12 }}>{r.email || ""}</Text>
        </Space>
      ),
    },
    {
      title: "状态", dataIndex: "enabled", width: 76,
      render: (v: boolean) => (v ? <Tag color="green">启用</Tag> : <Tag>停用</Tag>),
    },
    { title: "备注", dataIndex: "remark", ellipsis: true, render: (v: string) => v || "—" },
  ];
  if (isAdmin) {
    contactColumns.push({
      title: "操作", key: "op", width: 118, fixed: "right" as const,
      render: (_: any, r: any) => (
        <Space size={4}>
          <a onClick={() => openEdit(r)}>编辑</a>
          <Popconfirm title="确认删除该联系人？" onConfirm={() => removeContact(r.id)}>
            <a style={{ color: "#ff4d4f" }}>删除</a>
          </Popconfirm>
        </Space>
      ),
    });
  }

  const logColumns: any[] = [
    { title: "时间", dataIndex: "created_at", width: 158 },
    {
      title: "场景", dataIndex: "scene", width: 104,
      render: (v: string, r: any) => (
        <Tag color={r.trigger === "test" ? "orange" : r.trigger === "auto" ? "purple" : "blue"}>
          {v === "manual" ? "手动发送" : v}
        </Tag>
      ),
    },
    {
      title: "收件人", width: 180,
      render: (_: any, r: any) => (
        <Space direction="vertical" size={0}>
          <span>{r.recipient_name || (r.oa_user_id ? `OA用户#${r.oa_user_id}` : "未知")}</span>
          <Text type="secondary" style={{ fontSize: 11 }}>
            {r.receive_id_type}:{r.receive_id ? `${String(r.receive_id).slice(0, 16)}${String(r.receive_id).length > 16 ? "…" : ""}` : "-"}
          </Text>
        </Space>
      ),
    },
    {
      title: "内容", dataIndex: "content", ellipsis: true,
      render: (v: string, r: any) => (
        <Tooltip title={<div style={{ whiteSpace: "pre-wrap", maxWidth: 440, maxHeight: 300, overflow: "auto" }}>{v}</div>}>
          <span>{r.title ? <b>{r.title}　</b> : null}{v}</span>
        </Tooltip>
      ),
    },
    {
      title: "状态", dataIndex: "status", width: 84,
      render: (v: string, r: any) => v === "success"
        ? <Tag color="green">成功</Tag>
        : <Tooltip title={r.error || "发送失败"}><Tag color="red" style={{ cursor: "help" }}>失败</Tag></Tooltip>,
    },
    {
      title: "来源/操作人", dataIndex: "sender_name", width: 120,
      render: (v: string, r: any) => v || (r.trigger === "auto" ? "系统自动" : r.trigger === "api" ? "接口调用" : "—"),
    },
    {
      title: "飞书消息ID", dataIndex: "feishu_message_id", width: 150, ellipsis: true,
      render: (v: string) => (v ? <Text code style={{ fontSize: 11 }}>{v}</Text> : "—"),
    },
  ];

  return (
    <div>
      <Card size="small" style={{ marginBottom: 12 }}>
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 12, flexWrap: "wrap" }}>
          <Space size={8} wrap>
            <span style={{ fontSize: 16, fontWeight: 700, display: "inline-flex", alignItems: "center", gap: 6 }}>
              <Bot size={18} color="#3370ff" />
              机器人飞书通知中心
            </span>
            <Tag color={cfg?.configured ? "green" : "red"}>{cfg?.configured ? "应用已配置" : "应用未配置"}</Tag>
            {cfg?.app_id_masked && (
              <Tag color={cfg?.source === "db" ? "blue" : "default"}>
                {cfg.source === "db" && cfg.app_name ? `${cfg.app_name} · ` : ""}
                {cfg.app_id_masked}
                {cfg.source === "db" ? "（页面配置）"
                  : cfg.source === "env_notify" ? "（服务器专用应用）"
                  : "（服务器全局应用）"}
              </Tag>
            )}
          </Space>
          <Space>
            <Button size="small" icon={<RefreshCw size={14} />} onClick={() => { loadCfg(); loadApps(); loadContacts(); loadLogs(); }}>刷新</Button>
            <Button size="small" type="primary" ghost loading={testing} onClick={testConnection}>连通性检测</Button>
          </Space>
        </div>
        <Alert
          style={{ marginTop: 10 }}
          type="info"
          showIcon
          message="通过飞书自建应用机器人向飞书联系人私发消息。其他业务板块（审批、考勤、下午茶等）可调用后端 feishu_dm_service 或 POST /notify-bots/feishu-dm/send 接入自动私发；所有手动与自动消息均在「发送记录」留痕。"
        />
      </Card>

      <Tabs
        activeKey={tab}
        onChange={setTab}
        items={[
          {
            key: "apps",
            label: `应用配置 (${apps.length})`,
            children: (
              <Card
                size="small"
                title="飞书应用机器人（与放假通知的群机器人一样可在页面维护）"
                extra={isAdmin ? (
                  <Space>
                    <Button size="small" loading={importingEnv} onClick={importEnvApp}>导入服务器配置</Button>
                    <Button type="primary" size="small" icon={<Plus size={14} />} onClick={openCreateApp}>新增应用</Button>
                  </Space>
                ) : <Tag>仅管理员可维护</Tag>}
              >
                <Alert
                  type="info"
                  showIcon
                  style={{ marginBottom: 12 }}
                  message="支持配置多个飞书自建应用并指定一个默认应用：「私发消息」页可临时切换应用，其他业务板块的自动私发默认走默认应用；页面未配置任何应用时，使用服务器 .env 中的 FEISHU_NOTIFY_APP_ID/SECRET（或全局 FEISHU_APP_ID/SECRET）。"
                />
                <Table
                  rowKey="id"
                  size="small"
                  loading={loadingApps}
                  dataSource={apps}
                  columns={appColumns}
                  scroll={{ x: 900 }}
                  pagination={false}
                />
                {apps.length === 0 && (
                  <Alert
                    style={{ marginTop: 12 }}
                    type="warning"
                    showIcon
                    message={cfg?.configured
                      ? "当前使用服务器 .env 中的飞书应用。点右上角「导入服务器配置」可直接转为页面管理（Secret 一并迁入数据库），或点「新增应用」填写新的 App ID / Secret。"
                      : "尚未配置飞书应用：请点「新增应用」填写飞书开放平台应用的 App ID / App Secret，或在服务器 .env 配置 FEISHU_NOTIFY_APP_ID/SECRET。"}
                  />
                )}
                <Alert
                  style={{ marginTop: 12 }}
                  type="warning"
                  showIcon
                  message="应用需在飞书开放平台开通 im:message（以应用身份发送消息）等权限、将收件人加入「可用范围」并发布版本后才能私发；App Secret 仅保存在业务数据库，列表只显示后 4 位掩码，编辑时留空表示不修改。"
                />
              </Card>
            ),
          },
          {
            key: "send",
            label: "私发消息",
            children: (
              <Card size="small" title="新建私发消息">
                <Form layout="vertical" style={{ maxWidth: 760 }}>
                  <Form.Item label="发送应用（不选则使用默认应用；配置多个飞书应用时可切换）">
                    <Select
                      allowClear
                      showSearch
                      optionFilterProp="label"
                      placeholder="默认应用（页面默认应用，或服务器 .env 配置）"
                      value={sendAppId}
                      onChange={(v) => setSendAppId(v as number | undefined)}
                      options={apps.filter((a) => a.enabled !== false).map((a) => ({
                        value: a.id,
                        label: `${a.name} · ${a.app_id_masked}${a.is_default ? "（默认）" : ""}`,
                      }))}
                    />
                  </Form.Item>
                  <Form.Item label="收件人来源">
                    <Segmented
                      value={targetMode}
                      onChange={(v) => setTargetMode(v as "contacts" | "oa")}
                      options={[
                        { label: "联系人簿", value: "contacts" },
                        { label: "OA 员工", value: "oa" },
                      ]}
                    />
                  </Form.Item>
                  {targetMode === "contacts" ? (
                    <Form.Item label="选择联系人（可多选）" required>
                      <Select
                        mode="multiple"
                        showSearch
                        allowClear
                        optionFilterProp="label"
                        placeholder="从飞书联系人簿选择收件人"
                        value={selectedContacts}
                        onChange={(v) => setSelectedContacts(v as number[])}
                        options={contacts.map((c) => ({
                          value: c.id,
                          label: `${c.name}${c.enabled === false ? "（停用）" : ""} · ${c.receive_id_type}:${c.receive_id || c.open_id || "未配置目标"}`,
                        }))}
                      />
                      {!contacts.length && (
                        <Text type="secondary" style={{ fontSize: 12 }}>
                          联系人簿为空，可先到「飞书联系人」页签新增（支持手机号/邮箱解析）。
                        </Text>
                      )}
                    </Form.Item>
                  ) : (
                    <Form.Item label="选择 OA 员工（需已绑定飞书联系人，或员工档案有邮箱）" required>
                      <Select
                        mode="multiple"
                        showSearch
                        allowClear
                        optionFilterProp="label"
                        placeholder="按 OA 用户选择收件人"
                        value={selectedOaUsers}
                        onChange={(v) => setSelectedOaUsers(v as number[])}
                        options={oaUsers.map((u) => ({
                          value: u.id,
                          label: `${u.nickname || u.username}（${u.username}）${u.email ? "" : " · 无邮箱"}`,
                        }))}
                      />
                    </Form.Item>
                  )}
                  <Form.Item label="标题（可选，作为消息首行发送）">
                    <Input
                      value={sendTitle}
                      onChange={(e) => setSendTitle(e.target.value)}
                      maxLength={100}
                      placeholder="例如：请假待审批提醒"
                    />
                  </Form.Item>
                  <Form.Item label="消息内容" required>
                    <Input.TextArea
                      rows={6}
                      value={sendText}
                      onChange={(e) => setSendText(e.target.value)}
                      maxLength={2000}
                      showCount
                      placeholder="输入要私发给飞书联系人的文本内容…"
                    />
                  </Form.Item>
                  <Space>
                    <Button type="primary" icon={<Send size={14} />} loading={sending} onClick={doSend}>发送私信</Button>
                    <Button onClick={() => { setSendText(""); setSendTitle(""); }}>清空内容</Button>
                  </Space>
                </Form>
                <Alert
                  style={{ marginTop: 14 }}
                  type="warning"
                  showIcon
                  message="收件人必须在该飞书应用的「可用范围」内，且应用已开通 im:message（以应用身份发送消息）权限；不满足时飞书会返回错误，可在「发送记录」的失败标签上悬停查看原因。"
                />
              </Card>
            ),
          },
          {
            key: "contacts",
            label: `飞书联系人 (${contacts.length})`,
            children: (
              <Card
                size="small"
                title="飞书联系人簿"
                extra={isAdmin
                  ? <Button type="primary" size="small" icon={<UserPlus size={14} />} onClick={openCreate}>新增联系人</Button>
                  : <Tag>仅管理员可维护</Tag>}
              >
                <Table
                  rowKey="id"
                  size="small"
                  loading={loadingContacts}
                  dataSource={contacts}
                  columns={contactColumns}
                  scroll={{ x: 1000 }}
                  pagination={{ defaultPageSize: 10, showSizeChanger: true, pageSizeOptions: [10, 20, 50] }}
                />
              </Card>
            ),
          },
          {
            key: "logs",
            label: "发送记录",
            children: (
              <Card
                size="small"
                title="私发消息记录（最近 300 条，含各板块自动发送）"
                extra={<Button size="small" icon={<RefreshCw size={14} />} onClick={loadLogs} loading={loadingLogs}>刷新</Button>}
              >
                <Table
                  rowKey="id"
                  size="small"
                  loading={loadingLogs}
                  dataSource={logs}
                  columns={logColumns}
                  scroll={{ x: 1100 }}
                  pagination={{ defaultPageSize: 20, showSizeChanger: true, pageSizeOptions: [20, 50, 100] }}
                />
              </Card>
            ),
          },
        ]}
      />

      <Modal
        title={editingId ? "编辑飞书联系人" : "新增飞书联系人"}
        open={modalOpen}
        width={580}
        confirmLoading={savingContact}
        onOk={saveContact}
        onCancel={() => setModalOpen(false)}
        okText="保存"
        cancelText="取消"
      >
        <Form form={contactForm} layout="vertical" style={{ marginTop: 8 }}>
          <Form.Item name="name" label="联系人姓名/备注" rules={[{ required: true, message: "请填写联系人姓名" }]}>
            <Input placeholder="例如：张三（仓库主管）" maxLength={100} />
          </Form.Item>
          <Form.Item name="oa_user_id" label="关联 OA 员工（可选，用于其他板块按 OA 用户自动私发）">
            <Select
              allowClear
              showSearch
              optionFilterProp="label"
              placeholder="选择 OA 员工"
              options={oaUsers.map((u) => ({ value: u.id, label: `${u.nickname || u.username}（${u.username}）` }))}
            />
          </Form.Item>
          <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 12 }}>
            <Form.Item name="mobile" label="手机号（用于解析 open_id）">
              <Input placeholder="飞书账号手机号" maxLength={30} />
            </Form.Item>
            <Form.Item name="email" label="邮箱（用于解析 open_id）">
              <Input placeholder="飞书账号邮箱" maxLength={200} />
            </Form.Item>
          </div>
          <Space style={{ marginBottom: 12 }} wrap>
            <Button icon={<Search size={14} />} loading={resolving} onClick={resolveOpenId}>用手机号/邮箱解析 open_id</Button>
            <Text type="secondary" style={{ fontSize: 12 }}>需应用开通「通过手机号或邮箱获取用户 ID」权限</Text>
          </Space>
          <Form.Item name="open_id" label="飞书 open_id（解析后自动填入，也可手动填写）">
            <Input placeholder="ou_ 开头" maxLength={64} />
          </Form.Item>
          <Form.Item name="receive_id_type" label="接收 ID 类型" initialValue="open_id">
            <Select
              onChange={(t: string) => {
                const f = contactForm.getFieldsValue();
                if (t === "open_id" && f.open_id) contactForm.setFieldValue("receive_id", f.open_id);
                if (t === "email" && f.email) contactForm.setFieldValue("receive_id", f.email);
              }}
              options={["open_id", "email", "user_id", "union_id"].map((v) => ({ value: v, label: v }))}
            />
          </Form.Item>
          <Form.Item
            name="receive_id"
            label="接收目标（实际发送 ID）"
            rules={[{ required: true, message: "请填写接收目标，或先用手机号/邮箱解析 open_id" }]}
          >
            <Input placeholder="open_id / 邮箱 / 手机号" maxLength={255} />
          </Form.Item>
          <Form.Item name="remark" label="备注">
            <Input placeholder="可选" maxLength={200} />
          </Form.Item>
          <Form.Item name="enabled" label="启用" valuePropName="checked" initialValue={true}>
            <Switch />
          </Form.Item>
        </Form>
      </Modal>

      <Modal
        title={editingAppId ? "编辑飞书应用" : "新增飞书应用"}
        open={appModalOpen}
        width={560}
        confirmLoading={savingApp}
        onOk={saveApp}
        onCancel={() => setAppModalOpen(false)}
        okText="保存"
        cancelText="取消"
        destroyOnClose
      >
        <Form form={appForm} layout="vertical" style={{ marginTop: 8 }}>
          <Form.Item name="name" label="应用 / 机器人名称" rules={[{ required: true, message: "请填写应用名称" }]}>
            <Input placeholder="例如：宝鑫华盛通知机器人" maxLength={100} />
          </Form.Item>
          <Form.Item name="app_id" label="App ID（飞书开放平台 → 凭证与基础信息，cli_ 开头）"
            rules={[{ required: true, message: "请填写 App ID" }]}>
            <Input placeholder="cli_aba..." maxLength={64} autoComplete="off" />
          </Form.Item>
          <Form.Item
            name="app_secret"
            label={editingAppId ? "App Secret（留空表示不修改原 Secret）" : "App Secret"}
            rules={editingAppId ? [] : [{ required: true, message: "请填写 App Secret" }]}
          >
            <Input.Password placeholder={editingAppId ? "留空则保持原 Secret 不变" : "填写飞书应用 App Secret"}
              maxLength={200} autoComplete="new-password" />
          </Form.Item>
          <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 12 }}>
            <Form.Item name="is_default" label="设为默认应用" valuePropName="checked">
              <Switch />
            </Form.Item>
            <Form.Item name="enabled" label="启用" valuePropName="checked" initialValue={true}>
              <Switch />
            </Form.Item>
          </div>
          <Form.Item name="remark" label="备注">
            <Input placeholder="可选，例如：用于审批/下午茶私发通知" maxLength={200} />
          </Form.Item>
          <Alert
            type="warning"
            showIcon
            message="保存后请在列表点「测试」验证连通；并确认应用已开通 im:message 权限、收件人在「可用范围」内且应用版本已发布。"
          />
        </Form>
      </Modal>
    </div>
  );
}

function NotificationModule({ kindKey }: { kindKey: string }) {
  if (kindKey === "holiday") return <HolidayNotifyModule />;
  const kind = NOTIF_KINDS[kindKey] || NOTIF_KINDS.custom;
  const { user } = useAuth();
  const isAdmin = isAdminRole(user?.role);
  const [form] = Form.useForm();
  const [items, setItems] = useState<any[]>([]);
  const [loading, setLoading] = useState(true);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const res: any = await adminRobotApi.getTree();
      const cats: any[] = res?.data?.data?.categories || [];
      const cat = cats.find((c) => c.category === kind.category);
      const list = Object.values(cat?.groups || {})
        .flatMap((g: any) => (g.items || []).map((it: any) => ({ ...it, group: g.group })))
        .reverse();
      setItems(list);
    } finally {
      setLoading(false);
    }
  }, [kind.category]);
  useEffect(() => { load(); }, [load]);

  const unread = items.filter((x) => x.status !== "已完成").length;

  const publish = async (v: any) => {
    const res: any = await adminRobotApi.createItem({
      category: kind.category,
      item_group: (v.type || kind.types[0]).trim() || "一般",
      title: v.title,
      note: v.content || undefined,
      assignee: user?.nickname || user?.username,
    });
    // status 白名单仅 未开始/进行中/已完成：创建后置「未开始」，即未读
    const id = res?.data?.data?.id;
    if (id) await adminRobotApi.updateItem(id, { status: "未开始" });
    message.success("通知已发布，全员可见");
    form.resetFields();
    load();
  };

  const markRead = async (it: any) => {
    await adminRobotApi.updateItem(it.id, { status: "已完成" });
    message.success("已标记为已读");
    load();
  };

  return (
    <Spin spinning={loading}>
      <Card size="small" title={<span style={{ fontWeight: 600 }}>{kind.title}</span>} extra={<Badge count={unread} color="#ff4d4f" overflowCount={99} />}>
        <Alert type="info" showIcon message={kind.desc} style={{ marginBottom: 12 }} />
        {isAdmin && (
          <Card size="small" style={{ marginBottom: 12, background: "#fafafa" }} title="发布通知">
            <Form form={form} layout="vertical" onFinish={publish}>
              <div style={{ display: "grid", gridTemplateColumns: "220px 1fr", gap: 12 }}>
                <Form.Item name="type" label="通知类型" initialValue={kind.types[0]} rules={[{ required: true, message: "请选择类型" }]}>
                  <Select
                    options={kind.types.map((t) => ({ value: t, label: t }))}
                    showSearch
                    {...(kind.freeType ? { mode: undefined } : {})}
                    onChange={(v) => { if (kind.freeType && v && !kind.types.includes(v)) form.setFieldValue("type", v); }}
                    dropdownRender={(menu) =>
                      kind.freeType ? (
                        <>
                          {menu}
                          <div style={{ padding: 4 }}>
                            <Input
                              size="small"
                              placeholder="自定义类型，回车确认"
                              onKeyDown={(e) => {
                                if (e.key === "Enter") {
                                  const val = (e.target as HTMLInputElement).value.trim();
                                  if (val) form.setFieldValue("type", val);
                                }
                              }}
                            />
                          </div>
                        </>
                      ) : menu
                    }
                  />
                </Form.Item>
                <Form.Item name="title" label="标题" rules={[{ required: true, message: "请输入标题" }]}>
                  <Input placeholder="通知标题" />
                </Form.Item>
              </div>
              <Form.Item name="content" label="通知内容">
                <TextArea rows={3} placeholder="详细内容（可选）" />
              </Form.Item>
              <Button type="primary" htmlType="submit" icon={<Plus size={14} />}>发布通知</Button>
            </Form>
          </Card>
        )}
        {!isAdmin && <Alert type="warning" showIcon message="通知由管理员发布，如需发布请联系管理员。" style={{ marginBottom: 12 }} />}
        <Card size="small" title={`通知记录（${items.length}）`}>
          {items.length === 0 && <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="暂无通知" />}
          {items.map((it) => {
            const isRead = it.status === "已完成";
            return (
              <div key={it.id} style={{ padding: "10px 0", borderBottom: "1px dashed #f0f0f0", display: "flex", justifyContent: "space-between", gap: 8, alignItems: "flex-start" }}>
                <div style={{ flex: 1 }}>
                  <Space wrap size={6}>
                    {!isRead && <Badge status="error" />}
                    {it.group && <Tag color="blue">{it.group}</Tag>}
                    <Text strong={!isRead} delete={false} style={isRead ? { color: "#8c8c8c" } : undefined}>{it.title}</Text>
                    {it.assignee && <Tag>{it.assignee}</Tag>}
                    <Tag color={isRead ? "default" : "red"}>{isRead ? "已读" : "未读"}</Tag>
                  </Space>
                  {it.note && <div style={{ fontSize: 13, marginTop: 4, color: isRead ? "#8c8c8c" : "#595959", lineHeight: 1.8 }}>{it.note}</div>}
                </div>
                <Space size={4}>
                  {!isRead && <Button size="small" onClick={() => markRead(it)}>标记已读</Button>}
                  {isAdmin && (
                    <Popconfirm title="确认删除该通知？" onConfirm={async () => { await adminRobotApi.deleteItem(it.id); message.success("已删除"); load(); }}>
                      <Button size="small" danger icon={<Trash2 size={13} />} />
                    </Popconfirm>
                  )}
                </Space>
              </div>
            );
          })}
        </Card>
      </Card>
    </Spin>
  );
}

// ==================== 主页面 ====================

type SpecialKind = "recruit" | "announcement" | "supply" | "sms" | "leave" | null;

function specialKind(category: string): SpecialKind {
  if (category.includes("招聘")) return "recruit";
  if (category.includes("公告")) return "announcement";
  if (category.includes("耗材")) return "supply";
  if (category.includes("验证码")) return "sms";
  if (category.includes("请假")) return "leave";
  return null;
}

export default function OASystem() {
  return (
    <ConfigProvider
      locale={zhCN}
      theme={{
        token: {
          colorPrimary: "#3370ff",
          colorInfo: "#3370ff",
          borderRadius: 8,
        },
      }}
    >
      <OASystemInner />
    </ConfigProvider>
  );
}

function OASystemInner() {
  const { user, logout } = useAuth();
  const navigate = useNavigate();
  const [active, setActive] = useState<string>("dashboard");
  const [recruitTab, setRecruitTab] = useState<string>("position");
  const [categories, setCategories] = useState<string[]>([]);
  const [expanded, setExpanded] = useState<Record<string, boolean>>({ hr: true, admin: true });
  const isMobile = useIsMobile();
  const [navOpen, setNavOpen] = useState(false);

  // 手机端给 body 挂作用域类：Modal / Drawer 挂载在 body 下，需要该作用域才能应用移动端样式
  useEffect(() => {
    if (!isMobile) return;
    document.body.classList.add("oa-mobile-body");
    return () => document.body.classList.remove("oa-mobile-body");
  }, [isMobile]);

  // 权限设置联动：我的可见板块（null=未配置默认全部可见；管理员返回 null）
  const [myNavModules, setMyNavModules] = useState<string[] | null>(null);
  useEffect(() => {
    oaApi.getModulePerms()
      .then((r: any) => setMyNavModules(r?.data?.data?.mine ?? null))
      .catch(() => setMyNavModules(null));
  }, []);
  const canNav = useCallback(
    (key: string) => !myNavModules || myNavModules.includes(key),
    [myNavModules],
  );

  useEffect(() => {
    (async () => {
      try {
        const res = await adminRobotApi.getTree();
        const cats: any[] = res?.data?.data?.categories || [];
        // 过滤数据库来源的「入职」分类，仅保留手动渲染的独立顶级入口
        setCategories(cats.map((c) => c.category).filter((n: string) => !n.includes("入职")));
      } catch {
        setCategories([]);
      }
    })();
  }, []);

  // 六大板块导航：人事管理（招聘/入职/离职）、行政管理（固定五项）、绩效统计、审批板块、规章制度、企业文化建设
  const navSections: { key: string; label: string; icon: React.ReactNode; subs: { key: string; label: string }[] }[] = useMemo(
    () => [
      {
        key: "hr",
        label: "人事管理",
        icon: <Users size={16} />,
        subs: [
          { key: "sub:recruit", label: "招聘" },
          { key: "sub:onboard", label: "入职" },
          { key: "sub:social", label: "社保公积金缴纳情况" },
          { key: "sub:staff", label: "花名册" },
          { key: "sub:profile", label: "个人中心" },
        ],
      },
      {
        key: "admin",
        label: "行政管理",
        icon: <LayoutGrid size={16} />,
        subs: [
          { key: "sub:meeting", label: "会议室预约" },
          { key: "cat:外出团建", label: "外出团建" },
          { key: "cat:公司聚餐", label: "公司聚餐" },
          { key: "cat:下午茶", label: "下午茶" },
          { key: "cat:客人接待", label: "客人接待" },
          { key: "cat:公司耗材申请", label: "设备领用申请" },
          { key: "cat:行政资料库", label: "行政资料库" },
        ],
      },
      {
        key: "perf",
        label: "绩效板块",
        icon: <BarChart3 size={16} />,
        subs: [
          { key: "sub:perf-att", label: "考勤绩效" },
          { key: "sub:perf-biz", label: "业绩绩效" },
          { key: "sub:perf-report", label: "汇报" },
        ],
      },
      {
        key: "approval",
        label: "审批板块",
        icon: <ClipboardList size={16} />,
        subs: [
          { key: "sub:ap-offboard", label: "离职申请" },
          { key: "sub:ap-leave", label: "请假" },
          { key: "sub:ap-overtime", label: "加班申请" },
          { key: "sub:ap-outing", label: "外出" },
          { key: "sub:ap-expense", label: "报销" },
          { key: "sub:ap-hiring", label: "主管申请岗位招聘" },
        ],
      },
      {
        key: "notif",
        label: "通知中心",
        icon: <Bell size={16} />,
        subs: [
          { key: "sub:notif-sms", label: "验证码" },
          { key: "sub:notif-call", label: "来电通知" },
          { key: "sub:notif-holiday", label: "放假通知" },
          { key: "sub:notif-custom", label: "机器人飞书通知中心" },
          { key: "sub:notif-task", label: "任务中心" },
          { key: "sub:notif-ziniao", label: "紫鸟IP监控" },
        ],
      },
      {
        key: "policy",
        label: "规章制度",
        icon: <FileText size={16} />,
        subs: [{ key: "sec:规章制度", label: "规章制度" }],
      },
      {
        key: "culture",
        label: "企业文化建设",
        icon: <PartyPopper size={16} />,
        subs: [{ key: "sec:企业文化建设", label: "企业文化建设" }],
      },
    ],
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [],
  );
  // 权限过滤：未配置(默认)或管理员 → 全部可见；已配置 → 仅显示勾选板块
  const visibleNavSections = useMemo(
    () => navSections
      .map((sec) => ({ ...sec, subs: sec.subs.filter((s) => canNav(s.key)) }))
      .filter((sec) => sec.subs.length > 0),
    [navSections, canNav],
  );

  const handleNavigate = (key: string) => {
    if (key === "__announcement__") {
      const cat = categories.find((n) => n.includes("公告"));
      if (cat) { setActive(`cat:${cat}`); return; }
    }
    if (key === "__leave__") {
      const cat = categories.find((n) => n.includes("请假"));
      if (cat) { setActive(`cat:${cat}`); return; }
    }
    setActive(key);
  };

  // 导航选择：手机端点击后自动收起抽屉
  const selectActive = (key: string) => {
    handleNavigate(key);
    setNavOpen(false);
  };

  const currentLabel = useMemo(() => {
    for (const sec of navSections) {
      for (const s of sec.subs) {
        if (s.key === active) return s.label;
      }
    }
    return active === "dashboard" ? "工作台" : "";
  }, [active, navSections]);

  const renderContent = () => {
    if (active === "dashboard") return <DashboardModule onNavigate={handleNavigate} />;
    // 权限守卫：无权限板块不可进入（导航已隐藏，防手动跳转）
    if (!canNav(active)) {
      return (
        <Empty
          image={Empty.PRESENTED_IMAGE_SIMPLE}
          description="无权限访问该板块，请联系管理员在「工作台 · 权限设置」中开通"
          style={{ marginTop: 60 }}
        />
      );
    }
    if (active === "sub:recruit") {
      return (
        <Tabs
          activeKey={recruitTab}
          onChange={setRecruitTab}
          items={[
            { key: "position", label: "招聘岗位", children: <PositionModule onJumpInterview={() => setRecruitTab("interview")} /> },
            { key: "interview", label: "面试", children: <InterviewModule /> },
            { key: "background", label: "背景调查", children: <BackgroundCheckModule /> },
            { key: "candidate", label: "候选", children: <CandidateModule /> },
          ]}
        />
      );
    }
    if (active === "sub:onboard") return <OnboardingModule />;
    if (active === "sub:ap-offboard") return <OffboardApplyModule />;
    if (active === "sub:ap-leave") return <LeaveRequestModule />;
    if (active === "sub:ap-overtime") return <OvertimeModule />;
    if (active === "sub:ap-outing") return <OutingModule />;
    if (active === "sub:perf-att") return <PerformanceModule panel="att" />;
    if (active === "sub:perf-biz") return <PerformanceModule panel="biz" />;
    if (active === "sub:perf-report") return <PerformanceModule panel="report" />;
    if (active === "sub:notif-sms") return <SmsModule />;
    if (active === "sub:meeting") return <MeetingRoomModule />;
    if (active === "sub:notif-task") return <OaPublishTask />;
    if (active === "sub:notif-custom") return <FeishuDmCenter />;
    if (active?.startsWith("sub:notif-")) return <NotificationModule kindKey={active.replace("sub:notif-", "")} />;
    if (active === "sub:ap-expense") return <ReimbursementModule />;
    if (active === "sub:ap-hiring") return <HiringRequestModule />;
    if (active === "sub:social") return <SocialSecurityModule />;
    if (active === "sub:staff") return <StaffModule />;
    if (active === "sub:profile") return <PersonalCenterModule />;
    if (active.startsWith("sec:")) return <GenericChecklistModule category={active.slice(4)} />;
    if (active.startsWith("cat:")) {
      const category = active.slice(4);
      const kind = specialKind(category);
      if (kind === "announcement") return <AnnouncementModule />;
      if (kind === "supply") return <SupplyModule />;
      if (kind === "sms") return <SmsModule />;
      if (kind === "leave") return <LeaveModule />;
      if (category === "下午茶") return <TeaModule />;
      if (category === "外出团建") return <TeamBuildingModule />;
      if (category === "公司聚餐") return <DinnerModule />;
      if (category === "客人接待") return <GuestReceptionModule />;
      if (category === "行政资料库") return <AdminDocsModule />;
      return <GenericChecklistModule category={category} />;
    }
    return <Empty description="请选择左侧板块" />;
  };

  const navContent = (
    <>
      <div className="oa-nav-header" style={{ padding: "18px 16px", display: "flex", alignItems: "center", gap: 8, borderBottom: "1px solid #f0f1f5", color: "#3370ff", flexShrink: 0 }}>
        <Building2 size={20} />
        <span style={{ fontSize: 16, fontWeight: 600, color: "#1f2329" }}>宝鑫华盛行政OA系统</span>
      </div>
      <div style={{ flex: 1, overflowY: "auto", padding: "8px 0" }}>
          {/* 工作台 */}
          <div
            onClick={() => selectActive("dashboard")}
            style={{
              margin: "2px 8px",
              padding: "9px 12px",
              cursor: "pointer",
              display: "flex",
              alignItems: "center",
              gap: 10,
              borderRadius: 8,
              background: active === "dashboard" ? "#eaf2ff" : "transparent",
              color: active === "dashboard" ? "#3370ff" : "#4e5969",
              fontWeight: active === "dashboard" ? 600 : 400,
              fontSize: 14,
              transition: "background 0.2s, color 0.2s",
            }}
            onMouseEnter={(e) => { if (active !== "dashboard") e.currentTarget.style.background = "#f2f3f5"; }}
            onMouseLeave={(e) => { if (active !== "dashboard") e.currentTarget.style.background = "transparent"; }}
          >
            <span style={{ color: active === "dashboard" ? "#3370ff" : "#8f959e", display: "flex" }}><Home size={16} /></span>
            工作台
          </div>

          {/* 六大板块分组（按权限设置过滤可见板块） */}
          {visibleNavSections.map((sec) => {
            const isOpen = !!expanded[sec.key];
            const secActive = sec.subs.some((s) => s.key === active);
            const single = sec.subs.length === 1;
            return (
              <div key={sec.key}>
                <div
                  onClick={() => {
                    if (single) selectActive(sec.subs[0].key);
                    setExpanded((p) => ({ ...p, [sec.key]: !isOpen }));
                  }}
                  style={{
                    margin: "2px 8px",
                    padding: "9px 12px",
                    cursor: "pointer",
                    display: "flex",
                    alignItems: "center",
                    gap: 10,
                    borderRadius: 8,
                    background: secActive && !isOpen ? "#eaf2ff" : "transparent",
                    color: secActive ? "#3370ff" : "#1f2329",
                    fontWeight: 600,
                    fontSize: 14,
                    transition: "background 0.2s, color 0.2s",
                  }}
                  onMouseEnter={(e) => { if (!secActive) e.currentTarget.style.background = "#f2f3f5"; }}
                  onMouseLeave={(e) => { if (!secActive) e.currentTarget.style.background = "transparent"; }}
                >
                  <span style={{ color: secActive ? "#3370ff" : "#8f959e", display: "flex" }}>{sec.icon}</span>
                  <span style={{ flex: 1 }}>{sec.label}</span>
                  <span style={{ color: "#8f959e", fontSize: 12, transform: isOpen ? "rotate(90deg)" : "none", transition: "transform 0.2s" }}>›</span>
                </div>
                {isOpen &&
                  sec.subs.map((s) => {
                    const isActive = active === s.key;
                    return (
                      <div
                        key={s.key}
                        onClick={() => selectActive(s.key)}
                        style={{
                          margin: "2px 8px 2px 28px",
                          padding: "8px 12px",
                          cursor: "pointer",
                          borderRadius: 8,
                          background: isActive ? "#eaf2ff" : "transparent",
                          color: isActive ? "#3370ff" : "#4e5969",
                          fontWeight: isActive ? 600 : 400,
                          fontSize: 13.5,
                          transition: "background 0.2s, color 0.2s",
                        }}
                        onMouseEnter={(e) => { if (!isActive) e.currentTarget.style.background = "#f2f3f5"; }}
                        onMouseLeave={(e) => { if (!isActive) e.currentTarget.style.background = "transparent"; }}
                      >
                        {s.label}
                      </div>
                    );
                  })}
              </div>
            );
          })}
        </div>
      <div style={{ padding: 12, borderTop: "1px solid #f0f1f5", flexShrink: 0 }}>
        {isMobile && (
          <div style={{ fontSize: 13, color: "#4e5969", marginBottom: 8, padding: "0 2px" }}>
            当前用户：{user?.nickname || user?.username}
          </div>
        )}
        <Button
          block
          icon={<LogOut size={14} />}
          style={{ color: "#4e5969", borderColor: "#e5e6eb" }}
          onClick={() => {
            logout();
            navigate("/oa/login");
          }}
        >
          退出登录
        </Button>
      </div>
    </>
  );

  return (
    <div className={`oa-root${isMobile ? " oa-mobile" : ""}`} style={{ display: "flex", overflow: "hidden", background: "#f5f6f8" }}>
      {/* 手机端导航抽屉 */}
      {isMobile && (
        <Drawer
          placement="left"
          open={navOpen}
          onClose={() => setNavOpen(false)}
          width={260}
          closable={false}
          rootClassName="oa-nav-drawer"
          styles={{ body: { padding: 0, display: "flex", flexDirection: "column", height: "100%" } }}
        >
          {navContent}
        </Drawer>
      )}

      {/* 侧边栏（桌面端，飞书式白底） */}
      {!isMobile && (
        <div style={{ width: 220, background: "#ffffff", color: "#1f2329", flexShrink: 0, display: "flex", flexDirection: "column", borderRight: "1px solid #e5e6eb" }}>
          {navContent}
        </div>
      )}

      {/* 主内容 */}
      <div style={{ flex: 1, minWidth: 0, display: "flex", flexDirection: "column" }}>
        <div style={{ height: isMobile ? 52 : 56, background: "#fff", borderBottom: "1px solid #e5e6eb", display: "flex", alignItems: "center", justifyContent: "space-between", padding: isMobile ? "0 12px" : "0 24px", flexShrink: 0 }}>
          <div style={{ display: "flex", alignItems: "center", gap: 6, minWidth: 0, flex: 1 }}>
            {isMobile && (
              <Button
                type="text"
                size="small"
                aria-label="打开导航"
                icon={<MenuIcon size={20} />}
                onClick={() => setNavOpen(true)}
                style={{ padding: 4, flexShrink: 0 }}
              />
            )}
            <Text strong ellipsis style={{ fontSize: isMobile ? 15 : 16, minWidth: 0 }}>
              {currentLabel || "宝鑫华盛行政OA系统"}
            </Text>
          </div>
          {isMobile ? (
            <Text type="secondary" ellipsis style={{ fontSize: 12, marginLeft: 8, maxWidth: 96, flexShrink: 0 }}>
              {user?.nickname || user?.username}
            </Text>
          ) : (
            <Space>
              <Text type="secondary">{user?.nickname || user?.username}</Text>
              <Button
                size="small"
                style={{ color: "#3370ff", borderColor: "#3370ff" }}
                onClick={() => navigate("/")}
              >
                返回系统
              </Button>
            </Space>
          )}
        </div>
        <div className="oa-content" style={{ flex: 1, overflowY: "auto", padding: isMobile ? 12 : 20 }}>
          {renderContent()}
        </div>
      </div>
    </div>
  );
}
