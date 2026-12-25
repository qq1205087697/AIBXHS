"""OA 独立系统模型（行政机器人独立页面）

包含：公告通知、请假申请、耗材领用登记 三张表，均按租户隔离。
"""
from sqlalchemy import Column, String, Text, Integer, Date, DateTime, Float, JSON, Numeric, UniqueConstraint
from sqlalchemy.sql import func

from models.base import BaseModel


class OaAnnouncement(BaseModel):
    """OA公告通知表"""
    __tablename__ = "oa_announcements"
    __table_args__ = {"comment": "OA公告通知表"}

    id = Column(Integer, primary_key=True, autoincrement=True, comment="主键ID")
    tenant_id = Column(Integer, nullable=False, default=0, comment="租户ID")
    title = Column(String, nullable=False, comment="公告标题")
    content = Column(Text, comment="公告内容")
    level = Column(String, default="普通", comment="重要程度：普通/重要/紧急")
    publisher = Column(String, comment="发布人")


class OaLeaveRequest(BaseModel):
    """OA请假申请表"""
    __tablename__ = "oa_leave_requests"
    __table_args__ = {"comment": "OA请假申请表"}

    id = Column(Integer, primary_key=True, autoincrement=True, comment="主键ID")
    tenant_id = Column(Integer, nullable=False, default=0, comment="租户ID")
    username = Column(String, nullable=False, comment="申请人账号")
    nickname = Column(String, comment="申请人姓名")
    leave_type = Column(String, default="事假", comment="类型：事假/病假/年假/调休/婚假/产假/其他")
    start_date = Column(Date, comment="开始日期")
    end_date = Column(Date, comment="结束日期")
    reason = Column(Text, comment="请假事由")
    status = Column(String, default="待审批", comment="状态：待审批/已通过/已驳回")
    approver = Column(String, comment="审批人")
    approve_note = Column(Text, comment="审批备注")
    attachments = Column(JSON, nullable=True, comment="附件（事假通知部门主管截图等）")


class OaSupplyRecord(BaseModel):
    """OA耗材/办公用品领用登记表"""
    __tablename__ = "oa_supply_records"
    __table_args__ = {"comment": "OA耗材/办公用品领用登记表"}

    id = Column(Integer, primary_key=True, autoincrement=True, comment="主键ID")
    tenant_id = Column(Integer, nullable=False, default=0, comment="租户ID")
    username = Column(String, nullable=False, comment="领用人账号")
    nickname = Column(String, comment="领用人姓名")
    item_name = Column(String, comment="物品名称（纸巾/饮品/纸张/打印墨盒等）")
    quantity = Column(Integer, default=0, comment="领用数量")
    note = Column(Text, comment="用途/备注")
    status = Column(String(20), default="待审批", comment="状态：待审批/已通过/已驳回")
    reviewer_name = Column(String(64), comment="审批人姓名")
    review_note = Column(String(255), comment="审批意见（驳回原因等）")
    reviewed_at = Column(DateTime(timezone=True), comment="审批时间")
    is_borrow = Column(Integer, default=0, comment="是否借用需归还")
    expected_return_date = Column(String(20), comment="预计归还日期")
    borrow_status = Column(String(20), comment="借还状态：借出中/已归还")
    returned_at = Column(DateTime(timezone=True), comment="归还登记时间")
    return_note = Column(String(255), comment="归还备注")
    return_operator = Column(String(100), comment="归还登记人")


class OaAdminDoc(BaseModel):
    """OA行政资料库（文件打印留存/合同留存/发票留存 + 打印需求通知行政）"""
    __tablename__ = "oa_admin_docs"
    __table_args__ = {"comment": "OA行政资料库"}

    id = Column(Integer, primary_key=True, autoincrement=True, comment="主键ID")
    tenant_id = Column(Integer, nullable=False, default=0, comment="租户ID")
    category = Column(String(20), nullable=False, comment="分类：打印留存/合同留存/发票留存/其他留存/打印需求")
    title = Column(String(200), nullable=False, comment="标题")
    note = Column(String(500), default="", comment="备注（打印要求等）")
    file_url = Column(String(500), default="", comment="附件URL")
    file_name = Column(String(255), default="", comment="附件原名")
    requester = Column(String(64), comment="提交人账号")
    requester_name = Column(String(64), comment="提交人姓名")
    status = Column(String(20), default="已归档", comment="状态：已归档/待打印/已打印")


class OaAdminDocCategory(BaseModel):
    """OA行政资料库自定义留存分类（管理员维护）"""
    __tablename__ = "oa_admin_doc_categories"
    __table_args__ = {"comment": "OA行政资料库自定义留存分类"}

    id = Column(Integer, primary_key=True, autoincrement=True, comment="主键ID")
    tenant_id = Column(Integer, nullable=False, default=0, comment="租户ID")
    name = Column(String(50), nullable=False, comment="分类名称")
    creator = Column(String(64), comment="创建人")


class OaCompDay(BaseModel):
    """OA调休日期表（员工休息日/放假节点上班自动累计调休天数）"""
    __tablename__ = "oa_comp_days"
    __table_args__ = {"comment": "OA调休日期表"}

    id = Column(Integer, primary_key=True, autoincrement=True, comment="主键ID")
    tenant_id = Column(Integer, nullable=False, default=0, comment="租户ID")
    user_id = Column(Integer, nullable=False, index=True, comment="用户ID")
    username = Column(String(100), nullable=False, index=True, comment="用户账号")
    nickname = Column(String(100), comment="用户姓名")
    date = Column(String(10), nullable=False, index=True, comment="上班日期 YYYY-MM-DD（该日为休息日/放假节点）")
    days = Column(Float, nullable=False, default=1, comment="获得调休天数（默认1）")
    source = Column(String(20), default="考勤", comment="来源：考勤/手动调整")
    note = Column(String(200), comment="备注")


class OaEmployeeProfile(BaseModel):
    """OA员工档案表（员工信息表导入）"""
    __tablename__ = "oa_employee_profiles"
    __table_args__ = {"comment": "OA员工档案表"}

    id = Column(Integer, primary_key=True, autoincrement=True, comment="主键ID")
    tenant_id = Column(Integer, nullable=False, default=0, comment="租户ID")
    username = Column(String(64), default="", comment="关联系统账号（按姓名匹配，可为空）")
    nickname = Column(String(64), nullable=False, comment="姓名")
    title = Column(String(128), comment="职务")
    phone = Column(String(32), comment="电话")
    id_number = Column(String(32), comment="身份证号")
    birthday = Column(String(32), comment="生日")
    id_address = Column(String(255), comment="身份证地址")
    living_address = Column(String(255), comment="居住地址")
    bank_card = Column(String(64), comment="银行卡号")
    bank_name = Column(String(128), comment="银行名称")
    bank_branch = Column(String(255), comment="开户行名称")
    hire_date = Column(String(32), comment="入职时间")
    fund = Column(String(16), comment="公积金（是/否）")
    ethnicity = Column(String(32), comment="民族")
    annual_note = Column(String(255), comment="年假备注")
    emergency_contact = Column(String(255), comment="紧急联系人")
    ziniao_terminal_code = Column(String(255), comment="紫鸟终端码")
    ziniao_accounts = Column(Text, comment="经常登录的紫鸟账号")
    feishu_open_id = Column(String(64), nullable=True, comment="飞书Open ID（紫鸟花名册多维表填写人同步）")


class OaModulePerm(BaseModel):
    """OA工作台模块可见性配置（部门×角色 → 可见模块 key 列表）"""
    __tablename__ = "oa_module_perms"
    __table_args__ = {"comment": "OA工作台模块可见性配置"}

    id = Column(Integer, primary_key=True, autoincrement=True, comment="主键ID")
    tenant_id = Column(Integer, nullable=False, default=0, comment="租户ID")
    department_id = Column(Integer, default=0, comment="部门ID（0=全部部门）")
    role_id = Column(Integer, default=0, comment="角色ID（0=全部角色）")
    modules = Column(Text, comment="可见模块 key 列表（JSON 数组）")
    updated_by = Column(String(64), comment="最后修改人")


class OaPhoneBinding(BaseModel):
    """OA验证码手机号绑定表"""
    __tablename__ = "oa_phone_bindings"
    __table_args__ = {"comment": "OA验证码手机号绑定表"}

    id = Column(Integer, primary_key=True, autoincrement=True, comment="主键ID")
    tenant_id = Column(Integer, nullable=False, default=0, comment="租户ID")
    username = Column(String, nullable=False, comment="绑定的用户账号")
    nickname = Column(String, comment="用户姓名")
    phone = Column(String, comment="接码手机号")


class OaSmsForwarder(BaseModel):
    """OA 短信转发器配置表（SmsForwarder App → 系统，支持多个手机号/多台设备）"""
    __tablename__ = "oa_sms_forwarders"
    __table_args__ = {"comment": "OA短信转发器配置表"}

    id = Column(Integer, primary_key=True, autoincrement=True, comment="主键ID")
    tenant_id = Column(Integer, nullable=False, default=0, comment="租户ID")
    name = Column(String(100), nullable=False, comment="转发器名称（如 前台手机/业务机1）")
    phone = Column(String(50), default="", comment="转发手机号（SIM 卡号，可空）")
    token = Column(String(64), nullable=False, unique=True, comment="webhook 路径令牌（URL 自定义标识）")
    enabled = Column(Integer, default=1, comment="是否启用：0停用/1启用")
    remark = Column(String(255), default="", comment="备注")
    creator = Column(String(64), comment="创建人")


class OaSmsCode(BaseModel):
    """OA验证码短信表"""
    __tablename__ = "oa_sms_codes"
    __table_args__ = {"comment": "OA验证码短信表"}

    id = Column(Integer, primary_key=True, autoincrement=True, comment="主键ID")
    tenant_id = Column(Integer, nullable=False, default=0, comment="租户ID")
    phone = Column(String, default="", comment="接码手机号（SIM卡号）")
    sender = Column(String, comment="发送方号码/平台签名")
    platform = Column(String, comment="识别出的平台名称（如 抖音/亚马逊）")
    code = Column(String, comment="提取出的验证码")
    content = Column(Text, comment="短信原文")
    is_read = Column(Integer, default=0, comment="是否已读：0未读/1已读")
    confirmed_by = Column(String, comment="确认人姓名（点击确认的用户）")
    confirmed_at = Column(DateTime(timezone=True), comment="确认时间")
    received_at = Column(DateTime(timezone=True), server_default=func.now(), comment="短信接收时间")


class OaMeetingRoom(BaseModel):
    """OA 会议室表（管理员维护，支持增删改）"""
    __tablename__ = "oa_meeting_rooms"
    __table_args__ = {"comment": "OA会议室表"}

    id = Column(Integer, primary_key=True, autoincrement=True, comment="主键ID")
    tenant_id = Column(Integer, nullable=False, default=0, comment="租户ID")
    name = Column(String(100), nullable=False, comment="会议室名称")
    capacity = Column(Integer, default=0, comment="容纳人数")
    location = Column(String(200), default="", comment="位置（如 3楼东侧）")
    equipment = Column(String(500), default="", comment="设备（如 投影仪/白板/视频会议）")
    enabled = Column(Integer, default=1, comment="是否启用：0停用/1启用")
    owner = Column(String(64), default="", comment="会议室负责人账号")
    owner_name = Column(String(64), default="", comment="会议室负责人姓名")
    remark = Column(String(255), default="", comment="备注")
    creator = Column(String(64), comment="创建人")


class OaMeetingBooking(BaseModel):
    """OA 会议室预约表"""
    __tablename__ = "oa_meeting_bookings"
    __table_args__ = {"comment": "OA会议室预约表"}

    id = Column(Integer, primary_key=True, autoincrement=True, comment="主键ID")
    tenant_id = Column(Integer, nullable=False, default=0, comment="租户ID")
    room_id = Column(Integer, nullable=False, comment="会议室ID")
    title = Column(String(200), nullable=False, comment="会议主题")
    booker = Column(String(64), comment="预约人账号")
    booker_name = Column(String(64), comment="预约人姓名")
    participants = Column(String(500), default="", comment="参与人（逗号分隔姓名）")
    start_time = Column(DateTime(timezone=True), nullable=False, comment="开始时间")
    end_time = Column(DateTime(timezone=True), nullable=False, comment="结束时间")
    status = Column(String(20), default="已预约", comment="状态：已预约/已取消")
    note = Column(String(500), default="", comment="备注")


class OaGuestVisit(BaseModel):
    """OA 客人接待单（管理员创建：客户名称/到达时间/指定人员/准备工作）"""
    __tablename__ = "oa_guest_visits"
    __table_args__ = {"comment": "OA客人接待单"}

    id = Column(Integer, primary_key=True, autoincrement=True, comment="主键ID")
    tenant_id = Column(Integer, nullable=False, default=0, comment="租户ID")
    guest_name = Column(String(200), nullable=False, comment="客户名称")
    guest_company = Column(String(200), default="", comment="客户单位（选填）")
    arrive_time = Column(DateTime(timezone=True), nullable=False, comment="到达时间")
    place = Column(String(200), default="", comment="接待地点")
    receptionist = Column(String(64), default="", comment="主接待人账号")
    receptionist_name = Column(String(64), default="", comment="主接待人姓名")
    note = Column(String(500), default="", comment="备注")
    status = Column(String(20), default="待准备", comment="状态：待准备/接待中/已完成/已取消")
    creator = Column(String(64), comment="创建人")


class OaGuestTask(BaseModel):
    """OA 客人接待准备工作（按人员拆分，完成打勾留痕）"""
    __tablename__ = "oa_guest_tasks"
    __table_args__ = {"comment": "OA客人接待准备工作"}

    id = Column(Integer, primary_key=True, autoincrement=True, comment="主键ID")
    tenant_id = Column(Integer, nullable=False, default=0, comment="租户ID")
    visit_id = Column(Integer, nullable=False, comment="接待单ID")
    assignee = Column(String(64), default="", comment="负责人账号")
    assignee_name = Column(String(64), default="", comment="负责人姓名")
    content = Column(String(500), nullable=False, comment="准备工作内容")
    status = Column(String(20), default="待完成", comment="状态：待完成/已完成")
    done_by = Column(String(64), comment="完成人")
    done_at = Column(DateTime(timezone=True), comment="完成时间")


class OaRecruitPosition(BaseModel):
    """OA招聘岗位表"""
    __tablename__ = "oa_recruit_positions"
    __table_args__ = {"comment": "OA招聘岗位表"}

    id = Column(Integer, primary_key=True, autoincrement=True, comment="主键ID")
    tenant_id = Column(Integer, nullable=False, default=0, comment="租户ID")
    position_name = Column(String, nullable=False, comment="岗位名称")
    requirement = Column(Text, comment="岗位需求")
    salary = Column(String, comment="薪资")
    candidates = Column(String, comment="待面试人员填写")
    resume_url = Column(Text, comment="待面试人员简历附件URL（TOS）")
    status = Column(String, default="招聘中", comment="岗位状态：招聘中/已招满/已关闭")
    creator = Column(String, comment="创建人")


class OaInterview(BaseModel):
    """OA面试记录表"""
    __tablename__ = "oa_interviews"
    __table_args__ = {"comment": "OA面试记录表"}

    id = Column(Integer, primary_key=True, autoincrement=True, comment="主键ID")
    tenant_id = Column(Integer, nullable=False, default=0, comment="租户ID")
    position_id = Column(Integer, nullable=False, comment="关联招聘岗位ID（oa_recruit_positions.id）")
    candidate_id = Column(Integer, comment="关联候选人ID（oa_recruit_candidates.id），历史数据为空")
    round = Column(Integer, comment="面试轮数：1/2/3")
    result = Column(String, default="待面试", comment="面试结果：待面试/通过/未通过")
    situation = Column(Text, comment="面试情况")
    start_time = Column(String(30), comment="面试开启时间 YYYY-MM-DD HH:MM")
    round_started_at = Column(String(30), comment="开启本轮面试的批次时间（同一批同值，用于面试栏分组）")
    interview_time = Column(String(30), comment="面试时间 YYYY-MM-DD HH:MM")
    interviewer = Column(String(64), comment="面试人")
    creator = Column(String, comment="记录人")


class OaAttendanceSetting(BaseModel):
    """考勤加班计算全局设置（每租户一行）"""
    __tablename__ = "oa_attendance_settings"
    __table_args__ = (
        UniqueConstraint("tenant_id", name="uk_ot_setting_tenant"),
        {"comment": "考勤加班计算全局设置"},
    )

    id = Column(Integer, primary_key=True, autoincrement=True, comment="主键ID")
    tenant_id = Column(Integer, nullable=False, default=0, index=True, comment="租户ID")
    off_work_time = Column(String(8), nullable=False, default="18:30", comment="下班起算时间 HH:MM")
    grace_minutes = Column(Integer, nullable=False, default=0, comment="签退宽限分钟数")
    rounding = Column(String(16), nullable=False, default="minute", comment="取整方式：minute=精确到分钟 floor30=满30分钟取整")
    count_rest_day = Column(Integer, nullable=False, default=0, comment="是否计算休息日/节假日加班 1是 0否（一期默认关）")
    ot_offset_leave = Column(Integer, nullable=False, default=0, comment="是否允许加班时长抵扣请假时长 1是 0否")
    ot_offset_leave_types = Column(String(100), nullable=False, default="事假,病假", comment="参与加班抵扣的请假类型，逗号分隔")
    updated_by = Column(String(64), comment="最后修改人")


class OaRoleOvertimeRule(BaseModel):
    """角色加班费规则：哪些角色享有加班费及单价（每租户每角色一行）"""
    __tablename__ = "oa_overtime_role_rules"
    __table_args__ = (
        UniqueConstraint("tenant_id", "role_id", name="uk_ot_role"),
        {"comment": "角色加班费规则"},
    )

    id = Column(Integer, primary_key=True, autoincrement=True, comment="主键ID")
    tenant_id = Column(Integer, nullable=False, default=0, index=True, comment="租户ID")
    role_id = Column(Integer, nullable=False, index=True, comment="角色ID（roles.id）")
    eligible = Column(Integer, nullable=False, default=0, comment="是否享有加班费 1是 0否")
    hourly_rate = Column(Numeric(10, 2), nullable=True, comment="加班费单价 元/小时")
    updated_by = Column(String(64), comment="最后修改人")


class OaRecruitCandidate(BaseModel):
    """OA招聘岗位候选人表"""
    __tablename__ = "oa_recruit_candidates"
    __table_args__ = {"comment": "OA招聘岗位候选人表"}

    id = Column(Integer, primary_key=True, autoincrement=True, comment="主键ID")
    tenant_id = Column(Integer, nullable=False, default=0, comment="租户ID")
    position_id = Column(Integer, nullable=False, comment="关联招聘岗位ID（oa_recruit_positions.id）")
    name = Column(String, comment="候选人姓名")
    resume_url = Column(Text, comment="该候选人简历附件URL（TOS）")


class OaBackgroundCheck(BaseModel):
    """OA背景调查表（三轮面试通过自动生成）"""
    __tablename__ = "oa_background_checks"
    __table_args__ = {"comment": "OA背景调查表（三轮面试通过自动生成）"}

    id = Column(Integer, primary_key=True, autoincrement=True, comment="主键ID")
    tenant_id = Column(Integer, nullable=False, default=0, comment="租户ID")
    position_id = Column(Integer, nullable=False, comment="关联招聘岗位ID（oa_recruit_positions.id）")
    candidate_id = Column(Integer, comment="关联候选人ID（oa_recruit_candidates.id）")
    job_performance = Column(Text, comment="面试表现")
    resignation_match = Column(String, default="", comment="离职原因是否一致：一致/不一致/未核实")
    resignation_remark = Column(Text, comment="离职原因核实备注")
    previous_salary = Column(String, comment="上家公司薪资")
    passed = Column(Integer, default=0, comment="背调是否通过：0未通过/1通过")
    creator = Column(String, comment="记录人")


class OaOnboarding(BaseModel):
    """OA入职表（背调通过自动生成，一人一条）"""
    __tablename__ = "oa_onboardings"
    __table_args__ = {"comment": "OA入职表（背调通过自动生成，一人一条）"}

    id = Column(Integer, primary_key=True, autoincrement=True, comment="主键ID")
    tenant_id = Column(Integer, nullable=False, default=0, comment="租户ID")
    position_id = Column(Integer, comment="关联招聘岗位ID（oa_recruit_positions.id）")
    candidate_id = Column(Integer, comment="关联候选人ID（oa_recruit_candidates.id）")
    name = Column(String, nullable=False, comment="入职人员姓名")
    position_name = Column(String, comment="岗位名称快照")
    salary = Column(String, comment="定薪")
    status = Column(String, default="待入职", comment="入职状态：待入职/已入职/已放弃")
    note = Column(Text, comment="入职备注")
    creator = Column(String, comment="记录人")
    id_card_url = Column(Text, comment="身份证附件URL（TOS）")
    medical_report_url = Column(Text, comment="体检报告附件URL（TOS）")
    diploma_url = Column(Text, comment="毕业证附件URL（TOS）")
    resignation_cert_url = Column(Text, comment="上家公司离职证明附件URL（TOS）")
    bank_card_no = Column(String, comment="银行卡卡号")
    bank_name = Column(String, comment="开户行")
    social_security = Column(String, comment="社保")
    housing_fund = Column(String, comment="公积金")
    contract_url = Column(Text, comment="签署合同附件URL（TOS）")
    contract_status = Column(String, default="未签署", comment="合同签署状态：未签署/已签署")
    hire_date = Column(Date, comment="入职时间")
    address = Column(String, comment="住址")
    phone = Column(String, comment="电话")
    commission = Column(String(30), comment="提成")
    id_number = Column(String(30), comment="身份证号（同步花名册）")
    ethnicity = Column(String(20), comment="民族（同步花名册）")
    emergency_contact = Column(String(100), comment="紧急联系人（同步花名册）")
