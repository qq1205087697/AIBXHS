import React, { useState, useEffect, useCallback, useMemo } from 'react';
import {
  Card, Row, Col, Table, Statistic, DatePicker, Button, Tag, Space, Typography, Tooltip, Modal, Form,
  Input, InputNumber, Select, Popconfirm, message, Empty, Divider, Popover, Radio, AutoComplete, Checkbox,
  Upload, Descriptions, Spin, Dropdown, Segmented,
} from 'antd';
import type { UploadFile } from 'antd';
import { PlusOutlined } from '@ant-design/icons';
import {
  ComposedChart, Bar, Line, XAxis, YAxis, CartesianGrid,
  Tooltip as RechartsTooltip, Legend, ResponsiveContainer, PieChart, Pie, Cell,
} from 'recharts';
import {
  Wallet, TrendingUp, TrendingDown, RefreshCw, Scale, Landmark, Users, ShoppingBag,
  Briefcase, Truck, Banknote, SearchCheck, Megaphone, Building2, Store,
  FolderTree, ChevronRight, ChevronDown, Pencil, Trash2, ArrowLeft, Plus, ListChecks, Calculator, ArrowUp, ArrowDown, FileText,
} from 'lucide-react';
import dayjs, { Dayjs } from 'dayjs';
import axios from 'axios';
import {
  financeApi, financeCategoryApi, FinanceRecordItem, FinanceCategoryItem,
  FinanceAttachmentItem, FinancePayeeTagItem, departmentsApi, permissionsApi,
} from '../api';
import { useAuth } from '../contexts/AuthContext';

const { Text } = Typography;
const { RangePicker } = DatePicker;

// ============================================================
// 财务机器人：顶部收支可视化（快捷日期 + 按跨度下钻趋势图 + 支出构成环形图）
// 底部数据板块（收支类型/一级分类筛选 + 固定高度明细表格 + 详情/编辑弹窗）
// 分类（一级/二级）存储于 finance_categories 表，首次访问自动初始化种子数据
// ============================================================

// 一级分类图标映射（icon 字段存的是 lucide 组件名）
const ICON_MAP: Record<string, React.ReactNode> = {
  Landmark: <Landmark size={15} />,
  Users: <Users size={15} />,
  ShoppingBag: <ShoppingBag size={15} />,
  Briefcase: <Briefcase size={15} />,
  Truck: <Truck size={15} />,
  Banknote: <Banknote size={15} />,
  SearchCheck: <SearchCheck size={15} />,
  Megaphone: <Megaphone size={15} />,
  Building2: <Building2 size={15} />,
  Store: <Store size={15} />,
  Wallet: <Wallet size={15} />,
};

const PIE_COLORS = ['#1890ff', '#eb2f96', '#fa541c', '#fa8c16', '#722ed1', '#8c8c8c', '#13c2c2', '#cf1322', '#faad14', '#389e0d', '#d9d9d9'];

// ----- 状态常量（支出含待审批，收入没有待审批） -----
const EXPENSE_STATUSES = ['已支付', '待支付', '部分支付', '待审批'];
const INCOME_STATUSES = ['已收款', '待收款', '部分收款'];
const STATUS_COLOR: Record<string, string> = {
  已支付: 'green',
  待支付: 'orange',
  部分支付: 'blue',
  待审批: 'purple',
  已收款: 'green',
  待收款: 'orange',
  部分收款: 'blue',
};

// ----- 趋势图下钻层级 -----
type TrendLevel = 'year' | 'month' | 'week' | 'day';
const LEVEL_NAMES: Record<TrendLevel, string> = { year: '年', month: '月', week: '周', day: '天' };

// 周桶 key：以周日为一周起点（对应横坐标「11-15~11-21」样式）
const weekStartKey = (dateStr: string): string => {
  const d = dayjs(dateStr);
  if (!dateStr || !d.isValid()) return '';
  return d.subtract(d.day(), 'day').format('YYYY-MM-DD');
};

const bucketKeyOf = (dateStr: string, level: TrendLevel): string => {
  if (!dateStr) return '';
  const d = dayjs(dateStr);
  if (!d.isValid()) return '';
  if (level === 'year') return d.format('YYYY');
  if (level === 'month') return d.format('YYYY-MM');
  if (level === 'week') return weekStartKey(dateStr);
  return d.format('YYYY-MM-DD');
};

// 横坐标：年=YYYY、月=YYYY-MM、周=该周日期跨度 11-15~11-21、日=MM-DD
const bucketLabel = (key: string, level: TrendLevel): string => {
  const d = dayjs(key.length === 4 ? `${key}-01-01` : key);
  if (!d.isValid()) return key;
  if (level === 'week') return `${d.format('MM-DD')}~${d.add(6, 'day').format('MM-DD')}`;
  if (level === 'day') return d.format('MM-DD');
  return key;
};

// ----- 快捷日期范围（点击设置 RangePicker 并触发查询） -----
const QUICK_RANGES: { label: string; range: () => [Dayjs, Dayjs] }[] = [
  { label: '昨日', range: () => [dayjs().subtract(1, 'day'), dayjs().subtract(1, 'day')] },
  { label: '近一周', range: () => [dayjs().subtract(6, 'day'), dayjs()] },
  { label: '近一个月', range: () => [dayjs().subtract(1, 'month').add(1, 'day'), dayjs()] },
  { label: '近一年', range: () => [dayjs().subtract(1, 'year').add(1, 'day'), dayjs()] },
];

const fmt2 = (n: number): string => Number(n || 0).toLocaleString('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2 });

// 筛选胶囊样式（选中=蓝色高亮）
const pillStyle = (active: boolean): React.CSSProperties => ({
  display: 'inline-flex',
  alignItems: 'center',
  gap: 6,
  padding: '4px 14px',
  borderRadius: 999,
  fontSize: 14,
  lineHeight: '22px',
  cursor: 'pointer',
  userSelect: 'none',
  whiteSpace: 'nowrap',
  background: active ? '#e6f4ff' : '#fafafa',
  border: `1px solid ${active ? '#1890ff' : '#d9d9d9'}`,
  color: active ? '#1890ff' : 'rgba(0, 0, 0, 0.88)',
  fontWeight: active ? 600 : 400,
  transition: 'all 0.2s',
});

// Upload 选中列表按 uid 去重（同名文件 uid 唯一，不误拦）
const dedupeFiles = (list: UploadFile[]): UploadFile[] => {
  const seen = new Set<string>();
  return list.filter((f) => {
    if (seen.has(f.uid)) return false;
    seen.add(f.uid);
    return true;
  });
};

// 暂存的 UploadFile 提取为 File[]（供 multipart 上传）
const toFiles = (list: UploadFile[]): File[] =>
  list.reduce<File[]>((acc, f) => {
    const raw = f.originFileObj;
    if (raw) acc.push(raw as File);
    return acc;
  }, []);

// 自定义公式类型（页面演示数据，未接后端）
interface FinanceFormulaDemo {
  id: number;
  name: string;
  categoryId: number | null; // 归属板块，null=通用
  fields: string[];          // 自定义字段名
  expression: string;        // 表达式：字段名 + 数字 + + - * / ( )
}

// 公式求值：字段名替换为所填值后按四则运算计算；不合法返回 null
const evalFormula = (f: FinanceFormulaDemo | undefined, values: Record<string, number | undefined>): number | null => {
  if (!f) return null;
  let expr = f.expression;
  for (const field of [...f.fields].sort((a, b) => b.length - a.length)) {
    const v = values[field];
    expr = expr.split(field).join(v === undefined || v === null || !isFinite(Number(v)) ? 'NaN' : String(Number(v)));
  }
  if (!/^[0-9+\-*/().\s]*$/.test(expr)) return null; // 含未定义字段或非法字符
  try {
    const r = Function(`"use strict";return (${expr})`)();
    return typeof r === 'number' && isFinite(r) ? r : null;
  } catch {
    return null;
  }
};

// 演示用初始公式
const DEFAULT_FORMULAS: FinanceFormulaDemo[] = [
  { id: 1, name: '应发工资', categoryId: null, fields: ['基本工资', '绩效奖金', '社保扣款'], expression: '基本工资 + 绩效奖金 - 社保扣款' },
];

// ============================================================
// demo 账号演示数据（不走数据库）：分类/流水/收款人标签
// 判定方式同首页：tenant_id=6 或 username=demo
// ============================================================

const DEMO_L1: [string, string, string, string][] = [
  ["税务", "Landmark", "#cf1322", "VAT / 关税 / 申报缴费流水"],
  ["工资", "Users", "#722ed1", "薪资发放 / 社保公积金流水"],
  ["采购", "ShoppingBag", "#1890ff", "采购付款 / 应付账款流水"],
  ["服务商", "Briefcase", "#13c2c2", "服务商合同费用 / 月结账单流水"],
  ["物流商", "Truck", "#fa8c16", "头程/尾程运费 / 对账付款流水"],
  ["收款", "Banknote", "#389e0d", "平台回款 / 到账流水"],
  ["核查", "SearchCheck", "#faad14", "差异调整 / 异常流水冲正"],
  ["广告费", "Megaphone", "#eb2f96", "各店铺广告花费流水"],
  ["房租物业", "Building2", "#8c8c8c", "办公室/仓库租金 / 物业水电流水"],
  ["平台费用", "Store", "#fa541c", "平台佣金 / FBA配送仓储费扣款流水"],
  ["其他", "Wallet", "#d9d9d9", "其他收支流水"],
];

const DEMO_L2: Record<string, string[]> = {
  "税务": ["VAT申报", "关税", "税务服务费", "其他税费", "其他"],
  "工资": ["基本工资", "绩效奖金", "社保公积金", "补贴", "其他"],
  "采购": ["采购货款", "采购定金", "样品费", "模具费", "其他"],
  "服务商": ["财税代理", "商标专利", "系统软件", "摄影设计", "其他"],
  "物流商": ["头程运费", "尾程派送", "海外仓费用", "退货处理", "其他"],
  "收款": ["平台回款", "其他收入", "其他"],
  "核查": ["差异冲正", "赔付追回", "异常调整", "其他"],
  "广告费": ["SP广告", "SB广告", "SD广告", "秒杀费用", "其他"],
  "房租物业": ["办公室租金", "仓库租金", "物业水电", "其他"],
  "平台费用": ["平台佣金", "FBA配送费", "FBA仓储费", "店铺月租", "其他"],
  "其他": ["杂项", "其他"],
};

const DEMO_PAYEE_TAGS = ['华昌电子', '顺丰速运', '深圳云仓', '李会计税务工作室', '物业服务中心', '亚马逊平台', '极兔国际', '豆豆财税'];

// 各板块金额区间（元）
const DEMO_AMOUNT_RANGE: Record<string, [number, number]> = {
  税务: [800, 9000], 工资: [4500, 12000], 采购: [1500, 30000], 服务商: [500, 8000],
  物流商: [300, 15000], 收款: [5000, 60000], 核查: [100, 3000], 广告费: [200, 5000],
  房租物业: [2000, 15000], 平台费用: [1000, 20000], 其他: [50, 1200],
};

// 各板块示例描述
const DEMO_DESC: Record<string, string[]> = {
  税务: ['德国站 VAT 申报缴费', '美国关税缴纳', '税务服务月费'],
  工资: ['10月工资发放', '社保公积金缴纳', '绩效奖金发放'],
  采购: ['10月采购货款', '新品打样费', '模具开发费'],
  服务商: ['财税代理月费', '商标注册费', 'ERP 系统年费'],
  物流商: ['头程海运费', '尾程派送费', '海外仓仓储费'],
  收款: ['亚马逊平台回款', 'Temu 平台回款', '线下客户货款'],
  核查: ['库存差异冲正', '丢失赔付追回', '异常订单调整'],
  广告费: ['美国站 SP 广告花费', '品牌 SB 广告花费', 'Prime Day 秒杀费'],
  房租物业: ['办公室月租', '仓库月租', '物业水电费'],
  平台费用: ['亚马逊平台佣金', 'FBA 配送费', '店铺月租扣款'],
  其他: ['办公用品采购', '差旅报销', '杂项支出'],
};

// 确定性伪随机：同一天打开生成的数据保持稳定
const demoRand = (seed: number): number => {
  const x = Math.sin(seed * 12.9898) * 43758.5453;
  return x - Math.floor(x);
};

const buildDemoCats = (): FinanceCategoryItem[] => {
  const out: FinanceCategoryItem[] = [];
  let id = 0;
  DEMO_L1.forEach(([name, icon, color, remark], i) => {
    const pid = ++id;
    out.push({ id: pid, parentId: null, name, sort: i, isSystem: true, remark, icon, color });
    (DEMO_L2[name] || []).forEach((s, j) => {
      out.push({ id: ++id, parentId: pid, name: s, sort: j, isSystem: true, remark: '', icon: '', color: '' });
    });
  });
  return out;
};

// 近 11 个月各板块生成 10~17 条流水（收款板块为收入，其余为支出）
const buildDemoRecords = (): FinanceRecordItem[] => {
  const cats = buildDemoCats();
  const l1 = cats.filter(c => c.parentId === null);
  const l2Of = (pid: number) => cats.filter(c => c.parentId === pid);
  const out: FinanceRecordItem[] = [];
  let seed = 7;
  let id = 1000;
  l1.forEach((cat) => {
    const income = cat.name === '收款';
    const count = 28 + Math.floor(demoRand(++seed) * 15); // 每板块 28~42 条
    for (let i = 0; i < count; i++) {
      seed += 1;
      const dayOff = Math.floor(demoRand(seed) * 400); // 散布近 13 个月
      const [lo, hi] = DEMO_AMOUNT_RANGE[cat.name] || [100, 5000];
      const amount = Math.round((lo + demoRand(seed * 3.7) * (hi - lo)) * 100) / 100;
      const subs = l2Of(cat.id);
      const sub = subs.length ? subs[Math.floor(demoRand(seed * 5.1) * subs.length)] : null;
      const descs = DEMO_DESC[cat.name] || [`${cat.name}流水`];
      const desc = descs[Math.floor(demoRand(seed * 7.3) * descs.length)];
      const payee = DEMO_PAYEE_TAGS[Math.floor(demoRand(seed * 9.7) * DEMO_PAYEE_TAGS.length)];
      const statusPool = income ? INCOME_STATUSES : EXPENSE_STATUSES;
      const status = statusPool[Math.floor(demoRand(seed * 11.9) * statusPool.length)];
      const d = dayjs().subtract(dayOff, 'day');
      out.push({
        id: ++id,
        category: cat.name,
        categoryId: cat.id,
        subCategoryId: sub?.id ?? null,
        subCategoryName: sub?.name || '',
        flowType: income ? '收入' : '支出',
        status,
        recordDate: d.format('YYYY-MM-DD'),
        amount,
        description: `${desc}，收款人：${payee}`,
        createdBy: 'demo',
        createdAt: d.hour(10).minute(30).toISOString(),
      });
    }
  });
  return out.sort((a, b) => (a.recordDate < b.recordDate ? 1 : -1));
};

// ----- 登记模板（api.ts 未封装，按后端 /finance/templates 约定本地调用） -----
interface FinanceTemplateItem {
  id: number;
  name: string;
  categoryId: number;
  items: { subCategoryId: number; subName: string }[];
}

const tplHttp = axios.create({ baseURL: '/api', timeout: 60000 });
tplHttp.interceptors.request.use((config) => {
  const token = localStorage.getItem('token');
  if (token) config.headers.Authorization = `Bearer ${token}`;
  return config;
});

const financeTemplateApi = {
  list: () => tplHttp.get<{ success: boolean; data: FinanceTemplateItem[] }>('/finance/templates'),
  create: (data: { name: string; category_id: number; sub_category_ids: number[] }) =>
    tplHttp.post<{ success: boolean; data: FinanceTemplateItem }>('/finance/templates', data),
  update: (id: number, data: { name?: string; sub_category_ids?: number[] }) =>
    tplHttp.put<{ success: boolean; data: FinanceTemplateItem }>(`/finance/templates/${id}`, data),
  remove: (id: number) => tplHttp.delete<{ success: boolean }>(`/finance/templates/${id}`),
};

// ----- 表格状态单元格：彩色 Tag + Popover 内 Radio 快捷修改 -----
const StatusCell: React.FC<{ record: FinanceRecordItem; onChanged: (id: number, status: string) => void; demo?: boolean }> = ({ record, onChanged, demo }) => {
  const [open, setOpen] = useState(false);
  const [val, setVal] = useState<string>(record.status || '');
  // 旧数据 status 为空：显示 '-'，不造假数据
  if (!record.status) return <span style={{ color: '#bfbfbf' }}>-</span>;
  const options = record.flowType === '收入' ? INCOME_STATUSES : EXPENSE_STATUSES;
  const confirmStatus = async () => {
    if (demo) {
      // demo 演示：仅改本地
      onChanged(record.id, val);
      setOpen(false);
      message.success('状态已更新（演示模式）');
      return;
    }
    try {
      await financeApi.updateStatus(record.id, val);
      onChanged(record.id, val);
      setOpen(false);
      message.success('状态已更新');
    } catch {
      message.error('状态更新失败');
    }
  };
  return (
    <Popover
      trigger="click"
      open={open}
      onOpenChange={(o) => {
        setOpen(o);
        if (o) setVal(record.status || '');
      }}
      title="修改状态"
      content={
        <div style={{ width: 180 }}>
          <Radio.Group value={val} onChange={(e) => setVal(e.target.value)} style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
            {options.map((s) => (
              <Radio key={s} value={s}>{s}</Radio>
            ))}
          </Radio.Group>
          <Button type="primary" size="small" block style={{ marginTop: 8 }} onClick={confirmStatus}>
            确定
          </Button>
        </div>
      }
    >
      <Tag color={STATUS_COLOR[record.status] || 'default'} style={{ cursor: 'pointer' }}>{record.status}</Tag>
    </Popover>
  );
};

// ----- 附件渲染：图片缩略图 / PDF 图标卡片，点击新窗口打开 -----
const renderAttachments = (items: FinanceAttachmentItem[], onRemove?: (id: number) => void) => {
  if (items.length === 0) return <Text type="secondary">暂无附件</Text>;
  return (
    <Space wrap size={12}>
      {items.map((a) => (
        <div key={a.id} style={{ display: 'flex', flexDirection: 'column', alignItems: 'center', gap: 2 }}>
          {a.fileType === 'image' ? (
            <img
              src={a.fileUrl}
              alt={a.fileName}
              onClick={() => window.open(a.fileUrl, '_blank')}
              style={{ width: 64, height: 64, objectFit: 'cover', borderRadius: 6, border: '1px solid #eee', cursor: 'pointer' }}
            />
          ) : (
            <div
              onClick={() => window.open(a.fileUrl, '_blank')}
              style={{
                width: 64, height: 64, borderRadius: 6, border: '1px solid #eee', cursor: 'pointer',
                display: 'flex', flexDirection: 'column', alignItems: 'center', justifyContent: 'center', background: '#fafafa',
              }}
            >
              <FileText size={22} color="#cf1322" />
              <Text style={{ fontSize: 10, marginTop: 2 }}>PDF</Text>
            </div>
          )}
          <Text style={{ fontSize: 11, maxWidth: 76 }} ellipsis={{ tooltip: a.fileName }}>{a.fileName}</Text>
          {onRemove && (
            <Popconfirm title="确认删除该附件？" zIndex={1080} onConfirm={() => onRemove(a.id)}>
              <Button type="link" size="small" danger style={{ padding: 0, height: 'auto', fontSize: 11 }}>删除</Button>
            </Popconfirm>
          )}
        </div>
      ))}
    </Space>
  );
};

// ============================================================
// 工资明细板块（纯前端演示态：工资记录存内存 state，常用数值/员工档案存 localStorage）
// 计算语义：应发 = 底薪 + 提成；实发 = 应发 − 社保个人 − 公积金个人 − 考勤 − 其他（公司部分不扣个人工资）
// ============================================================

type PayrollStatus = '已发放' | '待发放';

// 8 个金额字段（常用数值模板 / 批量填充通用）
type PayrollField = 'base' | 'commission' | 'socialCompany' | 'socialPersonal' | 'fundCompany' | 'fundPersonal' | 'attendance' | 'other';

// 一键通改仅限档案字段（底薪/社保公司/社保个人/公积金公司/公积金个人）
type UniField = 'base' | 'socialCompany' | 'socialPersonal' | 'fundCompany' | 'fundPersonal';

const UNI_FIELDS: UniField[] = ['base', 'socialCompany', 'socialPersonal', 'fundCompany', 'fundPersonal'];
const PAYROLL_FIELDS: PayrollField[] = ['base', 'commission', 'socialCompany', 'socialPersonal', 'fundCompany', 'fundPersonal', 'attendance', 'other'];

const PRESET_FIELD_META: Record<PayrollField, { label: string; color: string }> = {
  base: { label: '底薪', color: 'blue' },
  commission: { label: '提成', color: 'gold' },
  socialCompany: { label: '社保(公司)', color: 'green' },
  socialPersonal: { label: '社保(个人)', color: 'cyan' },
  fundCompany: { label: '公积金(公司)', color: 'purple' },
  fundPersonal: { label: '公积金(个人)', color: 'magenta' },
  attendance: { label: '考勤扣款', color: 'orange' },
  other: { label: '其他扣减', color: 'red' },
};

interface PayrollRecord {
  id: number;
  month: string; // YYYY-MM
  name: string;
  dept: string;
  base: number;
  commission: number;
  socialCompany: number;
  socialPersonal: number;
  fundCompany: number;
  fundPersonal: number;
  attendance: number;
  other: number;
  status: PayrollStatus;
}

// 批量登记行（金额可留空，后续快捷填充）
interface PayrollRow {
  key: string;
  name: string;
  dept: string;
  base?: number;
  commission?: number;
  socialCompany?: number;
  socialPersonal?: number;
  fundCompany?: number;
  fundPersonal?: number;
  attendance?: number;
  other?: number;
}

// 用户列表条目（从用户列表添加档案用）
interface PayrollUserItem {
  id: number;
  username: string;
  nickname?: string;
  role_id?: number;
}

// 角色表条目（登记工资胶囊选项，读 permissions/roles）
interface PayrollRoleItem {
  id: number;
  name: string;
  code?: string;
}

// 实发 = 应发 − 社保个人 − 公积金个人 − 考勤 − 其他
const netOf = (r: { base?: number; commission?: number; socialPersonal?: number; fundPersonal?: number; attendance?: number; other?: number }): number =>
  (r.base || 0) + (r.commission || 0) - (r.socialPersonal || 0) - (r.fundPersonal || 0) - (r.attendance || 0) - (r.other || 0);

// 演示数据：租户6 demo 员工 9 人 × 2026-10/11/12 三个月 = 27 条
// 部门字段=角色；社保公积金取 OA 社保公积金缴纳记录（单位/个人：440/110、公积金 220/220）；
// late 为该月随机模拟考勤迟到次数，考勤扣款 = 迟到次数 × 50
const PAYROLL_MONTHS = ['2026-10', '2026-11', '2026-12'];
const PAYROLL_STAFF = [
  { name: '王明远', dept: '管理员', base: 12000, comm: 2000, socialC: 440, socialP: 110, fundC: 220, fundP: 220, late: [0, 1, 1], other: 0 },
  { name: '林晓芸', dept: 'HR', base: 8500, comm: 800, socialC: 440, socialP: 110, fundC: 220, fundP: 220, late: [1, 0, 1], other: 0 },
  { name: '陈志豪', dept: '运营-主管', base: 10000, comm: 3000, socialC: 440, socialP: 110, fundC: 220, fundP: 220, late: [0, 0, 0], other: 0 },
  { name: '张雨欣', dept: '运营', base: 7000, comm: 2000, socialC: 440, socialP: 110, fundC: 220, fundP: 220, late: [0, 0, 0], other: 0 },
  { name: '刘浩然', dept: '运营', base: 7000, comm: 1800, socialC: 440, socialP: 110, fundC: 220, fundP: 220, late: [1, 0, 0], other: 0 },
  { name: '赵思琪', dept: '运营', base: 6800, comm: 1900, socialC: 440, socialP: 110, fundC: 220, fundP: 220, late: [0, 1, 0], other: 0 },
  { name: '孙梦洁', dept: '美工', base: 7500, comm: 800, socialC: 440, socialP: 110, fundC: 220, fundP: 220, late: [0, 0, 1], other: 0 },
  { name: '李国栋', dept: '采购', base: 7200, comm: 1000, socialC: 440, socialP: 110, fundC: 220, fundP: 220, late: [0, 1, 0], other: 0 },
  { name: '周天宇', dept: '仓库', base: 6000, comm: 900, socialC: 440, socialP: 110, fundC: 220, fundP: 220, late: [0, 0, 0], other: 0 },
];
const mockStaffByName = new Map(PAYROLL_STAFF.map(s => [s.name, s]));

const buildMockPayrolls = (): PayrollRecord[] => {
  const list: PayrollRecord[] = [];
  PAYROLL_MONTHS.forEach((month, mi) => {
    PAYROLL_STAFF.forEach((s, si) => {
      // 最近一个月以待发放为主，其余月份已发放
      const isLast = mi === PAYROLL_MONTHS.length - 1;
      const status: PayrollStatus = isLast ? (si === 0 ? '已发放' : '待发放') : '已发放';
      list.push({
        id: 900000 + mi * 100 + si,
        month,
        name: s.name,
        dept: s.dept,
        base: s.base,
        commission: s.comm,
        socialCompany: s.socialC,
        socialPersonal: s.socialP,
        fundCompany: s.fundC,
        fundPersonal: s.fundP,
        attendance: (s.late[mi] || 0) * 50,
        other: s.other,
        status,
      });
    });
  });
  return list;
};

// 批量行金额列定义（列宽合计 ≤ 弹窗内宽，不出现横向滚动）
const ROW_FIELDS: { key: PayrollField; width: number }[] = [
  { key: 'base', width: 118 },
  { key: 'commission', width: 118 },
  { key: 'socialCompany', width: 118 },
  { key: 'socialPersonal', width: 118 },
  { key: 'fundCompany', width: 118 },
  { key: 'fundPersonal', width: 118 },
  { key: 'attendance', width: 118 },
  { key: 'other', width: 118 },
];

// ----- 常用数值（localStorage：fin_payroll_presets，上限 30 条） -----
interface PayrollPreset {
  id: number;
  name: string;
  field: PayrollField;
  value: number;
  note?: string;
}

const PRESETS_KEY = 'fin_payroll_presets';
const DEFAULT_PRESETS: PayrollPreset[] = [
  { id: 1, name: '社保-通用档(公司)', field: 'socialCompany', value: 988 },
  { id: 2, name: '社保-通用档(个人)', field: 'socialPersonal', value: 520 },
  { id: 3, name: '公积金-通用档(公司)', field: 'fundCompany', value: 714 },
  { id: 4, name: '公积金-通用档(个人)', field: 'fundPersonal', value: 420 },
  { id: 5, name: '考勤扣款-半天', field: 'attendance', value: 100 },
];

const loadPresets = (): PayrollPreset[] => {
  let list: PayrollPreset[] | null = null;
  try {
    const raw = localStorage.getItem(PRESETS_KEY);
    if (raw) {
      const parsed = JSON.parse(raw);
      if (Array.isArray(parsed)) list = parsed as PayrollPreset[];
    }
  } catch { /* 数据损坏则重置 */ }
  // 兼容过滤：丢弃结构不完整或 field 已废弃（如拆分公司/个人前的 'social'/'fund'）的旧数据，防渲染崩溃
  const clean = (list || []).filter(p => p && typeof p.value === 'number' && !!PRESET_FIELD_META[p.field]);
  if (clean.length > 0) return clean;
  try { localStorage.setItem(PRESETS_KEY, JSON.stringify(DEFAULT_PRESETS)); } catch { /* ignore */ }
  return DEFAULT_PRESETS;
};

const savePresets = (list: PayrollPreset[]) => {
  try { localStorage.setItem(PRESETS_KEY, JSON.stringify(list)); } catch { /* ignore */ }
};

// ----- 员工固定值档案（localStorage：fin_employee_fixed_vals，首次从演示工资提取各人最新月记录） -----
interface EmpFixedVal {
  id: number;
  name: string;
  dept?: string;
  base?: number;
  socialCompany?: number;
  socialPersonal?: number;
  fundCompany?: number;
  fundPersonal?: number;
}

const FIXED_KEY = 'fin_employee_fixed_vals_v2';

const buildDefaultFixed = (): EmpFixedVal[] => {
  const mock = buildMockPayrolls();
  return PAYROLL_STAFF.map((s, i) => {
    const recs = mock.filter(m => m.name === s.name).sort((a, b) => a.month.localeCompare(b.month));
    const latest = recs[recs.length - 1];
    return {
      id: i + 1,
      name: s.name,
      dept: latest?.dept || undefined,
      base: latest.base,
      socialCompany: latest.socialCompany,
      socialPersonal: latest.socialPersonal,
      fundCompany: latest.fundCompany,
      fundPersonal: latest.fundPersonal,
    };
  });
};

const loadFixedVals = (): EmpFixedVal[] => {
  let list: EmpFixedVal[] | null = null;
  try {
    const raw = localStorage.getItem(FIXED_KEY);
    if (raw) {
      const parsed = JSON.parse(raw);
      if (Array.isArray(parsed)) list = parsed as EmpFixedVal[];
    }
  } catch { /* 数据损坏则重置 */ }
  // 兼容旧版档案（拆分公司/个人前只有 base/social/fund）→ 映射到新字段；缺部门的从演示工资回填
  let dirty = false;
  const mock = buildMockPayrolls();
  const deptOf = (name: string): string | undefined => {
    const recs = mock.filter(m => m.name === name).sort((a, b) => a.month.localeCompare(b.month));
    return recs[recs.length - 1]?.dept || undefined;
  };
  const migrated = (list || []).map((f, i) => {
    if (!f || typeof f.name !== 'string') { dirty = true; return null; }
    const legacy = f as EmpFixedVal & { social?: number; fund?: number };
    const fixedVal: EmpFixedVal = {
      id: typeof f.id === 'number' ? f.id : i + 1,
      name: f.name,
      dept: typeof f.dept === 'string' && f.dept ? f.dept : deptOf(f.name),
      base: typeof f.base === 'number' ? f.base : undefined,
      socialCompany: typeof f.socialCompany === 'number' ? f.socialCompany : 0,
      socialPersonal: typeof f.socialPersonal === 'number' ? f.socialPersonal : (typeof legacy.social === 'number' ? legacy.social : 0),
      fundCompany: typeof f.fundCompany === 'number' ? f.fundCompany : 0,
      fundPersonal: typeof f.fundPersonal === 'number' ? f.fundPersonal : (typeof legacy.fund === 'number' ? legacy.fund : 0),
    };
    dirty = true; // 统一重写为新结构
    return fixedVal;
  }).filter((f): f is EmpFixedVal => f !== null);
  if (migrated.length > 0) {
    if (dirty) { try { localStorage.setItem(FIXED_KEY, JSON.stringify(migrated)); } catch { /* ignore */ } }
    return migrated;
  }
  const defaults = buildDefaultFixed();
  try { localStorage.setItem(FIXED_KEY, JSON.stringify(defaults)); } catch { /* ignore */ }
  return defaults;
};

const saveFixedVals = (list: EmpFixedVal[]) => {
  try { localStorage.setItem(FIXED_KEY, JSON.stringify(list)); } catch { /* ignore */ }
};

// 按字段安全更新批量行（union key 计算属性的 TS 兼容写法）
const setRowField = (row: PayrollRow, field: PayrollField, v: number | undefined): PayrollRow => {
  switch (field) {
    case 'base': return { ...row, base: v };
    case 'commission': return { ...row, commission: v };
    case 'socialCompany': return { ...row, socialCompany: v };
    case 'socialPersonal': return { ...row, socialPersonal: v };
    case 'fundCompany': return { ...row, fundCompany: v };
    case 'fundPersonal': return { ...row, fundPersonal: v };
    case 'attendance': return { ...row, attendance: v };
    case 'other': return { ...row, other: v };
  }
};

// 按字段安全更新档案（一键通改）
const setFixedField = (row: EmpFixedVal, field: UniField, v: number | undefined): EmpFixedVal => {
  switch (field) {
    case 'base': return { ...row, base: v };
    case 'socialCompany': return { ...row, socialCompany: v };
    case 'socialPersonal': return { ...row, socialPersonal: v };
    case 'fundCompany': return { ...row, fundCompany: v };
    case 'fundPersonal': return { ...row, fundPersonal: v };
  }
};

// 工资状态单元格：彩色 Tag + Popover 内 Radio 快捷修改（本地 state）
const PayrollStatusCell: React.FC<{ record: PayrollRecord; onChanged: (id: number, status: PayrollStatus) => void }> = ({ record, onChanged }) => {
  const [open, setOpen] = useState(false);
  const [val, setVal] = useState<PayrollStatus>(record.status);
  return (
    <Popover
      trigger="click"
      open={open}
      onOpenChange={(o) => {
        setOpen(o);
        if (o) setVal(record.status);
      }}
      title="修改发放状态"
      content={
        <div style={{ width: 150 }}>
          <Radio.Group value={val} onChange={(e) => setVal(e.target.value)} style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
            <Radio value="已发放">已发放</Radio>
            <Radio value="待发放">待发放</Radio>
          </Radio.Group>
          <Button
            type="primary"
            size="small"
            block
            style={{ marginTop: 8 }}
            onClick={() => { onChanged(record.id, val); setOpen(false); }}
          >
            确定
          </Button>
        </div>
      }
    >
      <Tag color={record.status === '已发放' ? 'green' : 'orange'} style={{ cursor: 'pointer' }}>{record.status}</Tag>
    </Popover>
  );
};

const FinanceBot: React.FC = () => {
  const [dateRange, setDateRange] = useState<[Dayjs, Dayjs]>([dayjs().startOf('month'), dayjs()]);
  const [records, setRecords] = useState<FinanceRecordItem[]>([]);
  const [loading, setLoading] = useState(false);
  const { user } = useAuth();
  // demo 账号演示模式：全部走本地测试数据，不读写数据库（判定同首页）
  const financeDemoMode = (user as any)?.tenant_id === 6 || ((user as any)?.username || '').toLowerCase() === 'demo';

  // 底部数据板块筛选
  const [flowFilter, setFlowFilter] = useState<'all' | '收入' | '支出'>('all');
  const [sectionFilter, setSectionFilter] = useState<number[]>([]); // 一级分类多选，空=所有

  // 趋势图下钻状态
  const [drillIdx, setDrillIdx] = useState(0);
  const [drillPath, setDrillPath] = useState<{ level: TrendLevel; key: string }[]>([]);
  const [perDayMode, setPerDayMode] = useState(false);

  // 分类（数据库）
  const [cats, setCats] = useState<FinanceCategoryItem[]>([]);

  // 模板（数据库）
  const [tpls, setTpls] = useState<FinanceTemplateItem[]>([]);
  const [tplOpen, setTplOpen] = useState(false);
  const [tplFormOpen, setTplFormOpen] = useState(false); // false=列表视图，true=新建/编辑表单
  const [tplEditing, setTplEditing] = useState<FinanceTemplateItem | null>(null); // null=新建
  const [tplName, setTplName] = useState('');
  const [tplCatId, setTplCatId] = useState<number | null>(null);
  const [tplSubIds, setTplSubIds] = useState<number[]>([]);
  const [tplSaving, setTplSaving] = useState(false);

  // 自定义公式（页面演示数据，未接后端）
  const [formulas, setFormulas] = useState<FinanceFormulaDemo[]>(DEFAULT_FORMULAS);
  const [fmlOpen, setFmlOpen] = useState(false);
  const [fmlFormOpen, setFmlFormOpen] = useState(false); // false=列表，true=新建/编辑
  const [fmlEditing, setFmlEditing] = useState<FinanceFormulaDemo | null>(null);
  const [fmlName, setFmlName] = useState('');
  const [fmlCatId, setFmlCatId] = useState<number | null>(null);
  const [fmlFields, setFmlFields] = useState<string[]>([]);
  const [fmlNewField, setFmlNewField] = useState('');
  const [fmlExpr, setFmlExpr] = useState('');

  // 登记弹窗
  const [registerOpen, setRegisterOpen] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [form] = Form.useForm();
  const [wantInvoice, setWantInvoice] = useState(false);
  const [wantOther, setWantOther] = useState(false);
  const [invoiceFiles, setInvoiceFiles] = useState<UploadFile[]>([]);
  const [otherFiles, setOtherFiles] = useState<UploadFile[]>([]);

  // 收款人常用标签
  const [payeeTags, setPayeeTags] = useState<FinancePayeeTagItem[]>([]);
  const [payeeKw, setPayeeKw] = useState('');
  const [payeeAddOpen, setPayeeAddOpen] = useState(false);
  const [payeeName, setPayeeName] = useState('');
  const [payeeSaving, setPayeeSaving] = useState(false);

  // 详情 / 编辑弹窗
  const [detailRecord, setDetailRecord] = useState<FinanceRecordItem | null>(null);
  const [detailAtts, setDetailAtts] = useState<FinanceAttachmentItem[]>([]);
  const [attLoading, setAttLoading] = useState(false);
  const [editOpen, setEditOpen] = useState(false);
  const [editSaving, setEditSaving] = useState(false);
  const [editForm] = Form.useForm();
  const [editStaged, setEditStaged] = useState<UploadFile[]>([]);

  // 分类管理弹窗
  const [catOpen, setCatOpen] = useState(false);
  const [activeCat, setActiveCat] = useState<number | null>(null);
  const [editingCat, setEditingCat] = useState<{ id: number; text: string } | null>(null); // 二级编辑
  const [editingL1, setEditingL1] = useState<{ id: number; text: string } | null>(null);   // 一级编辑
  const [newCatName, setNewCatName] = useState('');

  // ----- 工资明细（纯前端演示态） -----
  const [payrolls, setPayrolls] = useState<PayrollRecord[]>(buildMockPayrolls);
  // 默认展示最近一个月（数据里最大的月份）
  const [payrollMonthFilter, setPayrollMonthFilter] = useState<string>(() => {
    const months = Array.from(new Set(buildMockPayrolls().map(p => p.month))).sort();
    return months.length > 0 ? months[months.length - 1] : 'all';
  });
  const [payrollOpen, setPayrollOpen] = useState(false);
  const [payrollRoles, setPayrollRoles] = useState<PayrollRoleItem[]>([]); // 登记工资胶囊选项（读角色表，去重）
  const [payrollSelRoleKeys, setPayrollSelRoleKeys] = useState<string[]>([]); // 已选胶囊（高亮；__all__=全部员工）
  const [payrollSelRows, setPayrollSelRows] = useState<string[]>([]);        // 勾选的员工行 key（快捷填充/编辑只作用于勾选行）
  const [rowsEditing, setRowsEditing] = useState(false);                     // 编辑模式：勾选行进入可编辑态，点保存退出
  const [payrollEditing, setPayrollEditing] = useState<PayrollRecord | null>(null);
  const [payrollMonth, setPayrollMonth] = useState<Dayjs>(dayjs().subtract(1, 'month'));
  const [payrollStatus, setPayrollStatus] = useState<PayrollStatus>('已发放');
  const [payrollRows, setPayrollRows] = useState<PayrollRow[]>([]); // 初始 0 行
  const [fillField, setFillField] = useState<PayrollField>('base');
  const [fillValue, setFillValue] = useState<number | undefined>(undefined);
  // 常用数值
  const [presets, setPresets] = useState<PayrollPreset[]>(loadPresets);
  const [presetOpen, setPresetOpen] = useState(false);
  const [presetName, setPresetName] = useState('');
  const [presetField, setPresetField] = useState<PayrollField>('base');
  const [presetValue, setPresetValue] = useState<number | undefined>(undefined);
  const [presetFilter, setPresetFilter] = useState<PayrollField | ''>('');   // 按字段筛选
  const [presetSelKeys, setPresetSelKeys] = useState<React.Key[]>([]);       // 常用数值多选
  const [batchFieldOn, setBatchFieldOn] = useState(false);                   // 批量修改：改字段
  const [batchValueOn, setBatchValueOn] = useState(false);                   // 批量修改：改数值
  const [batchPresetField, setBatchPresetField] = useState<PayrollField>('base');
  const [batchPresetValue, setBatchPresetValue] = useState<number | undefined>(undefined);
  const [dragPresetId, setDragPresetId] = useState<number | null>(null);     // 拖拽排序：拖动中的条目
  const [dragOverId, setDragOverId] = useState<number | null>(null);         // 拖拽排序：悬停目标条目
  // 员工固定值档案
  const [fixedList, setFixedList] = useState<EmpFixedVal[]>(financeDemoMode ? buildDefaultFixed : loadFixedVals);
  const [fixedOpen, setFixedOpen] = useState(false);
  const [fixedEditingId, setFixedEditingId] = useState<number | null>(null);
  const [fixedName, setFixedName] = useState('');
  const [fixedBase, setFixedBase] = useState<number | undefined>(undefined);
  const [fixedSocialC, setFixedSocialC] = useState<number | undefined>(undefined);
  const [fixedSocialP, setFixedSocialP] = useState<number | undefined>(undefined);
  const [fixedFundC, setFixedFundC] = useState<number | undefined>(undefined);
  const [fixedFundP, setFixedFundP] = useState<number | undefined>(undefined);
  const [uniField, setUniField] = useState<UniField>('base');
  const [uniValue, setUniValue] = useState<number | undefined>(undefined);
  const [fixedSearch, setFixedSearch] = useState('');          // 档案姓名筛选
  const [fixedDeptFilter, setFixedDeptFilter] = useState<string>('');  // 部门筛选
  const [fixedSelKeys, setFixedSelKeys] = useState<React.Key[]>([]);   // 档案多选（一键通改优先作用于勾选）
  const [fixedDept, setFixedDept] = useState('');              // 编辑/新增时的部门
  const [uniOpen, setUniOpen] = useState(false);               // 一键通改展开（点按钮才显示）
  const [fixedFormOpen, setFixedFormOpen] = useState(false);   // 新增/编辑表单展开（点新增或单个编辑才显示）
  // 从用户列表添加档案
  const [usersOpen, setUsersOpen] = useState(false);
  const [usersList, setUsersList] = useState<PayrollUserItem[]>([]);
  const [usersLoading, setUsersLoading] = useState(false);
  const [usersSelected, setUsersSelected] = useState<React.Key[]>([]);

  // ----- 派生数据：一级/二级分类视图 -----
  const l1Cats = useMemo(
    () => cats.filter(c => c.parentId === null).sort((a, b) => a.sort - b.sort),
    [cats],
  );
  const l2ByParent = useMemo(() => {
    const map = new Map<number, FinanceCategoryItem[]>();
    cats.filter(c => c.parentId !== null).forEach(c => {
      const list = map.get(c.parentId!) || [];
      list.push(c);
      map.set(c.parentId!, list);
    });
    map.forEach(list => list.sort((a, b) => a.sort - b.sort));
    return map;
  }, [cats]);

  // ----- 加载流水（趋势图与表格只统计所选日期范围内） -----
  const loadRecords = useCallback(async () => {
    setLoading(true);
    try {
      if (financeDemoMode) {
        const s = dateRange[0].format('YYYY-MM-DD');
        const e = dateRange[1].format('YYYY-MM-DD');
        setRecords(buildDemoRecords().filter(r => r.recordDate >= s && r.recordDate <= e));
        return;
      }
      const res = await financeApi.list({
        start_date: dateRange[0].format('YYYY-MM-DD'),
        end_date: dateRange[1].format('YYYY-MM-DD'),
      });
      setRecords(res.data.data || []);
    } catch {
      message.error('查询财务流水失败');
    } finally {
      setLoading(false);
    }
  }, [dateRange, financeDemoMode]);

  // ----- 加载分类（数据库，首访自动种子） -----
  const loadCategories = useCallback(async () => {
    if (financeDemoMode) {
      setCats(buildDemoCats());
      return;
    }
    try {
      const res = await financeCategoryApi.list();
      setCats(res.data.data || []);
    } catch {
      message.error('查询财务分类失败');
    }
  }, [financeDemoMode]);

  useEffect(() => {
    loadRecords();
  }, [loadRecords]);

  useEffect(() => {
    loadCategories();
  }, [loadCategories]);

  // ----- 加载模板 -----
  const loadTemplates = useCallback(async () => {
    if (financeDemoMode) {
      setTpls([]);
      return;
    }
    try {
      const res = await financeTemplateApi.list();
      setTpls(res.data.data || []);
    } catch {
      message.error('查询模板失败');
    }
  }, [financeDemoMode]);

  useEffect(() => {
    loadTemplates();
  }, [loadTemplates]);

  // ----- 加载收款人常用标签 -----
  const loadPayees = useCallback(async () => {
    if (financeDemoMode) {
      setPayeeTags(DEMO_PAYEE_TAGS.map((n, i) => ({ id: i + 1, name: n })));
      return;
    }
    try {
      const res = await financeApi.listPayeeTags();
      setPayeeTags(res.data.data || []);
    } catch {
      /* 静默失败，不影响主流程 */
    }
  }, [financeDemoMode]);

  useEffect(() => {
    loadPayees();
  }, [loadPayees]);

  // 日期范围变化：重置下钻与按天模式
  useEffect(() => {
    setDrillIdx(0);
    setDrillPath([]);
    setPerDayMode(false);
  }, [dateRange]);

  // ----- 汇总指标（所选日期范围） -----
  const summary = useMemo(() => {
    const income = records.filter(r => r.flowType === '收入').reduce((s, r) => s + Number(r.amount), 0);
    const expense = records.filter(r => r.flowType === '支出').reduce((s, r) => s + Number(r.amount), 0);
    return { income, expense, profit: income - expense, margin: income > 0 ? ((income - expense) / income * 100).toFixed(1) : '0.0' };
  }, [records]);

  // ----- 趋势图：按跨度匹配最粗下钻层级（≤7天按日；约40天 月→周→天；近一年 年→月→周→天） -----
  const spanDays = dateRange[1].diff(dateRange[0], 'day') + 1;
  const drillLevels = useMemo<TrendLevel[]>(() => {
    if (spanDays <= 7) return ['day'];
    if (spanDays <= 45) return ['month', 'week', 'day'];
    return ['year', 'month', 'week', 'day'];
  }, [spanDays]);

  // 当前下钻路径过滤后的流水（趋势图与支出构成饼图共用）
  const scopedRecords = useMemo(() => {
    let list = records;
    for (const p of drillPath) {
      if (p.level === 'year') list = list.filter(r => (r.recordDate || '').slice(0, 4) === p.key);
      else if (p.level === 'month') list = list.filter(r => (r.recordDate || '').slice(0, 7) === p.key);
      else if (p.level === 'week') list = list.filter(r => weekStartKey(r.recordDate || '') === p.key);
    }
    return list;
  }, [records, drillPath]);

  // 按当前层级聚合（生成完整桶序列，含无数据桶，保证横轴连续）
  const trendData = useMemo(() => {
    const level: TrendLevel = perDayMode ? 'day' : drillLevels[Math.min(drillIdx, drillLevels.length - 1)];
    let start = dateRange[0].startOf('day');
    let end = dateRange[1].startOf('day');
    for (const p of drillPath) {
      if (p.level === 'year') {
        const y = dayjs(`${p.key}-01-01`);
        if (y.isValid() && y.isAfter(start)) start = y.startOf('day');
        const ye = y.isValid() ? y.endOf('year').startOf('day') : end;
        if (ye.isBefore(end)) end = ye;
      } else if (p.level === 'month') {
        const m = dayjs(`${p.key}-01`);
        if (m.isValid() && m.isAfter(start)) start = m.startOf('day');
        const me = m.isValid() ? m.endOf('month').startOf('day') : end;
        if (me.isBefore(end)) end = me;
      } else if (p.level === 'week') {
        const w = dayjs(p.key);
        if (w.isValid() && w.isAfter(start)) start = w.startOf('day');
        const we = w.isValid() ? w.add(6, 'day') : end;
        if (we.isBefore(end)) end = we.startOf('day');
      }
    }
    if (end.isBefore(start)) return [];
    const keys: string[] = [];
    if (level === 'year') {
      for (let y = start.year(); y <= end.year(); y++) keys.push(String(y));
    } else if (level === 'month') {
      let cur = start.startOf('month');
      const last = end.startOf('month');
      let guard = 0;
      while ((cur.isBefore(last) || cur.isSame(last)) && guard < 600) {
        keys.push(cur.format('YYYY-MM'));
        cur = cur.add(1, 'month');
        guard += 1;
      }
    } else if (level === 'week') {
      let cur = start.subtract(start.day(), 'day');
      const last = end.subtract(end.day(), 'day');
      let guard = 0;
      while ((cur.isBefore(last) || cur.isSame(last)) && guard < 600) {
        keys.push(cur.format('YYYY-MM-DD'));
        cur = cur.add(7, 'day');
        guard += 1;
      }
    } else {
      let cur = start;
      let guard = 0;
      while ((cur.isBefore(end) || cur.isSame(end)) && guard < 600) {
        keys.push(cur.format('YYYY-MM-DD'));
        cur = cur.add(1, 'day');
        guard += 1;
      }
    }
    const map = new Map<string, { income: number; expense: number }>();
    scopedRecords.forEach((r) => {
      const k = bucketKeyOf(r.recordDate || '', level);
      if (!k) return;
      const cur = map.get(k) || { income: 0, expense: 0 };
      if (r.flowType === '收入') cur.income += Number(r.amount) || 0;
      else cur.expense += Number(r.amount) || 0;
      map.set(k, cur);
    });
    return keys.map((k) => {
      const v = map.get(k) || { income: 0, expense: 0 };
      return { key: k, label: bucketLabel(k, level), income: v.income, expense: v.expense, profit: v.income - v.expense };
    });
  }, [perDayMode, drillLevels, drillIdx, drillPath, dateRange, scopedRecords]);

  // 支出构成（按板块，环形图）：跟随趋势图当前下钻范围
  const pieData = useMemo(() => {
    const map = new Map<string, number>();
    scopedRecords.filter(r => r.flowType === '支出').forEach((r) => {
      const name = r.category || '未分类';
      map.set(name, (map.get(name) || 0) + Number(r.amount));
    });
    return Array.from(map.entries())
      .sort(([, a], [, b]) => b - a)
      .map(([name, value]) => ({ name, value }));
  }, [scopedRecords]);

  const curLevel: TrendLevel = perDayMode ? 'day' : drillLevels[Math.min(drillIdx, drillLevels.length - 1)];
  const canDrillNow = !perDayMode && drillIdx < drillLevels.length - 1;
  const trendScopeText = perDayMode
    ? `${dateRange[0].format('YYYY-MM-DD')} ~ ${dateRange[1].format('YYYY-MM-DD')}`
    : drillPath.map(p => p.key).join(' · ');
  const barSize = trendData.length > 40 ? 10 : 26; // 桶数多时收窄柱宽防挤压

  // 点击柱子下钻下一层（按天模式不可下钻）
  const handleBarClick = (data: { payload?: { key?: string } }) => {
    if (!canDrillNow) return;
    const key = data?.payload?.key;
    if (!key) return;
    setDrillPath(prev => [...prev, { level: drillLevels[drillIdx], key }]);
    setDrillIdx(prev => prev + 1);
  };

  const drillBack = () => {
    setDrillPath(prev => prev.slice(0, -1));
    setDrillIdx(prev => Math.max(0, prev - 1));
  };

  // ----- 底部数据板块筛选 -----
  // 流水归属过滤：新数据按 categoryId，旧数据回退 category 文本
  const belongsTo = useCallback((r: FinanceRecordItem, cat: FinanceCategoryItem) => {
    if (r.categoryId) return r.categoryId === cat.id;
    return r.category === cat.name;
  }, []);

  const sectionFiltered = useMemo(() => {
    if (sectionFilter.length === 0) return records;
    const selected = l1Cats.filter(c => sectionFilter.includes(c.id));
    return records.filter(r => selected.some(c => belongsTo(r, c)));
  }, [records, sectionFilter, l1Cats, belongsTo]);

  const tableRecords = useMemo(() => {
    if (flowFilter === 'all') return sectionFiltered;
    return sectionFiltered.filter(r => r.flowType === flowFilter);
  }, [sectionFiltered, flowFilter]);

  const pillIncome = useMemo(() => sectionFiltered.filter(r => r.flowType === '收入').reduce((s, r) => s + Number(r.amount), 0), [sectionFiltered]);
  const pillExpense = useMemo(() => sectionFiltered.filter(r => r.flowType === '支出').reduce((s, r) => s + Number(r.amount), 0), [sectionFiltered]);
  const tableIncome = useMemo(() => tableRecords.filter(r => r.flowType === '收入').reduce((s, r) => s + Number(r.amount), 0), [tableRecords]);
  const tableExpense = useMemo(() => tableRecords.filter(r => r.flowType === '支出').reduce((s, r) => s + Number(r.amount), 0), [tableRecords]);

  const singleSection = sectionFilter.length === 1 ? sectionFilter[0] : null;

  // 一级分类多选：全部选满时自动清空（回所有）
  const toggleSection = (id: number) => {
    setSectionFilter(prev => {
      const next = prev.includes(id) ? prev.filter(x => x !== id) : [...prev, id];
      if (l1Cats.length > 0 && next.length === l1Cats.length) return [];
      return next;
    });
  };

  // ----- 登记弹窗 -----
  const selectedCategoryId = Form.useWatch('category', form);
  const regFlowType = Form.useWatch('flow_type', form);
  const regStatusOptions = regFlowType === '收入' ? INCOME_STATUSES : EXPENSE_STATUSES;
  const payeeOptions = useMemo(() => payeeTags
    .filter(t => !payeeKw || t.name.toLowerCase().includes(payeeKw.toLowerCase()))
    .slice(0, 12)
    .map(t => ({ value: t.name })), [payeeTags, payeeKw]);

  const openRegister = (categoryId?: number) => {
    form.setFieldsValue({
      category: categoryId ?? l1Cats[0]?.id,
      sub_category: undefined,
      record_date: dayjs(),
      flow_type: '支出',
      status: '已支付',
      amount: undefined,
      payee: '',
      description: '',
    });
    setWantInvoice(false);
    setWantOther(false);
    setInvoiceFiles([]);
    setOtherFiles([]);
    setPayeeKw('');
    setRegisterOpen(true);
  };

  const submitRegister = async () => {
    try {
      const values = await form.validateFields();
      const descBase = (values.description || '').trim();
      const payee = (values.payee || '').trim();
      const desc = payee ? `${descBase ? `${descBase}，` : ''}收款人：${payee}` : descBase;
      setSubmitting(true);
      if (financeDemoMode) {
        // demo 演示：仅写本地内存，不落库、不上传附件
        const cat = cats.find(c => c.id === values.category);
        const sub = cats.find(c => c.id === values.sub_category);
        const rec: FinanceRecordItem = {
          id: Math.max(0, ...records.map(r => r.id)) + 1,
          category: cat?.name || '',
          categoryId: values.category ?? null,
          subCategoryId: values.sub_category ?? null,
          subCategoryName: sub?.name || '',
          flowType: values.flow_type,
          status: values.status,
          recordDate: values.record_date.format('YYYY-MM-DD'),
          amount: values.amount,
          description: desc,
          createdBy: (user as any)?.username || 'demo',
          createdAt: new Date().toISOString(),
        };
        setRecords(prev => [rec, ...prev]);
        message.success('登记成功（演示模式，仅本地保存）');
        setRegisterOpen(false);
        setInvoiceFiles([]);
        setOtherFiles([]);
        setWantInvoice(false);
        setWantOther(false);
        return;
      }
      const res = await financeApi.create({
        category_id: values.category,
        sub_category_id: values.sub_category || undefined,
        flow_type: values.flow_type,
        record_date: values.record_date.format('YYYY-MM-DD'),
        amount: values.amount,
        description: desc,
        status: values.status,
      });
      const newId = res.data.data?.id;
      const files = toFiles([...invoiceFiles, ...otherFiles]);
      if (newId && files.length > 0) {
        try {
          await financeApi.uploadAttachments(newId, files);
        } catch {
          message.warning('流水已登记，但附件上传失败，可在详情/编辑中重试');
        }
      }
      message.success('登记成功');
      setRegisterOpen(false);
      setInvoiceFiles([]);
      setOtherFiles([]);
      setWantInvoice(false);
      setWantOther(false);
      loadRecords();
    } catch (e: any) {
      if (e?.errorFields) return; // 表单校验错误
      message.error(e?.response?.data?.detail || '登记失败');
    } finally {
      setSubmitting(false);
    }
  };

  const savePayee = async () => {
    const name = payeeName.trim();
    if (!name) {
      message.warning('请输入收款人名称');
      return;
    }
    setPayeeSaving(true);
    try {
      if (financeDemoMode) {
        setPayeeTags(prev => [...prev, { id: Math.max(0, ...prev.map(t => t.id)) + 1, name }]);
        message.success(`已新增收款人「${name}」（演示模式，仅本地保存）`);
        setPayeeAddOpen(false);
        setPayeeName('');
        form.setFieldValue('payee', name);
        return;
      }
      await financeApi.addPayeeTag(name);
      message.success(`已新增收款人「${name}」`);
      setPayeeAddOpen(false);
      setPayeeName('');
      await loadPayees();
      form.setFieldValue('payee', name);
    } catch (e: any) {
      message.error(e?.response?.data?.detail || '新增收款人失败');
    } finally {
      setPayeeSaving(false);
    }
  };

  // ----- 详情 / 编辑 -----
  const loadAtts = useCallback(async (recordId: number) => {
    if (financeDemoMode) {
      setDetailAtts([]);
      return;
    }
    setAttLoading(true);
    try {
      const res = await financeApi.listAttachments(recordId);
      setDetailAtts(res.data.data || []);
    } catch {
      setDetailAtts([]);
    } finally {
      setAttLoading(false);
    }
  }, [financeDemoMode]);

  const openDetail = (r: FinanceRecordItem) => {
    setDetailRecord(r);
    loadAtts(r.id);
  };

  const deleteRecord = async (id: number) => {
    if (financeDemoMode) {
      setRecords(prev => prev.filter(r => r.id !== id));
      message.success('已删除（演示模式，仅本地生效）');
      return;
    }
    try {
      await financeApi.remove(id);
      message.success('已删除');
      loadRecords();
    } catch {
      message.error('删除失败');
    }
  };

  const handleStatusChanged = (id: number, status: string) => {
    setRecords(prev => prev.map(r => (r.id === id ? { ...r, status } : r)));
  };

  const removeAtt = async (attId: number) => {
    const rid = detailRecord?.id;
    if (!rid) return;
    if (financeDemoMode) {
      setDetailAtts(prev => prev.filter(a => a.id !== attId));
      message.success('附件已删除（演示模式）');
      return;
    }
    try {
      await financeApi.removeAttachment(attId);
      message.success('附件已删除');
      loadAtts(rid);
    } catch {
      message.error('删除附件失败');
    }
  };

  const editCategoryId = Form.useWatch('category', editForm);
  const editFlowType = Form.useWatch('flow_type', editForm);
  const editStatusOptions = editFlowType === '收入' ? INCOME_STATUSES : EXPENSE_STATUSES;

  const openEdit = () => {
    if (!detailRecord) return;
    editForm.setFieldsValue({
      record_date: dayjs(detailRecord.recordDate),
      category: detailRecord.categoryId ?? undefined,
      sub_category: detailRecord.subCategoryId ?? undefined,
      flow_type: detailRecord.flowType,
      amount: detailRecord.amount,
      description: detailRecord.description,
      status: detailRecord.status || undefined,
    });
    setEditStaged([]);
    setEditOpen(true);
  };

  const saveEdit = async () => {
    if (!detailRecord) return;
    try {
      const v = await editForm.validateFields();
      setEditSaving(true);
      if (financeDemoMode) {
        // demo 演示：仅改本地内存
        const cat = cats.find(c => c.id === v.category);
        const sub = cats.find(c => c.id === v.sub_category);
        const updated: FinanceRecordItem = {
          ...detailRecord,
          recordDate: v.record_date.format('YYYY-MM-DD'),
          amount: v.amount,
          flowType: v.flow_type,
          category: cat?.name || detailRecord.category,
          categoryId: v.category ?? null,
          subCategoryId: v.sub_category ?? null,
          subCategoryName: sub?.name || '',
          description: (v.description || '').trim(),
          status: v.status || detailRecord.status,
        };
        setRecords(prev => prev.map(r => (r.id === updated.id ? updated : r)));
        setDetailRecord(updated);
        setEditStaged([]);
        setEditOpen(false);
        message.success('已保存（演示模式，仅本地生效）');
        return;
      }
      const res = await financeApi.update(detailRecord.id, {
        record_date: v.record_date.format('YYYY-MM-DD'),
        amount: v.amount,
        flow_type: v.flow_type,
        category_id: v.category,
        sub_category_id: v.sub_category || null,
        description: (v.description || '').trim(),
        status: v.status || undefined,
      });
      const files = toFiles(editStaged);
      if (files.length > 0) {
        try {
          await financeApi.uploadAttachments(detailRecord.id, files);
        } catch {
          message.warning('已保存，但新增附件上传失败，可重试');
        }
      }
      message.success('已保存');
      if (res.data.data) setDetailRecord(res.data.data);
      setEditStaged([]);
      setEditOpen(false);
      loadRecords();
      loadAtts(detailRecord.id);
    } catch (e: any) {
      if (e?.errorFields) return;
      message.error(e?.response?.data?.detail || '保存失败');
    } finally {
      setEditSaving(false);
    }
  };

  // ----- 分类管理操作（走数据库接口） -----
  const reloadCats = () => loadCategories();

  const renameCategory = async (id: number, newName: string) => {
    const name = newName.trim();
    if (!name) {
      setEditingCat(null);
      setEditingL1(null);
      return;
    }
    try {
      if (financeDemoMode) {
        setCats(prev => prev.map(c => (c.id === id ? { ...c, name } : c)));
        message.success('已重命名（演示模式）');
        setEditingCat(null);
        setEditingL1(null);
        return;
      }
      await financeCategoryApi.update(id, { name });
      message.success('已重命名');
      reloadCats();
    } catch (e: any) {
      message.error(e?.response?.data?.detail || '重命名失败');
    } finally {
      setEditingCat(null);
      setEditingL1(null);
    }
  };

  const addSubCat = async () => {
    const name = newCatName.trim();
    if (activeCat === null || !name) return;
    try {
      if (financeDemoMode) {
        const newId = Math.max(0, ...cats.map(c => c.id)) + 1;
        const subItem: FinanceCategoryItem = { id: newId, parentId: activeCat, name, sort: 99, isSystem: false, remark: '', icon: '', color: '' };
        setCats(prev => [...prev, subItem]);
        message.success(`已添加「${name}」（演示模式）`);
        setNewCatName('');
        if (registerOpen) form.setFieldsValue({ sub_category: newId });
        return;
      }
      const res = await financeCategoryApi.create({ name, parent_id: activeCat });
      message.success(`已添加「${name}」`);
      setNewCatName('');
      reloadCats();
      // 若是从登记弹窗的下拉进入的，直接把新增的二级分类填入登记表单
      if (registerOpen && res.data.data?.id) {
        form.setFieldsValue({ sub_category: res.data.data.id });
      }
    } catch (e: any) {
      message.error(e?.response?.data?.detail || '添加失败');
    }
  };

  const deleteSubCat = async (id: number) => {
    try {
      if (financeDemoMode) {
        setCats(prev => prev.filter(c => c.id !== id));
        message.success('已删除（演示模式）');
        return;
      }
      await financeCategoryApi.remove(id);
      message.success('已删除');
      reloadCats();
    } catch (e: any) {
      message.error(e?.response?.data?.detail || '删除失败');
    }
  };

  const activeCatItem = l1Cats.find(c => c.id === activeCat);

  // ----- 模板管理操作 -----
  const openTplModal = () => {
    setTplEditing(null);
    setTplName('');
    setTplCatId(null);
    setTplSubIds([]);
    setTplFormOpen(false);
    setTplOpen(true);
  };

  const openTplEdit = (t: FinanceTemplateItem) => {
    setTplEditing(t);
    setTplName(t.name);
    setTplCatId(t.categoryId);
    setTplSubIds(t.items.map(i => i.subCategoryId));
    setTplFormOpen(true);
  };

  const saveTpl = async () => {
    if (!tplName.trim()) {
      message.warning('请输入模板名称');
      return;
    }
    if (!tplCatId) {
      message.warning('请选择所属板块');
      return;
    }
    if (tplSubIds.length === 0) {
      message.warning('请至少选择一个二级分类');
      return;
    }
    setTplSaving(true);
      try {
        if (financeDemoMode) {
          // demo 演示：模板仅本地内存（模板接口保留但 demo 不落库）
          const subs = tplSubIds.map(sid => ({ subCategoryId: sid, subName: cats.find(c => c.id === sid)?.name || '' }));
          if (tplEditing) {
            setTpls(prev => prev.map(t => (t.id === tplEditing.id ? { ...t, name: tplName.trim(), items: subs } : t)));
            message.success('模板已更新（演示模式）');
          } else {
            setTpls(prev => [...prev, { id: Math.max(0, ...prev.map(t => t.id)) + 1, name: tplName.trim(), categoryId: tplCatId, items: subs }]);
            message.success('模板已创建（演示模式）');
          }
          setTplOpen(false);
          return;
        }
        if (tplEditing) {
        await financeTemplateApi.update(tplEditing.id, { name: tplName.trim(), sub_category_ids: tplSubIds });
        message.success('模板已更新');
      } else {
        await financeTemplateApi.create({ name: tplName.trim(), category_id: tplCatId, sub_category_ids: tplSubIds });
        message.success('模板已创建');
      }
      setTplOpen(false);
      loadTemplates();
    } catch (e: any) {
      message.error(e?.response?.data?.detail || '保存失败');
    } finally {
      setTplSaving(false);
    }
  };

  const deleteTpl = async (id: number) => {
    if (financeDemoMode) {
      setTpls(prev => prev.filter(t => t.id !== id));
      message.success('模板已删除（演示模式）');
      return;
    }
    try {
      await financeTemplateApi.remove(id);
      message.success('模板已删除');
      loadTemplates();
    } catch (e: any) {
      message.error(e?.response?.data?.detail || '删除失败');
    }
  };

  // ----- 自定义公式管理（演示数据，未接后端） -----
  const openFmlModal = () => {
    setFmlEditing(null);
    setFmlName('');
    setFmlCatId(null);
    setFmlFields([]);
    setFmlExpr('');
    setFmlFormOpen(false);
    setFmlOpen(true);
  };

  const openFmlEdit = (f: FinanceFormulaDemo) => {
    setFmlEditing(f);
    setFmlName(f.name);
    setFmlCatId(f.categoryId);
    setFmlFields([...f.fields]);
    setFmlExpr(f.expression);
    setFmlFormOpen(true);
  };

  const addFmlField = () => {
    const name = fmlNewField.trim();
    if (!name) return;
    if (fmlFields.includes(name)) {
      message.warning('该字段已存在');
      return;
    }
    setFmlFields(prev => [...prev, name]);
    setFmlNewField('');
  };

  const saveFml = () => {
    const name = fmlName.trim();
    if (!name) {
      message.warning('请输入公式名称');
      return;
    }
    const fields = fmlFields.map(f => f.trim()).filter(Boolean);
    if (fields.length === 0) {
      message.warning('请至少添加一个自定义字段');
      return;
    }
    const expr = fmlExpr.trim();
    if (!expr) {
      message.warning('请输入计算表达式');
      return;
    }
    // 校验表达式：只能包含字段名与数字/运算符
    let rest = expr;
    for (const f of [...fields].sort((a, b) => b.length - a.length)) {
      rest = rest.split(f).join('');
    }
    if (/[^0-9+\-*/().\s]/.test(rest.replace(/\s/g, ''))) {
      message.warning('表达式包含未定义的字段或非法字符（支持 + - * / ( ) 和数字）');
      return;
    }
    // 用全 1 试算，确保表达式可计算
    const trial: Record<string, number | undefined> = {};
    fields.forEach(f => { trial[f] = 1; });
    const trialResult = evalFormula({ id: 0, name, categoryId: null, fields, expression: expr }, trial);
    if (trialResult === null) {
      message.warning('表达式无法计算，请检查书写');
      return;
    }
    if (fmlEditing) {
      setFormulas(prev => prev.map(f => (f.id === fmlEditing.id ? { ...f, name, categoryId: fmlCatId, fields, expression: expr } : f)));
      message.success('公式已更新');
    } else {
      const newId = Math.max(0, ...formulas.map(f => f.id)) + 1;
      setFormulas(prev => [...prev, { id: newId, name, categoryId: fmlCatId, fields, expression: expr }]);
      message.success('公式已创建');
    }
    setFmlOpen(false);
    setFmlFormOpen(false);
  };

  const deleteFml = (id: number) => {
    setFormulas(prev => prev.filter(f => f.id !== id));
    message.success('公式已删除');
  };

  // ----- 二级分类排序（上移/下移） -----
  const moveSubCat = (cat: FinanceCategoryItem, dir: -1 | 1) => {
    if (cat.parentId === null) return;
    const siblings = (l2ByParent.get(cat.parentId) || []).slice();
    const idx = siblings.findIndex(c => c.id === cat.id);
    const target = idx + dir;
    if (idx < 0 || target < 0 || target >= siblings.length) return;
    siblings.splice(target, 0, siblings.splice(idx, 1)[0]);
    const newIds = siblings.map(c => c.id);
    // 乐观更新：本地先重排 sort 再同步后端
    const sortMap = new Map(newIds.map((id, i) => [id, i]));
    setCats(prev => prev.map(c => (sortMap.has(c.id) ? { ...c, sort: sortMap.get(c.id)! } : c)));
    if (financeDemoMode) return; // demo 演示：排序仅本地生效
    financeCategoryApi.reorder(newIds).catch(() => {
      message.error('保存排序失败，已恢复');
      loadCategories();
    });
  };

  // ============================================================
  // 工资明细（演示态）
  // ============================================================

  // 月份筛选选项（跟随数据各月，联动表格与合计行）
  const payrollMonthOptions = useMemo(() => Array.from(new Set(payrolls.map(p => p.month))).sort(), [payrolls]);
  const filteredPayrolls = useMemo(
    () => (payrollMonthFilter === 'all' ? payrolls : payrolls.filter(p => p.month === payrollMonthFilter)),
    [payrolls, payrollMonthFilter],
  );

  const changePayrollStatus = (id: number, status: PayrollStatus) => {
    setPayrolls(prev => prev.map(p => (p.id === id ? { ...p, status } : p)));
  };

  // ----- 登记工资（多人批量）/ 编辑（表格预填 1 行，只更新该条） -----
  // 新增行时若员工有固定值档案，自动带入底薪/社保/公积金模板值
  const addPayrollRow = (name: string, dept: string) => {
    const n = name.trim();
    if (!n) return;
    setPayrollRows(prev => {
      if (prev.some(r => r.name === n)) return prev; // 已存在行去重跳过
      const f = fixedList.find(x => x.name === n);
      return [...prev, {
        key: `row-${Date.now()}-${Math.random().toString(36).slice(2, 7)}`,
        name: n,
        dept: dept || f?.dept || mockStaffByName.get(n)?.dept || '',
        base: f?.base,
        socialCompany: f?.socialCompany,
        socialPersonal: f?.socialPersonal,
        fundCompany: f?.fundCompany,
        fundPersonal: f?.fundPersonal,
      }];
    });
  };

  const updatePayrollRow = (idx: number, field: PayrollField, v: number | undefined) => {
    setPayrollRows(prev => prev.map((r, i) => (i === idx ? setRowField(r, field, v) : r)));
  };

  // 登记工资胶囊：角色表按名称去重（同名多 code 归并，保留首个出现顺序），并汇总该名称下所有角色 id
  const payrollRolePills = useMemo(() => {
    const map = new Map<string, { name: string; ids: number[]; order: number }>();
    payrollRoles.forEach((r, i) => {
      const g = map.get(r.name);
      if (g) g.ids.push(r.id);
      else map.set(r.name, { name: r.name, ids: [r.id], order: i });
    });
    return Array.from(map.values()).sort((a, b) => a.order - b.order);
  }, [payrollRoles]);

  // 胶囊选中切换：选中=一键加人+高亮；再点取消=移除该胶囊加入的行
  // __all__=全部员工：员工范围=固定值档案（常登记员工）；临时工走「添加员工」手动输入
  const togglePayrollRole = (key: string) => {
    if (payrollSelRoleKeys.includes(key)) {
      const names = key === '__all__'
        ? fixedList.map(f => f.name)
        : usersList
          .filter(u => u.role_id !== undefined && (payrollRolePills.find(r => r.name === key)?.ids.includes(u.role_id) || false))
          .map(u => u.nickname || u.username);
      setPayrollRows(prev => prev.filter(row => !names.includes(row.name)));
      setPayrollSelRoleKeys(prev => prev.filter(k => k !== key));
      return;
    }
    if (key === '__all__') {
      fixedList.forEach(f => addPayrollRow(f.name, f.dept || ''));
    } else {
      usersList
        .filter(u => u.role_id !== undefined && (payrollRolePills.find(r => r.name === key)?.ids.includes(u.role_id) || false))
        .forEach(u => addPayrollRow(u.nickname || u.username, key));
    }
    setPayrollSelRoleKeys(prev => [...prev, key]);
  };

  const openPayrollRegister = (edit?: PayrollRecord) => {
    if (edit) {
      setPayrollEditing(edit);
      setPayrollMonth(dayjs(`${edit.month}-01`));
      setPayrollStatus(edit.status);
      setPayrollRows([{
        key: `edit-${edit.id}`,
        name: edit.name,
        dept: edit.dept,
        base: edit.base,
        commission: edit.commission,
        socialCompany: edit.socialCompany,
        socialPersonal: edit.socialPersonal,
        fundCompany: edit.fundCompany,
        fundPersonal: edit.fundPersonal,
        attendance: edit.attendance,
        other: edit.other,
      }]);
    } else {
      setPayrollEditing(null);
      setPayrollMonth(dayjs().subtract(1, 'month'));
      setPayrollStatus('已发放');
      setPayrollRows([]);
    }
    setFillField('base');
    setFillValue(undefined);
    setPayrollSelRoleKeys([]);
    setPayrollSelRows([]);
    setRowsEditing(false);
    // 拉取角色表（胶囊选项）+ 用户列表（按角色一键加人），已缓存则跳过
    if (financeDemoMode) {
      // demo 演示：不读真实角色/用户表，用演示员工按部门生成胶囊
      if (payrollRoles.length === 0) {
        const depts = Array.from(new Set(PAYROLL_STAFF.map(s => s.dept)));
        setPayrollRoles(depts.map((d, i) => ({ id: i + 1, name: d })) as unknown as PayrollRoleItem[]);
        setUsersList(PAYROLL_STAFF.map((s, i) => ({ id: 100 + i, nickname: s.name, role_id: depts.indexOf(s.dept) + 1 })) as unknown as PayrollUserItem[]);
      }
      setPayrollOpen(true);
      return;
    }
    if (payrollRoles.length === 0) {
      permissionsApi.getRoles()
        .then(res => { if (res.data?.success) setPayrollRoles((res.data.data || []) as PayrollRoleItem[]); })
        .catch(() => { message.warning('角色列表加载失败，胶囊选项暂不可用'); });
    }
    if (usersList.length === 0) {
      departmentsApi.getAllUsers()
        .then(res => { if (res.data?.success) setUsersList((res.data.data || []) as PayrollUserItem[]); })
        .catch(() => {});
    }
    setPayrollOpen(true);
  };

  const savePayrollRegister = () => {
    const valid = payrollRows.filter(r => r.name.trim());
    if (valid.length === 0) {
      message.warning('请至少添加一名员工并填写姓名');
      return;
    }
    const names = valid.map(r => r.name.trim());
    const dup = names.find((n, i) => names.indexOf(n) !== i);
    if (dup) {
      message.error(`姓名重复：${dup}，请修改后再保存`);
      return;
    }
    const monthStr = payrollMonth.format('YYYY-MM');
    if (payrollEditing) {
      const r = valid[0];
      setPayrolls(prev => prev.map(p => (p.id === payrollEditing.id ? {
        ...p,
        month: monthStr,
        name: r.name.trim(),
        dept: payrollEditing.dept || r.dept || '—',
        base: r.base || 0,
        commission: r.commission || 0,
        socialCompany: r.socialCompany || 0,
        socialPersonal: r.socialPersonal || 0,
        fundCompany: r.fundCompany || 0,
        fundPersonal: r.fundPersonal || 0,
        attendance: r.attendance || 0,
        other: r.other || 0,
        status: payrollStatus,
      } : p)));
      message.success('工资记录已更新');
    } else {
      const base = Date.now();
      const newOnes: PayrollRecord[] = valid.map((r, i) => ({
        id: base + i,
        month: monthStr,
        name: r.name.trim(),
        dept: r.dept || mockStaffByName.get(r.name.trim())?.dept || '—',
        base: r.base || 0,
        commission: r.commission || 0,
        socialCompany: r.socialCompany || 0,
        socialPersonal: r.socialPersonal || 0,
        fundCompany: r.fundCompany || 0,
        fundPersonal: r.fundPersonal || 0,
        attendance: r.attendance || 0,
        other: r.other || 0,
        status: payrollStatus,
      }));
      setPayrolls(prev => [...prev, ...newOnes]);
      message.success(`已登记 ${newOnes.length} 条工资记录（${monthStr}）`);
    }
    setPayrollOpen(false);
    setPayrollRows([]);
    setPayrollEditing(null);
    setPayrollSelRows([]);
    setRowsEditing(false);
  };

  // ----- 批量行快捷填充（有勾选行时仅作用于勾选行） -----
  const fillColumn = () => {
    if (fillValue === undefined) {
      message.warning('请先输入填充数值');
      return;
    }
    if (payrollRows.length === 0) {
      message.warning('请先添加员工行');
      return;
    }
    const n = payrollSelRows.length > 0 ? payrollSelRows.length : payrollRows.length;
    setPayrollRows(prev => prev.map(r => (payrollSelRows.length === 0 || payrollSelRows.includes(r.key) ? setRowField(r, fillField, fillValue) : r)));
    message.success(`已把「${PRESET_FIELD_META[fillField].label}」填入 ${n} 行`);
  };

  // 编辑模式保存：退出编辑态
  const saveRowEdits = () => {
    setRowsEditing(false);
    message.success(`已保存 ${payrollSelRows.length} 行修改`);
  };

  // ----- 常用数值管理 -----
  const persistPresets = (list: PayrollPreset[]) => {
    setPresets(list);
    savePresets(list);
  };

  const addPreset = () => {
    const name = presetName.trim();
    if (!name) {
      message.warning('请输入名称');
      return;
    }
    if (presetValue === undefined) {
      message.warning('请输入数值');
      return;
    }
    if (presets.length >= 30) {
      message.warning('常用数值最多 30 条，请先删除部分');
      return;
    }
    persistPresets([...presets, { id: Date.now(), name, field: presetField, value: presetValue }]);
    setPresetName('');
    setPresetValue(undefined);
    message.success('已添加常用数值');
  };

  const removePreset = (id: number) => {
    persistPresets(presets.filter(p => p.id !== id));
    setPresetSelKeys(keys => keys.filter(k => k !== id));
    message.success('已删除');
  };

  // 按字段分组（PAYROLL_FIELDS 顺序），应用字段筛选
  const presetGroups = useMemo(() => {
    const visible = presetFilter ? presets.filter(p => p.field === presetFilter) : presets;
    return PAYROLL_FIELDS
      .map(f => ({ field: f, items: visible.filter(p => p.field === f) }))
      .filter(g => g.items.length > 0);
  }, [presets, presetFilter]);

  // 拖拽排序：把拖动条目移动到目标条目的位置
  const reorderPreset = (srcId: number, dstId: number) => {
    if (srcId === dstId) return;
    const from = presets.findIndex(p => p.id === srcId);
    const to = presets.findIndex(p => p.id === dstId);
    if (from < 0 || to < 0) return;
    const next = [...presets];
    const [moved] = next.splice(from, 1);
    next.splice(to, 0, moved);
    persistPresets(next);
  };

  // 批量删除勾选的常用数值
  const removePresetsBatch = () => {
    const n = presetSelKeys.length;
    persistPresets(presets.filter(p => !presetSelKeys.includes(p.id)));
    setPresetSelKeys([]);
    message.success(`已删除 ${n} 条常用数值`);
  };

  // 批量修改勾选项（按开关生效：字段 / 数值）
  const applyBatchPreset = () => {
    if (!batchFieldOn && !batchValueOn) {
      message.warning('请先勾选要修改的内容（字段或数值）');
      return;
    }
    if (batchValueOn && batchPresetValue === undefined) {
      message.warning('请输入批量数值');
      return;
    }
    persistPresets(presets.map(p => (presetSelKeys.includes(p.id) ? {
      ...p,
      field: batchFieldOn ? batchPresetField : p.field,
      value: batchValueOn && batchPresetValue !== undefined ? batchPresetValue : p.value,
    } : p)));
    message.success(`已修改 ${presetSelKeys.length} 条常用数值`);
  };

  // 列头常用数值下拉（仅该字段有模板时显示蓝色虚线样式）
  const presetMenuFor = (field: PayrollField) => ({
    items: [
      ...presets.filter(p => p.field === field).map(p => ({
        key: String(p.id),
        label: (
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 16, minWidth: 150 }}>
            <span>{p.name}</span>
            <span style={{ fontFamily: 'Consolas, Menlo, monospace' }}>¥ {p.value.toFixed(2)}</span>
          </div>
        ),
      })),
      { type: 'divider' as const },
      { key: '__manage', label: '管理常用数值…' },
    ],
    onClick: ({ key }: { key: string }) => {
      if (key === '__manage') {
        setPresetFilter('');
        setPresetSelKeys([]);
        setBatchFieldOn(false);
        setBatchValueOn(false);
        setPresetOpen(true);
        return;
      }
      const p = presets.find(x => String(x.id) === key);
      if (p) setPayrollRows(prev => prev.map(r => setRowField(r, field, p.value)));
    },
  });

  const renderFieldHeader = (field: PayrollField) => {
    const meta = PRESET_FIELD_META[field];
    const hasPreset = presets.some(p => p.field === field);
    if (!hasPreset) {
      return <span style={{ color: 'rgba(0, 0, 0, 0.45)' }}>{meta.label}</span>;
    }
    return (
      <Dropdown
        menu={presetMenuFor(field)}
        trigger={['click']}
        getPopupContainer={(node) => node.parentNode as HTMLElement}
        overlayStyle={{ borderRadius: 10, minWidth: 190, boxShadow: '0 3px 12px rgba(0, 0, 0, 0.15)' }}
      >
        <span style={{ color: '#1890ff', borderBottom: '1px dashed #1890ff', cursor: 'pointer', display: 'inline-flex', alignItems: 'center', gap: 2 }}>
          {meta.label}
          <ChevronDown size={12} />
        </span>
      </Dropdown>
    );
  };

  // ----- 员工固定值档案 -----
  // demo 模式：初始数据用演示员工档案，不读 localStorage（避免混入真实账号存过的档案）
  const persistFixed = (list: EmpFixedVal[]) => {
    setFixedList(list);
    if (!financeDemoMode) saveFixedVals(list);
  };

  // 筛选后的档案（姓名 + 部门；一键通改作用于筛选结果，勾选了员工时优先作用于勾选）
  const fixedFiltered = useMemo(() => {
    const kw = fixedSearch.trim();
    const dep = fixedDeptFilter.trim();
    return fixedList.filter(f =>
      (!kw || f.name.includes(kw)) && (!dep || (f.dept || '') === dep),
    );
  }, [fixedList, fixedSearch, fixedDeptFilter]);
  const uniTargets = useMemo(
    () => (fixedSelKeys.length > 0 ? fixedFiltered.filter(f => fixedSelKeys.includes(f.id)) : fixedFiltered),
    [fixedFiltered, fixedSelKeys],
  );
  const fixedDeptOptions = useMemo(
    () => Array.from(new Set(fixedList.map(f => f.dept || '').filter(Boolean))),
    [fixedList],
  );

  const resetFixedForm = () => {
    setFixedEditingId(null);
    setFixedName('');
    setFixedDept('');
    setFixedBase(undefined);
    setFixedSocialC(undefined);
    setFixedSocialP(undefined);
    setFixedFundC(undefined);
    setFixedFundP(undefined);
  };

  const editFixed = (f: EmpFixedVal) => {
    setFixedEditingId(f.id);
    setFixedName(f.name);
    setFixedDept(f.dept || '');
    setFixedBase(f.base);
    setFixedSocialC(f.socialCompany);
    setFixedSocialP(f.socialPersonal);
    setFixedFundC(f.fundCompany);
    setFixedFundP(f.fundPersonal);
    setFixedFormOpen(true);
  };

  const saveFixed = () => {
    const name = fixedName.trim();
    if (!name) {
      message.warning('请输入员工姓名');
      return;
    }
    if (fixedEditingId !== null) {
      persistFixed(fixedList.map(f => (f.id === fixedEditingId ? {
        ...f,
        name,
        dept: fixedDept.trim() || undefined,
        base: fixedBase,
        socialCompany: fixedSocialC,
        socialPersonal: fixedSocialP,
        fundCompany: fixedFundC,
        fundPersonal: fixedFundP,
      } : f)));
      message.success('档案已更新');
    } else {
      if (fixedList.some(f => f.name === name)) {
        message.warning('该员工档案已存在');
        return;
      }
      persistFixed([...fixedList, {
        id: Date.now(),
        name,
        dept: fixedDept.trim() || undefined,
        base: fixedBase,
        socialCompany: fixedSocialC,
        socialPersonal: fixedSocialP,
        fundCompany: fixedFundC,
        fundPersonal: fixedFundP,
      }]);
      message.success('已新增员工档案');
    }
    resetFixedForm();
    setFixedFormOpen(false);
  };

  const removeFixed = (id: number) => {
    persistFixed(fixedList.filter(f => f.id !== id));
    if (fixedEditingId === id) resetFixedForm();
    message.success('已删除档案');
  };

  // 一键通改作用于勾选（优先）或筛选结果
  const applyUniform = () => {
    if (uniValue === undefined) {
      message.warning('请输入数值');
      return;
    }
    if (uniTargets.length === 0) {
      message.warning('没有符合条件的档案（请调整筛选或勾选）');
      return;
    }
    persistFixed(fixedList.map(f => (uniTargets.some(x => x.id === f.id) ? setFixedField(f, uniField, uniValue) : f)));
    message.success(`已为 ${uniTargets.length} 人统一设置「${PRESET_FIELD_META[uniField].label}」`);
  };

  const applyAddValue = () => {
    if (uniValue === undefined) {
      message.warning('请输入加值数值（可为负）');
      return;
    }
    if (uniTargets.length === 0) {
      message.warning('没有符合条件的档案（请调整筛选或勾选）');
      return;
    }
    persistFixed(fixedList.map(f => (uniTargets.some(x => x.id === f.id) ? setFixedField(f, uniField, Math.max(0, (f[uniField] || 0) + uniValue)) : f)));
    message.success(`「${PRESET_FIELD_META[uniField].label}」加值已对 ${uniTargets.length} 人生效`);
  };

  // ----- 从用户列表添加空白档案 -----
  const openUsersModal = async () => {
    setUsersOpen(true);
    setUsersSelected([]);
    if (financeDemoMode) {
      // demo 演示：不读真实用户/角色表，用演示员工
      if (payrollRoles.length === 0) {
        const depts = Array.from(new Set(PAYROLL_STAFF.map(s => s.dept)));
        setPayrollRoles(depts.map((d, i) => ({ id: i + 1, name: d })) as unknown as PayrollRoleItem[]);
        setUsersList(PAYROLL_STAFF.map((s, i) => ({ id: 100 + i, nickname: s.name, role_id: depts.indexOf(s.dept) + 1 })) as unknown as PayrollUserItem[]);
      }
      return;
    }
    // 角色表用于把用户的角色名写进档案部门，未加载则补拉
    if (payrollRoles.length === 0) {
      permissionsApi.getRoles()
        .then(res => { if (res.data?.success) setPayrollRoles((res.data.data || []) as PayrollRoleItem[]); })
        .catch(() => {});
    }
    if (usersList.length === 0) {
      setUsersLoading(true);
      try {
        const res = await departmentsApi.getAllUsers();
        setUsersList((res.data?.data || []) as PayrollUserItem[]);
      } catch {
        message.error('加载用户列表失败');
      } finally {
        setUsersLoading(false);
      }
    }
  };

  const addUsersAsFixed = () => {
    const chosen = usersList.filter(u => usersSelected.includes(u.id));
    if (chosen.length === 0) {
      message.warning('请先勾选用户');
      return;
    }
    const base = Date.now();
    // 部门取用户角色名（角色表 id→name），无角色则留空
    const roleNameOf = (roleId?: number) => (roleId !== undefined ? payrollRoles.find(r => r.id === roleId)?.name || '' : '');
    persistFixed([...fixedList, ...chosen.map((u, i) => ({ id: base + i, name: u.nickname || u.username, dept: roleNameOf(u.role_id) }))]);
    message.success(`已添加 ${chosen.length} 条档案（部门=角色，金额为空可编辑补全）`);
    setUsersOpen(false);
    setUsersSelected([]);
  };

  return (
    <div style={{ padding: 24, height: '100%', overflowY: 'auto' }}>
      {/* 页头：快捷日期 + 范围选择 + 刷新 + 登记入口 */}
      <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: 16, flexWrap: 'wrap', gap: 12 }}>
        <Space size={10}>
          <Wallet size={22} color="#1890ff" />
          <Text type="secondary">收支总览与各板块明细，数据来自「登记流水」录入</Text>
        </Space>
        <Space wrap>
          {QUICK_RANGES.map(q => (
            <Button key={q.label} size="small" onClick={() => setDateRange(q.range())}>
              {q.label}
            </Button>
          ))}
          <RangePicker
            value={dateRange}
            onChange={(v) => v && v[0] && v[1] && setDateRange([v[0], v[1]])}
            allowClear={false}
          />
          <Button icon={<RefreshCw size={14} />} onClick={() => { loadRecords(); reloadCats(); }}>刷新</Button>
          <Button type="primary" icon={<PlusOutlined />} onClick={() => openRegister()}>登记流水</Button>
        </Space>
      </div>

      {/* 顶部汇总指标卡 */}
      <Row gutter={[16, 16]}>
        <Col xs={24} sm={12} lg={6}>
          <Card>
            <Statistic
              title={<Space size={6}><TrendingUp size={14} color="#389e0d" />收入合计</Space>}
              value={summary.income}
              precision={2}
              valueStyle={{ color: '#389e0d' }}
            />
          </Card>
        </Col>
        <Col xs={24} sm={12} lg={6}>
          <Card>
            <Statistic
              title={<Space size={6}><TrendingDown size={14} color="#cf1322" />支出合计</Space>}
              value={summary.expense}
              precision={2}
              valueStyle={{ color: '#cf1322' }}
            />
          </Card>
        </Col>
        <Col xs={24} sm={12} lg={6}>
          <Card>
            <Statistic
              title={<Space size={6}><Scale size={14} color="#1890ff" />净额（收入-支出）</Space>}
              value={summary.profit}
              precision={2}
              valueStyle={{ color: '#1890ff' }}
            />
          </Card>
        </Col>
        <Col xs={24} sm={12} lg={6}>
          <Card>
            <Statistic title="净利率" value={summary.margin} suffix="%" valueStyle={{ color: '#722ed1' }} />
          </Card>
        </Col>
      </Row>

      {/* 收支可视化图表：趋势（可下钻/按天） + 支出构成（环形，联动当前下钻范围） */}
      <Row gutter={[16, 16]} style={{ marginTop: 16 }}>
        <Col xs={24} lg={16}>
          <Card
            title={
              <Space size={8} wrap>
                <span>收入 / 支出 / 净额趋势</span>
                <Tag color="blue" style={{ marginInlineEnd: 0 }}>
                  {perDayMode ? `按天 · ${trendScopeText}` : `按${LEVEL_NAMES[curLevel]}聚合${trendScopeText ? ` · ${trendScopeText}` : ''}`}
                </Tag>
              </Space>
            }
            extra={
              <Space size={8}>
                {!perDayMode && drillIdx > 0 && (
                  <Button size="small" icon={<ArrowLeft size={13} />} onClick={drillBack}>
                    返回上一级
                  </Button>
                )}
                <Button size="small" type={perDayMode ? 'primary' : 'default'} onClick={() => setPerDayMode(v => !v)}>
                  按天
                </Button>
              </Space>
            }
          >
            {trendData.length === 0 ? (
              <Empty description="暂无数据，请先在各板块登记流水" style={{ padding: '60px 0' }} />
            ) : (
              <ResponsiveContainer width="100%" height={320}>
                <ComposedChart data={trendData} margin={{ top: 8, right: 8, left: 0, bottom: 0 }}>
                  <defs>
                    <linearGradient id="gradIncome" x1="0" y1="0" x2="0" y2="1">
                      <stop offset="0%" stopColor="#95de64" />
                      <stop offset="100%" stopColor="#389e0d" />
                    </linearGradient>
                    <linearGradient id="gradExpense" x1="0" y1="0" x2="0" y2="1">
                      <stop offset="0%" stopColor="#ff9c6e" />
                      <stop offset="100%" stopColor="#cf1322" />
                    </linearGradient>
                  </defs>
                  <CartesianGrid strokeDasharray="3 3" stroke="#f0f0f0" />
                  <XAxis dataKey="label" fontSize={11} />
                  <YAxis fontSize={11} />
                  <RechartsTooltip
                    formatter={(v: any) => Number(v).toLocaleString('zh-CN', { minimumFractionDigits: 2 })}
                  />
                  <Legend />
                  <Bar
                    dataKey="income"
                    name="收入"
                    fill="url(#gradIncome)"
                    radius={[4, 4, 0, 0]}
                    barSize={barSize}
                    onClick={handleBarClick}
                    cursor={canDrillNow ? 'pointer' : 'default'}
                  />
                  <Bar
                    dataKey="expense"
                    name="支出"
                    fill="url(#gradExpense)"
                    radius={[4, 4, 0, 0]}
                    barSize={barSize}
                    onClick={handleBarClick}
                    cursor={canDrillNow ? 'pointer' : 'default'}
                  />
                  <Line type="monotone" dataKey="profit" name="净额" stroke="#1890ff" strokeWidth={2} dot={false} />
                </ComposedChart>
              </ResponsiveContainer>
            )}
          </Card>
        </Col>
        <Col xs={24} lg={8}>
          <Card title="支出构成（按板块 · 跟随趋势图范围）">
            {pieData.length === 0 ? (
              <Empty description="暂无支出数据" style={{ padding: '60px 0' }} />
            ) : (
              <ResponsiveContainer width="100%" height={320}>
                <PieChart>
                  <Pie
                    data={pieData}
                    dataKey="value"
                    nameKey="name"
                    cx="50%"
                    cy="45%"
                    innerRadius={55}
                    outerRadius={85}
                    paddingAngle={2}
                    label={({ percent }: any) => `${((percent || 0) * 100).toFixed(0)}%`}
                    labelLine={false}
                  >
                    {pieData.map((entry, index) => (
                      <Cell key={entry.name} fill={PIE_COLORS[index % PIE_COLORS.length]} />
                    ))}
                  </Pie>
                  <RechartsTooltip formatter={(v: any) => Number(v).toLocaleString('zh-CN', { minimumFractionDigits: 2 })} />
                  <Legend wrapperStyle={{ fontSize: 12 }} />
                </PieChart>
              </ResponsiveContainer>
            )}
          </Card>
        </Col>
      </Row>

      {/* 底部数据板块：筛选区 + 固定高度明细表格 */}
      <Card
        style={{ marginTop: 16 }}
        title={
          <Space size={8} wrap>
            <span style={{ fontWeight: 600 }}>收支明细</span>
            {singleSection !== null && (
              <Text type="secondary">{l1Cats.find(c => c.id === singleSection)?.name || ''}</Text>
            )}
            <Tag color="green">收入 {fmt2(tableIncome)}</Tag>
            <Tag color="red">支出 {fmt2(tableExpense)}</Tag>
          </Space>
        }
      >
        {/* 第一行：收支类型胶囊筛选 + 管理按钮 */}
        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 10, marginBottom: 10 }}>
          <Space size={8} wrap>
            <span style={pillStyle(flowFilter === 'all')} onClick={() => setFlowFilter('all')}>所有</span>
            <span style={pillStyle(flowFilter === '收入')} onClick={() => setFlowFilter(flowFilter === '收入' ? 'all' : '收入')}>
              收入
              <Tag color="green" style={{ marginInlineEnd: 0 }}>{fmt2(pillIncome)}</Tag>
            </span>
            <span style={pillStyle(flowFilter === '支出')} onClick={() => setFlowFilter(flowFilter === '支出' ? 'all' : '支出')}>
              支出
              <Tag color="red" style={{ marginInlineEnd: 0 }}>{fmt2(pillExpense)}</Tag>
            </span>
          </Space>
          <Space size={8} wrap>
            <Button
              icon={<FolderTree size={14} />}
              onClick={() => {
                setActiveCat(null);
                setEditingCat(null);
                setEditingL1(null);
                setNewCatName('');
                setCatOpen(true);
              }}
            >
              分类管理
            </Button>
            <Button icon={<ListChecks size={14} />} onClick={openTplModal}>
              模板管理
            </Button>
            <Button icon={<Calculator size={14} />} onClick={openFmlModal}>
              公式管理
            </Button>
            <Button type="primary" icon={<PlusOutlined />} onClick={() => openRegister(singleSection ?? undefined)}>
              登记流水
            </Button>
          </Space>
        </div>
        {/* 第二行：一级分类多选胶囊 + 重置 */}
        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 10, marginBottom: 12 }}>
          <Space size={8} wrap>
            {l1Cats.map(c => {
              const active = sectionFilter.includes(c.id);
              const pill = (
                <span key={c.id} style={pillStyle(active)} onClick={() => toggleSection(c.id)}>
                  {ICON_MAP[c.icon] ?? <Wallet size={14} />}
                  {c.name}
                </span>
              );
              return c.remark ? (
                <Tooltip key={c.id} title={c.remark}>{pill}</Tooltip>
              ) : (
                pill
              );
            })}
          </Space>
          <Button size="small" disabled={sectionFilter.length === 0} onClick={() => setSectionFilter([])}>
            重置
          </Button>
        </div>
        {/* 表格固定高度区域：表头 + 10 行 + 分页恒定，不用 scroll.y 内部滚动 */}
        <div style={{ height: 560 }}>
          <Table
            size="small"
            loading={loading}
            columns={[
              { title: '日期', dataIndex: 'recordDate', key: 'recordDate', width: 105 },
              // 「所有」或多个板块时显示一级分类列；单选某板块时隐藏（都是它本身）
              ...(sectionFilter.length !== 1 ? [{ title: '一级分类', dataIndex: 'category', key: 'category', width: 110, ellipsis: true }] : []),
              { title: '二级分类', dataIndex: 'subCategoryName', key: 'subCategoryName', width: 110, render: (v: string) => v || '-' },
              {
                title: '金额',
                dataIndex: 'amount',
                key: 'amount',
                width: 130,
                align: 'right' as const,
                render: (v: number, row: FinanceRecordItem) => `${row.flowType === '收入' ? '+' : '-'}${fmt2(Number(v))}`,
              },
              { title: '收支类型', dataIndex: 'flowType', key: 'flowType', width: 88 },
              {
                title: '状态',
                key: 'status',
                width: 96,
                render: (_: unknown, row: FinanceRecordItem) => <StatusCell record={row} onChanged={handleStatusChanged} demo={financeDemoMode} />,
              },
              { title: '摘要', dataIndex: 'description', key: 'description', ellipsis: true },
              {
                title: '查看',
                key: 'view',
                width: 66,
                render: (_: unknown, row: FinanceRecordItem) => (
                  <Button type="link" size="small" style={{ padding: 0 }} onClick={() => openDetail(row)}>查看</Button>
                ),
              },
            ]}
            dataSource={tableRecords}
            rowKey="id"
            pagination={{ pageSize: 10, showSizeChanger: false, showTotal: (t) => `共 ${t} 条` }}
            locale={{ emptyText: <Empty description="暂无流水，点击右上角「登记流水」录入" /> }}
          />
        </div>
      </Card>

      {/* 工资明细板块（纯前端演示态：测试数据 + localStorage 常用数值/员工档案） */}
      <Card
        style={{ marginTop: 16 }}
        title={
          <Space size={8} wrap>
            <span style={{ fontWeight: 600 }}>工资明细</span>
            <Text type="secondary" style={{ fontSize: 12, fontWeight: 400 }}>租户6演示员工数据 · 部门=角色 · 社保公积金/考勤同步自OA</Text>
          </Space>
        }
        extra={
          <Space size={8} wrap>
            <Segmented
              value={payrollMonthFilter}
              onChange={(v) => setPayrollMonthFilter(String(v))}
              options={[{ label: '全部', value: 'all' }, ...payrollMonthOptions.map(m => ({ label: m, value: m }))]}
            />
            <Tooltip title="员工固定值档案（底薪/社保/公积金），登记工资时可「按档案填充」">
              <Button icon={<Users size={14} />} onClick={() => { setFixedSearch(''); setFixedDeptFilter(''); setFixedSelKeys([]); setUniOpen(false); setFixedFormOpen(false); setFixedOpen(true); }}>员工固定值</Button>
            </Tooltip>
            <Tooltip title="常用数值模板，登记工资时列头可一键填充整列">
              <Button icon={<Calculator size={14} />} onClick={() => { setPresetFilter(''); setPresetSelKeys([]); setBatchFieldOn(false); setBatchValueOn(false); setPresetOpen(true); }}>常用数值</Button>
            </Tooltip>
            <Button type="primary" icon={<PlusOutlined />} onClick={() => openPayrollRegister()}>登记工资</Button>
          </Space>
        }
      >
        <Table<PayrollRecord>
          size="small"
          columns={[
            { title: '月份', dataIndex: 'month', key: 'month', width: 90 },
            { title: '姓名', dataIndex: 'name', key: 'name', width: 92 },
            { title: '部门', dataIndex: 'dept', key: 'dept', width: 78, render: (v: string) => v || '-' },
            { title: '底薪', dataIndex: 'base', key: 'base', width: 98, align: 'right' as const, render: (v: number) => fmt2(v) },
            { title: '提成', dataIndex: 'commission', key: 'commission', width: 98, align: 'right' as const, render: (v: number) => fmt2(v) },
            { title: '应发', key: 'gross', width: 108, align: 'right' as const, render: (_: unknown, r: PayrollRecord) => <Text strong>{fmt2(r.base + r.commission)}</Text> },
            {
              title: '社保', key: 'social', children: [
                { title: '公司', dataIndex: 'socialCompany', key: 'socialCompany', width: 98, align: 'right' as const, render: (v: number) => fmt2(v) },
                { title: '个人', dataIndex: 'socialPersonal', key: 'socialPersonal', width: 98, align: 'right' as const, render: (v: number) => fmt2(v) },
              ],
            },
            {
              title: '公积金', key: 'fund', children: [
                { title: '公司', dataIndex: 'fundCompany', key: 'fundCompany', width: 106, align: 'right' as const, render: (v: number) => fmt2(v) },
                { title: '个人', dataIndex: 'fundPersonal', key: 'fundPersonal', width: 106, align: 'right' as const, render: (v: number) => fmt2(v) },
              ],
            },
            { title: '考勤扣款', dataIndex: 'attendance', key: 'attendance', width: 98, align: 'right' as const, render: (v: number) => fmt2(v) },
            { title: '其他扣减', dataIndex: 'other', key: 'other', width: 98, align: 'right' as const, render: (v: number) => fmt2(v) },
            { title: '实发', key: 'net', width: 116, align: 'right' as const, render: (_: unknown, r: PayrollRecord) => <Text strong style={{ color: '#722ed1' }}>{fmt2(netOf(r))}</Text> },
            { title: '状态', key: 'status', width: 90, render: (_: unknown, r: PayrollRecord) => <PayrollStatusCell record={r} onChanged={changePayrollStatus} /> },
            {
              title: '编辑', key: 'edit', width: 62, align: 'center' as const,
              render: (_: unknown, r: PayrollRecord) => (
                <Button type="link" size="small" icon={<Pencil size={13} />} style={{ padding: 0 }} onClick={() => openPayrollRegister(r)} />
              ),
            },
          ]}
          dataSource={filteredPayrolls}
          rowKey="id"
          pagination={{ pageSize: 10, showSizeChanger: false, showTotal: (t) => `共 ${t} 条` }}
          locale={{ emptyText: <Empty description="暂无工资记录，点击右上角「登记工资」录入" /> }}
          summary={() => {
            const cnt = filteredPayrolls.length;
            const t = (f: (p: PayrollRecord) => number) => filteredPayrolls.reduce((s, p) => s + f(p), 0);
            return (
              <Table.Summary.Row style={{ background: '#fafafa' }}>
                <Table.Summary.Cell index={0} colSpan={3}><Text strong>合计（{cnt} 人）</Text></Table.Summary.Cell>
                <Table.Summary.Cell index={3}><Text strong>{fmt2(t(p => p.base))}</Text></Table.Summary.Cell>
                <Table.Summary.Cell index={4}><Text strong>{fmt2(t(p => p.commission))}</Text></Table.Summary.Cell>
                <Table.Summary.Cell index={5}><Text strong>{fmt2(t(p => p.base + p.commission))}</Text></Table.Summary.Cell>
                <Table.Summary.Cell index={6}><Text strong>{fmt2(t(p => p.socialCompany))}</Text></Table.Summary.Cell>
                <Table.Summary.Cell index={7}><Text strong>{fmt2(t(p => p.socialPersonal))}</Text></Table.Summary.Cell>
                <Table.Summary.Cell index={8}><Text strong>{fmt2(t(p => p.fundCompany))}</Text></Table.Summary.Cell>
                <Table.Summary.Cell index={9}><Text strong>{fmt2(t(p => p.fundPersonal))}</Text></Table.Summary.Cell>
                <Table.Summary.Cell index={10}><Text strong>{fmt2(t(p => p.attendance))}</Text></Table.Summary.Cell>
                <Table.Summary.Cell index={11}><Text strong>{fmt2(t(p => p.other))}</Text></Table.Summary.Cell>
                <Table.Summary.Cell index={12}><Text strong style={{ color: '#722ed1' }}>{fmt2(t(p => netOf(p)))}</Text></Table.Summary.Cell>
                <Table.Summary.Cell index={13} colSpan={2} />
              </Table.Summary.Row>
            );
          }}
        />
      </Card>

      {/* 流水详情弹窗 */}
      <Modal
        title="流水详情"
        open={!!detailRecord}
        onCancel={() => setDetailRecord(null)}
        width={560}
        zIndex={1040}
        footer={[
          <Popconfirm
            key="del"
            title="确认删除这条流水？"
            zIndex={1080}
            onConfirm={() => {
              if (detailRecord) {
                deleteRecord(detailRecord.id);
                setDetailRecord(null);
              }
            }}
          >
            <Button danger>删除</Button>
          </Popconfirm>,
          <Button key="edit" type="primary" onClick={openEdit}>编辑</Button>,
          <Button key="close" onClick={() => setDetailRecord(null)}>关闭</Button>,
        ]}
      >
        {detailRecord && (
          <>
            <Descriptions column={2} size="small" bordered style={{ marginTop: 8 }}>
              <Descriptions.Item label="日期">{detailRecord.recordDate || '-'}</Descriptions.Item>
              <Descriptions.Item label="板块">{detailRecord.category || '-'}</Descriptions.Item>
              <Descriptions.Item label="二级分类">{detailRecord.subCategoryName || '-'}</Descriptions.Item>
              <Descriptions.Item label="收支类型">{detailRecord.flowType}</Descriptions.Item>
              <Descriptions.Item label="金额">{fmt2(Number(detailRecord.amount))}</Descriptions.Item>
              <Descriptions.Item label="状态">
                {detailRecord.status
                  ? <Tag color={STATUS_COLOR[detailRecord.status] || 'default'} style={{ marginInlineEnd: 0 }}>{detailRecord.status}</Tag>
                  : '-'}
              </Descriptions.Item>
              <Descriptions.Item label="登记人">{detailRecord.createdBy || '-'}</Descriptions.Item>
              <Descriptions.Item label="登记时间">{detailRecord.createdAt || '-'}</Descriptions.Item>
              <Descriptions.Item label="摘要" span={2}>{detailRecord.description || '-'}</Descriptions.Item>
            </Descriptions>
            <Divider style={{ margin: '14px 0 10px' }}>
              <Text type="secondary" style={{ fontSize: 13 }}>附件（{detailAtts.length}）</Text>
            </Divider>
            {attLoading ? (
              <div style={{ textAlign: 'center', padding: '12px 0' }}><Spin /></div>
            ) : (
              renderAttachments(detailAtts)
            )}
          </>
        )}
      </Modal>

      {/* 编辑流水弹窗：字段全可改 + 附件增删 */}
      <Modal
        title="编辑流水"
        open={editOpen}
        onOk={saveEdit}
        onCancel={() => setEditOpen(false)}
        confirmLoading={editSaving}
        okText="保存"
        cancelText="取消"
        width={560}
        zIndex={1060}
        destroyOnClose
      >
        <Form form={editForm} layout="vertical" style={{ marginTop: 12 }}>
          <Row gutter={12}>
            <Col span={12}>
              <Form.Item label="日期" name="record_date" rules={[{ required: true, message: '请选择日期' }]}>
                <DatePicker style={{ width: '100%' }} getPopupContainer={(node) => node.parentNode as HTMLElement} />
              </Form.Item>
            </Col>
            <Col span={12}>
              <Form.Item label="板块" name="category" rules={[{ required: true, message: '请选择板块' }]}>
                <Select
                  placeholder="请选择板块"
                  getPopupContainer={(node) => node.parentNode as HTMLElement}
                  onChange={() => editForm.setFieldValue('sub_category', undefined)}
                >
                  {l1Cats.map(s => (
                    <Select.Option key={s.id} value={s.id}>
                      <Space size={6}>{ICON_MAP[s.icon] ?? <Wallet size={15} />}{s.name}</Space>
                    </Select.Option>
                  ))}
                </Select>
              </Form.Item>
            </Col>
          </Row>
          <Row gutter={12}>
            <Col span={12}>
              <Form.Item label="二级分类" name="sub_category">
                <Select
                  placeholder="选择该板块的二级分类（选填）"
                  allowClear
                  getPopupContainer={(node) => node.parentNode as HTMLElement}
                  options={(l2ByParent.get(editCategoryId) || []).map(c => ({ label: c.name, value: c.id }))}
                />
              </Form.Item>
            </Col>
            <Col span={12}>
              <Form.Item label="收支类型" name="flow_type" rules={[{ required: true, message: '请选择收支类型' }]}>
                <Select
                  getPopupContainer={(node) => node.parentNode as HTMLElement}
                  onChange={(v) => {
                    const opts = v === '收入' ? INCOME_STATUSES : EXPENSE_STATUSES;
                    if (!opts.includes(editForm.getFieldValue('status'))) {
                      editForm.setFieldValue('status', v === '收入' ? '已收款' : '已支付');
                    }
                  }}
                >
                  <Select.Option value="支出">支出</Select.Option>
                  <Select.Option value="收入">收入</Select.Option>
                </Select>
              </Form.Item>
            </Col>
          </Row>
          <Row gutter={12}>
            <Col span={12}>
              <Form.Item label="金额" name="amount" rules={[{ required: true, message: '请输入金额' }]}>
                <InputNumber style={{ width: '100%' }} min={0.01} precision={2} placeholder="请输入金额" />
              </Form.Item>
            </Col>
            <Col span={12}>
              <Form.Item label="状态" name="status">
                <Select
                  allowClear
                  placeholder="选择状态"
                  getPopupContainer={(node) => node.parentNode as HTMLElement}
                  options={editStatusOptions.map(s => ({ label: s, value: s }))}
                />
              </Form.Item>
            </Col>
          </Row>
          <Form.Item label="摘要说明" name="description">
            <Input.TextArea rows={2} maxLength={200} placeholder="选填" />
          </Form.Item>
          <Form.Item label="附件管理">
            <Spin spinning={attLoading}>
              {renderAttachments(detailAtts, removeAtt)}
              <div style={{ marginTop: 10 }}>
                <Upload
                  multiple
                  accept="image/*,.pdf"
                  beforeUpload={() => false}
                  fileList={editStaged}
                  onChange={({ fileList }) => setEditStaged(dedupeFiles(fileList))}
                >
                  <Button icon={<PlusOutlined />}>新增附件（图片 / PDF，可多选）</Button>
                </Upload>
              </div>
            </Spin>
          </Form.Item>
        </Form>
      </Modal>

      {/* 登记流水弹窗（zIndex 1050：可与上方 1100 的分类管理弹窗叠放） */}
      <Modal
        title="登记流水"
        open={registerOpen}
        onOk={submitRegister}
        onCancel={() => {
          setRegisterOpen(false);
          setInvoiceFiles([]);
          setOtherFiles([]);
        }}
        confirmLoading={submitting}
        okText="保存"
        cancelText="取消"
        width={520}
        zIndex={1050}
        destroyOnClose
      >
        <Form form={form} layout="vertical" style={{ marginTop: 12 }}>
          <Row gutter={12}>
            <Col span={12}>
              <Form.Item label="板块" name="category" rules={[{ required: true, message: '请选择板块' }]}>
                <Select
                  placeholder="请选择流水归属板块"
                  getPopupContainer={(node) => node.parentNode as HTMLElement}
                  onChange={() => form.setFieldValue('sub_category', undefined)}
                >
                  {l1Cats.map(s => (
                    <Select.Option key={s.id} value={s.id}>
                      <Space size={6}>{ICON_MAP[s.icon] ?? <Wallet size={15} />}{s.name}</Space>
                    </Select.Option>
                  ))}
                </Select>
              </Form.Item>
            </Col>
            <Col span={12}>
              <Form.Item label="日期" name="record_date" rules={[{ required: true, message: '请选择日期' }]}>
                <DatePicker style={{ width: '100%' }} getPopupContainer={(node) => node.parentNode as HTMLElement} />
              </Form.Item>
            </Col>
          </Row>
          <Row gutter={12}>
            <Col span={12}>
              <Form.Item label="二级分类" name="sub_category">
                <Select
                  placeholder="选择该板块的二级分类（选填）"
                  allowClear
                  getPopupContainer={(node) => node.parentNode as HTMLElement}
                  options={(l2ByParent.get(selectedCategoryId) || []).map(c => ({ label: c.name, value: c.id }))}
                  dropdownRender={(menu) => (
                    <>
                      {menu}
                      <Divider style={{ margin: '8px 0' }} />
                      <Button
                        type="link"
                        block
                        icon={<Plus size={13} />}
                        onClick={() => {
                          setActiveCat(selectedCategoryId ?? null);
                          setEditingCat(null);
                          setEditingL1(null);
                          setNewCatName('');
                          setCatOpen(true);
                        }}
                      >
                        没有合适的选项？新增二级分类
                      </Button>
                    </>
                  )}
                />
              </Form.Item>
            </Col>
            <Col span={12}>
              <Form.Item label="收支类型" name="flow_type" rules={[{ required: true, message: '请选择收支类型' }]}>
                <Select
                  getPopupContainer={(node) => node.parentNode as HTMLElement}
                  onChange={(v) => form.setFieldValue('status', v === '收入' ? '已收款' : '已支付')}
                >
                  <Select.Option value="支出">支出</Select.Option>
                  <Select.Option value="收入">收入</Select.Option>
                </Select>
              </Form.Item>
            </Col>
          </Row>
          <Row gutter={12}>
            <Col span={12}>
              <Form.Item label="金额" name="amount" rules={[{ required: true, message: '请输入金额' }]}>
                <InputNumber style={{ width: '100%' }} min={0.01} precision={2} placeholder="请输入金额" />
              </Form.Item>
            </Col>
            <Col span={12}>
              <Form.Item label="状态" name="status">
                <Radio.Group>
                  {regStatusOptions.map(s => (
                    <Radio key={s} value={s} style={{ marginRight: 8, marginBottom: 4 }}>
                      <Tag color={STATUS_COLOR[s]} style={{ width: 72, textAlign: 'center', marginInlineEnd: 0, cursor: 'pointer' }}>{s}</Tag>
                    </Radio>
                  ))}
                </Radio.Group>
              </Form.Item>
            </Col>
          </Row>
          <Form.Item
            label={
              <Space size={8}>
                <span>收款人</span>
                <Button
                  type="dashed"
                  size="small"
                  icon={<Plus size={12} />}
                  style={{ color: '#1890ff', borderColor: '#1890ff' }}
                  onClick={() => {
                    setPayeeName('');
                    setPayeeAddOpen(true);
                  }}
                >
                  新增
                </Button>
              </Space>
            }
            name="payee"
          >
            <AutoComplete
              options={payeeOptions}
              onSearch={setPayeeKw}
              onFocus={() => setPayeeKw('')}
              allowClear
              getPopupContainer={(node) => node.parentNode as HTMLElement}
              filterOption={(input, option) => String(option?.value ?? '').toLowerCase().includes(input.toLowerCase())}
              placeholder="输入或选择常用收款人（可直接输入新名称）"
            />
          </Form.Item>
          <Form.Item label="摘要说明" name="description">
            <Input.TextArea rows={2} maxLength={200} placeholder="选填，如：11月VAT申报 / 华昌电子采购尾款" />
          </Form.Item>
          <Form.Item label="附件" style={{ marginBottom: wantInvoice || wantOther ? 8 : 12 }}>
            <Space size={16}>
              <Checkbox checked={wantInvoice} onChange={(e) => setWantInvoice(e.target.checked)}>发票</Checkbox>
              <Checkbox checked={wantOther} onChange={(e) => setWantOther(e.target.checked)}>其他附件</Checkbox>
            </Space>
          </Form.Item>
          {wantInvoice && (
            <Form.Item>
              <Upload.Dragger
                multiple
                accept="image/*,.pdf"
                beforeUpload={() => false}
                fileList={invoiceFiles}
                onChange={({ fileList }) => setInvoiceFiles(dedupeFiles(fileList))}
              >
                <p style={{ margin: 0, color: '#999' }}>点击或拖拽上传发票（支持图片 / PDF，可多选）</p>
              </Upload.Dragger>
            </Form.Item>
          )}
          {wantOther && (
            <Form.Item>
              <Upload.Dragger
                multiple
                accept="image/*,.pdf"
                beforeUpload={() => false}
                fileList={otherFiles}
                onChange={({ fileList }) => setOtherFiles(dedupeFiles(fileList))}
              >
                <p style={{ margin: 0, color: '#999' }}>点击或拖拽上传其他附件（支持图片 / PDF，可多选）</p>
              </Upload.Dragger>
            </Form.Item>
          )}
        </Form>
      </Modal>

      {/* 新增收款人小弹窗 */}
      <Modal
        title="新增收款人"
        open={payeeAddOpen}
        onOk={savePayee}
        onCancel={() => {
          setPayeeAddOpen(false);
          setPayeeName('');
        }}
        confirmLoading={payeeSaving}
        okText="确定"
        cancelText="取消"
        width={360}
        zIndex={1200}
      >
        <Input
          value={payeeName}
          onChange={(e) => setPayeeName(e.target.value)}
          onPressEnter={savePayee}
          placeholder="请输入收款人名称"
          maxLength={30}
          style={{ marginTop: 12 }}
        />
      </Modal>

      {/* 登记工资弹窗（多人批量；编辑态预填 1 行） */}
      <Modal
        title={payrollEditing ? '编辑工资记录' : '登记工资（多人批量）'}
        open={payrollOpen}
        onOk={savePayrollRegister}
        onCancel={() => { setPayrollOpen(false); setPayrollRows([]); setPayrollEditing(null); setPayrollSelRoleKeys([]); setPayrollSelRows([]); setRowsEditing(false); }}
        okText="保存"
        cancelText="取消"
        width={1250}
        zIndex={1100}
        destroyOnClose
        centered
        styles={{ body: { maxHeight: 'calc(100vh - 180px)', overflowY: 'auto', overflowX: 'hidden' } }}
      >
        {/* 月份 + 状态 */}
        <div style={{ display: 'flex', alignItems: 'center', gap: 24, flexWrap: 'wrap', marginTop: 4, marginBottom: 12 }}>
          <Space size={8}>
            <Text>月份</Text>
            <DatePicker.MonthPicker
              value={payrollMonth}
              onChange={(v) => v && setPayrollMonth(v)}
              allowClear={false}
              style={{ width: 160 }}
              getPopupContainer={(node) => node.parentNode as HTMLElement}
            />
          </Space>
          <Space size={8}>
            <Text>状态</Text>
            <Select
              value={payrollStatus}
              onChange={(v) => setPayrollStatus(v)}
              style={{ width: 140 }}
              options={[{ label: '已发放', value: '已发放' }, { label: '待发放', value: '待发放' }]}
              getPopupContainer={(node) => node.parentNode as HTMLElement}
            />
          </Space>
        </div>
        {/* 选人区（Tab 行样式）：全部员工 / 各部门 / 添加员工 */}
        <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap', paddingBottom: 10, marginBottom: 10, borderBottom: '1px solid #f0f0f0' }}>
          <span
            style={pillStyle(payrollSelRoleKeys.includes('__all__'))}
            onClick={() => togglePayrollRole('__all__')}
          >全部员工</span>
          {payrollRolePills.map(r => (
            <span
              key={r.name}
              style={pillStyle(payrollSelRoleKeys.includes(r.name))}
              title={payrollSelRoleKeys.includes(r.name) ? `点击取消「${r.name}」加入的员工` : `按角色「${r.name}」一键加人`}
              onClick={() => togglePayrollRole(r.name)}
            >
              {r.name}
            </span>
          ))}
          <Select
            mode="tags"
            value={[]}
            placeholder="添加员工（临时工等非常登记员工可直接输入名字回车）"
            style={{ minWidth: 240, flex: 1, maxWidth: 320 }}
            options={fixedList.map(f => ({ label: f.dept ? `${f.name}（${f.dept}）` : f.name, value: f.name }))}
            onChange={(vals: string[]) => {
              const v = vals[vals.length - 1];
              if (v) addPayrollRow(v, '');
            }}
            getPopupContainer={(node) => node.parentNode as HTMLElement}
          />
          <Button
            size="small"
            onClick={() => { setPayrollRows([]); setPayrollSelRoleKeys([]); }}
            disabled={payrollRows.length === 0 && payrollSelRoleKeys.length === 0}
          >
            重置
          </Button>
        </div>
        {/* 快捷填充条 */}
        <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap', marginBottom: 10 }}>
          <Text type="secondary">快捷填充：</Text>
          <Radio.Group
            optionType="button"
            buttonStyle="solid"
            size="small"
            value={fillField}
            onChange={(e) => setFillField(e.target.value)}
            options={PAYROLL_FIELDS.map(f => ({ label: PRESET_FIELD_META[f].label, value: f }))}
          />
          <InputNumber
            size="small"
            prefix="¥"
            min={0}
            precision={2}
            placeholder="数值"
            style={{ width: 130 }}
            value={fillValue}
            onChange={(v) => setFillValue(v ?? undefined)}
          />
          <Button size="small" type="primary" onClick={fillColumn}>填充整列</Button>
          <Button
            size="small"
            icon={<Pencil size={13} />}
            disabled={payrollSelRows.length === 0 || rowsEditing}
            onClick={() => setRowsEditing(true)}
          >
            编辑{payrollSelRows.length > 0 ? `（${payrollSelRows.length} 行）` : ''}
          </Button>
          {rowsEditing && (
            <Button size="small" type="primary" onClick={saveRowEdits}>保存</Button>
          )}
          <Text type="secondary" style={{ fontSize: 12 }}>
            范围说明：填充有勾选时仅作用于勾选行、无勾选作用于全部行；「编辑」把勾选行切换为可编辑，改完点保存；添加员工时若有固定值档案，底薪/社保/公积金自动带入
          </Text>
        </div>
        {/* 批量行网格（自定义布局，无横向滚动；勾选行=填充目标，铅笔=行内编辑） */}
        <div style={{ border: '1px solid #e8ecf3', borderRadius: 8, overflow: 'hidden' }}>
          <div style={{ display: 'flex', alignItems: 'center', background: '#f7f9fc', borderBottom: '1px solid #e8ecf3', fontSize: 14, fontWeight: 600 }}>
            <div style={{ width: 34, textAlign: 'center', padding: '7px 0' }}>
              <Checkbox
                checked={payrollRows.length > 0 && payrollSelRows.length === payrollRows.length}
                indeterminate={payrollSelRows.length > 0 && payrollSelRows.length < payrollRows.length}
                disabled={payrollRows.length === 0}
                onChange={(e) => setPayrollSelRows(e.target.checked ? payrollRows.map(r => r.key) : [])}
              />
            </div>
            <div style={{ flex: 1, minWidth: 110, padding: '7px 8px' }}>姓名 / 部门</div>
            {ROW_FIELDS.map(f => (
              <div key={f.key} style={{ width: f.width, padding: '7px 4px', textAlign: 'center' }}>
                {renderFieldHeader(f.key)}
              </div>
            ))}
            <div style={{ width: 104, padding: '7px 8px', textAlign: 'center' }}>实发</div>
            <div style={{ width: 44, padding: '7px 2px', textAlign: 'center' }}>操作</div>
          </div>
          <div style={{ maxHeight: 420, overflowY: 'auto' }}>
            {payrollRows.length === 0 ? (
            <div style={{ padding: '26px 0', textAlign: 'center', color: 'rgba(0,0,0,0.45)' }}>
              暂无员工行，请从上方「全部员工 / 角色 / 添加员工」添加，金额可留空后使用快捷填充
            </div>
          ) : payrollRows.map((r, idx) => {
            const checked = payrollSelRows.includes(r.key);
            const editing = rowsEditing && checked;
            return (
              <div
                key={r.key}
                style={{
                  display: 'flex', alignItems: 'center',
                  borderBottom: idx === payrollRows.length - 1 ? 'none' : '1px solid #f0f2f5',
                  padding: '4px 0',
                  background: checked ? '#f0f5ff' : (idx % 2 === 1 ? '#fafbfc' : '#fff'),
                  transition: 'background 0.2s',
                }}
              >
                <div style={{ width: 34, textAlign: 'center' }}>
                  <Checkbox
                    checked={checked}
                    onChange={(e) => setPayrollSelRows(e.target.checked ? [...payrollSelRows, r.key] : payrollSelRows.filter(k => k !== r.key))}
                  />
                </div>
                <div style={{ flex: 1, minWidth: 110, padding: '3px 8px', display: 'flex', alignItems: 'center', gap: 8 }}>
                  {editing ? (
                    <Input
                      size="small"
                      value={r.name}
                      placeholder="姓名"
                      maxLength={20}
                      style={{ width: 110 }}
                      onChange={(e) => setPayrollRows(prev => prev.map((x, i) => (i === idx ? { ...x, name: e.target.value } : x)))}
                    />
                  ) : (
                    <>
                      <span style={{ fontWeight: 600, fontSize: 14, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                        {r.name || <span style={{ color: 'rgba(0,0,0,0.3)', fontWeight: 400 }}>未命名</span>}
                      </span>
                      {r.dept && <span style={{ fontSize: 12, color: 'rgba(0,0,0,0.45)', whiteSpace: 'nowrap' }}>{r.dept}</span>}
                    </>
                  )}
                </div>
                {ROW_FIELDS.map(f => (
                  <div key={f.key} style={{ width: f.width, padding: '3px 4px', textAlign: editing ? 'left' : 'right' }}>
                    {editing ? (
                      <InputNumber
                        size="small"
                        min={0}
                        precision={2}
                        style={{ width: 110 }}
                        value={r[f.key]}
                        onChange={(v) => updatePayrollRow(idx, f.key, v ?? undefined)}
                      />
                    ) : (
                      <span style={{ fontSize: 16, fontFamily: 'Consolas, Menlo, monospace', color: r[f.key] === undefined ? 'rgba(0,0,0,0.3)' : 'rgba(0,0,0,0.88)' }}>
                        {r[f.key] === undefined ? '-' : fmt2(r[f.key] as number)}
                      </span>
                    )}
                  </div>
                ))}
                <div style={{ width: 104, padding: '3px 8px', textAlign: 'right' }}>
                  <span style={{ color: '#722ed1', fontWeight: 600, fontSize: 16, fontFamily: 'Consolas, Menlo, monospace' }}>
                    {fmt2(netOf(r))}
                  </span>
                </div>
                <div style={{ width: 44, textAlign: 'center', whiteSpace: 'nowrap' }}>
                  <Popconfirm
                    title="删除该员工行？"
                    onConfirm={() => {
                      setPayrollRows(prev => prev.filter((_, i) => i !== idx));
                      setPayrollSelRows(prev => prev.filter(k => k !== r.key));
                    }}
                  >
                    <Button type="text" size="small" danger icon={<Trash2 size={13} />} />
                  </Popconfirm>
                </div>
              </div>
            );
          })}
          </div>
        </div>
      </Modal>

      {/* 常用数值管理弹窗 */}
      <Modal
        title="常用数值管理"
        open={presetOpen}
        onCancel={() => setPresetOpen(false)}
        footer={null}
        width={760}
        zIndex={1100}
      >
        <Text type="secondary" style={{ display: 'block', margin: '4px 0 12px' }}>
          登记工资时对应列头可一键填充模板值（上限 30 条，本地保存）；支持按字段筛选、调整顺序、勾选后批量修改/删除
        </Text>
        {/* 工具条：字段筛选 + 统计 */}
        <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: 10 }}>
          <Select
            allowClear
            placeholder="按字段筛选"
            style={{ width: 180 }}
            value={presetFilter || undefined}
            onChange={(v) => setPresetFilter(v || '')}
            options={PAYROLL_FIELDS.map(f => ({ label: PRESET_FIELD_META[f].label, value: f }))}
            getPopupContainer={(node) => node.parentNode as HTMLElement}
          />
          <Text type="secondary">
            共 {presets.length} 条{presetFilter && `（筛选出 ${presetGroups.reduce((n, g) => n + g.items.length, 0)} 条）`}
          </Text>
        </div>
        {/* 按字段分组的列表（勾选行高亮，组头支持整组勾选） */}
        <div style={{ display: 'flex', flexDirection: 'column', gap: 12, maxHeight: 360, overflowY: 'auto', paddingRight: 2 }}>
          {presets.length === 0 && <Empty description="暂无常用数值" />}
          {presetGroups.map(g => {
            const gIds = g.items.map(p => p.id);
            const allSel = gIds.every(id => presetSelKeys.includes(id));
            const someSel = gIds.some(id => presetSelKeys.includes(id));
            return (
              <div key={g.field}>
                <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: 6, padding: '0 4px' }}>
                  <Checkbox
                    checked={allSel}
                    indeterminate={!allSel && someSel}
                    onChange={(e) => setPresetSelKeys(e.target.checked ? Array.from(new Set([...presetSelKeys, ...gIds])) : presetSelKeys.filter(k => !gIds.includes(k as number)))}
                  />
                  <Tag color={PRESET_FIELD_META[g.field]?.color || 'default'} style={{ marginInlineEnd: 0 }}>{PRESET_FIELD_META[g.field]?.label || g.field}</Tag>
                  <Text type="secondary" style={{ fontSize: 12 }}>{g.items.length} 条</Text>
                </div>
                {g.items.map(p => (
                  <div
                    key={p.id}
                    draggable
                    onDragStart={(e) => { setDragPresetId(p.id); e.dataTransfer.effectAllowed = 'move'; }}
                    onDragEnd={() => { setDragPresetId(null); setDragOverId(null); }}
                    onDragOver={(e) => { e.preventDefault(); if (dragPresetId !== null && dragPresetId !== p.id) setDragOverId(p.id); }}
                    onDragLeave={() => setDragOverId(prev => (prev === p.id ? null : prev))}
                    onDrop={(e) => { e.preventDefault(); if (dragPresetId !== null && dragPresetId !== p.id) reorderPreset(dragPresetId, p.id); setDragPresetId(null); setDragOverId(null); }}
                    style={{
                      display: 'flex', alignItems: 'center', gap: 8, padding: '7px 12px',
                      background: presetSelKeys.includes(p.id) ? '#f0f5ff' : (dragOverId === p.id ? '#e6f4ff' : '#fafafa'),
                      border: dragOverId === p.id ? '1px dashed #1890ff' : '1px dashed transparent',
                      borderRadius: 8, marginBottom: 6, cursor: 'grab',
                    }}
                  >
                    <Checkbox
                      checked={presetSelKeys.includes(p.id)}
                      onChange={(e) => setPresetSelKeys(e.target.checked ? [...presetSelKeys, p.id] : presetSelKeys.filter(k => k !== p.id))}
                    />
                    <span title="拖动调整顺序" style={{ color: dragPresetId === p.id ? '#1890ff' : '#bfbfbf', fontSize: 14, lineHeight: 1, userSelect: 'none' }}>⋮⋮</span>
                    <span style={{ fontWeight: 600, minWidth: 0, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{p.name}</span>
                    <Tag color={PRESET_FIELD_META[p.field]?.color || 'default'} style={{ marginInlineEnd: 0 }}>{PRESET_FIELD_META[p.field]?.label || p.field}</Tag>
                    {p.note && <Text type="secondary" style={{ fontSize: 12 }}>{p.note}</Text>}
                    <span style={{ marginLeft: 'auto', fontFamily: 'Consolas, Menlo, monospace' }}>¥ {p.value.toFixed(2)}</span>
                    <Popconfirm title="删除该常用数值？" onConfirm={() => removePreset(p.id)}>
                      <Button type="text" size="small" danger icon={<Trash2 size={13} />} />
                    </Popconfirm>
                  </div>
                ))}
              </div>
            );
          })}
        </div>
        {/* 批量操作条（有勾选时出现） */}
        {presetSelKeys.length > 0 && (
          <div style={{ marginTop: 10, padding: 10, background: '#f0f5ff', border: '1px solid #d6e4ff', borderRadius: 8, display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
            <Text strong style={{ fontSize: 13 }}>已选 {presetSelKeys.length} 条</Text>
            <Checkbox checked={batchFieldOn} onChange={(e) => setBatchFieldOn(e.target.checked)}>改字段</Checkbox>
            <Select
              size="small"
              disabled={!batchFieldOn}
              value={batchPresetField}
              onChange={(v) => setBatchPresetField(v)}
              style={{ width: 110 }}
              options={PAYROLL_FIELDS.map(f => ({ label: PRESET_FIELD_META[f].label, value: f }))}
              getPopupContainer={(node) => node.parentNode as HTMLElement}
            />
            <Checkbox checked={batchValueOn} onChange={(e) => setBatchValueOn(e.target.checked)}>改数值</Checkbox>
            <InputNumber
              size="small"
              disabled={!batchValueOn}
              prefix="¥"
              min={0}
              precision={2}
              value={batchPresetValue}
              onChange={(v) => setBatchPresetValue(v ?? undefined)}
              style={{ width: 120 }}
            />
            <Button size="small" type="primary" onClick={applyBatchPreset}>应用修改</Button>
            <Popconfirm title={`删除勾选的 ${presetSelKeys.length} 条常用数值？`} onConfirm={removePresetsBatch}>
              <Button size="small" danger>批量删除</Button>
            </Popconfirm>
            <Button size="small" onClick={() => setPresetSelKeys([])}>清空选择</Button>
          </div>
        )}
        <Divider />
        <Space.Compact style={{ width: '100%' }}>
          <Input
            placeholder="名称，如：社保-通用档(公司)"
            value={presetName}
            onChange={(e) => setPresetName(e.target.value)}
            maxLength={30}
            style={{ width: '38%' }}
          />
          <Select
            value={presetField}
            onChange={(v) => setPresetField(v)}
            style={{ width: '28%' }}
            options={PAYROLL_FIELDS.map(f => ({ label: PRESET_FIELD_META[f].label, value: f }))}
            getPopupContainer={(node) => node.parentNode as HTMLElement}
          />
          <InputNumber
            placeholder="数值"
            prefix="¥"
            min={0}
            precision={2}
            value={presetValue}
            onChange={(v) => setPresetValue(v ?? undefined)}
            style={{ width: '22%' }}
          />
          <Button type="primary" onClick={addPreset} style={{ width: '12%' }}>添加</Button>
        </Space.Compact>
      </Modal>

      {/* 员工固定值档案弹窗 */}
      <Modal
        title="员工固定值档案"
        open={fixedOpen}
        onCancel={() => { setFixedOpen(false); resetFixedForm(); }}
        footer={null}
        width={820}
        zIndex={1100}
      >
        <Text type="secondary" style={{ display: 'block', margin: '4px 0 12px' }}>
          固定值 = 每位员工的底薪 / 社保 / 公积金常用档案，登记工资时「按档案填充」直接带入（本地保存）
        </Text>
        {/* 员工档案 */}
        <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: 8 }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
            <div style={{ width: 4, height: 14, background: '#1890ff', borderRadius: 2 }} />
            <Text strong>员工档案</Text>
            <Text type="secondary">共 {fixedFiltered.length} 人{(fixedSearch.trim() || fixedDeptFilter.trim()) && `（全部 ${fixedList.length} 人）`}</Text>
          </div>
          <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
            <Input
              size="small"
              allowClear
              placeholder="筛选姓名"
              maxLength={20}
              style={{ width: 140 }}
              value={fixedSearch}
              onChange={(e) => setFixedSearch(e.target.value)}
            />
            <Select
              size="small"
              allowClear
              placeholder="筛选部门"
              style={{ width: 120 }}
              value={fixedDeptFilter || undefined}
              onChange={(v) => setFixedDeptFilter(v || '')}
              options={fixedDeptOptions.map(d => ({ label: d, value: d }))}
              notFoundContent={null}
              getPopupContainer={(node) => node.parentNode as HTMLElement}
            />
            <Button
              size="small"
              type={fixedFormOpen && fixedEditingId === null ? 'default' : 'primary'}
              onClick={() => { resetFixedForm(); setFixedFormOpen(true); }}
            >
              新增档案
            </Button>
            <Button size="small" onClick={() => setUniOpen(prev => !prev)} type={uniOpen ? 'primary' : 'default'} ghost={uniOpen}>
              一键通改
            </Button>
          </div>
        </div>
        <Table<EmpFixedVal>
          size="small"
          rowKey="id"
          dataSource={fixedFiltered}
          rowSelection={{
            selectedRowKeys: fixedSelKeys,
            onChange: (keys) => setFixedSelKeys(keys),
            columnWidth: 32,
          }}
          pagination={{ pageSize: 8, showSizeChanger: false, showTotal: (t) => `共 ${t} 人` }}
          columns={[
            { title: '姓名', dataIndex: 'name', key: 'name', width: 80 },
            { title: '部门', dataIndex: 'dept', key: 'dept', width: 70, render: (v?: string) => v || '-' },
            { title: '底薪', dataIndex: 'base', key: 'base', width: 92, align: 'right' as const, render: (v?: number) => (v === undefined ? '-' : fmt2(v)) },
            { title: '社保(公司)', dataIndex: 'socialCompany', key: 'socialCompany', width: 96, align: 'right' as const, render: (v?: number) => (v === undefined ? '-' : fmt2(v)) },
            { title: '社保(个人)', dataIndex: 'socialPersonal', key: 'socialPersonal', width: 96, align: 'right' as const, render: (v?: number) => (v === undefined ? '-' : fmt2(v)) },
            { title: '公积金(公司)', dataIndex: 'fundCompany', key: 'fundCompany', width: 104, align: 'right' as const, render: (v?: number) => (v === undefined ? '-' : fmt2(v)) },
            { title: '公积金(个人)', dataIndex: 'fundPersonal', key: 'fundPersonal', width: 104, align: 'right' as const, render: (v?: number) => (v === undefined ? '-' : fmt2(v)) },
            {
              title: '操作', key: 'op', width: 76, align: 'center' as const,
              render: (_: unknown, f: EmpFixedVal) => (
                <Space size={0}>
                  <Button type="text" size="small" icon={<Pencil size={13} />} onClick={() => editFixed(f)} />
                  <Popconfirm title="删除该档案？" onConfirm={() => removeFixed(f.id)}>
                    <Button type="text" size="small" danger icon={<Trash2 size={13} />} />
                  </Popconfirm>
                </Space>
              ),
            },
          ]}
          locale={{ emptyText: <Empty description={fixedSearch.trim() || fixedDeptFilter.trim() ? '没有匹配筛选条件的档案' : '暂无员工档案'} /> }}
        />
        {/* 勾选提示条：一键通改优先作用于勾选员工 */}
        {fixedSelKeys.length > 0 && (
          <div style={{ marginTop: 8, padding: '6px 10px', background: '#fff7e6', border: '1px solid #ffd591', borderRadius: 6, display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}>
            <Text type="secondary" style={{ fontSize: 12 }}>
              已勾选 {fixedSelKeys.length} 人，一键通改将仅作用于勾选的员工
            </Text>
            <Button type="text" size="small" onClick={() => setFixedSelKeys([])}>清空勾选</Button>
          </div>
        )}
        {/* 一键通改（默认收起，点按钮展开；勾选优先，否则作用于筛选结果） */}
        {uniOpen && (
          <div style={{ marginTop: 14, padding: 12, background: '#f0f5ff', border: '1px solid #d6e4ff', borderRadius: 8 }}>
            <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}>
              <Text strong>
                一键通改（{fixedSelKeys.length > 0 ? `已勾选 ${uniTargets.length} 人` : `筛选结果 ${fixedFiltered.length} 人`}）
              </Text>
              <Button type="text" size="small" onClick={() => setUniOpen(false)}>收起</Button>
            </div>
            <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap', marginTop: 8 }}>
              <Radio.Group
                optionType="button"
                buttonStyle="solid"
                size="small"
                value={uniField}
                onChange={(e) => setUniField(e.target.value)}
                options={UNI_FIELDS.map(f => ({ label: PRESET_FIELD_META[f].label, value: f }))}
              />
              <InputNumber
                size="small"
                prefix="¥"
                precision={2}
                placeholder="数值"
                style={{ width: 130 }}
                value={uniValue}
                onChange={(v) => setUniValue(v ?? undefined)}
              />
              <Button size="small" type="primary" disabled={uniValue === undefined || uniTargets.length === 0} onClick={applyUniform}>统一设为</Button>
              <Button size="small" disabled={uniValue === undefined || uniTargets.length === 0} onClick={applyAddValue}>每人加值</Button>
            </div>
            <Text type="secondary" style={{ fontSize: 12, display: 'block', marginTop: 6 }}>
              加值可负，结果小于 0 时按 0 处理；操作仅对{fixedSelKeys.length > 0 ? `勾选的 ${uniTargets.length} 人` : `当前筛选出的 ${fixedFiltered.length} 人`}生效
            </Text>
          </div>
        )}
        {/* 新增/编辑卡片（点新增或单个编辑才展开） */}
        {fixedFormOpen && (
          <div style={{ marginTop: 14, padding: 12, background: '#fafafa', borderRadius: 8, border: fixedEditingId !== null ? '1px solid #ffd591' : '1px solid #f0f0f0' }}>
            <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: 10 }}>
              <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                <div style={{ width: 4, height: 14, background: fixedEditingId !== null ? '#fa8c16' : '#52c41a', borderRadius: 2 }} />
                {fixedEditingId !== null ? (
                  <Text strong style={{ color: '#fa8c16' }}>正在编辑「{fixedList.find(f => f.id === fixedEditingId)?.name || ''}」</Text>
                ) : (
                  <Text strong>新增员工档案</Text>
                )}
              </div>
              {fixedEditingId === null && <Button size="small" icon={<Users size={13} />} onClick={openUsersModal}>从用户列表添加</Button>}
            </div>
            <div style={{ display: 'flex', gap: 8, marginBottom: 10 }}>
              <Input placeholder="员工姓名" value={fixedName} onChange={(e) => setFixedName(e.target.value)} maxLength={20} style={{ flex: 1 }} />
              <Input placeholder="部门（可选）" value={fixedDept} onChange={(e) => setFixedDept(e.target.value)} maxLength={20} style={{ width: 120 }} />
              {fixedEditingId !== null && <Button onClick={() => { resetFixedForm(); setFixedFormOpen(false); }}>取消编辑</Button>}
              <Button type="primary" onClick={saveFixed}>保存</Button>
              <Button onClick={() => { resetFixedForm(); setFixedFormOpen(false); }}>收起</Button>
            </div>
            <div style={{ display: 'grid', gridTemplateColumns: 'repeat(5, 1fr)', gap: 8 }}>
              <InputNumber placeholder="底薪" min={0} precision={2} style={{ width: '100%' }} value={fixedBase} onChange={(v) => setFixedBase(v ?? undefined)} />
              <InputNumber placeholder="社保公司" min={0} precision={2} style={{ width: '100%' }} value={fixedSocialC} onChange={(v) => setFixedSocialC(v ?? undefined)} />
              <InputNumber placeholder="社保个人" min={0} precision={2} style={{ width: '100%' }} value={fixedSocialP} onChange={(v) => setFixedSocialP(v ?? undefined)} />
              <InputNumber placeholder="公积金公司" min={0} precision={2} style={{ width: '100%' }} value={fixedFundC} onChange={(v) => setFixedFundC(v ?? undefined)} />
              <InputNumber placeholder="公积金个人" min={0} precision={2} style={{ width: '100%' }} value={fixedFundP} onChange={(v) => setFixedFundP(v ?? undefined)} />
            </div>
          </div>
        )}
      </Modal>

      {/* 从用户列表添加档案（嵌套弹窗） */}
      <Modal
        title="从用户列表添加档案"
        open={usersOpen}
        onCancel={() => { setUsersOpen(false); setUsersSelected([]); }}
        width={560}
        zIndex={1150}
        footer={[
          <Button key="cancel" onClick={() => { setUsersOpen(false); setUsersSelected([]); }}>取消</Button>,
          <Button key="add" type="primary" onClick={addUsersAsFixed}>
            添加{usersSelected.length > 0 ? `（${usersSelected.length}）` : ''}
          </Button>,
        ]}
      >
        {/* 全选 / 重置：一键选中所有可选用户（已有档案的禁选用户自动跳过）或清空 */}
        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 8 }}>
          <Space size={8}>
            <Button
              size="small"
              onClick={() => setUsersSelected(usersList.filter(u => !fixedList.some(f => f.name === (u.nickname || u.username))).map(u => u.id))}
              disabled={usersLoading || usersList.length === 0}
            >
              一键全选
            </Button>
            <Button size="small" onClick={() => setUsersSelected([])} disabled={usersSelected.length === 0}>
              重置
            </Button>
          </Space>
          <Text type="secondary" style={{ fontSize: 12 }}>已选 {usersSelected.length} 人</Text>
        </div>
        <Table<PayrollUserItem>
          size="small"
          rowKey="id"
          dataSource={usersList}
          loading={usersLoading}
          pagination={{ pageSize: 10, showSizeChanger: false, showTotal: (t) => `共 ${t} 人` }}
          rowSelection={{
            selectedRowKeys: usersSelected,
            onChange: (keys) => setUsersSelected(keys),
            getCheckboxProps: (u) => ({ disabled: fixedList.some(f => f.name === (u.nickname || u.username)) }),
          }}
          columns={[
            { title: '姓名', key: 'name', render: (_: unknown, u: PayrollUserItem) => <Text strong>{u.nickname || u.username}</Text> },
            { title: '用户名', dataIndex: 'username', key: 'username' },
          ]}
          locale={{ emptyText: <Empty description="暂无用户" /> }}
        />
        <Text type="secondary" style={{ fontSize: 12, display: 'block', marginTop: 8 }}>
          已有档案的用户不可勾选；添加后生成空白档案（金额为空，可在档案卡片中编辑补全）
        </Text>
      </Modal>

      {/* 分类管理弹窗：一级分类 → 二级分类增删改（数据库存储） */}
      <Modal
        title={
          activeCat ? (
            <Space size={8}>
              <Button
                type="text"
                size="small"
                icon={<ArrowLeft size={14} />}
                onClick={() => {
                  setActiveCat(null);
                  setEditingCat(null);
                }}
              />
              {activeCatItem?.name || ''} · 二级分类
            </Space>
          ) : (
            '分类管理'
          )
        }
        open={catOpen}
        onCancel={() => {
          setCatOpen(false);
          setActiveCat(null);
          setEditingCat(null);
          setEditingL1(null);
        }}
        footer={null}
        width={480}
        zIndex={1100}
      >
        {activeCat === null ? (
          <>
            <Text type="secondary" style={{ display: 'block', marginBottom: 12 }}>
              一级分类（与页面板块一致），点击查看二级分类，✏️ 重命名（数据库存储）
            </Text>
            <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
              {l1Cats.map((s) => (
                editingL1?.id === s.id ? (
                  <Input
                    key={s.id}
                    value={editingL1.text}
                    autoFocus
                    onChange={(e) => setEditingL1({ id: s.id, text: e.target.value })}
                    onPressEnter={() => renameCategory(s.id, editingL1.text)}
                    onBlur={() => renameCategory(s.id, editingL1.text)}
                    suffix={
                      <Button type="link" size="small" style={{ padding: 0 }} onMouseDown={(e) => e.preventDefault()} onClick={() => renameCategory(s.id, editingL1.text)}>
                        保存
                      </Button>
                    }
                  />
                ) : (
                  <div
                    key={s.id}
                    onClick={() => {
                      setActiveCat(s.id);
                      setEditingCat(null);
                      setNewCatName('');
                    }}
                    style={{
                      display: 'flex',
                      justifyContent: 'space-between',
                      alignItems: 'center',
                      padding: '14px 16px',
                      borderRadius: 8,
                      background: '#fafafa',
                      cursor: 'pointer',
                      fontSize: 15,
                    }}
                  >
                    <Space size={8}>
                      {ICON_MAP[s.icon] ?? <Wallet size={15} />}
                      <span>{s.name}</span>
                    </Space>
                    <Space size={4}>
                      <Text type="secondary" style={{ fontSize: 12 }}>
                        {(l2ByParent.get(s.id) || []).length} 项
                      </Text>
                      <Button
                        type="text"
                        size="small"
                        icon={<Pencil size={13} />}
                        onClick={(e) => {
                          e.stopPropagation();
                          setEditingL1({ id: s.id, text: s.name });
                        }}
                      />
                      <ChevronRight size={16} color="#bfbfbf" />
                    </Space>
                  </div>
                )
              ))}
            </div>
          </>
        ) : (
          <>
            <div style={{ display: 'flex', flexDirection: 'column', gap: 10, marginBottom: 16 }}>
              {(l2ByParent.get(activeCat) || []).map((c, idx) =>
                editingCat?.id === c.id ? (
                  <Input
                    key={c.id}
                    value={editingCat.text}
                    autoFocus
                    onChange={(e) => setEditingCat({ id: c.id, text: e.target.value })}
                    onPressEnter={() => renameCategory(c.id, editingCat.text)}
                    onBlur={() => renameCategory(c.id, editingCat.text)}
                    suffix={
                      <Button type="link" size="small" style={{ padding: 0 }} onMouseDown={(e) => e.preventDefault()} onClick={() => renameCategory(c.id, editingCat.text)}>
                        保存
                      </Button>
                    }
                  />
                ) : (
                  <div
                    key={c.id}
                    style={{
                      display: 'flex',
                      justifyContent: 'space-between',
                      alignItems: 'center',
                      padding: '11px 16px',
                      borderRadius: 8,
                      background: '#fafafa',
                      fontSize: 14,
                    }}
                  >
                    <span>{c.name}</span>
                    <Space size={2}>
                      <Button
                        type="text"
                        size="small"
                        icon={<ArrowUp size={13} />}
                        disabled={idx === 0}
                        onClick={() => moveSubCat(c, -1)}
                      />
                      <Button
                        type="text"
                        size="small"
                        icon={<ArrowDown size={13} />}
                        disabled={idx === (l2ByParent.get(activeCat) || []).length - 1}
                        onClick={() => moveSubCat(c, 1)}
                      />
                      <Button
                        type="text"
                        size="small"
                        icon={<Pencil size={13} />}
                        onClick={() => setEditingCat({ id: c.id, text: c.name })}
                      />
                      <Popconfirm title="确认删除该二级分类？" onConfirm={() => deleteSubCat(c.id)}>
                        <Button type="text" size="small" danger icon={<Trash2 size={13} />} />
                      </Popconfirm>
                    </Space>
                  </div>
                ),
              )}
            </div>
            <Space.Compact style={{ width: '100%' }}>
              <Input
                placeholder="新增二级分类名称"
                value={newCatName}
                onChange={(e) => setNewCatName(e.target.value)}
                onPressEnter={addSubCat}
                maxLength={50}
              />
              <Button type="primary" icon={<Plus size={14} />} onClick={addSubCat}>
                添加
              </Button>
            </Space.Compact>
          </>
        )}
      </Modal>
      {/* 模板管理弹窗：新建/编辑 = 名称 + 板块 + 勾选若干二级分类 */}
      <Modal
        title="模板管理"
        open={tplOpen}
        onCancel={() => setTplOpen(false)}
        footer={null}
        width={520}
        zIndex={1100}
      >
        {!tplFormOpen ? (
          // 模板列表
          <>
            <Text type="secondary" style={{ display: 'block', marginBottom: 12 }}>
              模板 = 某板块下常用的几个二级分类，登记时选模板逐项填金额、自动汇总
            </Text>
            <div style={{ display: 'flex', flexDirection: 'column', gap: 10, marginBottom: 16 }}>
              {tpls.length === 0 && (
                <Empty description="还没有模板，点击下方「新建模板」创建" />
              )}
              {tpls.map(t => {
                const catName = l1Cats.find(c => c.id === t.categoryId)?.name || '';
                return (
                  <div
                    key={t.id}
                    style={{
                      display: 'flex',
                      justifyContent: 'space-between',
                      alignItems: 'center',
                      padding: '12px 16px',
                      borderRadius: 8,
                      background: '#fafafa',
                    }}
                  >
                    <div>
                      <div style={{ fontWeight: 600 }}>{t.name}</div>
                      <Text type="secondary" style={{ fontSize: 12 }}>
                        {catName} · {t.items.map(i => i.subName).join(' / ')}
                      </Text>
                    </div>
                    <Space size={2}>
                      <Button type="text" size="small" icon={<Pencil size={13} />} onClick={() => openTplEdit(t)} />
                      <Popconfirm title="确认删除该模板？" onConfirm={() => deleteTpl(t.id)}>
                        <Button type="text" size="small" danger icon={<Trash2 size={13} />} />
                      </Popconfirm>
                    </Space>
                  </div>
                );
              })}
            </div>
            <Button type="primary" block icon={<Plus size={14} />} onClick={() => { setTplEditing(null); setTplName(''); setTplCatId(null); setTplSubIds([]); setTplFormOpen(true); }}>
              新建模板
            </Button>
          </>
        ) : (
          // 新建/编辑表单
          <>
            <Form layout="vertical" style={{ marginTop: 8 }}>
              <Form.Item label="模板名称" required>
                <Input
                  value={tplName}
                  onChange={(e) => setTplName(e.target.value)}
                  placeholder="如：月度固定开销 / 工资发放"
                  maxLength={50}
                />
              </Form.Item>
              <Form.Item label="所属板块" required>
                <Select
                  placeholder="选择一级分类"
                  value={tplCatId ?? undefined}
                  disabled={tplEditing !== null} // 编辑时不允许换板块（子项跨板块无意义）
                  getPopupContainer={(node) => node.parentNode as HTMLElement}
                  onChange={(v) => {
                    setTplCatId(v);
                    setTplSubIds([]);
                  }}
                >
                  {l1Cats.map(s => (
                    <Select.Option key={s.id} value={s.id}>
                      <Space size={6}>{ICON_MAP[s.icon] ?? <Wallet size={15} />}{s.name}</Space>
                    </Select.Option>
                  ))}
                </Select>
              </Form.Item>
              <Form.Item label="包含的二级分类" required>
                <Select
                  mode="multiple"
                  placeholder={tplCatId ? '勾选该板块下的二级分类（按勾选顺序）' : '请先选择所属板块'}
                  value={tplSubIds}
                  disabled={!tplCatId}
                  getPopupContainer={(node) => node.parentNode as HTMLElement}
                  onChange={setTplSubIds}
                  options={(l2ByParent.get(tplCatId || 0) || []).map(c => ({ label: c.name, value: c.id }))}
                />
              </Form.Item>
            </Form>
            <Space style={{ width: '100%', justifyContent: 'flex-end' }}>
              <Button onClick={() => { setTplFormOpen(false); setTplEditing(null); setTplName(''); setTplCatId(null); setTplSubIds([]); }}>
                {tplEditing ? '返回列表' : '取消'}
              </Button>
              <Button type="primary" loading={tplSaving} onClick={saveTpl}>保存</Button>
            </Space>
          </>
        )}
      </Modal>

      {/* 公式管理弹窗：自定义字段 + 计算表达式（演示数据，未接后端） */}
      <Modal
        title="自定义公式管理"
        open={fmlOpen}
        onCancel={() => setFmlOpen(false)}
        footer={null}
        width={520}
        zIndex={1100}
      >
        {!fmlFormOpen ? (
          // 公式列表
          <>
            <Text type="secondary" style={{ display: 'block', marginBottom: 12 }}>
              公式 = 自定义字段 + 计算表达式；登记时填字段值，自动算出金额（当前为演示数据，未接后端）
            </Text>
            <div style={{ display: 'flex', flexDirection: 'column', gap: 10, marginBottom: 16 }}>
              {formulas.length === 0 && (
                <Empty description="还没有公式，点击下方「新建公式」创建" />
              )}
              {formulas.map(f => {
                const catName = f.categoryId ? (l1Cats.find(c => c.id === f.categoryId)?.name || '') : '通用';
                return (
                  <div
                    key={f.id}
                    style={{
                      padding: '12px 16px',
                      borderRadius: 8,
                      background: '#fafafa',
                      display: 'flex',
                      justifyContent: 'space-between',
                      alignItems: 'center',
                      gap: 8,
                    }}
                  >
                    <div style={{ minWidth: 0 }}>
                      <div style={{ fontWeight: 600 }}>{f.name}</div>
                      <Text type="secondary" style={{ fontSize: 12 }}>
                        {catName} · {f.expression}
                      </Text>
                    </div>
                    <Space size={2} style={{ flexShrink: 0 }}>
                      <Button type="text" size="small" icon={<Pencil size={13} />} onClick={() => openFmlEdit(f)} />
                      <Popconfirm title="确认删除该公式？" onConfirm={() => deleteFml(f.id)}>
                        <Button type="text" size="small" danger icon={<Trash2 size={13} />} />
                      </Popconfirm>
                    </Space>
                  </div>
                );
              })}
            </div>
            <Button type="primary" block icon={<Plus size={14} />} onClick={() => { setFmlEditing(null); setFmlName(''); setFmlCatId(null); setFmlFields([]); setFmlExpr(''); setFmlFormOpen(true); }}>
              新建公式
            </Button>
          </>
        ) : (
          // 新建/编辑表单
          <>
            <Form layout="vertical" style={{ marginTop: 8 }}>
              <Form.Item label="公式名称" required>
                <Input
                  value={fmlName}
                  onChange={(e) => setFmlName(e.target.value)}
                  placeholder="如：应发工资 / 运费结算"
                  maxLength={50}
                />
              </Form.Item>
              <Form.Item label="归属板块（选填，不选则所有板块可用）">
                <Select
                  placeholder="选择一级分类"
                  allowClear
                  value={fmlCatId ?? undefined}
                  disabled={fmlEditing !== null}
                  getPopupContainer={(node) => node.parentNode as HTMLElement}
                  onChange={(v) => setFmlCatId(v ?? null)}
                >
                  {l1Cats.map(s => (
                    <Select.Option key={s.id} value={s.id}>
                      <Space size={6}>{ICON_MAP[s.icon] ?? <Wallet size={15} />}{s.name}</Space>
                    </Select.Option>
                  ))}
                </Select>
              </Form.Item>
              <Form.Item label="自定义字段" required>
                <div style={{ display: 'flex', flexDirection: 'column', gap: 8, marginBottom: 8 }}>
                  {fmlFields.map((f, i) => (
                    <div key={i} style={{ display: 'flex', gap: 8, alignItems: 'center' }}>
                      <Input
                        value={f}
                        onChange={(e) => setFmlFields(prev => prev.map((x, j) => (j === i ? e.target.value : x)))}
                        placeholder="字段名，如：基本工资"
                        maxLength={20}
                      />
                      <Popconfirm title="删除该字段？" onConfirm={() => setFmlFields(prev => prev.filter((_, j) => j !== i))}>
                        <Button type="text" size="small" danger icon={<Trash2 size={13} />} />
                      </Popconfirm>
                    </div>
                  ))}
                </div>
                <Space.Compact style={{ width: '100%' }}>
                  <Input
                    value={fmlNewField}
                    onChange={(e) => setFmlNewField(e.target.value)}
                    onPressEnter={addFmlField}
                    placeholder="新增字段名"
                    maxLength={20}
                  />
                  <Button icon={<Plus size={13} />} onClick={addFmlField}>添加字段</Button>
                </Space.Compact>
              </Form.Item>
              <Form.Item
                label="计算表达式"
                required
                extra={fmlFields.filter(Boolean).length > 0 ? `可用字段：${fmlFields.filter(Boolean).join('、')}（支持 + - * / ( ) 和数字）` : '请先添加字段'}
              >
                <Input
                  value={fmlExpr}
                  onChange={(e) => setFmlExpr(e.target.value)}
                  placeholder="如：基本工资 + 绩效奖金 * 1.5 - 社保扣款"
                  maxLength={200}
                />
              </Form.Item>
            </Form>
            <Space style={{ width: '100%', justifyContent: 'flex-end' }}>
              <Button onClick={() => { setFmlFormOpen(false); setFmlEditing(null); }}>
                {fmlEditing ? '返回列表' : '取消'}
              </Button>
              <Button type="primary" onClick={saveFml}>保存</Button>
            </Space>
          </>
        )}
      </Modal>
    </div>
  );
};

export default FinanceBot;
