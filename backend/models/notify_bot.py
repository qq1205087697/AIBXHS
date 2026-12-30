"""通知中心机器人模块：群机器人 / 休假通知模板与日期节点 / 发送记录"""
from sqlalchemy import Column, Integer, String, Text, DateTime, Boolean, JSON
from sqlalchemy.sql import func

from database.database import Base


class NotifyBot(Base):
    """消息群机器人（飞书群机器人 / QQ群机器人 / 企业微信群机器人）"""
    __tablename__ = "notify_bots"

    id = Column(Integer, primary_key=True, autoincrement=True)
    tenant_id = Column(Integer, nullable=False, index=True)
    name = Column(String(100), nullable=False, comment="机器人名称")
    platform = Column(String(20), nullable=False, default="feishu", comment="feishu/qq/wecom")
    webhook_url = Column(Text, nullable=False, comment="机器人 webhook 地址")
    secret = Column(String(200), nullable=True, comment="飞书加签密钥/QQ官方AppSecret")
    app_id = Column(String(64), nullable=True, comment="QQ官方机器人AppID")
    extra = Column(JSON, nullable=True, comment="扩展信息：QQ官方机器人存群openid/msg_id缓存等")
    remark = Column(String(200), nullable=True, comment="备注/所属群聊说明")
    enabled = Column(Boolean, nullable=False, default=True, comment="是否启用")
    created_at = Column(DateTime, server_default=func.now())
    updated_at = Column(DateTime, server_default=func.now(), onupdate=func.now())


class NotifyTemplate(Base):
    """休假通知模板（支持 {node}/{start}/{end}/{days} 占位符）"""
    __tablename__ = "notify_templates"

    id = Column(Integer, primary_key=True, autoincrement=True)
    tenant_id = Column(Integer, nullable=False, index=True)
    name = Column(String(100), nullable=False, comment="模板名称")
    content = Column(Text, nullable=False, comment="模板内容，支持占位符")
    overrides = Column(JSON, nullable=True, comment="各群独立内容 {bot_id: {enabled, content}}")
    created_at = Column(DateTime, server_default=func.now())


class NotifyNode(Base):
    """休假日期节点：到开始日期前一天自动发送"""
    __tablename__ = "notify_nodes"

    id = Column(Integer, primary_key=True, autoincrement=True)
    tenant_id = Column(Integer, nullable=False, index=True)
    name = Column(String(100), nullable=False, comment="节点名称，如：春节")
    start_date = Column(String(10), nullable=False, comment="开始日期 YYYY-MM-DD")
    end_date = Column(String(10), nullable=False, comment="结束日期 YYYY-MM-DD")
    template_id = Column(Integer, nullable=True, comment="关联模板")
    # 各群单独内容覆盖：{bot_id: "内容"}，空则用模板渲染
    overrides = Column(JSON, nullable=True)
    enabled = Column(Boolean, nullable=False, default=True)
    last_sent_cycle = Column(String(10), nullable=True, comment="上次已发送的周期（开始日期），防重发")
    source = Column(String(10), nullable=True, comment="来源：manual 手动 / auto 大小周自动生成")
    week_type = Column(String(10), nullable=True, comment="大小周类型：single 单休（周日）/ double 双休（周六日）")
    send_time = Column(String(5), nullable=False, server_default="18:00", comment="发送时间点 HH:MM")
    send_day = Column(String(10), nullable=True, comment="实际发送日期（空则默认开始日期前一天）")
    need_confirm = Column(Boolean, nullable=False, server_default="0", comment="时段被修改后需管理员确认才发送")
    confirmed = Column(Boolean, nullable=False, server_default="0", comment="管理员已确认")
    created_at = Column(DateTime, server_default=func.now())


class NotifyWeekSuppress(Base):
    """管理员手动删除的自动生成周末时段（按周记录），自动生成时跳过该周，避免删了又被补回"""
    __tablename__ = "notify_node_suppress"

    id = Column(Integer, primary_key=True, autoincrement=True)
    tenant_id = Column(Integer, nullable=False, index=True)
    name = Column(String(100), nullable=False, comment="节点名称")
    week_start = Column(String(10), nullable=False, comment="被抑制的周一日期 YYYY-MM-DD")
    created_at = Column(DateTime, server_default=func.now())


class NotifySendLog(Base):
    """发送记录"""
    __tablename__ = "notify_send_logs"

    id = Column(Integer, primary_key=True, autoincrement=True)
    tenant_id = Column(Integer, nullable=False, index=True)
    bot_id = Column(Integer, nullable=False)
    bot_name = Column(String(100), nullable=True)
    node_id = Column(Integer, nullable=True, comment="关联节点（手动自定义消息为空）")
    title = Column(String(200), nullable=True)
    content = Column(Text, nullable=True)
    status = Column(String(20), nullable=False, default="success", comment="success/failed")
    error = Column(Text, nullable=True)
    trigger = Column(String(20), nullable=False, default="manual", comment="auto/manual/test")
    sent_at = Column(DateTime, server_default=func.now())


class NotifyFeishuApp(Base):
    """机器人飞书通知中心 - 页面可配置的飞书自建应用（支持多应用，租户隔离）。

    凭证优先取本表（租户默认应用），未配置时回退 .env 的
    FEISHU_NOTIFY_APP_ID/SECRET → FEISHU_APP_ID/SECRET。
    """
    __tablename__ = "notify_feishu_apps"

    id = Column(Integer, primary_key=True, autoincrement=True)
    tenant_id = Column(Integer, nullable=False, index=True)
    name = Column(String(100), nullable=False, comment="应用/机器人备注名称")
    app_id = Column(String(64), nullable=False, comment="飞书应用 App ID，cli_ 开头")
    app_secret = Column(String(200), nullable=False, comment="飞书应用 App Secret（接口不回显）")
    enabled = Column(Boolean, nullable=False, default=True, comment="是否启用")
    is_default = Column(Boolean, nullable=False, default=False, comment="是否为租户默认私发应用")
    remark = Column(String(200), nullable=True, comment="备注")
    created_at = Column(DateTime, server_default=func.now())
    updated_at = Column(DateTime, server_default=func.now(), onupdate=func.now())


class NotifyFeishuContact(Base):
    """机器人飞书通知中心 - 飞书联系人簿（租户隔离）。

    可关联 OA 用户（oa_user_id），也可只保存飞书身份；
    receive_id_type/receive_id 为实际发送目标（open_id/user_id/email/mobile）。
    """
    __tablename__ = "notify_feishu_contacts"

    id = Column(Integer, primary_key=True, autoincrement=True)
    tenant_id = Column(Integer, nullable=False, index=True)
    name = Column(String(100), nullable=False, comment="联系人姓名/备注名")
    oa_user_id = Column(Integer, nullable=True, index=True, comment="关联 OA users.id")
    receive_id_type = Column(String(20), nullable=False, default="open_id",
                             comment="接收者 ID 类型：open_id/user_id/email/mobile")
    receive_id = Column(String(255), nullable=False, default="", comment="接收者 ID（实际发送目标）")
    open_id = Column(String(64), nullable=True, index=True, comment="飞书 open_id（解析后冗余存储）")
    email = Column(String(255), nullable=True, comment="飞书账号邮箱")
    mobile = Column(String(50), nullable=True, comment="飞书账号手机号")
    remark = Column(String(200), nullable=True, comment="备注")
    enabled = Column(Boolean, nullable=False, default=True, comment="是否启用")
    created_at = Column(DateTime, server_default=func.now())
    updated_at = Column(DateTime, server_default=func.now(), onupdate=func.now())


class NotifyDmLog(Base):
    """机器人飞书通知中心 - 私聊消息记录（页面手动发送 / 各业务板块经服务或接口自动发送，全部留痕）"""
    __tablename__ = "notify_dm_logs"

    id = Column(Integer, primary_key=True, autoincrement=True)
    tenant_id = Column(Integer, nullable=False, index=True)
    scene = Column(String(50), nullable=False, default="manual", index=True,
                   comment="业务场景码：manual=页面手动；其他板块传如 leave_approve/tea_remind")
    trigger = Column(String(20), nullable=False, default="manual", comment="manual/auto/api/test")
    sender_id = Column(Integer, nullable=True, comment="OA 操作人 users.id（自动发送为空）")
    sender_name = Column(String(100), nullable=True, comment="操作人姓名（冗余）")
    contact_id = Column(Integer, nullable=True, index=True, comment="关联联系人簿 ID（临时目标为空）")
    oa_user_id = Column(Integer, nullable=True, index=True, comment="目标 OA 用户 ID（按 OA 用户发送时）")
    recipient_name = Column(String(100), nullable=True, comment="收件人姓名/备注")
    receive_id_type = Column(String(20), nullable=False, default="open_id")
    receive_id = Column(String(255), nullable=True, comment="实际发送目标 ID")
    msg_type = Column(String(20), nullable=False, default="text", comment="消息类型：text/post 等")
    title = Column(String(200), nullable=True, comment="标题（可选，拼入文本）")
    content = Column(Text, nullable=True, comment="文本内容")
    feishu_message_id = Column(String(100), nullable=True, comment="飞书消息 ID（发送成功返回）")
    status = Column(String(20), nullable=False, default="success", comment="success/failed")
    error = Column(Text, nullable=True, comment="失败原因")
    created_at = Column(DateTime, server_default=func.now(), index=True)
