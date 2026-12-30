/**
 * Demo 租户（tenant_id=6 或用户名 demo）OA 模拟数据适配器。
 *
 * 原理：安装自定义 axios adapter，对 OA 相关接口直接返回模拟数据，
 * 所有写操作（POST/PATCH/PUT/DELETE）返回成功桩，不写库；
 * 其余接口（登录、聊天、业务板块等）走原生 adapter 不受影响。
 * 安装入口：AuthContext 中根据当前用户身份调用 installDemoMock(user)。
 */
import axios, { type AxiosAdapter } from "axios"
import { apiClient } from "../api"

// demo 身份判定（与 PublishTask/Dashboard 的 isDemoUser 口径一致）
export const isDemoUser = (user?: { tenant_id?: number | null; username?: string } | null) =>
  !!user &&
  (user.tenant_id === 6 || (user.username || "").toLowerCase() === "demo")

// 公积金/社保「缴纳单位」下拉的模拟选项（demo 租户使用，替代真实公司名）
export const DEMO_COMPANY_OPTIONS = [
  "演示科技有限公司",
  "演示网络股份公司",
  "演示贸易有限责任公司",
  "演示人力资源服务有限公司",
  "演示电子商务有限公司",
]

const d = (offsetDays = 0) => {
  const t = new Date()
  t.setDate(t.getDate() + offsetDays)
  return t.toISOString().slice(0, 10)
}
const dt = (offsetDays = 0, hhmm = "09:30") => `${d(offsetDays)} ${hhmm}`
let idSeq = 1000
const nid = () => ++idSeq

// ============ 花名册人员（demo 租户全员，含档案） ============
const mkProfile = (title: string, phone: string) => ({
  title, phone,
  id_number: "4403011990010100" + Math.floor(Math.random() * 90 + 10),
  birthday: "1995-06-15",
  id_address: "广东省深圳市南山区科技园模拟路 1 号",
  living_address: "广东省深圳市福田区演示社区 8 栋 1201",
  bank_card: "6222020200112233445",
  bank_name: "中国工商银行",
  bank_branch: "深圳科技园支行",
  fund: "12%",
  ethnicity: "汉族",
  annual_note: "司龄满 1 年，年假按天数折算",
  emergency_contact: "张三 13800138000",
})

const rawPeople: [string, string, string, string, string][] = [
  // [用户名, 姓名, 角色, 角色名, 部门]
  ["demo", "演示管理员", "admin", "管理员", "人事行政部"],
  ["zhangwei", "张伟", "member", "运营-主管", "运营部"],
  ["liting", "李婷", "hr", "人事行政", "人事行政部"],
  ["wangfang", "王芳", "member", "财务专员", "财务部"],
  ["liuyang", "刘洋", "member", "运营专员", "运营部"],
  ["chenchen", "陈晨", "member", "运营专员", "运营部"],
  ["yangfan", "杨帆", "member", "物流专员", "仓储物流部"],
  ["zhaomin", "赵敏", "member", "设计专员", "运营部"],
  ["huanglei", "黄磊", "member", "客服专员", "客服部"],
  ["zhoujie", "周杰", "member", "采购专员", "供应链部"],
  ["wujing", "吴静", "member", "人事助理", "人事行政部"],
  ["xulei", "徐磊", "member", "仓储专员", "仓储物流部"],
  ["sunli", "孙丽", "member", "运营专员", "运营部"],
  ["machao", "马超", "member", "开发工程师", "技术部"],
  ["zhulin", "朱琳", "member", "客服专员", "客服部"],
  ["hujun", "胡军", "member", "运营-主管", "运营部"],
  ["guoxin", "郭欣", "member", "行政前台", "人事行政部"],
  ["heping", "何平", "member", "质检专员", "供应链部"],
]

const demoUsers = rawPeople.map(([username, nickname, role, roleName, dept], i) => ({
  id: i + 1,
  username,
  nickname,
  email: `${username}@demo.com`,
  role,
  role_id: role === "admin" ? 1 : role === "hr" ? 2 : 3,
  role_name: roleName,
  department_names: dept,
  status: "active",
  profile: mkProfile(
    roleName.includes("主管") ? "部门主管" : roleName,
    "1380000000" + String(i + 10).slice(-2),
  ),
}))

const me = demoUsers[0]

// ============ 各板块模拟数据 ============
const demoDepartments = [
  { id: 1, name: "人事行政部", description: "人事与行政事务" },
  { id: 2, name: "运营部", description: "电商平台运营" },
  { id: 3, name: "财务部", description: "财务核算与报销" },
  { id: 4, name: "客服部", description: "客户服务" },
  { id: 5, name: "仓储物流部", description: "仓储与物流" },
  { id: 6, name: "供应链部", description: "采购与质检" },
  { id: 7, name: "技术部", description: "系统开发与维护" },
]

const demoSummary = {
  todo_total: 5,
  todo_done: 12,
  todo_mine: 3,
  pending_leaves: 2,
  my_supplies_month: 2,
  announcements: [
    { id: nid(), title: "本月团建活动报名通知", content: "本月 26 日组织户外团建，请有意向的同事于本周五前在「外出团建」板块提交申请。", level: "通知", created_at: dt(-1) },
    { id: nid(), title: "公积金缴纳基数调整说明", content: "自本月起公积金缴纳基数按新年度标准执行，明细见社保公积金板块。", level: "重要", created_at: dt(-3) },
    { id: nid(), title: "办公室耗材领用时间调整", content: "耗材领用统一调整为每周三下午，请提前在耗材申请板块提交。", level: "通知", created_at: dt(-5) },
  ],
  my_leaves: [
    { id: nid(), leave_type: "年假", start_date: d(10), end_date: d(11), status: "待审批", reason: "家中有事需要处理" },
    { id: nid(), leave_type: "调休", start_date: d(-6), end_date: d(-6), status: "已通过", reason: "上周末加班调休" },
  ],
}

const demoLeaves = [
  { id: nid(), username: "liuyang", applicant: "刘洋", leave_type: "年假", start_date: d(3), end_date: d(4), reason: "陪同家人体检", status: "待审批", approver: "", approve_note: "", created_at: dt(-1) },
  { id: nid(), username: "huanglei", applicant: "黄磊", leave_type: "事假", start_date: d(1), end_date: d(1), reason: "上午需要去银行办理业务", status: "待审批", approver: "", approve_note: "", created_at: dt(0) },
  { id: nid(), username: "chenchen", applicant: "陈晨", leave_type: "调休", start_date: d(-5), end_date: d(-5), reason: "上周六店铺活动加班调休", status: "已通过", approver: "演示管理员", approve_note: "同意", created_at: dt(-8) },
  { id: nid(), username: "zhaomin", applicant: "赵敏", leave_type: "病假", start_date: d(-2), end_date: d(-2), reason: "感冒发烧就诊", status: "已通过", approver: "演示管理员", approve_note: "注意休息", created_at: dt(-3) },
  { id: nid(), username: "sunli", applicant: "孙丽", leave_type: "年假", start_date: d(-14), end_date: d(-12), reason: "年假出行", status: "已通过", approver: "张伟", approve_note: "", created_at: dt(-20) },
  { id: nid(), username: "machao", applicant: "马超", leave_type: "事假", start_date: d(-9), end_date: d(-9), reason: "临时外出办事", status: "已驳回", approver: "演示管理员", approve_note: "当日有版本发布，请改期", created_at: dt(-10) },
]

const demoOvertimes = [
  { id: nid(), username: "liuyang", applicant: "刘洋", start_at: `${d(-3)} 19:00`, end_at: `${d(-3)} 22:00`, duration: 3, reason: "大促活动页面上线", status: "待审批", approve_note: "", created_at: dt(-3) },
  { id: nid(), username: "xulei", applicant: "徐磊", start_at: `${d(-6)} 18:30`, end_at: `${d(-6)} 21:30`, duration: 3, reason: "月度盘点加班", status: "已通过", approve_note: "同意，注意调休", created_at: dt(-7) },
  { id: nid(), username: "zhulin", applicant: "朱琳", start_at: `${d(-10)} 19:00`, end_at: `${d(-10)} 21:00`, duration: 2, reason: "售后工单集中处理", status: "已通过", approve_note: "", created_at: dt(-11) },
]

const demoReimbursements = [
  { id: nid(), username: "wangfang", applicant: "王芳", type: "差旅费", total: 868, reason: "广州供应商拜访差旅", status: "待审批", approve_note: "", created_at: dt(-1), details: [{ name: "高铁票", amount: 460 }, { name: "住宿", amount: 320 }, { name: "市内交通", amount: 88 }] },
  { id: nid(), username: "zhoujie", applicant: "周杰", type: "办公用品", total: 236, reason: "部门办公耗材采购", status: "待审批", approve_note: "", created_at: dt(0), details: [{ name: "打印纸", amount: 136 }, { name: "签字笔", amount: 100 }] },
  { id: nid(), username: "yangfan", applicant: "杨帆", type: "运费", total: 1250, reason: "海外仓补货物流费", status: "已通过", approve_note: "已付款", created_at: dt(-6), details: [{ name: "头程运费", amount: 1250 }] },
  { id: nid(), username: "guoxin", applicant: "郭欣", type: "招待费", total: 480, reason: "客户来访午餐", status: "已通过", approve_note: "", created_at: dt(-15), details: [{ name: "餐费", amount: 480 }] },
]

const demoHiringRequests = [
  { id: nid(), username: "zhangwei", applicant: "张伟", position_name: "亚马逊运营专员", department: "运营部", headcount: 2, expected_date: d(20), requirement: "1-3 年亚马逊运营经验，熟悉广告投放", status: "待审批", approve_note: "", created_at: dt(-2) },
  { id: nid(), username: "liting", applicant: "李婷", position_name: "行政前台", department: "人事行政部", headcount: 1, expected_date: d(15), requirement: "形象气质佳，沟通能力强", status: "待审批", approve_note: "", created_at: dt(-1) },
  { id: nid(), username: "hujun", applicant: "胡军", position_name: "客服专员", department: "客服部", headcount: 3, expected_date: d(30), requirement: "英语读写能力良好，能接受轮班", status: "已通过", approve_note: "同意，按流程招聘", created_at: dt(-12) },
]

const demoHiringNotices = [
  { id: nid(), title: "招新申请已通过：客服专员 × 3", content: "胡军申请的客服专员（客服部，3 人）已审批通过，请人事部门尽快安排招聘。", created_at: dt(-11), read: false },
]

const demoSupplies = [
  { id: nid(), applicant: "guoxin", item_name: "A4 打印纸", quantity: 5, note: "前台日常使用", status: "待审批", created_at: dt(-1) },
  { id: nid(), applicant: "machao", item_name: "无线鼠标", quantity: 2, note: "新同事入职配置", status: "待审批", created_at: dt(0) },
  { id: nid(), applicant: "zhaomin", item_name: "马克笔（彩色）", quantity: 3, note: "设计部画 storyboard", status: "已通过", created_at: dt(-7) },
  { id: nid(), applicant: "wujing", item_name: "档案盒", quantity: 10, note: "人事档案归档", status: "已通过", created_at: dt(-13) },
]

const demoSmsBindings = [
  { id: nid(), username: "demo", nickname: "演示管理员", phone: "138****0001", created_at: dt(-30) },
  { id: nid(), username: "zhangwei", nickname: "张伟", phone: "138****0002", created_at: dt(-25) },
]
const demoForwarders: { id: number; name: string; phone: string; token: string; enabled: number; remark: string; creator?: string; created_at?: string }[] = [
  // 手机号与真实转发器配置保持一致（展示时脱敏为 191****3155 格式）
  { id: nid(), name: "F账号手机", phone: "19146453155", token: "demo-front-desk-01", enabled: 1, remark: "演示用转发器", creator: "演示管理员", created_at: dt(-5) },
]

const demoSms = [
  { id: nid(), title: "阿里云验证码", content: "验证码 582914，您正在登录演示系统，5 分钟内有效。", phone: "19146453155", read: false, sent_at: dt(0, "10:21") },
  { id: nid(), title: "银行动态验证码", content: "验证码 306488，您正在进行身份验证，请勿泄露。", phone: "19129548647", read: false, sent_at: dt(-1, "16:40") },
  { id: nid(), title: "快递取件码", content: "您的取件码 8-2-3012，已存放至丰巢柜。", phone: "19068610271", read: true, sent_at: dt(-2, "14:05") },
]

// 招聘板块展示数据库灌入的真实简历（TOS 公网 URL，可直接在线查看/下载）
interface DemoInterview {
  id: number; position_id?: number; candidate_id?: number; candidate?: string
  round: number; result: string; situation?: string
  interview_time?: string; interviewer?: string; creator?: string; created_at?: string
}
const demoRecruit: {
  id: number; position_name: string; requirement: string; salary: string
  created_at: string
  candidates: { id: number; name: string; resume_url: string; result: string }[]
  interviews: DemoInterview[]
}[] = [
  {
    id: nid(), position_name: "跨境电商采购助理", requirement: "熟悉跨境电商采购流程，具备供应商谈判能力", salary: "5-7K",
    created_at: dt(-1),
    candidates: [
      { id: nid(), name: "欧甜甜", resume_url: "https://cdn.bxhsrpa.com/uploads/resumes/9851ee075efc41e3b5f39fb14b229754.pdf", result: "待定" },
    ],
    interviews: [],
  },
  {
    id: nid(), position_name: "跨境电商仓库发货专员", requirement: "熟悉仓库发货与库存管理流程", salary: "5-7K",
    created_at: dt(-1),
    candidates: [
      { id: nid(), name: "张明荣", resume_url: "https://cdn.bxhsrpa.com/uploads/resumes/08ef81b37ab24789b42180a91441e882.pdf", result: "待定" },
      { id: nid(), name: "蒋金保", resume_url: "https://cdn.bxhsrpa.com/uploads/resumes/5394cbbcdad3410ca034c7e0ab3cc3ee.pdf", result: "待定" },
      { id: nid(), name: "覃桂甜", resume_url: "https://cdn.bxhsrpa.com/uploads/resumes/6ceb42a8841e4450a07cc59949760e09.pdf", result: "待定" },
    ],
    interviews: [],
  },
]

const demoBackgroundChecks = [
  { id: nid(), name: "李梦瑶", position: "亚马逊运营专员", company: "某跨境电商公司", job_performance: "", resignation_match: "", previous_salary: "9K", status: "待背调", created_at: dt(-2) },
  { id: nid(), name: "陈晓雨", position: "行政前台", company: "某贸易公司", job_performance: "表现良好，无违纪记录", resignation_match: "属实", previous_salary: "6.5K", status: "已通过", created_at: dt(-5) },
]

const demoOnboardings = [
  { id: nid(), name: "陈晓雨", username: "chenxiaoyu", position: "行政前台", department: "人事行政部", entry_date: d(5), status: "待入职", mentor: "李婷", created_at: dt(-3) },
  { id: nid(), name: "刘晓峰", username: "liuxiaofeng", position: "客服专员", department: "客服部", entry_date: d(-20), status: "已入职", mentor: "胡军", created_at: dt(-30) },
]

const demoCandidates = [
  { id: nid(), name: "欧甜甜", position: "跨境电商采购助理", source: "招聘网站", result: "待定", resume_url: "https://cdn.bxhsrpa.com/uploads/resumes/9851ee075efc41e3b5f39fb14b229754.pdf", created_at: dt(-1) },
  { id: nid(), name: "张明荣", position: "跨境电商仓库发货专员", source: "招聘网站", result: "待定", resume_url: "https://cdn.bxhsrpa.com/uploads/resumes/08ef81b37ab24789b42180a91441e882.pdf", created_at: dt(-1) },
  { id: nid(), name: "蒋金保", position: "跨境电商仓库发货专员", source: "招聘网站", result: "待定", resume_url: "https://cdn.bxhsrpa.com/uploads/resumes/5394cbbcdad3410ca034c7e0ab3cc3ee.pdf", created_at: dt(-1) },
  { id: nid(), name: "覃桂甜", position: "跨境电商仓库发货专员", source: "招聘网站", result: "待定", resume_url: "https://cdn.bxhsrpa.com/uploads/resumes/6ceb42a8841e4450a07cc59949760e09.pdf", created_at: dt(-1) },
]

const demoTeaMenus = {
  menus: {
    瑞幸咖啡: [
      { name: "生椰拿铁", price: 16, desc: "经典爆款，椰香浓郁" },
      { name: "厚乳拿铁", price: 15, desc: "" },
      { name: "冰吸生椰拿铁", price: 17, desc: "" },
      { name: "橙C美式", price: 13, desc: "" },
    ],
    喜茶: [
      { name: "多肉葡萄", price: 29, desc: "整颗葡萄果肉" },
      { name: "芝芝芒芒", price: 28, desc: "" },
      { name: "烤黑糖波波牛乳", price: 25, desc: "" },
    ],
    蜜雪冰城: [
      { name: "柠檬水", price: 4, desc: "" },
      { name: "珍珠奶茶", price: 7, desc: "" },
      { name: "摩天脆脆冰淇淋", price: 3, desc: "" },
    ],
  },
  sources: { 瑞幸咖啡: "db", 喜茶: "db", 蜜雪冰城: "db" },
}

const demoTeaOrders = [
  { id: nid(), username: "demo", user_name: "演示管理员", brand: "瑞幸咖啡", status: "已完成", note: "部门下午茶", created_at: dt(-2, "15:00"), items: [{ name: "生椰拿铁", price: 16, quantity: 6 }] },
  { id: nid(), username: "zhangwei", user_name: "张伟", brand: "喜茶", status: "待处理", note: "", created_at: dt(0, "10:30"), items: [{ name: "多肉葡萄", price: 29, quantity: 2 }, { name: "芝芝芒芒", price: 28, quantity: 1 }] },
]

const mkSsRow = (u: typeof demoUsers[number], company: string) => ({
  username: u.username,
  name: u.nickname,
  department: u.department_names,
  company,
  social_tier: "二档",
  social_amount: 1420,
  social_unit_amount: 1080,
  social_person_amount: 340,
  social_status: "已缴纳",
  fund_amount: 620,
  fund_unit_amount: 310,
  fund_person_amount: 310,
  fund_status: "已缴纳",
  note: "",
})

const demoSocialSecurity = demoUsers
  .filter((u) => u.status === "active")
  .map((u, i) => mkSsRow(u, DEMO_COMPANY_OPTIONS[i % DEMO_COMPANY_OPTIONS.length]))

const demoSocialPrice = {
  prices: [
    { item: "一档", amount: 1780 },
    { item: "二档", amount: 1420 },
    { item: "三档", amount: 1180 },
  ],
  unread_changes: [],
}

const demoStaffProfiles = demoUsers.map((u) => ({
  username: u.username,
  nickname: u.nickname,
  ...u.profile,
  hire_date: "2023-07-01",
}))

const demoLeaveQuota = { annual_days: 10, used_days: 3, remaining_days: 7 }
const demoLeaveExt = [
  { leave_id: demoLeaves[0].id, duration: 16, unit: "小时", start_at: `${d(3)} 09:00`, end_at: `${d(4)} 18:00` },
  { leave_id: demoLeaves[2].id, duration: 8, unit: "小时", start_at: `${d(-5)} 09:00`, end_at: `${d(-5)} 18:00` },
]

const demoOaTasks = [
  {
    id: nid(), subject: "组织本月团建活动", body: "统计参与人数并预订场地", publisher_id: 1, publisher_name: "演示管理员",
    platforms: ["其他事务", "招聘安排"], deadline: `${d(7)} 18:00`, priority: "重要", scope: "oa",
    status: "进行中", created_at: dt(-2),
    is_publisher: true, is_assignee: true,
    assignees: [
      { user_id: 3, user_name: "李婷", status: "进行中", completed_at: "" },
      { user_id: 18, user_name: "郭欣", status: "未开始", completed_at: "" },
    ],
    replies: [{ content: "场地初步选定南山区体育馆", sender_name: "李婷", time: dt(-1, "14:00") }],
  },
  {
    id: nid(), subject: "更新员工档案信息", body: "补齐新入职员工的证件与银行卡信息", publisher_id: 1, publisher_name: "演示管理员",
    platforms: ["入职办理", "证件办理"], deadline: `${d(3)} 18:00`, priority: "紧急", scope: "oa",
    status: "未开始", created_at: dt(-1),
    is_publisher: true, is_assignee: false,
    assignees: [{ user_id: 11, user_name: "吴静", status: "未开始", completed_at: "" }],
    replies: [],
  },
  {
    id: nid(), subject: "本月考勤异常核对", body: "核对迟到/缺卡记录并与员工确认", publisher_id: 2, publisher_name: "张伟",
    platforms: ["考勤核对", "加班核对"], deadline: `${d(1)} 18:00`, priority: "普通", scope: "oa",
    status: "进行中", created_at: dt(-4),
    is_publisher: false, is_assignee: true,
    assignees: [{ user_id: 1, user_name: "演示管理员", status: "进行中", completed_at: "" }],
    replies: [],
  },
]

// 绩效/考勤/汇报
const demoReportTypes = [
  { id: 1, name: "日报", sort: 1, enabled: true, due_day: null, sections: [{ name: "今日完成" }, { name: "明日计划" }], allow_attachment: false, rich_text: false },
  { id: 2, name: "周报", sort: 2, enabled: true, due_day: 2, sections: [{ name: "本周总结" }, { name: "下周计划" }], allow_attachment: true, rich_text: false },
  { id: 3, name: "月报", sort: 3, enabled: true, due_day: 5, sections: [{ name: "本月业绩情况" }, { name: "本月工作大纲" }, { name: "本月遇到的问题" }], allow_attachment: true, rich_text: false },
  { id: 4, name: "自由汇报", sort: 4, enabled: true, due_day: null, sections: [{ name: "汇报内容" }], allow_attachment: true, rich_text: true },
]

const mkReport = (i: number) => {
  const u = demoUsers[(i % (demoUsers.length - 1)) + 1]
  const rtypes = ["周报", "月报", "日报"] as const
  const rtype = rtypes[i % 3]
  const sections =
    rtype === "月报"
      ? [
          { name: "本月业绩情况", text: `完成月度销售目标 ${85 + (i * 3) % 15}%，重点客户跟进有序推进。` },
          { name: "本月工作大纲", text: "月初制定计划并拆解到周，中旬集中执行与复盘，月末汇总数据并输出月报。" },
          { name: "本月遇到的问题", text: "跨部门协作响应偏慢，已建议建立固定沟通机制。" },
        ]
      : rtype === "日报"
        ? [
            { name: "今日完成", text: "完成店铺日常运营与数据整理，处理售后工单。" },
            { name: "明日计划", text: "跟进新品上架进度，优化 listing 文案。" },
          ]
        : [
            { name: "本周总结", text: "完成店铺日常运营、广告数据整理与周报输出。" },
            { name: "下周计划", text: "跟进新品上架进度，优化 listing 文案。" },
          ]
  return {
    id: nid(), user_id: u.id, username: u.username, nickname: u.nickname, month: new Date().toISOString().slice(0, 7),
    rtype, title: rtype === "月报" ? "宝鑫华盛科技有限公司工作月报" : rtype === "周报" ? `第 ${i + 1} 周工作汇报` : `${d(0).slice(5)} 工作日报`,
    content: sections.map((s) => `【${s.name}】${s.text}`).join("\n"),
    sections,
    status: i % 5 === 0 ? "草稿" : "已提交",
    attachments: [],
    likes: (i * 2) % 5,
    reads: 3 + ((i * 3) % 9),
    comments:
      i % 3 === 1
        ? [{ nickname: "演示管理员", username: "demo", text: "收到，继续保持，注意跟进节奏。", created_at: dt(-i - 1, "10:20") }]
        : [],
    created_at: dt(-((i * 3) + 1) % 28 - 1),
  }
}

// 用户 1（演示管理员）的示例月报（飞书汇报风格示例数据）
const adminExampleReport = {
  id: nid(), user_id: demoUsers[0].id, username: demoUsers[0].username, nickname: demoUsers[0].nickname,
  month: new Date().toISOString().slice(0, 7),
  rtype: "月报", title: "宝鑫华盛科技有限公司工作月报",
  content:
    "【本月业绩情况】上月主要任务：开发OA系统，泽通第二批项目，维护过往开发项目。\n【本月工作大纲】月初开始开发泽通第二批项目，开发的同时第一批项目泽通对部分需求进行改动，进行了维护，月底泽通五个项目交付完成，继续对oa系统进行开发。\n【本月遇到的问题】项目在多端适配时出现样式不一致问题，已统一部分组件规范后解决。",
  sections: [
    { name: "本月业绩情况", text: "上月主要任务：开发OA系统，泽通第二批项目，维护过往开发项目。" },
    { name: "本月工作大纲", text: "月初开始开发泽通第二批项目，开发的同时第一批项目泽通对部分需求进行改动，进行了维护，月底泽通五个项目交付完成，继续对oa系统进行开发。" },
    { name: "本月遇到的问题", text: "项目在多端适配时出现样式不一致问题，已统一部分组件规范后解决。" },
  ],
  status: "已提交",
  attachments: [],
  likes: 3,
  reads: 6,
  comments: [
    { nickname: "张伟", username: "zhangwei", text: "本月交付很扎实，辛苦了！", created_at: dt(-1, "10:20") },
    { nickname: "李婷", username: "liting", text: "OA 系统新功能大家反馈很好，继续保持。", created_at: dt(-1, "15:42") },
  ],
  created_at: dt(-1),
}

// 每人一条测试月报（宝鑫华盛科技有限公司工作月报）
const mkMonthlyReport = (u: { id: number; username: string; nickname: string }, i: number) => {
  const sections = [
    { name: "本月业绩情况", text: `完成月度目标 ${85 + ((i * 7) % 15)}%，主要工作按计划推进。` },
    { name: "本月工作大纲", text: i % 2 === 0
      ? "月初制定工作计划并拆解到周，中旬集中执行与复盘，月末汇总数据并输出月报。"
      : "本月重点跟进店铺日常运营与活动准备，同步完成了数据整理与周报输出。" },
    { name: "本月遇到的问题", text: i % 3 === 0
      ? "跨部门协作响应偏慢，已建议建立固定沟通机制。"
      : "部分需求变更较多，已在周会中同步优先级并调整排期。" },
  ]
  return {
    id: nid(), user_id: u.id, username: u.username, nickname: u.nickname,
    month: new Date().toISOString().slice(0, 7),
    rtype: "月报", title: "宝鑫华盛科技有限公司工作月报",
    content: sections.map((s) => `【${s.name}】${s.text}`).join("\n"),
    sections,
    status: "已提交",
    attachments: [],
    likes: (i * 2) % 4,
    reads: 4 + ((i * 5) % 8),
    comments: [],
    created_at: dt(-(i % 5) - 1),
  }
}

const demoPerformanceAll = [
  // 用户 1（演示管理员）示例数据
  {
    user_id: demoUsers[0].id,
    username: demoUsers[0].username,
    nickname: demoUsers[0].nickname,
    department: demoUsers[0].department_names,
    scores: [
      { id: nid(), category: "业绩", score: 92, month: new Date().toISOString().slice(0, 7), items: [{ name: "项目交付", value: "5 个" }], remark: "" },
      { id: nid(), category: "协作", score: 90, month: new Date().toISOString().slice(0, 7), items: [], remark: "" },
    ],
    reports: [adminExampleReport, mkMonthlyReport(demoUsers[0], 0), mkReport(2), mkReport(5), mkReport(8)],
  },
  ...demoUsers.slice(1).map((u, i) => ({
  user_id: u.id,
  username: u.username,
  nickname: u.nickname,
  department: u.department_names,
  scores: [
    { id: nid(), category: "业绩", score: 80 + ((i * 3) % 15), month: new Date().toISOString().slice(0, 7), items: [{ name: "销售额", value: `${20 + i * 2} 万` }], remark: "" },
    { id: nid(), category: "协作", score: 85 + ((i * 5) % 10), month: new Date().toISOString().slice(0, 7), items: [], remark: "" },
  ],
  reports: [mkMonthlyReport(u, i + 3), mkReport(i + 1), mkReport(i + 4), mkReport(i + 7)],
  })),
]

const demoAttendance = (month: string) => {
  const records: { date: string; status: string; remark?: string }[] = []
  for (let i = 1; i <= 12; i++) {
    const day = `${month}-${String(i).padStart(2, "0")}`
    const dow = new Date(day).getDay()
    if (dow === 0 || dow === 6) continue
    const st = i % 9 === 0 ? "迟到" : i % 7 === 0 ? "缺卡" : "正常"
    records.push({ date: day, status: st, remark: st === "迟到" ? "地铁故障" : "" })
  }
  return { records, holidays: [] }
}

// 行政机器人分类树（外出/聚餐/接待/耗材/制度/文化建设/来电/自定义通知等）
const mkCat = (category: string, groups: Record<string, { title: string; note?: string; status?: string; assignee?: string }[]>) => ({
  category,
  groups: Object.fromEntries(
    Object.entries(groups).map(([g, items]) => [
      g,
      {
        group: g,
        items: items.map((it) => ({
          id: nid(), title: it.title, note: it.note || "", assignee: it.assignee || "演示管理员",
          status: it.status || "未开始", created_at: dt(-Math.floor(Math.random() * 7) - 1),
        })),
      },
    ]),
  ),
})

const demoTree = {
  categories: [
    mkCat("外出", {
      "市场调研": [
        { title: "华强北市场调研", note: "时间：外部 14:00 ~ 18:00；地址：华强北电子市场；【状态:待审批】", status: "未开始", assignee: "刘洋" },
        { title: "供应商工厂参观", note: "时间：外部 09:00 ~ 17:00；地址：东莞工厂；【状态:待审批】", status: "未开始", assignee: "周杰" },
      ],
      "团建活动": [
        { title: "本月户外团建", note: "时间：外部 09:00 ~ 18:00；地址：梧桐山；【状态:待审批】", status: "未开始", assignee: "李婷" },
      ],
    }),
    mkCat("外出团建", {
      "户外拓展": [
        { title: "梧桐山徒步团建", note: "时间：本月 26 日 09:00 ~ 18:00；地点：梧桐山森林公园；参与 15 人", status: "未开始", assignee: "李婷" },
        { title: "大梅沙海滨骑行", note: "时间：下月 8 日 10:00 ~ 16:00；地点：大梅沙海滨公园", status: "进行中", assignee: "张伟" },
      ],
      "室内团建": [
        { title: "部门密室逃脱", note: "时间：周五 18:30；地点：欢乐海岸密室；已订 3 间主题房", status: "已完成", assignee: "郭欣" },
        { title: "桌游竞技赛", note: "时间：待定；地点：公司多功能厅", status: "未开始", assignee: "赵敏" },
      ],
    }),
    mkCat("公司聚餐", {
      "部门聚餐": [
        { title: "运营部季度聚餐", note: "时间：周五 18:30；地点：演示酒楼", status: "进行中", assignee: "张伟" },
      ],
    }),
    mkCat("客人接待", {
      "商务接待": [
        { title: "供应商来访接待", note: "时间：周三 10:00；地点：公司会议室", status: "已完成", assignee: "郭欣" },
      ],
    }),
    mkCat("公司耗材申请", {
      "办公用品": [
        { title: "A4 打印纸 × 5", note: "前台日常使用；【状态:待审批】", status: "未开始", assignee: "郭欣" },
        { title: "签字笔 × 20", note: "行政备用", status: "已完成", assignee: "李婷" },
      ],
    }),
    mkCat("规章制度", {
      "人事制度": [
        { title: "考勤管理制度（2026 修订版）", note: "迟到 3 次以内不扣款，请全员知悉", status: "已完成" },
        { title: "请假审批流程说明", note: "事假需提前 1 天申请", status: "已完成" },
      ],
    }),
    mkCat("企业文化建设", {
      "员工活动": [
        { title: "生日会筹备（本月）", note: "本月生日员工：赵敏、马超、朱琳", status: "进行中" },
      ],
    }),
    mkCat("来电通知", {
      "未接来电": [
        { title: "未知号码 0755-88** 来电", note: "2026-12-10 15:20，未接来电，建议回访", status: "未开始" },
      ],
      "面试邀约来电": [
        { title: "候选人王志强来电确认面试时间", note: "确认周四 14:00 面试", status: "已完成" },
      ],
    }),
    mkCat("自定义通知", {
      "一般": [
        { title: "下周一晨会改至 10:00", note: "因管理层外出，晨会时间调整", status: "未开始" },
      ],
    }),
    mkCat("请假", {
      "待审批": [
        { title: "刘洋 年假申请", note: d(3) + " ~ " + d(4) + "；【状态:待审批】", status: "未开始", assignee: "刘洋" },
      ],
    }),
  ],
}

const demoNotifications = [
  { id: nid(), title: "本月团建活动报名通知", content: "请有意向的同事于本周五前提交申请。", link: "cat:外出团建", read: false, created_at: dt(-1) },
  { id: nid(), title: "公积金缴纳基数调整说明", content: "自本月起按新年度标准执行。", link: "", read: false, created_at: dt(-3) },
]

// ============ Adapter 安装 ============

type Cfg = { url?: string; method?: string; params?: Record<string, unknown>; data?: unknown }

const list = (rows: unknown[]) => rows

// GET 模拟路由：按注册顺序匹配
const getRoutes: [RegExp, (cfg: Cfg) => unknown][] = [
  [/\/departments\/users\/all$/, () => demoUsers],
  [/\/departments\/users\/batch|\/departments\/users\/\d+/, () => ({})],
  [/\/departments\/regions/, () => list([])],
  [/\/departments\/$/, () => demoDepartments],
  [/\/oa\/summary$/, () => demoSummary],
  [/\/oa\/announcements$/, () => list(demoSummary.announcements)],
  [/\/oa\/leaves$/, (c) => (c.params?.scope === "all" ? demoLeaves : demoLeaves.filter((l) => l.username === me.username || l.status === "待审批"))],
  [/\/oa\/leave-ext\/list$/, () => demoLeaveExt],
  [/\/oa\/leave-quota$/, () => demoLeaveQuota],
  [/\/oa-extra\/leave\/comp-days$/, () => ({ days: 1.5 })],
  [/\/oa-extra\/leave\/attachments-map$/, () => ({})],
  [/\/oa\/overtimes$/, (c) => (c.params?.scope === "all" ? demoOvertimes : demoOvertimes.filter((o) => o.username === me.username))],
  [/\/oa\/reimbursements$/, (c) => (c.params?.scope === "all" ? demoReimbursements : demoReimbursements.filter((r) => r.username === me.username || r.status === "待审批"))],
  [/\/oa\/hiring-requests\/notices$/, () => list(demoHiringNotices)],
  [/\/oa\/hiring-requests$/, (c) => (c.params?.scope === "all" ? demoHiringRequests : demoHiringRequests.filter((h) => h.username === me.username || h.status === "待审批"))],
  [/\/oa\/supplies$/, () => list(demoSupplies)],
  [/\/oa\/sms\/bindings$/, () => list(demoSmsBindings)],
  [/\/oa\/sms\/forwarders$/, () => list(demoForwarders)],
  [/\/oa\/sms$/, () => list(demoSms)],
  [/\/oa\/recruit$/, () => list(demoRecruit)],
  [/\/oa\/background-checks$/, () => list(demoBackgroundChecks)],
  [/\/oa\/onboardings$/, () => list(demoOnboardings)],
  [/\/oa\/candidates\/pool$/, () => list(demoCandidates)],
  [/\/oa\/tea-menus$/, () => demoTeaMenus],
  [/\/oa\/leave-quota$/, () => demoLeaveQuota],
  [/\/oa\/tea-orders$/, () => list(demoTeaOrders)],
  [/\/oa\/social-security$/, () => list(demoSocialSecurity)],
  [/\/oa\/social-price$/, () => demoSocialPrice],
  [/\/oa\/offboard\/notices$/, () => list([])],
  // 简历查看：按 candidate_id/姓名返回真实简历 URL（TOS）
  [/\/oa-extra\/staff\/resume$/, (c) => {
    const cid = Number(c.params?.candidate_id || 0)
    const name = String(c.params?.name || "")
    const all = [
      ...demoRecruit.flatMap((p) => p.candidates.map((cd) => ({ ...cd, position: p.position_name }))),
      ...demoCandidates,
    ]
    const hit = all.find((cd) => (cid && cd.id === cid) || (!cid && name && cd.name === name))
    return { url: (hit as { resume_url?: string } | undefined)?.resume_url || "" }
  }],
  [/\/oa-extra\/staff\/list$/, () => list(demoStaffProfiles)],
  [/\/oa-extra\/staff\/me$/, () => ({ ...me, ...me.profile })],
  [/\/oa-extra\/module-perms$/, () => ({ mine: null, all: [] })],
  [/\/tasks\/users$/, () => demoUsers.map((u) => ({ id: u.id, name: u.nickname, username: u.username }))],
  [/\/tasks\/oa\/published$/, () => list(demoOaTasks)],
  [/\/tasks\/oa\/mine$/, () => list(demoOaTasks)],
  [/\/tasks$/, () => list(demoOaTasks)],
  [/\/performance\/report-types$/, () => list(demoReportTypes)],
  [/\/performance\/all$/, () => list(demoPerformanceAll)],
  [/\/performance\/my$/, () => ({ scores: [], reports: [mkReport(0)] })],
  [/\/performance\/members$/, () => demoUsers.map((u) => ({ id: u.id, name: u.nickname, username: u.username, department: u.department_names }))],
  [/\/performance\/attendance$/, (c) => demoAttendance(String(c.params?.month || new Date().toISOString().slice(0, 7)))],
  [/\/admin-robot\/tree$/, () => demoTree],
  [/\/notifications\/unread-count$/, () => ({ count: demoNotifications.filter((n) => !n.read).length })],
  [/\/notifications\/$/, () => list(demoNotifications)],
  [/\/notify-bots\/(bots|templates|nodes|logs)$/, () => list([])],
  [/\/notify-bots\/preview$/, () => list([])],
]

// 需要拦截的接口前缀（写操作返回成功桩，读操作按路由模拟）
const MOCK_PREFIXES = ["/oa", "/oa-extra", "/admin-robot", "/performance", "/notify-bots", "/departments", "/notifications/", "/tasks"]

let originalAdapter: AxiosAdapter | null = null

const mockResponse = (cfg: any, data: unknown) => ({
  data: { success: true, data },
  status: 200,
  statusText: "OK",
  headers: {},
  config: cfg,
  request: {},
})

const mockError = (cfg: any, status: number, detail: string) => {
  const err: any = new Error(detail)
  err.response = { status, data: { detail }, config: cfg }
  err.config = cfg
  throw err
}

const demoAdapter = async (cfg: any) => {
  // 文件下载类请求（导出/附件）不走模拟，直接交给原生 adapter
  if (cfg.responseType === "blob" || cfg.responseType === "arraybuffer") {
    return originalAdapter!(cfg)
  }
  const url: string = (cfg.url || "").replace(/^https?:\/\/[^/]+/, "")
  const path = url.replace(/^\/api/, "")
  const method = (cfg.method || "get").toLowerCase()
  if (MOCK_PREFIXES.some((p) => path.startsWith(p))) {
    if (method === "get") {
      for (const [re, handler] of getRoutes) {
        if (re.test(path)) return mockResponse(cfg, handler(cfg))
      }
      // 未注册的 GET 也返回空数据，避免 demo 报错
      return mockResponse(cfg, null)
    }
    // 写操作：按接口做内存态处理（面试记录/短信转发器等，保证 demo 内刷新可见），其余返回成功桩
    const body = (() => {
      try { return typeof cfg.data === "string" ? JSON.parse(cfg.data || "{}") : cfg.data || {} } catch { return {} }
    })()
    // 短信转发器配置：内存态增删改（demo）
    const mFwd = path.match(/^\/oa\/sms\/forwarders(?:\/(\d+))?$/)
    if (mFwd) {
      if (method === "post") {
        const token = String(body.token || "").trim() || `demo${Math.random().toString(16).slice(2, 18)}`
        if (demoForwarders.some((x) => x.token === token)) return mockError(cfg, 400, "URL 标识已存在，请换一个")
        const row = {
          id: nid(), name: body.name || "转发器", phone: body.phone || "", token,
          enabled: body.enabled === false ? 0 : 1, remark: body.remark || "",
          creator: me.nickname, created_at: dt(0),
        }
        demoForwarders.unshift(row)
        return mockResponse(cfg, { id: row.id, token: row.token })
      }
      const fid = Number(mFwd[1] || 0)
      const row = demoForwarders.find((x) => x.id === fid)
      if (method === "patch") {
        if (row) Object.assign(row, {
          ...(body.name ? { name: body.name } : {}),
          ...(body.phone !== undefined ? { phone: body.phone } : {}),
          ...(body.token ? { token: body.token } : {}),
          ...(body.remark !== undefined ? { remark: body.remark } : {}),
          ...(body.enabled !== undefined ? { enabled: body.enabled ? 1 : 0 } : {}),
        })
        return mockResponse(cfg, row || {})
      }
      if (method === "delete") {
        const i = demoForwarders.findIndex((x) => x.id === fid)
        if (i >= 0) demoForwarders.splice(i, 1)
        return mockResponse(cfg, {})
      }
    }
    // 开始面试：为岗位下每位候选人生成一条待面试记录（返回 created 数量，与真实接口一致）
    const mStart = path.match(/^\/oa\/recruit\/(\d+)\/interviews$/)
    if (method === "post" && mStart) {
      const pos = demoRecruit.find((p) => p.id === Number(mStart[1]))
      if (pos) {
        const round = Number(body.round || 1)
        const created = (pos.candidates || []).map((cd) => ({
          id: nid(), position_id: pos.id, candidate_id: cd.id, candidate: cd.name,
          round, result: body.result || "待面试", situation: body.situation || "",
          interview_time: "", interviewer: "", creator: me.nickname, created_at: dt(0),
        }))
        pos.interviews.push(...created)
        return mockResponse(cfg, { created: created.length })
      }
      return mockResponse(cfg, { created: 0 })
    }
    // 编辑面试记录
    const mUpd = path.match(/^\/oa\/recruit\/interviews\/(\d+)$/)
    if (method === "patch" && mUpd) {
      const id = Number(mUpd[1])
      for (const p of demoRecruit) {
        const iv = (p.interviews || []).find((x) => x.id === id)
        if (iv) {
          Object.assign(iv, {
            ...(body.result !== undefined ? { result: body.result } : {}),
            ...(body.situation !== undefined ? { situation: body.situation } : {}),
            ...(body.interview_time !== undefined ? { interview_time: body.interview_time } : {}),
            ...(body.interviewer !== undefined ? { interviewer: body.interviewer } : {}),
          })
          return mockResponse(cfg, iv)
        }
      }
      return mockResponse(cfg, {})
    }
    // 删除面试记录
    if (method === "delete" && mUpd) {
      const id = Number(mUpd[1])
      for (const p of demoRecruit) {
        const idx = (p.interviews || []).findIndex((x) => x.id === id)
        if (idx >= 0) {
          p.interviews.splice(idx, 1)
          return mockResponse(cfg, {})
        }
      }
      return mockResponse(cfg, {})
    }
    return mockResponse(cfg, { id: nid() })
  }
  // blob 导出类接口（demo 内不下载真实文件）
  return originalAdapter!(cfg)
}

/** demo mock 总开关：2026-12-15 demo 数据已全部迁移至真实数据库（租户6），
 * 关闭前端 mock 拦截，避免 mock 旧数据遮蔽真实接口返回（如下午茶菜单/点单） */
const DEMO_MOCK_ENABLED = false

/** 按当前登录身份安装/卸载 demo 适配器（在 AuthContext 中调用） */
export const installDemoMock = (user?: { tenant_id?: number | null; username?: string } | null) => {
  if (!DEMO_MOCK_ENABLED) {
    if (originalAdapter) {
      apiClient.defaults.adapter = originalAdapter
      originalAdapter = null
    }
    return
  }
  if (isDemoUser(user)) {
    if (!originalAdapter) originalAdapter = axios.getAdapter(apiClient.defaults.adapter)
    apiClient.defaults.adapter = demoAdapter
  } else if (originalAdapter) {
    apiClient.defaults.adapter = originalAdapter
    originalAdapter = null
  }
}
