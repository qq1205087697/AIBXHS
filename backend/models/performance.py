from sqlalchemy import Column, Integer, String, Float, Text, JSON
from models.base import BaseModel
from database.database import Base


class PerfScore(BaseModel):
    """绩效分数记录（考勤绩效/业绩绩效）"""
    __tablename__ = "perf_scores"

    id = Column(Integer, primary_key=True, index=True, comment="ID")
    tenant_id = Column(Integer, nullable=True, index=True, comment="租户ID")
    user_id = Column(Integer, nullable=False, index=True, comment="用户ID")
    username = Column(String(100), nullable=False, comment="用户名")
    month = Column(String(10), nullable=False, index=True, comment="月份 YYYY-MM")
    category = Column(String(20), nullable=False, index=True, comment="分类：考勤绩效/业绩绩效")
    score = Column(Float, nullable=True, comment="总分")
    items = Column(JSON, nullable=True, comment="细项 [{name, value}]")
    remark = Column(String(500), nullable=True, comment="备注")


class PerfReportType(BaseModel):
    """汇报种类（可在设置中增删，章节模板可配置）"""
    __tablename__ = "perf_report_types"

    id = Column(Integer, primary_key=True, index=True, comment="ID")
    name = Column(String(20), nullable=False, comment="种类名称")
    sort = Column(Integer, nullable=False, default=0, comment="排序")
    enabled = Column(Integer, nullable=False, default=1, comment="是否启用")
    sections = Column(JSON, nullable=True, comment="填写章节模板 [{name}]")
    allow_attachment = Column(Integer, nullable=False, default=0, comment="是否启用附件栏")
    rich_text = Column(Integer, nullable=False, default=0, comment="章节是否使用富文本编辑")
    due_day = Column(Integer, nullable=True, comment="每月提交截止日（几号）")


class PerfMonthReport(BaseModel):
    """汇报（日报/周报/月报，飞书汇报风格）"""
    __tablename__ = "perf_month_reports"

    id = Column(Integer, primary_key=True, index=True, comment="ID")
    tenant_id = Column(Integer, nullable=True, index=True, comment="租户ID")
    user_id = Column(Integer, nullable=False, index=True, comment="用户ID")
    username = Column(String(100), nullable=False, comment="用户名")
    month = Column(String(10), nullable=False, index=True, comment="归属月份 YYYY-MM")
    rtype = Column(String(10), nullable=False, default="月报", comment="类型：日报/周报/月报")
    title = Column(String(200), nullable=True, comment="汇报标题")
    content = Column(Text, nullable=True, comment="纯文本内容（兼容旧数据）")
    sections = Column(JSON, nullable=True, comment="结构化章节 [{name, text}]")
    status = Column(String(10), nullable=False, default="已提交", comment="状态：草稿/已提交")
    attachments = Column(JSON, nullable=True, comment="附件 [{name, url}]")
    comments = Column(JSON, nullable=True, comment="评论 [{username, nickname, text, created_at}]")


class PerfAttendance(BaseModel):
    """考勤记录（日历展示：正常/异常）"""
    __tablename__ = "perf_attendance"

    id = Column(Integer, primary_key=True, index=True, comment="ID")
    tenant_id = Column(Integer, nullable=True, index=True, comment="租户ID")
    user_id = Column(Integer, nullable=False, index=True, comment="用户ID")
    username = Column(String(100), nullable=True, comment="用户名")
    date = Column(String(10), nullable=False, index=True, comment="考勤日期 YYYY-MM-DD")
    status = Column(String(10), nullable=False, default="正常", comment="状态：正常/异常")
    remark = Column(String(200), nullable=True, comment="备注")
    # 飞书考勤详情导入增强：打卡时段与加班计算依据
    check_in = Column(String(8), nullable=True, comment="首次签到 HH:MM")
    check_out = Column(String(8), nullable=True, comment="最后签退 HH:MM（加班计算依据）")
    punches_json = Column(Text, nullable=True, comment="全部打卡时段 [{in,out,result}] JSON")
    late_count = Column(Integer, nullable=False, default=0, comment="迟到次数（当天）")
    missing_punch = Column(Integer, nullable=False, default=0, comment="是否漏卡/缺卡 1是 0否")
    attendance_group = Column(String(100), nullable=True, comment="考勤组名称")
    rule_text = Column(String(100), nullable=True, comment="考勤规则原文，如 09:00-18:30")
    raw_json = Column(Text, nullable=True, comment="飞书原始行 JSON（兜底留痕）")
