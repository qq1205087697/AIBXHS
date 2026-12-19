import React, { useEffect, useState } from "react"
import {
  Card,
  Button,
  Form,
  Input,
  Select,
  DatePicker,
  Table,
  Tag,
  Space,
  Typography,
  Modal,
  message,
  Popconfirm,
  Progress,
  Empty,
} from "antd"
import {
  PlusOutlined,
  SendOutlined,
  ReloadOutlined,
  ClockCircleOutlined,
  FileTextOutlined,
  CheckCircleOutlined,
  TagsOutlined,
  UserOutlined,
} from "@ant-design/icons"
import dayjs from "dayjs"
import apiClient, { oaApi, teamBuildingApi } from "../api"
import { useAuth } from "../contexts/AuthContext"

const { Text } = Typography
const { TextArea } = Input

// 管理级角色（与 OA 其他模块口径一致：admin/HR 可处理打印需求、可见全部任务）
const isAdminRoleLocal = (role?: string | null) =>
  ["admin", "administrator", "hr"].includes(String(role || "").toLowerCase())

interface FeedbackItem {
  name: string
  status: "done" | "in_progress" | "received" | "none"
  content: string
  time: string
}

interface OaTaskItem {
  id: number
  title: string
  description: string
  eventTypes: string[]
  assignees: string[]
  assigner: string
  priority: string
  deadline: string
  created_at: string
  is_publisher: boolean
  feedbacks: FeedbackItem[]
}

// 人事行政版事件类型（不涉及业务）
export const OA_EVENT_TYPES = [
  "入职办理",
  "离职办理",
  "考勤核对",
  "社保公积金",
  "请假审批",
  "加班核对",
  "报销审批",
  "招聘安排",
  "培训安排",
  "绩效考核",
  "证件办理",
  "其他事务",
]

// 优先级前后端映射（前端 high/medium/low ↔ 后端 紧急/重要/普通）
const PRIO_TO_CN: Record<string, string> = { high: "紧急", medium: "重要", low: "普通" }
const CN_TO_PRIO: Record<string, string> = { 紧急: "high", 重要: "medium", 普通: "low" }
const ASSIGNEE_STATUS_MAP: Record<string, FeedbackItem["status"]> = {
  未开始: "received",
  进行中: "in_progress",
  已完成: "done",
}

const priorityConfig: Record<string, { color: string; label: string }> = {
  high: { color: "red", label: "紧急" },
  medium: { color: "orange", label: "重要" },
  low: { color: "blue", label: "普通" },
}

const statusConfig: Record<string, { color: string; label: string }> = {
  pending: { color: "default", label: "待开始" },
  in_progress: { color: "processing", label: "进行中" },
  done: { color: "success", label: "已完成" },
}

const feedbackStatusConfig: Record<FeedbackItem["status"], { color: string; label: string }> = {
  done: { color: "success", label: "已完成" },
  in_progress: { color: "processing", label: "进行中" },
  received: { color: "cyan", label: "未开始" },
  none: { color: "default", label: "未反馈" },
}

const feedbackProgressWeight: Record<FeedbackItem["status"], number> = {
  done: 100,
  in_progress: 50,
  received: 0,
  none: 0,
}

// 任务进度按接收人状态自动汇总（平均值）
const computeTaskProgress = (task: OaTaskItem): number => {
  const fbs = task.feedbacks
  if (fbs.length === 0) return 0
  const sum = fbs.reduce((acc, fb) => acc + feedbackProgressWeight[fb.status], 0)
  return Math.round(sum / fbs.length)
}

// 团建任务标记（展示时剔除，逻辑层保留用于关联活动）
const stripTbMarker = (s: string) => (s || "").replace(/\s*#TB:\d+#\s*/, "").trim()

// 任务状态由进度自动推导：0% → 待开始；100% → 已完成；其余 → 进行中
const deriveTaskStatus = (task: OaTaskItem): "pending" | "in_progress" | "done" => {
  const progress = computeTaskProgress(task)
  if (progress >= 100) return "done"
  if (progress > 0) return "in_progress"
  return "pending"
}

// 后端任务数据 → 前端 OaTaskItem（事件类型复用 platforms 字段存储）
const mapApiTask = (t: Record<string, unknown>): OaTaskItem => {
  const assignees = (t.assignees as Record<string, unknown>[] | undefined) || []
  const replies = (t.replies as Record<string, unknown>[] | undefined) || []
  return {
    id: t.id as number,
    title: (t.subject as string) || "",
    description: (t.body as string) || "",
    eventTypes: Array.isArray(t.platforms) ? (t.platforms as string[]) : [],
    assignees: assignees.map((a) => (a.user_name as string) || "").filter(Boolean),
    assigner: (t.assigner as string) || "",
    priority: CN_TO_PRIO[t.priority as string] || "medium",
    deadline: ((t.deadline as string) || "").slice(0, 10) || "-",
    created_at: (t.created_at as string) || "",
    is_publisher: !!t.is_publisher,
    feedbacks: assignees.map((a) => {
      const name = (a.user_name as string) || ""
      const myReply = replies.filter((r) => r.sender_name === name).pop()
      return {
        name,
        status: ASSIGNEE_STATUS_MAP[a.status as string] || "received",
        content: (myReply?.content as string) || "",
        time:
          (a.completed_at as string) ||
          (myReply?.time as string) ||
          "",
      }
    }),
  }
}

// 事件类型标签
const eventTypeTags = (types: string[], size: "small" | "default" = "default") =>
  types.length > 0 ? (
    <Space size={4} wrap>
      {types.map((t) => (
        <Tag key={t} color="geekblue" style={{ marginInlineEnd: 0, fontSize: size === "small" ? 12 : undefined }}>
          <TagsOutlined style={{ marginRight: 3 }} />
          {t}
        </Tag>
      ))}
    </Space>
  ) : (
    <Text type="secondary">-</Text>
  )

/**
 * 人事行政版发布任务板块
 * - 完整模式（compact=false）：统计卡片 + 任务表格 + 新建/编辑/详情弹窗（通知中心用）
 * - 紧凑模式（compact=true）：任务栏卡片，展示与我相关的任务（工作台用）
 */
const OaPublishTask: React.FC<{ compact?: boolean }> = ({ compact = false }) => {
  const { user } = useAuth()
  const isAdmin = isAdminRoleLocal(user?.role)
  const [tasks, setTasks] = useState<OaTaskItem[]>([])
  const [loading, setLoading] = useState(true)
  const [modalOpen, setModalOpen] = useState(false)
  const [detailTask, setDetailTask] = useState<OaTaskItem | null>(null)
  // 打印需求（并入任务中心：管理员/HR 可见待打印并处理）
  const [pendingPrints, setPendingPrints] = useState<any[]>([])
  // 团建任务：关联的团建活动（弹窗内可报名）
  const [tbInfo, setTbInfo] = useState<any | null>(null)
  const [tbLoading, setTbLoading] = useState(false)

  // 任务描述里的团建标记 → 关联团建活动
  const tbIdOf = (t: OaTaskItem | null): number | null => {
    const m = t?.description?.match(/#TB:(\d+)#/)
    return m ? Number(m[1]) : null
  }

  useEffect(() => {
    const id = tbIdOf(detailTask)
    setTbInfo(null)
    if (!id) return
    setTbLoading(true)
    teamBuildingApi
      .list()
      .then((r: any) => {
        const acts: any[] = r?.data?.data || []
        const a = acts.find((x) => x.id === id)
        setTbInfo(a || null)
      })
      .catch(() => setTbInfo(null))
      .finally(() => setTbLoading(false))
  }, [detailTask])

  const tbSignup = async () => {
    if (!tbInfo) return
    setTbLoading(true)
    try {
      const r: any = await teamBuildingApi.signup(tbInfo.id)
      message.success(r?.data?.data?.message || "操作成功")
      const res: any = await teamBuildingApi.list()
      const acts: any[] = res?.data?.data || []
      setTbInfo(acts.find((x) => x.id === tbInfo.id) || null)
    } catch (e: any) {
      message.error(e?.response?.data?.detail || "操作失败")
    } finally {
      setTbLoading(false)
    }
  }

  const [editingTask, setEditingTask] = useState<OaTaskItem | null>(null)
  const [form] = Form.useForm()
  // 同租户在职用户（选择负责人用）
  const [userOptions, setUserOptions] = useState<{ label: string; value: string }[]>([])
  // 姓名 → user_id 映射（落库时转换为接收人ID）
  const [nameToId, setNameToId] = useState<Record<string, number>>({})

  // 加载负责人选项（同租户在职用户）
  const loadUsers = () => {
    apiClient
      .get("/tasks/users")
      .then((res) => {
        const users: { id: number; name: string }[] = res.data?.data || []
        const map: Record<string, number> = {}
        users.forEach((u) => {
          if (u.name) map[u.name] = u.id
        })
        setNameToId(map)
        setUserOptions(users.filter((u) => u.name).map((u) => ({ label: u.name, value: u.name })))
      })
      .catch(() => {
        // 加载失败时新建任务时再提示
      })
  }

  // 加载任务列表：完整模式取我派发的，紧凑模式取与我相关的
  const loadTasks = () => {
    setLoading(true)
    apiClient
      .get(compact ? "/tasks/oa/mine" : "/tasks/oa/published")
      .then((res) => {
        const data = res.data?.data
        const list = Array.isArray(data) ? data.map(mapApiTask) : []
        // 新任务在上：按发布时间倒序（无时间时按 id 倒序兜底）
        list.sort((a, b) => {
          const ta = String(a.created_at || "")
          const tb = String(b.created_at || "")
          if (ta !== tb) return tb.localeCompare(ta)
          return (Number(b.id) || 0) - (Number(a.id) || 0)
        })
        setTasks(list)
        setLoading(false)
      })
      .catch(() => {
        setLoading(false)
        if (!compact) message.error("任务列表加载失败，请点击刷新重试")
      })
  }

  // 加载打印需求（并入任务中心，管理员/HR）
  const loadPrints = () => {
    if (!isAdmin) {
      setPendingPrints([])
      return
    }
    oaApi
      .listAdminDocs()
      .then((res: any) => {
        const list: any[] = res?.data?.data || res?.data || []
        const pending = list
          .filter((x) => x.category === "打印需求" && (x.status || "待打印") === "待打印")
          .sort((a, b) => {
            const ta = String(a.created_at || "")
            const tb = String(b.created_at || "")
            if (ta !== tb) return tb.localeCompare(ta)
            return (Number(b.id) || 0) - (Number(a.id) || 0)
          })
        setPendingPrints(pending)
      })
      .catch(() => setPendingPrints([]))
  }

  // 标记已打印并刷新
  const markPrinted = async (id: number) => {
    try {
      await oaApi.setAdminDocStatus(id, "已打印")
      message.success("已标记为已打印")
      loadPrints()
    } catch (e: any) {
      message.error(e?.response?.data?.detail || "操作失败")
    }
  }

  // 打印需求列表（任务中心内展示）
  const renderPrintItems = (max: number) => {
    const shown = pendingPrints.slice(0, max)
    if (!isAdmin) return null
    return (
      <div style={{ marginBottom: pendingPrints.length > 0 ? 10 : 0 }}>
        {pendingPrints.length > 0 && (
          <div style={{ padding: "6px 0", fontWeight: 600 }}>
            打印需求（待处理 {pendingPrints.length}）
          </div>
        )}
        {shown.map((p) => (
          <div
            key={p.id}
            style={{
              borderBottom: "1px solid #f0f0f0",
              background: "#fffbe6",
              borderRadius: 6,
              padding: "8px 10px",
              marginBottom: 6,
            }}
          >
            <div style={{ display: "flex", justifyContent: "space-between", gap: 8, alignItems: "center", flexWrap: "wrap" }}>
              <Space wrap size={6}>
                <Text strong>{p.title}</Text>
                <Tag color="gold" style={{ marginInlineEnd: 0 }}>打印需求</Tag>
                <Text type="secondary" style={{ fontSize: 12 }}>
                  {p.requester_name || p.requester}
                </Text>
                {p.created_at && (
                  <Text type="secondary" style={{ fontSize: 12 }}>{String(p.created_at).slice(5, 16)}</Text>
                )}
              </Space>
              <Space size={4}>
                {p.file_url && (
                  <a href={p.file_url} target="_blank" rel="noreferrer">
                    <Button size="small">查看附件</Button>
                  </a>
                )}
                <Button size="small" type="primary" onClick={() => markPrinted(p.id)}>
                  标记已打印
                </Button>
              </Space>
            </div>
            {p.note && (
              <div style={{ fontSize: 12, color: "#8c8c8c", marginTop: 2 }}>
                打印要求：{p.note}
              </div>
            )}
          </div>
        ))}
      </div>
    )
  }

  useEffect(() => {
    loadTasks()
    loadUsers()
    loadPrints()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [compact])

  // 打开新建弹窗
  const openCreateModal = () => {
    setEditingTask(null)
    form.resetFields()
    setModalOpen(true)
  }

  // 打开编辑弹窗（回填任务内容与负责人）
  const openEditModal = (record: OaTaskItem) => {
    setEditingTask(record)
    form.setFieldsValue({
      title: record.title,
      description: record.description,
      eventTypes: record.eventTypes,
      assignees: record.assignees,
      priority: record.priority,
      deadline: /^\d{4}-\d{2}-\d{2}$/.test(record.deadline) ? dayjs(record.deadline) : undefined,
    })
    setModalOpen(true)
  }

  // 发布/保存任务
  const handleSubmit = async () => {
    try {
      const values = await form.validateFields()
      const selectedNames: string[] = values.assignees || []
      const assigneeIds = selectedNames.map((n) => nameToId[n]).filter(Boolean)
      if (selectedNames.length > 0 && assigneeIds.length === 0) {
        message.warning("所选负责人未关联系统用户，请重新选择负责人")
        return
      }
      const payload = {
        subject: values.title,
        body: values.description || "",
        deadline: values.deadline ? values.deadline.format("YYYY-MM-DD") : null,
        priority: PRIO_TO_CN[values.priority] || "普通",
        platforms: values.eventTypes || [],
        assignee_ids: assigneeIds,
        scope: "oa",
      }
      try {
        if (editingTask) {
          await apiClient.put(`/tasks/${editingTask.id}`, payload)
          message.success("任务已更新")
        } else {
          await apiClient.post("/tasks", payload)
          message.success("任务发布成功")
        }
        setModalOpen(false)
        setEditingTask(null)
        form.resetFields()
        loadTasks()
      } catch {
        message.error("保存任务失败，请稍后重试")
      }
    } catch {
      // 校验失败，不处理
    }
  }

  // 删除任务
  const handleDelete = (id: number) => {
    apiClient
      .delete(`/tasks/${id}`)
      .then(() => {
        message.success("任务已删除")
        loadTasks()
      })
      .catch(() => message.error("删除任务失败，请稍后重试"))
  }

  const columns = [
    {
      title: "任务标题",
      dataIndex: "title",
      key: "title",
      width: 220,
      render: (text: string, record: OaTaskItem) => (
        <div>
          <Text strong>{text}</Text>
          {record.description && (
            <div>
              <Text type="secondary" style={{ fontSize: 12 }}>
                {(() => {
                  const d = stripTbMarker(record.description)
                  return d.length > 40 ? d.slice(0, 40) + "…" : d
                })()}
              </Text>
            </div>
          )}
        </div>
      ),
    },
    {
      title: "事件类型",
      key: "eventTypes",
      width: 220,
      render: (_: unknown, record: OaTaskItem) => eventTypeTags(record.eventTypes),
    },
    {
      title: "发起人",
      dataIndex: "assigner",
      key: "assigner",
      width: 180,
      render: (name: string) =>
        name ? (
          <Tag style={{ marginInlineEnd: 0 }}>
            <UserOutlined style={{ marginRight: 3 }} />
            {name}
          </Tag>
        ) : (
          <Text type="secondary">-</Text>
        ),
    },
    {
      title: "优先级",
      dataIndex: "priority",
      key: "priority",
      width: 80,
      render: (val: string) => (
        <Tag color={priorityConfig[val]?.color}>{priorityConfig[val]?.label || val}</Tag>
      ),
    },
    {
      title: "状态",
      key: "status",
      width: 80,
      render: (_: unknown, record: OaTaskItem) => {
        const st = statusConfig[deriveTaskStatus(record)]
        return <Tag color={st?.color}>{st?.label}</Tag>
      },
    },
    {
      title: "截止日期",
      dataIndex: "deadline",
      key: "deadline",
      width: 110,
      render: (val: string) => (
        <Space size={4}>
          <ClockCircleOutlined style={{ color: "#8c8c8c" }} />
          <span>{val}</span>
        </Space>
      ),
    },
    {
      title: "进度",
      key: "progress",
      width: 120,
      render: (_: unknown, record: OaTaskItem) => (
        <Progress
          percent={computeTaskProgress(record)}
          size="small"
          style={{ maxWidth: 100 }}
        />
      ),
    },
    {
      title: "发布时间",
      dataIndex: "created_at",
      key: "created_at",
      width: 140,
    },
    {
      title: "操作",
      key: "action",
      width: 110,
      render: (_: unknown, record: OaTaskItem) => (
        <Space size={0}>
          <Button
            type="link"
            size="small"
            disabled={!record.is_publisher}
            onClick={(e) => {
              e.stopPropagation()
              openEditModal(record)
            }}
          >
            编辑
          </Button>
          {record.is_publisher && (
            <Popconfirm
              title="确定删除该任务吗？"
              onConfirm={() => handleDelete(record.id)}
              onPopupClick={(e) => e.stopPropagation()}
            >
              <Button
                type="link"
                size="small"
                danger
                onClick={(e) => e.stopPropagation()}
              >
                删除
              </Button>
            </Popconfirm>
          )}
        </Space>
      ),
    },
  ].filter((c) => {
    if (!compact) return true
    // 紧凑模式只保留核心列
    const key = String(c.key ?? (c as { dataIndex?: string }).dataIndex ?? "")
    return ["title", "eventTypes", "assigner", "priority", "deadline"].includes(key)
  })

  // 紧凑模式：工作台任务栏（与我相关的任务）
  if (compact) {
    const hasContent = tasks.length > 0 || (isAdmin && pendingPrints.length > 0)
    return (
      <>
        <Card
          size="small"
          title="任务中心"
          style={{ height: "100%" }}
          extra={
            <Space size={8}>
              <Button size="small" type="primary" icon={<PlusOutlined />} onClick={openCreateModal}>
                新建任务
              </Button>
            </Space>
          }
        >
          {loading ? (
            <div style={{ textAlign: "center", padding: "16px 0", color: "#8c8c8c" }}>加载中…</div>
          ) : !hasContent ? (
            <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="暂无与我相关的任务" />
          ) : (
            <div className="oa-approval-scroll">
              {renderPrintItems(999)}
              {tasks.map((t) => {
                const st = statusConfig[deriveTaskStatus(t)]
                return (
                  <div
                    key={t.id}
                    onClick={() => setDetailTask(t)}
                    style={{
                      padding: "8px 0",
                      borderBottom: "1px solid #f0f0f0",
                      cursor: "pointer",
                    }}
                  >
                    <Space wrap size={6}>
                      <Text strong>{t.title}</Text>
                      {t.eventTypes.slice(0, 2).map((et) => (
                        <Tag key={et} color="geekblue" style={{ marginInlineEnd: 0, fontSize: 12 }}>
                          {et}
                        </Tag>
                      ))}
                      <Tag color={priorityConfig[t.priority]?.color} style={{ marginInlineEnd: 0 }}>
                        {priorityConfig[t.priority]?.label}
                      </Tag>
                      <Tag color={st?.color} style={{ marginInlineEnd: 0 }}>{st?.label}</Tag>
                      <Text type="secondary" style={{ fontSize: 12 }}>
                        <ClockCircleOutlined style={{ marginRight: 2 }} />
                        {t.deadline}
                      </Text>
                      {t.assigner && (
                        <Text type="secondary" style={{ fontSize: 12 }}>
                          发起人：{t.assigner}
                        </Text>
                      )}
                    </Space>
                  </div>
                )
              })}
            </div>
          )}
          {tasks.length > 5 && (
            <div style={{ paddingTop: 8, textAlign: "center" }}>
              <Text type="secondary" style={{ fontSize: 12 }}>
                共 {tasks.length} 条任务，前往通知中心 · 任务中心查看全部
              </Text>
            </div>
          )}
        </Card>

        {/* 工作台共用的新建/详情弹窗（与完整模式一致） */}
        {renderModals()}
      </>
    )
  }

  // 完整模式：统计卡片 + 任务表格
  const stats = {
    total: tasks.length,
    pending: tasks.filter((t) => deriveTaskStatus(t) === "pending").length,
    inProgress: tasks.filter((t) => deriveTaskStatus(t) === "in_progress").length,
    done: tasks.filter((t) => deriveTaskStatus(t) === "done").length,
  }

  function renderModals() {
    return (
      <>
        {/* 新建/编辑任务弹窗 */}
        <Modal
          title={editingTask ? "编辑任务" : "新建任务"}
          open={modalOpen}
          onCancel={() => {
            setModalOpen(false)
            setEditingTask(null)
          }}
          footer={null}
          width={680}
          destroyOnHidden
        >
          <Form form={form} layout="vertical" style={{ marginTop: 8 }}>
            <Form.Item
              name="title"
              label="任务标题"
              rules={[{ required: true, message: "请输入任务标题" }]}
            >
              <Input placeholder="请输入任务标题" maxLength={50} />
            </Form.Item>
            <Form.Item name="description" label="任务描述">
              <TextArea placeholder="请输入任务描述（选填）" rows={3} maxLength={200} showCount />
            </Form.Item>
            <div style={{ display: "flex", gap: 12 }}>
              <Form.Item
                name="eventTypes"
                label="事件类型"
                style={{ flex: 1 }}
                rules={[{ required: true, message: "请选择事件类型" }]}
              >
                <Select
                  mode="multiple"
                  allowClear
                  placeholder="请选择事件类型（人事行政事务，可多选）"
                  maxTagCount="responsive"
                  optionFilterProp="label"
                  options={OA_EVENT_TYPES.map((t) => ({ label: t, value: t }))}
                />
              </Form.Item>
              <Form.Item
                name="assignees"
                label="负责人"
                style={{ flex: 1 }}
                rules={[{ required: true, message: "请选择负责人" }]}
              >
                <Select
                  mode="multiple"
                  allowClear
                  placeholder="请选择负责人（系统在职用户，可多选）"
                  maxTagCount="responsive"
                  optionFilterProp="label"
                  options={userOptions}
                />
              </Form.Item>
            </div>
            <div style={{ display: "flex", gap: 12 }}>
              <Form.Item
                name="priority"
                label="优先级"
                style={{ flex: 1 }}
                initialValue="low"
                rules={[{ required: true, message: "请选择优先级" }]}
              >
                <Select
                  options={[
                    { label: "紧急", value: "high" },
                    { label: "重要", value: "medium" },
                    { label: "普通", value: "low" },
                  ]}
                />
              </Form.Item>
              <Form.Item name="deadline" label="截止日期" style={{ flex: 1 }}>
                <DatePicker style={{ width: "100%" }} placeholder="请选择截止日期" />
              </Form.Item>
            </div>
            <Form.Item style={{ marginBottom: 0, textAlign: "right" }}>
              <Space>
                <Button
                  onClick={() => {
                    setModalOpen(false)
                    setEditingTask(null)
                  }}
                >
                  取消
                </Button>
                <Button type="primary" icon={<SendOutlined />} onClick={handleSubmit}>
                  {editingTask ? "保存修改" : "发布任务"}
                </Button>
              </Space>
            </Form.Item>
          </Form>
        </Modal>

        {/* 任务详情弹窗 */}
        <Modal
          title={
            <Space size={8}>
              <FileTextOutlined style={{ color: "#1677ff" }} />
              <span>{detailTask?.title}</span>
            </Space>
          }
          open={!!detailTask}
          onCancel={() => setDetailTask(null)}
          footer={
            <Space>
              <Button onClick={() => setDetailTask(null)}>关闭</Button>
              {tbInfo && (
                <Button
                  type="primary"
                  loading={tbLoading}
                  danger={tbInfo.my_signed}
                  disabled={tbInfo.status !== "报名中" || (!tbInfo.my_signed && (tbInfo.max_people || 0) > 0 && tbInfo.signup_count >= tbInfo.max_people)}
                  onClick={tbSignup}
                >
                  {tbInfo.my_signed
                    ? "取消报名"
                    : (tbInfo.max_people || 0) > 0 && tbInfo.signup_count >= tbInfo.max_people
                      ? "已满员"
                      : "参加活动"}
                </Button>
              )}
              {detailTask?.is_publisher && (
                <Button
                  type="primary"
                  onClick={() => {
                    const target = detailTask
                    setDetailTask(null)
                    if (target) openEditModal(target)
                  }}
                >
                  编辑任务
                </Button>
              )}
            </Space>
          }
          width={640}
          destroyOnHidden
        >
          {detailTask && (
            <>
              {/* 团建活动信息卡 */}
              {tbIdOf(detailTask) && (
                <div
                  style={{
                    border: "1px solid #91caff",
                    background: "#e6f4ff",
                    borderRadius: 8,
                    padding: "10px 14px",
                    marginBottom: 12,
                    fontSize: 13,
                  }}
                >
                  {tbLoading ? (
                    <Text type="secondary">团建活动信息加载中…</Text>
                  ) : tbInfo ? (
                    <>
                      <div style={{ fontWeight: 600, marginBottom: 4 }}>
                        团建活动：{tbInfo.title}
                        <Tag style={{ marginLeft: 8 }} color={tbInfo.status === "报名中" ? "blue" : "default"}>
                          {tbInfo.status}
                        </Tag>
                      </div>
                      <div>时间：{tbInfo.start_at || "待定"} ~ {tbInfo.end_at || "待定"}</div>
                      <div>地点：{tbInfo.location || "待定"}　预算：{tbInfo.budget ? `${tbInfo.budget} 元/人` : "—"}</div>
                      <div>
                        已报名 {tbInfo.signup_count}
                        {tbInfo.max_people ? ` / ${tbInfo.max_people}` : ""} 人
                        {tbInfo.deadline ? `　报名截止：${tbInfo.deadline}` : ""}
                      </div>
                      {tbInfo.signups?.length > 0 && (
                        <div style={{ marginTop: 4 }}>
                          <Space size={4} wrap>
                            {tbInfo.signups.map((s: any) => (
                              <Tag key={s.username} style={{ marginInlineEnd: 0 }}>
                                {s.name || s.username}
                              </Tag>
                            ))}
                          </Space>
                        </div>
                      )}
                    </>
                  ) : (
                    <Text type="secondary">关联的团建活动不存在或已被删除</Text>
                  )}
                </div>
              )}
              {/* 基本信息 */}
              <div
                style={{
                  display: "flex",
                  gap: 12,
                  flexWrap: "wrap",
                  alignItems: "center",
                  marginBottom: 12,
                }}
              >
                <Tag color={priorityConfig[detailTask.priority]?.color}>
                  {priorityConfig[detailTask.priority]?.label}
                </Tag>
                <Tag color={statusConfig[deriveTaskStatus(detailTask)]?.color}>
                  {statusConfig[deriveTaskStatus(detailTask)]?.label}
                </Tag>
                <Text type="secondary" style={{ fontSize: 13 }}>
                  <ClockCircleOutlined style={{ marginRight: 4 }} />
                  截止：{detailTask.deadline}
                </Text>
                <Text type="secondary" style={{ fontSize: 13 }}>
                  发布于 {detailTask.created_at}
                </Text>
              </div>

              {/* 任务描述 */}
              <div
                style={{
                  background: "#fafafa",
                  borderRadius: 8,
                  padding: "10px 14px",
                  marginBottom: 14,
                }}
              >
                <Text type="secondary" style={{ fontSize: 12 }}>
                  任务描述
                </Text>
                <div style={{ marginTop: 4 }}>
                  {stripTbMarker(detailTask.description) || <Text type="secondary">暂无描述</Text>}
                </div>
              </div>

              {/* 事件类型与负责人 */}
              <div style={{ marginBottom: 14 }}>
                <Text type="secondary" style={{ fontSize: 12 }}>
                  事件类型
                </Text>
                <div style={{ marginTop: 6, marginBottom: 10 }}>
                  {eventTypeTags(detailTask.eventTypes)}
                </div>
                <Text type="secondary" style={{ fontSize: 12 }}>
                  发起人
                </Text>
                <div style={{ marginTop: 6 }}>
                  {detailTask.assigner ? (
                    <Tag style={{ marginInlineEnd: 0 }}>
                      <UserOutlined style={{ marginRight: 3 }} />
                      {detailTask.assigner}
                    </Tag>
                  ) : (
                    <Text type="secondary">-</Text>
                  )}
                </div>
              </div>

              {/* 反馈情况（只显示参加的人，没人参加则整块隐藏） */}
              {(() => {
                const participants = detailTask.feedbacks.filter(
                  (fb) => fb.status === "in_progress" || fb.status === "done" || fb.content
                )
                if (participants.length === 0) return null
                return (
                  <div
                    style={{
                      borderTop: "1px dashed #e8e8e8",
                      paddingTop: 12,
                    }}
                  >
                    <Text type="secondary" style={{ fontSize: 12 }}>
                      反馈情况（{participants.length} 人参加）
                    </Text>
                    <div style={{ marginTop: 8 }}>
                      {participants.map((fb) => {
                        const cfg = feedbackStatusConfig[fb.status]
                        return (
                          <div
                            key={fb.name}
                            style={{
                              padding: "10px 12px",
                              borderRadius: 8,
                              background: "#fafafa",
                              marginBottom: 8,
                            }}
                          >
                            <div style={{ display: "flex", gap: 10, alignItems: "center" }}>
                              <div style={{ minWidth: 90 }}>
                                <Tag style={{ marginInlineEnd: 0 }}>{fb.name}</Tag>
                              </div>
                              <Tag color={cfg.color} style={{ marginInlineEnd: 0 }}>
                                {cfg.label}
                              </Tag>
                              {fb.time && (
                                <Text type="secondary" style={{ fontSize: 12 }}>
                                  {fb.time}
                                </Text>
                              )}
                            </div>
                            {fb.content && (
                              <div style={{ marginTop: 5, lineHeight: 1.6 }}>{fb.content}</div>
                            )}
                          </div>
                        )
                      })}
                    </div>
                  </div>
                )
              })()}
            </>
          )}
        </Modal>
      </>
    )
  }

  return (
    <div style={{ padding: 20 }}>
      {/* 统计卡片 + 操作按钮 */}
      <div
        style={{
          display: "flex",
          gap: 12,
          marginBottom: 16,
          flexWrap: "wrap",
          alignItems: "stretch",
        }}
      >
        {[
          { label: "全部任务", value: stats.total, color: "#1677ff", icon: <FileTextOutlined /> },
          { label: "待开始", value: stats.pending, color: "#8c8c8c", icon: <ClockCircleOutlined /> },
          { label: "进行中", value: stats.inProgress, color: "#faad14", icon: <SendOutlined /> },
          { label: "已完成", value: stats.done, color: "#52c41a", icon: <CheckCircleOutlined /> },
        ].map((item) => (
          <Card
            key={item.label}
            size="small"
            style={{ flex: 1, minWidth: 150, borderRadius: 10 }}
            styles={{ body: { padding: "14px 18px" } }}
          >
            <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between" }}>
              <div>
                <Text type="secondary" style={{ fontSize: 13 }}>
                  {item.label}
                </Text>
                <div style={{ fontSize: 26, fontWeight: 700, color: item.color, lineHeight: 1.3 }}>
                  {item.value}
                </div>
              </div>
              <div
                style={{
                  width: 42,
                  height: 42,
                  borderRadius: 10,
                  background: `${item.color}18`,
                  display: "flex",
                  alignItems: "center",
                  justifyContent: "center",
                  fontSize: 20,
                  color: item.color,
                }}
              >
                {item.icon}
              </div>
            </div>
          </Card>
        ))}
        <Space style={{ flexShrink: 0, alignItems: "center" }}>
          <Button icon={<ReloadOutlined />} onClick={loadTasks}>
            刷新
          </Button>
          <Button type="primary" icon={<PlusOutlined />} onClick={openCreateModal}>
            新建任务
          </Button>
        </Space>
      </div>

      {/* 打印需求（并入任务中心：管理员/HR 可见待处理项） */}
      {renderPrintItems(999)}

      {/* 任务列表 */}
      <Card style={{ borderRadius: 10 }} styles={{ body: { padding: "12px 16px" } }}>
        <Table
          columns={columns}
          dataSource={tasks}
          loading={loading}
          rowKey="id"
          pagination={{ pageSize: 10, showTotal: (total) => `共 ${total} 条` }}
          size="middle"
          onRow={(record) => ({
            onClick: () => setDetailTask(record),
            style: { cursor: "pointer" },
          })}
        />
      </Card>

      {renderModals()}
    </div>
  )
}

export default OaPublishTask
