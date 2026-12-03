from sqlalchemy import Column, Integer, String, Text, Float
from models.base import BaseModel


class AplusDesign(BaseModel):
    """A+ 智能设计方案（GPT-5.6-terra 单方案，V2.0）

    一次设计任务一条记录；换一换产生新记录（version_number 递增、
    previous_concept_id 指向上一版）。生图任务通过 concept_id 引用，
    final_prompt 原文直传 Qwen direct workflow（PE 零调用）。
    """
    __tablename__ = "aplus_designs"

    id = Column(Integer, primary_key=True, index=True, comment="主键")
    tenant_id = Column(Integer, nullable=False, default=1, index=True, comment="租户ID")
    user_id = Column(Integer, nullable=False, default=0, index=True, comment="创建用户ID")
    concept_id = Column(String(32), nullable=False, unique=True, index=True, comment="方案唯一标识")
    aplus_type = Column(String(30), nullable=False, default="aplus_advanced", comment="A+ 类型（画布规格来源）")
    design_json = Column(Text, nullable=False, comment="完整设计对象 JSON（商品卡/策略/模块/布局/final_prompt）")
    strategy = Column(String(60), nullable=True, comment="唯一主策略 key")
    strategy_score = Column(Integer, nullable=True, comment="主策略得分 0-100")
    layout_type = Column(String(40), nullable=True, comment="布局类型")
    # designing 阶段尚无 final_prompt（后台任务预创建行），允许 NULL；完成态必填
    final_prompt = Column(Text, nullable=True, comment="GPT 最终英文提示词（原文直传 Qwen；designing 阶段为空）")
    prompt_hash = Column(String(64), nullable=True, comment="final_prompt SHA-256（一致性校验）")
    target_market = Column(String(60), nullable=True, comment="目标市场")
    canvas_spec = Column(String(120), nullable=True, comment="画布规格（宽x高 比例）")
    gpt_model = Column(String(60), nullable=True, comment="实际使用的 GPT 模型")
    version_number = Column(Integer, nullable=False, default=1, comment="版本号（换一换递增）")
    previous_concept_id = Column(String(32), nullable=True, comment="换一换的上一版 concept_id")
    status = Column(String(20), nullable=False, default="active",
                    comment="状态：designing=后台设计中 / active=当前可用 / superseded=被换一换替代 / failed=失败")
    design_request_id = Column(String(32), nullable=True, index=True,
                               comment="设计请求ID（后台任务轮询与切页恢复用）")
    error_message = Column(String(500), nullable=True, comment="设计失败原因")
    meta_json = Column(Text, nullable=True, comment="设计元信息 JSON（模型/耗时/attempt/prompt_sha 等）")
