# -*- coding: utf-8 -*-
"""系统设置-定时任务设置：查看全部定时任务、修改开关/执行时间/内容参数。"""
from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session

from database.database import get_db
from dependencies import PermissionChecker
from models.user import User
from services import scheduler_config_service as sc
from services import scheduler as scheduler_module

router = APIRouter(prefix="/api/scheduler", tags=["scheduler_settings"])

PERM = PermissionChecker("robot:inventory:settings")


class JobConfigBody(BaseModel):
    enabled: Optional[bool] = None
    trigger: Optional[Dict[str, Any]] = None
    params: Optional[Dict[str, Any]] = None


def _next_run(job_id: str):
    try:
        job = scheduler_module.scheduler.get_job(job_id)
        if job and job.next_run_time:
            return job.next_run_time.strftime("%Y-%m-%d %H:%M:%S")
    except Exception:
        pass
    return None


@router.get("/jobs")
async def list_jobs(
    db: Session = Depends(get_db),
    current_user: User = Depends(PERM),
):
    configs = sc.get_all_configs(db, current_user.tenant_id)
    for cfg in configs:
        cfg["next_run_time"] = _next_run(cfg["id"])
    return {"success": True, "data": configs}


@router.put("/jobs/{job_id}")
async def update_job(
    job_id: str,
    body: JobConfigBody,
    db: Session = Depends(get_db),
    current_user: User = Depends(PERM),
):
    try:
        cfg = sc.save_job_config(db, current_user.tenant_id, job_id, body.model_dump(exclude_none=True))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    scheduler_module.apply_job_schedule(job_id)
    cfg["next_run_time"] = _next_run(job_id)
    return {"success": True, "data": cfg}
