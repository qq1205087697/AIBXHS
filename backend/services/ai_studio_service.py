"""图片工作台（AI Studio）持久化服务。

职责单一：把原先存在浏览器 IndexedDB 的三类数据（任务 / 图片 / 策划会话）
搬进 MySQL，图片字节转存 TOS。

设计约束（改动前请先读）：
1. 与 AI 生图（ai_image_tasks / ai_image_service）零耦合，不共享任何表或函数
2. 图片来源一律走 TOS 内容寻址（upload_file_dedup），同一张图只占一个对象；
   因此删除是**软删（deleted_at）**，不做 TOS 物理删除——对象可能被其他用户共享
3. payload 列存前端原文 JSON。写库前按字节预算裁剪，避免 MEDIUMTEXT 溢出
4. 可见范围：普通用户仅本人，管理员（roles.code='admin'）可见同租户全部
"""
import json
import logging
from datetime import datetime
from io import BytesIO
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from sqlalchemy import func, or_, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from config import get_settings

from services.secret_cipher import decrypt_secret, encrypt_secret
from models.ai_studio import (
    AIStudioAsset,
    AIStudioProject,
    AIStudioServerConfig,
    AIStudioTask,
    AIStudioTaskAsset,
)
from models.product_bound_image import ProductBoundImage
from services import tos_service

logger = logging.getLogger(__name__)

# payload 上限：MEDIUMTEXT 上限 16MB，留出余量给其他列与索引开销
PAYLOAD_MAX_BYTES = 8 * 1024 * 1024
# 单次批量读写的条数上限，防止前端一次拉爆
PAGE_MAX = 200
# 资产列表默认页大小
PAGE_DEFAULT = 100

ASSET_SUBDIR = "ai-studio"
THUMB_WIDTH = 720


class AIStudioError(Exception):
    """业务异常（路由层按 status_code 转 400/403/404）。

    默认 400；"不存在或无权访问"类一律用 404 —— 不区分两者，
    避免调用方用 id 探测他人的数据是否存在。
    """

    def __init__(self, message: str, status_code: int = 400):
        super().__init__(message)
        self.status_code = status_code


# ============ 权限 ============

def is_admin(db: Session, user) -> bool:
    """是否管理员（与本项目既有判定同源：roles.code == 'admin'）"""
    role_id = getattr(user, "role_id", None)
    if not role_id:
        return False
    from sqlalchemy import text
    row = db.execute(
        text("SELECT code FROM roles WHERE id = :rid AND deleted_at IS NULL"),
        {"rid": role_id},
    ).fetchone()
    return bool(row and row[0] == "admin")


def _scope(db: Session, model, user, own_only: bool = True):
    """按可见范围过滤。

    own_only=True（默认）：只看本人数据。工作台的业务读写都走这个口径——
    前端启动时会「清理未被任何任务引用的图片」，如果管理员默认拿到整租户的资产，
    这个清理逻辑就会把同事的图删掉，所以这里必须是本人。
    own_only=False：管理员看整租户，普通用户仍是本人（管理端统计/审计用）。
    """
    q = db.query(model).filter(model.deleted_at.is_(None))
    tid = getattr(user, "tenant_id", 0) or 0
    q = q.filter(model.tenant_id == tid)
    if own_only or not is_admin(db, user):
        q = q.filter(model.user_id == getattr(user, "id", 0))
    return q


def _can_write(db: Session, row, user) -> bool:
    """写权限：本人，或同租户管理员。"""
    if row is None:
        return False
    if (getattr(user, "tenant_id", 0) or 0) != (row.tenant_id or 0):
        return False
    return row.user_id == getattr(user, "id", 0) or is_admin(db, user)


# ============ 序列化 ============

def _dump_payload(obj: Any, drop_keys: Sequence[str] = ()) -> str:
    """把前端对象序列化成落库 JSON；超预算时丢弃大字段而不是截半截。

    下划线开头的键是服务端下发的派生字段（_owner / _project_id / _product_code），
    只用于展示，落库前一律剔除——否则「恢复别人的策划会话再保存」会把自己的记录
    也打上别人的用户名。
    """
    data = dict(obj or {})
    for k in drop_keys:
        data.pop(k, None)
    for k in [k for k in data if isinstance(k, str) and k.startswith("_")]:
        data.pop(k, None)
    raw = json.dumps(data, ensure_ascii=False)
    if len(raw.encode("utf-8")) <= PAYLOAD_MAX_BYTES:
        return raw
    # 逐级瘦身：先丢原始响应，再丢 base64 大字段，最后只留骨架
    for key in ("rawResponsePayload", "rawImageUrls", "actualParamsByImage", "revisedPromptByImage"):
        data.pop(key, None)
        raw = json.dumps(data, ensure_ascii=False)
        if len(raw.encode("utf-8")) <= PAYLOAD_MAX_BYTES:
            logger.warning("[图片工作台] payload 超限，已丢弃字段 %s", key)
            return raw
    data.pop("params", None)
    raw = json.dumps(data, ensure_ascii=False)
    logger.warning("[图片工作台] payload 严重超限，已降级为骨架（%d 字节）", len(raw.encode("utf-8")))
    return raw[:PAYLOAD_MAX_BYTES]


def _load_payload(raw: Optional[str]) -> Dict[str, Any]:
    if not raw:
        return {}
    try:
        val = json.loads(raw)
        return val if isinstance(val, dict) else {}
    except Exception:  # noqa: BLE001 单条脏数据不应该让列表整体 500
        logger.warning("[图片工作台] payload 解析失败，按空对象返回")
        return {}


def _asset_to_dict(row: AIStudioAsset) -> Dict[str, Any]:
    return {
        "client_key": row.client_key,
        "url": row.url,
        "thumb_url": row.thumb_url,
        "object_key": row.object_key,
        "width": row.width,
        "height": row.height,
        "source": row.source or "upload",
        "bytes": row.bytes,
        "mime": row.mime,
        "created_at_ms": int(row.created_at.timestamp() * 1000) if row.created_at else None,
    }


def _task_to_dict(row: AIStudioTask, meta: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    payload = _load_payload(row.payload)
    # 冗余列兜底：payload 缺字段时用列值补齐，保证前端一定能拿到 id/status
    payload.setdefault("id", row.client_id)
    payload.setdefault("status", row.status or "done")
    payload.setdefault("createdAt", int(row.created_at.timestamp() * 1000) if row.created_at else 0)
    # 产品名称物化列兜底：旧任务 payload.category 没有 productName（或运维直接
    # 改了 product_name 列）时，用列值投影回 payload，保证前端分组/展示/复用与
    # 服务端筛选同口径；payload 已有显式 productName 时仍以 payload 为准。
    # 列值为 NULL 表示未回填的历史行，跳过以保留前端对 productTitle/prompt 的回退。
    if row.product_name is not None:
        category = payload.get("category")
        if isinstance(category, dict):
            if "productName" not in category:
                category["productName"] = row.product_name
        elif category is None:
            payload["category"] = {"productName": row.product_name}
    payload["_project_id"] = row.project_id
    payload["_product_code"] = row.product_code
    info = meta or {}
    # 管理员视角：别人的记录标出归属，并剥掉「断线恢复」字段——
    # 否则管理员客户端启动时会把同事的 fal/自定义异步任务当成自己的去轮询。
    if info.get("is_other") or info.get("owner"):
        payload["_owner"] = info.get("owner")
        for key in ("falRequestId", "falEndpoint", "falRecoverable",
                    "customTaskId", "customRecoverable"):
            payload.pop(key, None)
    return payload


def _project_to_dict(row: AIStudioProject) -> Dict[str, Any]:
    payload = _load_payload(row.payload)
    payload.setdefault("id", row.client_id)
    payload["_title"] = row.title
    payload["_product_code"] = row.product_code
    return payload


# ============ 图片资产 ============

def _image_size(data: bytes) -> Tuple[Optional[int], Optional[int]]:
    try:
        from PIL import Image
        with Image.open(BytesIO(data)) as im:
            return int(im.width), int(im.height)
    except Exception:  # noqa: BLE001 尺寸只用于排版提示，取不到不影响主流程
        return None, None


def upsert_asset(db: Session, user, *, client_key: str, data: bytes, filename: str,
                 source: str = "upload", mime: Optional[str] = None) -> Dict[str, Any]:
    """上传图片到 TOS 并登记资产。同一 client_key 重复提交直接返回已有记录。"""
    client_key = (client_key or "").strip()
    if not client_key or len(client_key) > 64:
        raise AIStudioError("client_key 非法")
    if not data:
        raise AIStudioError("图片内容为空")
    if len(data) > 20 * 1024 * 1024:
        raise AIStudioError("单张图片不能超过 20MB")

    tid = getattr(user, "tenant_id", 0) or 0
    uid = getattr(user, "id", 0)
    # 查重必须带 user_id：client_key 是内容哈希，别人上传过同一张图不代表你也有这行；
    # 同时不过滤 deleted_at —— 软删过的行仍占着唯一键，要复活它而不是再插一条。
    existing = db.query(AIStudioAsset).filter(
        AIStudioAsset.tenant_id == tid,
        AIStudioAsset.user_id == uid,
        AIStudioAsset.client_key == client_key,
    ).first()
    if existing and existing.deleted_at is None:
        # 顺手治愈历史行：早期版本没写 object_key，这里补一次（只在为空时执行）
        if not existing.object_key:
            key = tos_service.key_from_public_url(existing.url)
            if key:
                existing.object_key = key
                db.commit()
                db.refresh(existing)
        return _asset_to_dict(existing)

    content_type = mime or tos_service.image_content_type(filename or "image.png")
    url = tos_service.upload_file_dedup(data, filename or "image.png",
                                        content_type=content_type, subdir=ASSET_SUBDIR)
    width, height = _image_size(data)
    # 只有桶确实开通了图片处理能力才下发 thumb_url —— 否则该 URL 会 400，
    # 前端 <img> 加载失败反而退回 /media 拉 base64（比直接用 CDN 原图更慢）。
    thumb = (
        tos_service.build_thumbnail_url(url, THUMB_WIDTH)
        if get_settings().TOS_IMAGE_PROCESS_ENABLED
        else ""
    )

    row = existing or AIStudioAsset(
        tenant_id=tid, user_id=uid, client_key=client_key,
    )
    row.url = url
    row.thumb_url = thumb if thumb != url else None
    # object_key 从 URL 反解（upload_file_dedup 只回 URL）。反解失败说明不是本桶地址，
    # 留空而不是瞎填——清理任务会跳过空 key，不会误删外部图。
    row.object_key = tos_service.key_from_public_url(url) or row.object_key
    row.width = width
    row.height = height
    row.source = (source or "upload")[:16]
    row.bytes = len(data)
    row.mime = (content_type or "")[:64]
    row.deleted_at = None
    if existing is None:
        db.add(row)
    db.commit()
    db.refresh(row)
    return _asset_to_dict(row)


def list_assets(db: Session, user, *, keys: Optional[Iterable[str]] = None,
                limit: int = PAGE_DEFAULT, offset: int = 0) -> List[Dict[str, Any]]:
    # own_only=False：管理员要知道别人的图才看得见别人任务里的图；
    # 普通用户仍被 is_admin 判定挡在本人范围内。
    q = _scope(db, AIStudioAsset, user, own_only=False)
    if keys:
        key_list = [k for k in dict.fromkeys(keys) if k][:PAGE_MAX]
        if not key_list:
            return []
        q = q.filter(AIStudioAsset.client_key.in_(key_list))
    rows = q.order_by(AIStudioAsset.id.asc()).offset(max(0, offset)).limit(
        min(max(1, limit), PAGE_MAX)).all()
    return [_asset_to_dict(r) for r in rows]


def get_asset(db: Session, user, client_key: str) -> Optional[AIStudioAsset]:
    # 读图允许管理员跨用户（否则管理员列表里别人的卡全是裂图）；
    # 删除/清空仍然是本人口径，见 delete_asset / clear_assets。
    return _scope(db, AIStudioAsset, user, own_only=False).filter(
        AIStudioAsset.client_key == client_key).first()


def list_asset_ids(db: Session, user, limit: int = 50000) -> List[str]:
    """只取 id 列表（前端启动清理孤儿图时用），不传图片本体。"""
    rows = _scope(db, AIStudioAsset, user).with_entities(
        AIStudioAsset.client_key).order_by(AIStudioAsset.id.asc()).limit(limit).all()
    return [r[0] for r in rows]


def list_referenced_asset_ids(db: Session, user, limit: int = 200000) -> List[str]:
    """本人**全部有效任务**引用到的图片 client_key 并集（孤儿清理专用）。

    为什么需要它：前端启动时会把「本地 IndexedDB 有、但没有任何任务引用」的图片删掉。
    分页之后 tasks 只加载前 N 条，若仍用「已加载任务」判断引用集合，其余任务的图片
    会被误判为孤儿删除。因此必须由服务端给出完整引用集合。

    口径固定为**本人**（own_only），即使管理员也不放大：清理的是本机 IndexedDB，
    别人任务的图片不会落到本地。只读 input_ids / output_ids 两列，不解析 payload。
    """
    tid = getattr(user, "tenant_id", 0) or 0
    uid = getattr(user, "id", 0)
    rows = (
        db.query(AIStudioTask.input_ids, AIStudioTask.output_ids)
        .filter(
            AIStudioTask.deleted_at.is_(None),
            AIStudioTask.tenant_id == tid,
            AIStudioTask.user_id == uid,
        )
        .order_by(AIStudioTask.id.asc())
        .limit(limit)
        .all()
    )
    out: set = set()
    for raw_in, raw_out in rows:
        for raw in (raw_in, raw_out):
            if not raw:
                continue
            try:
                vals = json.loads(raw)
            except (TypeError, ValueError):
                continue
            if isinstance(vals, list):
                for v in vals:
                    if isinstance(v, str) and v:
                        out.add(v)
    return sorted(out)


def delete_asset(db: Session, user, client_key: str) -> int:
    """软删除（不动物体存储：TOS 对象按内容寻址，可能被他人共享）"""
    from datetime import datetime
    rows = _scope(db, AIStudioAsset, user).filter(
        AIStudioAsset.client_key == client_key).all()
    for r in rows:
        r.deleted_at = datetime.now()
    if rows:
        db.commit()
    return len(rows)


def clear_assets(db: Session, user) -> int:
    from datetime import datetime
    rows = _scope(db, AIStudioAsset, user).all()
    for r in rows:
        r.deleted_at = datetime.now()
    if rows:
        db.commit()
    return len(rows)


# ============ 任务 ============

def _collect_task_asset_refs(item: Dict[str, Any]) -> List[Tuple[str, str, int]]:
    """从 TaskRecord 原文抽出 (client_key, role, sort_order)。

    与前端字段一一对应：
      outputImages              → output
      inputImageIds             → input
      category.styleReferenceImageId → reference（风格参考图，含产品图当模板）
      maskTargetImageId         → edit_source（被编辑的原图）
      maskImageId               → mask（遮罩图本身）

    streamPartialImageIds 不收：那是失败任务的中间产物，不是正式内容，
    记进来会让"任务的输出图"变脏。
    """
    refs: List[Tuple[str, str, int]] = []

    def push(values, role: str) -> None:
        if values is None:
            return
        if isinstance(values, str):
            values = [values]
        for idx, raw in enumerate(values):
            key = str(raw or "").strip()
            if key and len(key) <= 64:
                refs.append((key, role, idx))

    push(item.get("outputImages"), "output")
    push(item.get("inputImageIds"), "input")
    category = item.get("category") or {}
    if isinstance(category, dict):
        push([category.get("styleReferenceImageId")], "reference")
    push([item.get("maskTargetImageId")], "edit_source")
    push([item.get("maskImageId")], "mask")

    seen = set()
    unique: List[Tuple[str, str, int]] = []
    for key, role, order in refs:
        if (key, role) in seen:
            continue
        seen.add((key, role))
        unique.append((key, role, order))
    return unique


def _sync_task_assets(db: Session, task_row: AIStudioTask, item: Dict[str, Any]) -> int:
    """把一条任务的图片引用同步进关联表，返回新增行数。

    只增量、不删除：关联同时是"这张图确实被这个任务用过"的审计轨迹，
    前端重试/改写任务时旧图关联保留是对的（那次生成真的发生过）。
    唯一键 (task_id, client_key, role) 保证重复 putTask 不产生重复行 ——
    这也是用户要求"图片去重命中时也必须创建关联"的落点：
    关联由任务侧驱动，不依赖图片上传是否命中 TOS 去重。
    """
    refs = _collect_task_asset_refs(item)
    if not refs:
        return 0

    existing = {
        (r.client_key, r.role): r
        for r in db.query(AIStudioTaskAsset).filter(
            AIStudioTaskAsset.task_id == task_row.id
        ).all()
    }
    added = 0
    for key, role, order in refs:
        hit = existing.get((key, role))
        if hit is not None:
            # 顺序可能随输出调整变化，软删过的行也在这里复活
            if hit.sort_order != order or hit.deleted_at is not None:
                hit.sort_order = order
                hit.deleted_at = None
            continue
        db.add(AIStudioTaskAsset(
            tenant_id=task_row.tenant_id,
            user_id=task_row.user_id,
            task_id=task_row.id,
            task_client_id=task_row.client_id,
            client_key=key,
            role=role,
            sort_order=order,
        ))
        added += 1
    return added


def upsert_tasks(db: Session, user, items: List[Dict[str, Any]]) -> List[str]:
    """批量 upsert（前端 putTask 单条 + 导入时批量，共用同一实现）"""
    if not items:
        return []
    if len(items) > PAGE_MAX:
        raise AIStudioError(f"单次最多提交 {PAGE_MAX} 条")
    tid = getattr(user, "tenant_id", 0) or 0
    uid = getattr(user, "id", 0)
    saved: List[str] = []

    client_ids = [str(it.get("id") or "").strip() for it in items]
    client_ids = [c for c in client_ids if c]
    exist_map = {}
    if client_ids:
        for row in db.query(AIStudioTask).filter(
            AIStudioTask.tenant_id == tid,
            AIStudioTask.client_id.in_(client_ids[:PAGE_MAX]),
        ).all():
            exist_map[row.client_id] = row

    for it in items:
        cid = str(it.get("id") or "").strip()
        if not cid or len(cid) > 64:
            continue
        payload = _dump_payload(it, drop_keys=("boundProduct", "autoBindType"))
        params = it.get("params") or {}
        category = it.get("category") or {}
        out_ids = it.get("outputImages") or []
        in_ids = it.get("inputImageIds") or []
        finished_ms = it.get("finishedAt")

        row = exist_map.get(cid)
        if row is None:
            row = AIStudioTask(tenant_id=tid, user_id=uid, client_id=cid)
            db.add(row)
        elif row.deleted_at is not None:
            # 软删过的任务又被提交（多端场景：A 端删了、B 端还在更新同一任务）：
            # upsert 语义上是"写入即存在"，这里复活主行，否则会写进一条查不到的任务。
            # 唯一键 (tenant_id, client_id) 不允许再插一条，只能复活。
            row.deleted_at = None
        # 归属不可被后续写入篡改：只允许本人在自己记录上更新
        elif row.user_id != uid and not is_admin(db, user):
            continue
        row.workflow = (str(category.get("workflow") or it.get("workflow") or "")[:32]) or None
        row.status = (str(it.get("status") or "")[:16]) or None
        row.prompt = (str(it.get("prompt") or "")[:20000]) or None
        row.product_code = (str(it.get("_product_code") or it.get("productCode") or "")[:64]) or None
        # 产品名称物化：筛选候选、过滤与需求归套都读这一列，payload 仍是唯一真源。
        # 新任务写 category.productName（显式空串表示「未识别产品」，不再回退标题）；
        # 旧端 payload 没有 productName 字段时回退 category.productTitle。
        # 历史任务由 scripts/migrate_task_product_name.py 回填，这里增量维护。
        if "productName" in category:
            product_name_raw = category.get("productName") or ""
        else:
            product_name_raw = category.get("productTitle") or ""
        row.product_name = str(product_name_raw).strip()[:255]
        # 商品标题继续保留（可选策划输入），不再作为筛选主键。
        row.product_title = (str(category.get("productTitle") or "").strip()[:255]) or None
        row.input_ids = json.dumps(in_ids, ensure_ascii=False)[:60000] if in_ids else None
        row.output_ids = json.dumps(out_ids, ensure_ascii=False)[:60000] if out_ids else None
        row.payload = payload
        if isinstance(finished_ms, (int, float)) and finished_ms > 0:
            row.finished_at = datetime.fromtimestamp(finished_ms / 1000)
        pid = it.get("_project_id")
        if isinstance(pid, int) and pid > 0:
            row.project_id = pid
        # ERP 媒体任务中心图片业务线（V1.1 P2）：任务所属提报单关联。
        # 前端在 category.mediaRequestId（或顶层 mediaRequestId）携带；核验同租户且
        # 是图片业务线单据（image_business_type 非空或 demand_type 为 Listing/普通A+）后才写入，
        # 防止任意传 ID 关联他人/无关单据；独立使用工作台时不携带该字段，保持为空。
        mreq_raw = category.get("mediaRequestId") or it.get("mediaRequestId")
        if mreq_raw is not None:
            try:
                mreq_id = int(mreq_raw)
            except (TypeError, ValueError):
                mreq_id = 0
            if mreq_id > 0:
                mreq = db.execute(text(
                    "SELECT id, image_business_type, demand_type FROM media_requests "
                    "WHERE id = :id AND tenant_id = :tid AND deleted_at IS NULL"
                ), {"id": mreq_id, "tid": tid}).fetchone()
                biz_demands = ("Listing 图片", "普通 A+ 图片")
                if mreq is not None and (
                    str(mreq[1] or "").strip() or str(mreq[2] or "") in biz_demands
                ):
                    row.media_request_id = mreq_id
                else:
                    logger.warning(
                        "[图片工作台] 拒绝关联媒体提报单 task=%s mreq=%s（不存在/租户不符/非图片业务线）",
                        cid[:12], mreq_id,
                    )
        # 新建任务时 row.id 要 flush 后才拿得到，关联表需要它
        db.flush()
        try:
            _sync_task_assets(db, row, it)
        except Exception as e:  # noqa: BLE001 关联失败不能连累任务保存
            logger.warning("[图片工作台] 任务关联写入失败 task=%s: %s", cid[:12], e)
        # V1.1 §6.6 完整语义：任务完成（done）且有产出、且已关联图片业务线提报单时，
        # 服务端自动把输出资产归集到 media_request_assets——不再只依赖编排回调一次性
        # 归集，用户在工作台手动生成 / 复用配置生成的新图同样回流。失败只记日志。
        try:
            if row.media_request_id and (row.status or "") == "done" and out_ids:
                _collect_task_outputs_to_request(db, row)
        except Exception as e:  # noqa: BLE001 归集失败不连累任务保存
            logger.warning("[图片工作台] 任务产出自动归集失败 task=%s mreq=%s: %s",
                           cid[:12], row.media_request_id, e)
        saved.append(cid)

    if saved:
        db.commit()
    return saved


def _collect_task_outputs_to_request(db: Session, task_row: AIStudioTask) -> int:
    """把完成任务的输出资产自动归集到关联提报单（V1.1 §6.6 / 用户确认方案）。

    - source_type：amazon-listing / amazon-aplus 任务 → generated；其它（编辑链路）→ edited；
    - 编辑任务按 payload.imageEditContext.sourceImageId 找本单父资产，
      parent_asset_id 与 version_no 递增成版本链；生成任务 version_no=1；
    - 幂等：唯一键 (tenant, request, asset, source_type) 命中即跳过；
    - 仅图片业务线单据（image_business_type 非空）归集。
    """
    tid = task_row.tenant_id
    rid = task_row.media_request_id
    if not rid:
        return 0
    mreq = db.execute(text(
        "SELECT id FROM media_requests "
        "WHERE id = :rid AND tenant_id = :tid AND deleted_at IS NULL "
        "AND image_business_type IS NOT NULL AND image_business_type != ''"
    ), {"rid": rid, "tid": tid}).fetchone()
    if mreq is None:
        return 0

    try:
        payload = json.loads(task_row.payload or "{}")
    except Exception:  # noqa: BLE001
        payload = {}
    category = payload.get("category") or {}
    slot = (str(category.get("amazonSlot") or "").strip()) or None
    workflow = (task_row.workflow or "")
    source_type = "edited" if workflow not in ("amazon-listing", "amazon-aplus") else "generated"

    out_keys = []
    try:
        out_keys = [str(k) for k in json.loads(task_row.output_ids or "[]") if k]
    except Exception:  # noqa: BLE001
        out_keys = []
    if not out_keys:
        return 0

    # 编辑来源：父资产行（同单内）→ 版本递增
    parent_row_id: Optional[int] = None
    version_no = 1
    if source_type == "edited":
        src_key = str(((payload.get("imageEditContext") or {}).get("sourceImageId") or "")).strip()
        if src_key:
            src_asset = db.query(AIStudioAsset).filter(
                AIStudioAsset.tenant_id == tid,
                AIStudioAsset.client_key == src_key,
                AIStudioAsset.deleted_at.is_(None),
            ).first()
            if src_asset is not None:
                parent = db.execute(text(
                    "SELECT id, version_no FROM media_request_assets "
                    "WHERE tenant_id = :tid AND request_id = :rid AND asset_id = :aid "
                    "ORDER BY id DESC LIMIT 1"
                ), {"tid": tid, "rid": rid, "aid": src_asset.id}).fetchone()
                if parent is not None:
                    parent_row_id = parent[0]
                    version_no = int(parent[1] or 1) + 1

    assets = db.query(AIStudioAsset).filter(
        AIStudioAsset.tenant_id == tid,
        AIStudioAsset.client_key.in_(out_keys),
        AIStudioAsset.deleted_at.is_(None),
    ).all()
    by_key = {a.client_key: a for a in assets}
    added = 0
    for key in out_keys:
        asset = by_key.get(key)
        if asset is None:
            continue
        dup = db.execute(text(
            "SELECT id FROM media_request_assets "
            "WHERE tenant_id = :tid AND request_id = :rid AND asset_id = :aid AND source_type = :stype"
        ), {"tid": tid, "rid": rid, "aid": asset.id, "stype": source_type}).fetchone()
        if dup is not None:
            continue
        db.execute(text(
            "INSERT INTO media_request_assets "
            "(tenant_id, request_id, asset_id, asset_client_key, source_task_id, "
            " source_type, source_slot, parent_asset_id, version_no, created_by) "
            "VALUES (:tid, :rid, :aid, :akey, :stid, :stype, :slot, :parent, :vno, :uid)"
        ), {
            "tid": tid, "rid": rid, "aid": asset.id, "akey": key,
            "stid": task_row.id, "stype": source_type, "slot": slot,
            "parent": parent_row_id, "vno": version_no, "uid": task_row.user_id,
        })
        added += 1
    return added


def get_task_detail(db: Session, user, task_client_id: str) -> Dict[str, Any]:
    """单任务详情（payload 原文 + 输入/输出资产元信息）。

    「复用配置」跳转用：前端拉原任务 prompt/params/参考图 URL 填入首页输入。
    权限与任务列表一致：本人或同租户管理员；跨租户 404。
    """
    task = _scope(db, AIStudioTask, user, own_only=False).filter(
        AIStudioTask.client_id == task_client_id).first()
    if task is None:
        raise AIStudioError("任务不存在或无权访问", status_code=404)

    data = _task_to_dict(task)
    keys: List[str] = []
    for raw in (task.input_ids, task.output_ids):
        try:
            keys.extend([str(k) for k in json.loads(raw or "[]") if k])
        except Exception:  # noqa: BLE001
            pass
    meta = _asset_meta_map(db, task.user_id, keys)
    in_keys = [str(k) for k in json.loads(task.input_ids or "[]") if k]
    out_keys = [str(k) for k in json.loads(task.output_ids or "[]") if k]
    data["input_assets"] = [meta.get(k) for k in in_keys if meta.get(k)]
    data["output_assets"] = [meta.get(k) for k in out_keys if meta.get(k)]
    data["media_request_id"] = task.media_request_id
    _attach_bound_products(db, [task], [data])
    return data


# ============ 工作台生成图绑定产品 ============

BOUND_IMAGE_TYPES = ("listing", "aplus")


def _infer_task_bound_type(payload: Dict[str, Any], workflow_hint: str = "") -> str:
    """按任务记录自动区分绑定类型：A+ 任务/槽位/提示词 → aplus，其余 → listing。

    依据（优先取任务自身记录）：
    - category.workflow / 顶层 workflow / ai_studio_tasks.workflow 列为 amazon-aplus
    - category.amazonSlot 以 A+ 开头（A+BANNER / A+L02 …）或带 aPlusType
    - 旧任务无显式分类时，按 A+ 策划提示词特征回退判断
    """
    category = payload.get("category") or {}
    workflow = str(category.get("workflow") or payload.get("workflow") or workflow_hint or "").strip().lower()
    slot = str(category.get("amazonSlot") or "").strip().upper()
    if workflow == "amazon-aplus" or slot.startswith("A+") or str(category.get("aPlusType") or "").strip():
        return "aplus"
    if workflow == "amazon-listing":
        return "listing"
    prompt = str(payload.get("prompt") or "").lower()
    if "amazon a+" in prompt or "a+ module requirements" in prompt or "seller central recommended upload size" in prompt:
        return "aplus"
    return "listing"


def bind_task_to_product(
    db: Session, user, task_client_id: str, product_id: int, image_type: Optional[str] = None,
) -> Dict[str, Any]:
    """把工作台已完成任务的全部生成输出图绑定到指定产品（Listing/A+ 分类展示）。

    同一任务重复绑定/换绑 = 软删旧绑定后写入新绑定；任务归属校验同任务详情
    （本人或同租户管理员）。返回绑定结果及最新 boundProduct。
    绑定类型（listing / aplus）始终按任务记录自动区分；image_type 参数仅为兼容旧调用保留，
    不再覆盖自动识别结果（传入非法值仍会返回 400）。
    """
    cid = (task_client_id or "").strip()
    if not cid:
        raise AIStudioError("缺少任务ID")
    task = _scope(db, AIStudioTask, user, own_only=False).filter(
        AIStudioTask.client_id == cid).first()
    if task is None:
        raise AIStudioError("任务不存在或无权访问", status_code=404)
    tid = int(task.tenant_id or 0)
    prod = db.execute(text(
        "SELECT id, product_code, name FROM products "
        "WHERE id = :pid AND tenant_id = :tid AND deleted_at IS NULL"
    ), {"pid": int(product_id), "tid": tid}).fetchone()
    if prod is None:
        raise AIStudioError("产品不存在或已删除", status_code=404)
    if (task.status or "") != "done":
        raise AIStudioError("仅已生成完成的任务图片可以绑定产品")
    payload = _load_payload(task.payload)
    req_type = (image_type or "").strip().lower()
    if req_type and req_type not in BOUND_IMAGE_TYPES:
        raise AIStudioError("图片类型只支持 listing / aplus")
    # 自动区分：忽略客户端传入的 image_type（仅保留合法性校验兼容旧调用）
    resolved_type = _infer_task_bound_type(payload, str(getattr(task, "workflow", "") or ""))

    try:
        out_keys = [str(k) for k in json.loads(task.output_ids or "[]") if k]
    except Exception:  # noqa: BLE001
        out_keys = []
    if not out_keys:
        raise AIStudioError("该任务没有可绑定的生成图片")
    meta = _asset_meta_map(db, task.user_id, out_keys)
    bindable: List[Tuple[str, str, Optional[str]]] = []
    for key in out_keys:
        info = meta.get(key) or {}
        url = str(info.get("url") or "").strip()
        if url:
            thumb = info.get("thumb_url")
            bindable.append((key, url, str(thumb) if thumb else None))
    if not bindable:
        raise AIStudioError("未找到可绑定的生成图片地址")

    category = payload.get("category") or {}
    slot = str(category.get("amazonSlot") or "").strip()[:32] or None
    now = datetime.now()
    db.query(ProductBoundImage).filter(
        ProductBoundImage.tenant_id == tid,
        ProductBoundImage.task_client_id == cid,
        ProductBoundImage.deleted_at.is_(None),
    ).update({ProductBoundImage.deleted_at: now}, synchronize_session=False)
    for key, url, thumb in bindable:
        db.add(ProductBoundImage(
            tenant_id=tid,
            product_id=int(prod[0]),
            image_type=resolved_type,
            url=url[:1000],
            thumb_url=thumb[:1000] if thumb else None,
            client_key=key[:64],
            task_client_id=cid,
            source_slot=slot,
            bound_by=getattr(user, "id", 0) or None,
            bound_at=now,
        ))
    db.commit()
    bound_product = {
        "id": int(prod[0]),
        "productCode": prod[1] or "",
        "name": prod[2] or "",
        "imageType": resolved_type,
        "imageCount": len(bindable),
    }
    return {
        "task_id": cid,
        "product": {"id": int(prod[0]), "product_code": prod[1] or "", "name": prod[2] or ""},
        "image_type": resolved_type,
        "image_count": len(bindable),
        "boundProduct": bound_product,
    }


def bind_tasks_to_product(
    db: Session, user, task_client_ids: List[str], product_id: int,
    bound_mode: Optional[str] = None,
) -> Dict[str, Any]:
    """批量绑定：多选任务绑定到同一产品。

    - 每条任务按自身记录自动区分 Listing/A+（不接收外部类型覆盖）。
    - 已绑定任务处理方式 bound_mode：
      * "skip"（默认）：保留原绑定不动，计为 skipped_bound；
      * "rebind"：已绑定任务也换绑到所选产品，计为 rebound（附带 from_product）。
    - 单条失败（未生成完成 / 无输出图 / 不存在）不影响其他任务，结果逐条返回。
    """
    ids: List[str] = []
    seen = set()
    for raw in task_client_ids or []:
        cid = str(raw or "").strip()
        if cid and cid not in seen:
            seen.add(cid)
            ids.append(cid)
    if not ids:
        raise AIStudioError("请选择要绑定的任务")
    if len(ids) > 200:
        raise AIStudioError("单次最多绑定 200 条任务")
    mode = (bound_mode or "skip").strip().lower()
    if mode not in ("skip", "rebind"):
        raise AIStudioError("已绑定任务处理方式只支持 skip / rebind")

    first_task = _scope(db, AIStudioTask, user, own_only=False).filter(
        AIStudioTask.client_id == ids[0]).first()
    if first_task is None:
        raise AIStudioError("任务不存在或无权访问", status_code=404)
    tid = int(first_task.tenant_id or 0)
    prod = db.execute(text(
        "SELECT id, product_code, name FROM products "
        "WHERE id = :pid AND tenant_id = :tid AND deleted_at IS NULL"
    ), {"pid": int(product_id), "tid": tid}).fetchone()
    if prod is None:
        raise AIStudioError("产品不存在或已删除", status_code=404)

    # 只对当前用户可见的任务做跳过/换绑判断；同租户不可见任务不得返回其绑定信息
    visible_ids = {
        str(r[0])
        for r in _scope(db, AIStudioTask, user, own_only=False)
        .filter(AIStudioTask.client_id.in_(ids))
        .with_entities(AIStudioTask.client_id)
        .all()
        if r[0]
    }
    # 预取当前有效绑定（仅可见任务；含已绑定任务原产品信息，用于跳过判断与换绑提示）
    existing_map: Dict[str, List[ProductBoundImage]] = {}
    bindings = db.query(ProductBoundImage).filter(
        ProductBoundImage.tenant_id == tid,
        ProductBoundImage.task_client_id.in_(list(visible_ids)),
        ProductBoundImage.deleted_at.is_(None),
    ).order_by(ProductBoundImage.id.desc()).all() if visible_ids else []
    for b in bindings:
        existing_map.setdefault(b.task_client_id or "", []).append(b)
    old_pids = {int(bs[0].product_id) for bs in existing_map.values() if bs}
    old_products: Dict[int, Dict[str, Any]] = {}
    if old_pids:
        ph = ",".join(str(pid) for pid in old_pids)
        for r in db.execute(text(
            f"SELECT id, product_code, name FROM products WHERE tenant_id = :tid AND id IN ({ph})"
        ), {"tid": tid}).fetchall():
            old_products[int(r[0])] = {"id": int(r[0]), "product_code": r[1] or "", "name": r[2] or ""}

    def _existing_info(bs: List[ProductBoundImage]) -> Dict[str, Any]:
        first = bs[0]
        base = old_products.get(int(first.product_id)) or {
            "id": int(first.product_id), "product_code": "", "name": f"产品#{first.product_id}",
        }
        return {**base, "image_type": first.image_type, "image_count": len(bs)}

    items: List[Dict[str, Any]] = []
    success = 0
    failed = 0
    skipped = 0
    for cid in ids:
        if cid not in visible_ids:
            failed += 1
            items.append({
                "task_id": cid,
                "ok": False,
                "status": "failed",
                "error": "任务不存在或无权访问",
            })
            continue
        existing = existing_map.get(cid) or []
        if existing and mode == "skip":
            skipped += 1
            items.append({
                "task_id": cid,
                "ok": False,
                "status": "skipped_bound",
                "bound_product": _existing_info(existing),
            })
            continue
        try:
            res = bind_task_to_product(db, user, cid, product_id, None)
            success += 1
            item: Dict[str, Any] = {
                "task_id": cid,
                "ok": True,
                "status": "rebound" if existing else "bound",
                "image_type": res["image_type"],
                "image_count": res["image_count"],
            }
            if existing:
                item["from_product"] = _existing_info(existing)
            items.append(item)
        except AIStudioError as e:
            failed += 1
            items.append({"task_id": cid, "ok": False, "status": "failed", "error": str(e)})
        except Exception as e:  # noqa: BLE001 单条失败不影响其余任务
            db.rollback()
            failed += 1
            items.append({"task_id": cid, "ok": False, "status": "failed", "error": f"绑定失败：{str(e)[:120]}"})

    return {
        "product": {"id": int(prod[0]), "product_code": prod[1] or "", "name": prod[2] or ""},
        "mode": mode,
        "total": len(ids),
        "success": success,
        "skipped": skipped,
        "failed": failed,
        "items": items,
    }


def unbind_task_from_product(db: Session, user, task_client_id: str) -> Dict[str, Any]:
    """解除任务图片与产品的绑定（软删绑定记录）。"""
    cid = (task_client_id or "").strip()
    if not cid:
        raise AIStudioError("缺少任务ID")
    task = _scope(db, AIStudioTask, user, own_only=False).filter(
        AIStudioTask.client_id == cid).first()
    if task is None:
        raise AIStudioError("任务不存在或无权访问", status_code=404)
    count = db.query(ProductBoundImage).filter(
        ProductBoundImage.tenant_id == int(task.tenant_id or 0),
        ProductBoundImage.task_client_id == cid,
        ProductBoundImage.deleted_at.is_(None),
    ).update({ProductBoundImage.deleted_at: datetime.now()}, synchronize_session=False)
    db.commit()
    return {"task_id": cid, "unbound": int(count or 0)}


def unbind_tasks_from_product(db: Session, user, task_client_ids: List[str]) -> Dict[str, Any]:
    """批量解除多选任务的产品绑定（每个任务解除其全部已绑定图片）。

    逐条处理并返回结果：不存在的任务记失败，不影响其余任务。
    """
    ids: List[str] = []
    seen = set()
    for raw in task_client_ids or []:
        cid = str(raw or "").strip()
        if cid and cid not in seen:
            seen.add(cid)
            ids.append(cid)
    if not ids:
        raise AIStudioError("请选择要解除绑定的任务")
    if len(ids) > 200:
        raise AIStudioError("单次最多解除 200 条任务")
    # 与批量绑定一致：首个任务不存在/不可见时直接 404；其余任务逐条返回结果
    first_task = _scope(db, AIStudioTask, user, own_only=False).filter(
        AIStudioTask.client_id == ids[0]).first()
    if first_task is None:
        raise AIStudioError("任务不存在或无权访问", status_code=404)

    items: List[Dict[str, Any]] = []
    success = 0
    failed = 0
    unbound = 0
    for cid in ids:
        try:
            res = unbind_task_from_product(db, user, cid)
            success += 1
            n = int(res.get("unbound") or 0)
            unbound += n
            items.append({"task_id": cid, "ok": True, "unbound": n})
        except AIStudioError as e:
            failed += 1
            items.append({"task_id": cid, "ok": False, "error": str(e)})
        except Exception as e:  # noqa: BLE001 单条失败不影响其余任务
            db.rollback()
            failed += 1
            items.append({"task_id": cid, "ok": False, "error": f"解除绑定失败：{str(e)[:120]}"})

    return {
        "total": len(ids),
        "success": success,
        "failed": failed,
        "unbound": unbound,
        "items": items,
    }


def _owner_names(db: Session, user_ids: Iterable[int]) -> Dict[int, str]:
    ids = [i for i in dict.fromkeys(user_ids) if i]
    if not ids:
        return {}
    from sqlalchemy import text
    rows = db.execute(
        text("SELECT id, username FROM users WHERE id IN :ids"),
        {"ids": tuple(ids)},
    ).fetchall()
    return {r[0]: r[1] for r in rows}


def _parse_day(value: Optional[str], end_of_day: bool = False) -> Optional[datetime]:
    """'YYYY-MM-DD' → datetime；非法值忽略（不因筛选参数写错而 500）。"""
    if not value:
        return None
    try:
        d = datetime.strptime(value[:10], "%Y-%m-%d")
    except (TypeError, ValueError):
        return None
    return d.replace(hour=23, minute=59, second=59, microsecond=999999) if end_of_day else d


def _bound_task_client_ids(db: Session, tenant_id: int) -> List[str]:
    """当前租户下存在有效绑定记录（未软删）的任务 client_id 列表。

    不直接做 product_bound_images.task_client_id = ai_studio_tasks.client_id 的 SQL 关联：
    新表与旧任务表的字符集排序规则可能不同（MySQL 1267 Illegal mix of collations）。
    先取出绑定任务集合，再在任务表上做 IN 参数比较，口径仍为「存在有效绑定记录」。
    旧库/测试库若尚未创建该表，按无绑定处理，避免任务列表与 facets 整体 500。
    """
    try:
        rows = db.execute(text(
            "SELECT DISTINCT task_client_id FROM product_bound_images "
            "WHERE tenant_id = :tid AND deleted_at IS NULL AND task_client_id IS NOT NULL"
        ), {"tid": int(tenant_id or 0)}).fetchall()
    except SQLAlchemyError:
        db.rollback()
        return []
    return [str(r[0]) for r in rows if r[0]]


def _task_query(
    db: Session,
    user,
    *,
    scope: str = "mine",
    workflow: Optional[str] = None,
    project_id: Optional[int] = None,
    status: Optional[str] = None,
    product_code: Optional[str] = None,
    product_name: Optional[str] = None,
    product_title: Optional[str] = None,
    favorite: Optional[bool] = None,
    aspect: Optional[str] = None,
    keyword: Optional[str] = None,
    created_from: Optional[str] = None,
    created_to: Optional[str] = None,
    bound: Optional[bool] = None,
):
    """任务查询的唯一构造点：列表与计数共用，保证 total 与 items 永远同口径。

    筛选全部下推到 SQL（status/workflow/product_code 有独立列与索引；
    favorite/aspect/product_name/product_title 是迁移出来的物化列；keyword 走 prompt LIKE）。
    产品筛选按 product_name 优先、product_title 回退（兼容旧任务数据）。
    排序固定 created_at DESC, id DESC —— 同一秒内多条也能稳定分页。
    """
    q = _scope(db, AIStudioTask, user, own_only=scope != "tenant")
    if workflow:
        q = q.filter(AIStudioTask.workflow == workflow)
    if project_id:
        q = q.filter(AIStudioTask.project_id == project_id)
    if status:
        q = q.filter(AIStudioTask.status == status)
    if product_code:
        q = q.filter(AIStudioTask.product_code == product_code)
    # 产品筛选：新参数 product_name 优先；旧参数 product_title 保留兼容。
    # 记录维度上 product_name 为 NULL（旧任务从未写过该列）时回退 product_title；
    # 新任务显式写入空串表示「未识别产品」，不参与回退。
    name_filter = product_name if product_name is not None else product_title
    if name_filter:
        effective_name = func.coalesce(AIStudioTask.product_name, AIStudioTask.product_title)
        if name_filter == UNCATEGORIZED_PRODUCT:
            # 前端「未识别产品」：产品名称与回退标题都为空的记录（与 facets 口径一致）
            q = q.filter(or_(effective_name.is_(None), func.trim(effective_name) == ""))
        else:
            # 与 facets 的 TRIM 分组口径一致，避免名称带首尾空格时下拉选中后查不到
            q = q.filter(func.trim(effective_name) == name_filter.strip())
    if favorite is not None:
        q = q.filter(AIStudioTask.is_favorite.is_(bool(favorite)))
    if bound is not None:
        # 是否已绑定产品：以存在有效绑定记录（未软删）为准，列表/计数/facets 同口径
        bound_ids = _bound_task_client_ids(db, int(getattr(user, "tenant_id", 0) or 0))
        bound_cond = AIStudioTask.client_id.in_(bound_ids)
        q = q.filter(bound_cond if bound else ~bound_cond)
    if aspect:
        q = q.filter(AIStudioTask.aspect == aspect)
    if keyword:
        kw = f"%{keyword.strip()[:100]}%"
        q = q.filter(AIStudioTask.prompt.like(kw))
    day_from = _parse_day(created_from)
    day_to = _parse_day(created_to, end_of_day=True)
    if day_from:
        q = q.filter(AIStudioTask.created_at >= day_from)
    if day_to:
        q = q.filter(AIStudioTask.created_at <= day_to)
    return q


def list_tasks(db: Session, user, *, limit: int = PAGE_MAX, offset: int = 0,
               workflow: Optional[str] = None, project_id: Optional[int] = None,
               scope: str = "mine", status: Optional[str] = None,
               product_code: Optional[str] = None, product_name: Optional[str] = None,
               product_title: Optional[str] = None,
               favorite: Optional[bool] = None,
               aspect: Optional[str] = None, keyword: Optional[str] = None,
               created_from: Optional[str] = None,
               created_to: Optional[str] = None,
               bound: Optional[bool] = None) -> List[Dict[str, Any]]:
    """任务列表（传统 offset 分页）。

    scope="mine"（默认）：只看本人，管理员也一样；scope="tenant"：管理员看整租户，
    普通用户仍被 _scope 强制收窄（后端拦截，不依赖前端）。
    """
    q = _task_query(
        db, user, scope=scope, workflow=workflow, project_id=project_id,
        status=status, product_code=product_code, product_name=product_name,
        product_title=product_title,
        favorite=favorite,
        aspect=aspect, keyword=keyword, created_from=created_from, created_to=created_to,
        bound=bound,
    )
    rows = q.order_by(AIStudioTask.created_at.desc(), AIStudioTask.id.desc()).offset(
        max(0, offset)).limit(min(max(1, limit), PAGE_MAX)).all()

    my_id = getattr(user, "id", 0)
    others = [r.user_id for r in rows if r.user_id != my_id]
    names = _owner_names(db, others) if others else {}
    out = []
    for r in rows:
        if r.user_id == my_id:
            out.append(_task_to_dict(r))
        else:
            out.append(_task_to_dict(r, {"is_other": True, "owner": names.get(r.user_id) or f"用户{r.user_id}"}))
    _attach_bound_products(db, rows, out)
    return out


def count_tasks(db: Session, user, *, scope: str = "mine",
                workflow: Optional[str] = None, project_id: Optional[int] = None,
                status: Optional[str] = None, product_code: Optional[str] = None,
                product_name: Optional[str] = None,
                product_title: Optional[str] = None,
                favorite: Optional[bool] = None, aspect: Optional[str] = None,
                keyword: Optional[str] = None, created_from: Optional[str] = None,
                created_to: Optional[str] = None,
                bound: Optional[bool] = None) -> int:
    """与 list_tasks 完全同口径（同一 _task_query），否则总页数会算错。"""
    q = _task_query(
        db, user, scope=scope, workflow=workflow, project_id=project_id,
        status=status, product_code=product_code, product_name=product_name,
        product_title=product_title,
        favorite=favorite,
        aspect=aspect, keyword=keyword, created_from=created_from, created_to=created_to,
        bound=bound,
    )
    return q.count()


def _attach_bound_products(db: Session, rows, payloads: List[Dict[str, Any]]) -> None:
    """给任务列表/详情补上 boundProduct（从 product_bound_images 实时读取，覆盖 payload 中旧字段）。"""
    if not payloads:
        return
    if not rows:
        for p in payloads:
            p["boundProduct"] = None
            p["autoBindType"] = _infer_task_bound_type(p)
        return
    tid = int(getattr(rows[0], "tenant_id", 0) or 0)
    cids = [r.client_id for r in rows]
    try:
        bindings = db.query(ProductBoundImage).filter(
            ProductBoundImage.tenant_id == tid,
            ProductBoundImage.task_client_id.in_(cids),
            ProductBoundImage.deleted_at.is_(None),
        ).order_by(ProductBoundImage.id.desc()).all()
    except SQLAlchemyError:
        # 旧库/测试库尚未创建 product_bound_images 表：绑定信息按空处理，不影响列表与详情
        db.rollback()
        bindings = []
    by_task: Dict[str, List[ProductBoundImage]] = {}
    for b in bindings:
        by_task.setdefault(b.task_client_id or "", []).append(b)
    pids = {b.product_id for bs in by_task.values() for b in bs}
    products: Dict[int, Dict[str, str]] = {}
    if pids:
        ph = ",".join(str(int(pid)) for pid in pids)
        prow = db.execute(text(
            f"SELECT id, product_code, name FROM products WHERE tenant_id = :tid AND id IN ({ph})"
        ), {"tid": tid}).fetchall()
        products = {int(r[0]): {"product_code": r[1] or "", "name": r[2] or ""} for r in prow}
    for row, payload in zip(rows, payloads):
        # 自动区分 Listing/A+：按任务自身记录（workflow/槽位/提示词）推断，前端绑定弹窗直接展示
        payload["autoBindType"] = _infer_task_bound_type(
            payload, str(getattr(row, "workflow", "") or ""))
        bs = by_task.get(row.client_id) or []
        if not bs:
            payload["boundProduct"] = None
            continue
        first = bs[0]
        prod = products.get(first.product_id) or {"product_code": "", "name": f"产品#{first.product_id}"}
        payload["boundProduct"] = {
            "id": int(first.product_id),
            "productCode": prod["product_code"],
            "name": prod["name"],
            "imageType": first.image_type,
            "imageCount": len(bs),
        }


def task_facets(db: Session, user, *, scope: str = "mine") -> Dict[str, Any]:
    """筛选候选值（服务端算，不能拿当前页推导）。

    口径：同 scope 的**全部**记录，**不带**已选条件（否则选了一个状态后
    其他状态就从候选里消失，用户无法切回）。与等级池 _pool_facets 同一思路。
    """
    base = _scope(db, AIStudioTask, user, own_only=scope != "tenant")

    def _group(col):
        rows = base.with_entities(col, func.count(AIStudioTask.id)).group_by(col).all()
        return [{"value": v, "count": c} for v, c in rows if v not in (None, "")]

    fav_rows = base.with_entities(
        AIStudioTask.is_favorite, func.count(AIStudioTask.id)
    ).group_by(AIStudioTask.is_favorite).all()
    favorite = {("true" if v else "false"): c for v, c in fav_rows}

    owners: List[Dict[str, Any]] = []
    if scope == "tenant":
        owner_rows = base.with_entities(
            AIStudioTask.user_id, func.count(AIStudioTask.id)
        ).group_by(AIStudioTask.user_id).all()
        names = _owner_names(db, [r[0] for r in owner_rows])
        owners = [{"id": uid, "name": names.get(uid) or f"用户{uid}", "count": c}
                  for uid, c in owner_rows]

    # 产品筛选按**产品名称**维度：product_code 列历史上从未写入（全 NULL），
    # 用它做候选只会剩一个「全部产品」。新任务读 product_name，旧任务（列为 NULL）
    # 回退 product_title；显式空串表示「未识别产品」，不参与回退。
    # TRIM 分组：避免尾随空格把同一产品拆成两个候选。
    effective_name = func.coalesce(AIStudioTask.product_name, AIStudioTask.product_title)
    product_groups = _group(func.trim(effective_name))
    bound_ids = _bound_task_client_ids(db, int(getattr(user, "tenant_id", 0) or 0))
    bound_cond = AIStudioTask.client_id.in_(bound_ids)
    bound_total = base.count()
    bound_count = base.filter(bound_cond).count()
    return {
        "status": _group(AIStudioTask.status),
        "workflow": _group(AIStudioTask.workflow),
        "aspect": _group(AIStudioTask.aspect),
        "product_names": product_groups,
        # 兼容旧前端字段名（口径与 product_names 一致）
        "product_titles": product_groups,
        "uncategorized_count": base.filter(or_(
            effective_name.is_(None),
            func.trim(effective_name) == "",
        )).count(),
        "favorite": favorite,
        "bound": {"true": int(bound_count), "false": int(max(0, bound_total - bound_count))},
        "owners": owners,
        "total": base.count(),
    }


def _asset_meta_map(db: Session, task_owner_id: int, keys: Sequence[str]) -> Dict[str, Dict[str, Any]]:
    """按 client_key 取资产元信息。

    同一 client_key 在 (tenant, user) 维度可能有多行（多人各自上传同一张图），
    优先取**任务所有者**那一行，没有才退到同租户任意一行 —— 这样管理员看别人
    的任务时，链接仍然指向能访问的那份记录。
    """
    wanted = [k for k in dict.fromkeys(keys) if k]
    if not wanted:
        return {}
    rows = db.query(AIStudioAsset).filter(
        AIStudioAsset.client_key.in_(wanted),
        AIStudioAsset.deleted_at.is_(None),
    ).all()
    out: Dict[str, Dict[str, Any]] = {}
    for row in rows:
        hit = out.get(row.client_key)
        if hit is None or row.user_id == task_owner_id:
            out[row.client_key] = {
                "client_key": row.client_key,
                "url": row.url,
                "thumb_url": row.thumb_url,
                "object_key": row.object_key,
                "width": row.width,
                "height": row.height,
                "bytes": row.bytes,
                "mime": row.mime,
                "source": row.source,
                "uploader_id": row.user_id,
            }
    return out


def list_task_assets(db: Session, user, task_client_id: str) -> Dict[str, Any]:
    """查询某个任务的输入/输出/参考等全部图片资产。

    权限与任务一致：本人，或同租户管理员；跨租户一律 404（不区分"不存在"和
    "无权访问"，避免用 id 探测他人数据是否存在）。
    """
    task = _scope(db, AIStudioTask, user, own_only=False).filter(
        AIStudioTask.client_id == task_client_id).first()
    if task is None:
        raise AIStudioError("任务不存在或无权访问", status_code=404)

    rows = db.query(AIStudioTaskAsset).filter(
        AIStudioTaskAsset.task_id == task.id,
        AIStudioTaskAsset.deleted_at.is_(None),
    ).order_by(AIStudioTaskAsset.role.asc(), AIStudioTaskAsset.sort_order.asc()).all()

    meta = _asset_meta_map(db, task.user_id, [r.client_key for r in rows])

    grouped: Dict[str, List[Dict[str, Any]]] = {}
    items: List[Dict[str, Any]] = []
    for r in rows:
        info = dict(meta.get(r.client_key) or {"client_key": r.client_key})
        info.update({
            "role": r.role,
            "sort_order": r.sort_order,
            "task_id": r.task_id,
            "task_client_id": r.task_client_id,
            # 元信息缺失（资产行被删或从未上传成功）时前端应显示占位而不是裂图
            "available": bool(meta.get(r.client_key)),
        })
        items.append(info)
        grouped.setdefault(r.role, []).append(info)

    return {
        "task_client_id": task.client_id,
        "task_id": task.id,
        "owner_id": task.user_id,
        "items": items,
        "by_role": grouped,
    }


def list_asset_tasks(db: Session, user, client_key: str) -> List[Dict[str, Any]]:
    """反查：某张图被哪些任务引用过（验证"一张图可关联多个任务"）。

    只在调用者有权访问的任务范围内返回 —— 普通用户看不到别人任务里的引用。
    """
    if not (client_key or "").strip():
        raise AIStudioError("client_key 不能为空")
    scoped = _scope(db, AIStudioTask, user, own_only=False)
    rows = db.query(AIStudioTaskAsset).join(
        AIStudioTask, AIStudioTask.id == AIStudioTaskAsset.task_id
    ).filter(
        AIStudioTaskAsset.client_key == client_key,
        AIStudioTaskAsset.deleted_at.is_(None),
        AIStudioTask.deleted_at.is_(None),
        AIStudioTask.tenant_id == (getattr(user, "tenant_id", 0) or 0),
    ).all()
    allowed = {t.client_id: t for t in scoped.all()}
    out = []
    for r in rows:
        task = allowed.get(r.task_client_id)
        if task is None:
            continue
        out.append({
            "role": r.role,
            "sort_order": r.sort_order,
            "task_client_id": r.task_client_id,
            "task_id": r.task_id,
            "workflow": task.workflow,
            "status": task.status,
            "owner_id": task.user_id,
            "created_at": task.created_at.isoformat() if task.created_at else None,
        })
    return out


def delete_task(db: Session, user, client_id: str) -> int:
    from datetime import datetime
    rows = _scope(db, AIStudioTask, user).filter(
        AIStudioTask.client_id == client_id).all()
    for r in rows:
        r.deleted_at = datetime.now()
    if rows:
        db.commit()
    return len(rows)


def clear_tasks(db: Session, user) -> int:
    from datetime import datetime
    rows = _scope(db, AIStudioTask, user).all()
    for r in rows:
        r.deleted_at = datetime.now()
    if rows:
        db.commit()
    return len(rows)


# ============ 策划会话 ============

def upsert_projects(db: Session, user, items: List[Dict[str, Any]]) -> List[str]:
    if not items:
        return []
    if len(items) > PAGE_MAX:
        raise AIStudioError(f"单次最多提交 {PAGE_MAX} 条")
    tid = getattr(user, "tenant_id", 0) or 0
    uid = getattr(user, "id", 0)
    saved: List[str] = []
    cids = [str(it.get("id") or "").strip() for it in items]
    cids = [c for c in cids if c]
    exist_map = {}
    if cids:
        for row in db.query(AIStudioProject).filter(
            AIStudioProject.tenant_id == tid,
            AIStudioProject.client_id.in_(cids[:PAGE_MAX]),
        ).all():
            exist_map[row.client_id] = row

    for it in items:
        cid = str(it.get("id") or "").strip()
        if not cid or len(cid) > 64:
            continue
        row = exist_map.get(cid)
        if row is None:
            row = AIStudioProject(tenant_id=tid, user_id=uid, client_id=cid)
            db.add(row)
        elif row.user_id != uid and not is_admin(db, user):
            continue
        draft = it.get("draft") or {}
        # 策划历史卡片标题展示产品名称；旧会话没有 productName 时回退商品标题。
        title = (
            draft.get("productName") or draft.get("productTitle") or it.get("title") or ""
        )[:255]
        row.title = title or None
        row.product_code = (str(it.get("_product_code") or "")[:64]) or None
        row.payload = _dump_payload(it)
        # 摘要必须与 payload 同步落库：列表接口只读摘要，
        # 漏写会让新保存的策划在历史列表里只剩一个标题（卡片其余信息全空）。
        try:
            row.summary_json = json.dumps(_build_project_summary(it), ensure_ascii=False)
        except (TypeError, ValueError):
            row.summary_json = None
        saved.append(cid)

    if saved:
        db.commit()
    return saved


SUMMARY_PREVIEW_CHARS = 140

# 「未识别商品」哨兵值：前端选它表示「没有商品标题的记录」。
# 与前端 taskHistory.ts 的 UNCATEGORIZED_PRODUCT_FILTER 保持一致。
UNCATEGORIZED_PRODUCT = "__uncategorized_product__"


def _build_project_summary(payload: Dict[str, Any]) -> Dict[str, Any]:
    """从完整策划 payload 生成列表摘要（写入 summary_json）。

    列表只读这个摘要，不反序列化 9.5KB 的完整 payload。字段刻意与前端卡片
    一一对应：标题 / 站点 / A+ 或 Listing 模式 / A+ 类型 / 计划张数 / Listing 预览。

    注意：不再产出 completed_count / slot_statuses / first_thumb_url —— 它们依赖
    任务与策划的关联（project_id），而历史数据该列全为 NULL，产出恒为 0/空，
    展示出来只会误导。等关联方案落地后再加。
    """
    draft = payload.get("draft") or {}
    if not isinstance(draft, dict):
        draft = {}
    plans = payload.get("imagePlans") or []
    preview_src = payload.get("listingText") or draft.get("sellingPoints") or ""
    preview = str(preview_src).replace("\n", " ").strip()[:SUMMARY_PREVIEW_CHARS]
    return {
        "title": str(
            draft.get("productName") or draft.get("productTitle") or payload.get("title") or ""
        )[:255],
        "marketplaceId": payload.get("marketplaceId") or None,
        "mode": payload.get("mode") or None,
        "aPlusType": payload.get("aPlusType") or None,
        "plannedCount": len(plans) if isinstance(plans, list) else 0,
        "listingPreview": preview,
    }


def _project_summary(row: AIStudioProject) -> Dict[str, Any]:
    """列表摘要：优先读 summary_json；缺失时（老数据/漏写）回退解析 payload 现算。

    回退分支保证「新保存的策划」不会出现只剩标题的空卡片 —— 摘要写入是
    upsert 的附带动作，任何历史遗漏都不该表现为界面缺失。
    """
    data: Dict[str, Any] = {}
    if row.summary_json:
        try:
            parsed = json.loads(row.summary_json)
            if isinstance(parsed, dict):
                data = parsed
        except (TypeError, ValueError):
            data = {}
    if not data:
        try:
            payload = json.loads(row.payload or "{}")
            if isinstance(payload, dict):
                data = _build_project_summary(payload)
        except (TypeError, ValueError):
            data = {}
    data["id"] = row.client_id
    data["title"] = row.title or data.get("title") or ""
    data["productCode"] = row.product_code
    data["updatedAt"] = int(row.updated_at.timestamp() * 1000) if row.updated_at else 0
    return data


def list_projects(db: Session, user, *, limit: int = PAGE_MAX, offset: int = 0) -> List[Dict[str, Any]]:
    """策划会话列表（分页 + 摘要）：按角色自动决定范围，不需要前端切换。

    - 管理员：本租户全部成员的策划（团队资产，便于复用）
    - 普通用户：只看自己的
    跨租户始终硬隔离。列表只返回摘要，完整内容走 get_project（点击时才拉）。
    """
    rows = _scope(db, AIStudioProject, user, own_only=False).order_by(
        AIStudioProject.updated_at.desc(), AIStudioProject.id.desc()).offset(
        max(0, offset)).limit(min(max(1, limit), PAGE_MAX)).all()
    my_id = getattr(user, "id", 0)
    others = [r.user_id for r in rows if r.user_id != my_id]
    names = _owner_names(db, others) if others else {}
    out = []
    for r in rows:
        item = _project_summary(r)
        if r.user_id != my_id:
            item["_owner"] = names.get(r.user_id) or f"用户{r.user_id}"
        out.append(item)
    return out


def count_projects(db: Session, user) -> int:
    """与 list_projects 同口径（管理员全租户、普通本人）。"""
    return _scope(db, AIStudioProject, user, own_only=False).count()


def get_project(db: Session, user, client_id: str) -> Optional[Dict[str, Any]]:
    """策划详情（完整 payload）。同租户可读，跨租户不可见。"""
    row = _scope(db, AIStudioProject, user, own_only=False).filter(
        AIStudioProject.client_id == client_id).first()
    if row is None:
        return None
    item = _project_to_dict(row)
    if row.user_id != getattr(user, "id", 0):
        names = _owner_names(db, [row.user_id])
        item["_owner"] = names.get(row.user_id) or f"用户{row.user_id}"
    return item


def delete_project(db: Session, user, client_id: str) -> int:
    from datetime import datetime
    rows = _scope(db, AIStudioProject, user).filter(
        AIStudioProject.client_id == client_id).all()
    for r in rows:
        r.deleted_at = datetime.now()
    if rows:
        db.commit()
    return len(rows)


def clear_projects(db: Session, user) -> int:
    from datetime import datetime
    rows = _scope(db, AIStudioProject, user).all()
    for r in rows:
        r.deleted_at = datetime.now()
    if rows:
        db.commit()
    return len(rows)


# ============ 产品库联动（参考图来源） ============

IMPORT_MAX_PER_CALL = 12
IMPORT_MAX_BYTES = 20 * 1024 * 1024


def _import_host_allowed(host: str) -> bool:
    """只允许抓取配置白名单内的图床（后缀匹配），避免接口变成任意 URL 代理。
    自有 TOS/CDN 域名始终放行（不依赖 AI_STUDIO_IMPORT_HOSTS 配置）。"""
    from config import get_settings
    host = (host or "").lower()
    if _is_our_cdn(host):
        return True
    raw = (get_settings().AI_STUDIO_IMPORT_HOSTS or "").strip()
    hosts = [h.strip().lower().lstrip(".") for h in raw.split(",") if h.strip()]
    return any(host == h or host.endswith("." + h) for h in hosts)


def _is_our_cdn(host: str) -> bool:
    """是否是我们自己的 TOS/CDN：这类地址不必重新下载上传，直接登记引用即可。"""
    from config import get_settings
    s = get_settings()
    host = (host or "").lower()
    ours = set()
    if s.TOS_CUSTOM_DOMAIN:
        ours.add(s.TOS_CUSTOM_DOMAIN.strip("/").lower())
    if s.TOS_BUCKET and s.TOS_ENDPOINT:
        ours.add(f"{s.TOS_BUCKET}.{s.TOS_ENDPOINT.strip('/')}".lower())
    return host in ours


def search_products(db: Session, user, *, keyword: str = "", limit: int = 24,
                    offset: int = 0, include_no_image: bool = False) -> Dict[str, Any]:
    """按关键字搜产品；默认只返回有图产品（参考图选图场景），绑定产品时可包含无图产品。"""
    from sqlalchemy import text
    tid = getattr(user, "tenant_id", 0) or 0
    kw = (keyword or "").strip()
    where = ["deleted_at IS NULL", "tenant_id = :tid"]
    if not include_no_image:
        where += ["images IS NOT NULL", "JSON_LENGTH(images) > 0"]
    params: Dict[str, Any] = {"tid": tid, "limit": min(max(1, limit), 60),
                              "offset": max(0, offset)}
    if kw:
        where.append("(product_code LIKE :kw OR name LIKE :kw)")
        params["kw"] = f"%{kw}%"
    where_sql = " AND ".join(where)

    total = db.execute(text(f"SELECT COUNT(*) FROM products WHERE {where_sql}"), params).scalar()
    rows = db.execute(text(
        f"SELECT id, product_code, name, category, brand, main_image, images "
        f"FROM products WHERE {where_sql} ORDER BY updated_at DESC LIMIT :limit OFFSET :offset"
    ), params).fetchall()

    items = []
    for r in rows:
        raw = r[6]
        try:
            images = json.loads(raw) if isinstance(raw, (str, bytes)) else (raw or [])
        except Exception:  # noqa: BLE001 单条脏 JSON 不影响整页
            images = []
        images = [str(u) for u in images if u][:20]
        items.append({
            "id": int(r[0]),
            "product_code": r[1],
            "name": r[2],
            "category": r[3],
            "brand": r[4],
            "main_image": r[5],
            "image_count": len(images),
            "images": images,
        })
    return {"items": items, "count": len(items), "total": int(total or 0)}


def list_product_listings(db: Session, user, product_code: str) -> Dict[str, Any]:
    """某产品在各店铺的在线 Listing（标题是店铺本地化的，策划要按店铺取标题）。

    数据源 platform_products（一条 = 一个店铺的 Listing），store_id 是 JSON 数组。
    """
    from sqlalchemy import text
    tid = getattr(user, "tenant_id", 0) or 0
    code = (product_code or "").strip()
    if not code:
        raise AIStudioError("缺少产品编码")
    head = db.execute(text(
        "SELECT id, name FROM products WHERE product_code = :c AND tenant_id = :t AND deleted_at IS NULL LIMIT 1"
    ), {"c": code, "t": tid}).fetchone()
    if not head:
        raise AIStudioError(f"产品不存在：{code}")

    rows = db.execute(text(
        "SELECT id, platform, store_id, asin, sku, title, title_en, price, currency, status, image_url "
        "FROM platform_products "
        "WHERE product_id = :p AND tenant_id = :t AND deleted_at IS NULL "
        "ORDER BY platform ASC, id ASC"
    ), {"p": head[0], "t": tid}).fetchall()

    # 店铺名一次查完
    store_ids = set()
    parsed_store_ids = []
    for r in rows:
        try:
            ids = json.loads(r[2]) if isinstance(r[2], (str, bytes)) else (r[2] or [])
        except Exception:  # noqa: BLE001
            ids = []
        ids = [int(i) for i in ids if str(i).isdigit()] if isinstance(ids, list) else []
        parsed_store_ids.append(ids)
        store_ids.update(ids)
    store_map: Dict[int, Dict[str, Any]] = {}
    if store_ids:
        for s in db.execute(text(
            "SELECT id, name, shop_abbr, site FROM stores WHERE id IN :ids"
        ), {"ids": tuple(store_ids)}).fetchall():
            store_map[s[0]] = {"name": s[1], "abbr": s[2], "site": s[3]}

    items = []
    for r, ids in zip(rows, parsed_store_ids):
        first = store_map.get(ids[0]) if ids else None
        items.append({
            "id": r[0],
            "platform": r[1],
            "store_ids": ids,
            "store_name": first["name"] if first else "",
            "shop_abbr": first["abbr"] if first else "",
            "site": first["site"] if first else "",
            "asin": r[3] or "",
            "sku": r[4] or "",
            "title": (r[5] or r[6] or "").strip(),
            "title_en": (r[6] or "").strip(),
            "price": float(r[7]) if r[7] is not None else None,
            "currency": r[8] or "",
            "status": r[9] or "",
            "image_url": r[10] or "",
        })

    return {"product_code": code, "product_name": head[1], "items": items}


def import_assets_from_urls(db: Session, user, urls: List[str]) -> Dict[str, Any]:
    """把产品库里的图片变成工作台资产。

    自己的 CDN 直接登记引用（不复制）；外部图床（领星/亚马逊）由服务端下载后
    转存 TOS，保证后续生图不依赖第三方图床是否还活着。
    返回 {assets: [...], failed: [{url, reason}]}
    """
    import hashlib
    from urllib.parse import urlparse
    import httpx

    tid = getattr(user, "tenant_id", 0) or 0
    uid = getattr(user, "id", 0)
    clean = [u.strip() for u in urls if u and u.strip().startswith("http")]
    clean = list(dict.fromkeys(clean))
    if not clean:
        raise AIStudioError("没有可导入的图片地址")
    overflow = 0
    if len(clean) > IMPORT_MAX_PER_CALL:
        overflow = len(clean) - IMPORT_MAX_PER_CALL
        clean = clean[:IMPORT_MAX_PER_CALL]

    assets: List[Dict[str, Any]] = []
    failed: List[Dict[str, str]] = []

    for url in clean:
        host = (urlparse(url).hostname or "").lower()
        if not _import_host_allowed(host):
            failed.append({"url": url, "reason": f"域名不在白名单：{host}"})
            continue
        try:
            if _is_our_cdn(host):
                key = hashlib.sha256(url.encode("utf-8")).hexdigest()
                row = db.query(AIStudioAsset).filter(
                    AIStudioAsset.tenant_id == tid,
                    AIStudioAsset.user_id == uid,
                    AIStudioAsset.client_key == key,
                ).first()
                if row and row.deleted_at is None:
                    assets.append(_asset_to_dict(row))
                    continue
                row = row or AIStudioAsset(tenant_id=tid, user_id=uid, client_key=key,
                                           url=url, source="product")
                row.url = url
                row.source = "product"
                row.deleted_at = None
                if row.id is None:
                    db.add(row)
                db.commit()
                db.refresh(row)
                assets.append(_asset_to_dict(row))
                continue

            # 外部图床：服务端代下，再转存 TOS
            with httpx.Client(timeout=httpx.Timeout(connect=10, read=30, write=30, pool=10),
                              follow_redirects=True, trust_env=False) as client:
                resp = client.get(url)
                resp.raise_for_status()
                data = resp.content
            if not data:
                raise ValueError("空文件")
            if len(data) > IMPORT_MAX_BYTES:
                raise ValueError("图片超过 20MB")
            ctype = (resp.headers.get("content-type") or "").split(";")[0].strip()
            if ctype and not ctype.startswith("image/"):
                raise ValueError(f"不是图片（{ctype}）")

            key = hashlib.sha256(data).hexdigest()
            row = db.query(AIStudioAsset).filter(
                AIStudioAsset.tenant_id == tid,
                AIStudioAsset.user_id == uid,
                AIStudioAsset.client_key == key,
            ).first()
            if row and row.deleted_at is None:
                assets.append(_asset_to_dict(row))
                continue

            tos_url = tos_service.upload_file_dedup(
                data, f"{key[:12]}.{_ext_from_content_type(ctype)}",
                content_type=ctype or None, subdir=ASSET_SUBDIR,
            )
            width, height = _image_size(data)
            thumb = tos_service.build_thumbnail_url(tos_url, THUMB_WIDTH)
            row = row or AIStudioAsset(tenant_id=tid, user_id=uid, client_key=key)
            row.url = tos_url
            row.thumb_url = thumb if thumb != tos_url else None
            row.width = width
            row.height = height
            row.source = "product"
            row.bytes = len(data)
            row.mime = (ctype or "")[:64]
            row.deleted_at = None
            if row.id is None:
                db.add(row)
            db.commit()
            db.refresh(row)
            assets.append(_asset_to_dict(row))
        except Exception as e:  # noqa: BLE001 单张失败不阻断整批
            db.rollback()
            logger.warning("[图片工作台] 导入产品图失败: %s -> %s", url[:80], e)
            failed.append({"url": url, "reason": str(e)[:120]})

    return {"assets": assets, "failed": failed, "overflow": overflow}


def _ext_from_content_type(ctype: Optional[str]) -> str:
    c = (ctype or "").lower()
    if "jpeg" in c or "jpg" in c:
        return "jpg"
    if "webp" in c:
        return "webp"
    if "gif" in c:
        return "gif"
    return "png"


# ============ 统计（管理端） ============

def stats(db: Session, user) -> Dict[str, Any]:
    from sqlalchemy import func
    q_task = _scope(db, AIStudioTask, user, own_only=False)
    q_asset = _scope(db, AIStudioAsset, user, own_only=False)
    q_proj = _scope(db, AIStudioProject, user, own_only=False)
    return {
        "tasks": q_task.count(),
        "assets": q_asset.count(),
        "projects": q_proj.count(),
        "assets_bytes": int(
            q_asset.with_entities(func.coalesce(func.sum(AIStudioAsset.bytes), 0)).scalar() or 0
        ),
        "is_admin": is_admin(db, user),
    }


# ============ 服务端密钥（管理员托管） ============

# ============ 服务端密钥（管理员托管，按用途槽位） ============

#: 用途槽位：与前端「图片生成 / AI 策划 / 图片编辑」三张卡片一一对应。
#: 之所以按用途而不是按提供方存：出图与策划本来就是两套上游/Key/模型，
#: 按提供方存只能留一套，两者会互相覆盖（2026-12-04 修）。
SERVER_SLOTS = ("image", "planner", "editor")
SLOT_LABELS = {"image": "图片生成", "planner": "AI 策划", "editor": "图片编辑"}

#: 允许托管的提供方；新增时同步前端 SERVER_PROVIDER_OPTIONS。
#: provider 只决定"路径后缀与管理归类"，真正发往哪里由该槽位的 base_url 决定。
SERVER_PROVIDERS = ("openai", "volcengine", "deepseek", "relay")
#: 各提供方的上游默认根地址（管理员只填 Key 时用）
DEFAULT_PROVIDER_BASE = {
    "openai": "https://api.openai.com",
    "volcengine": "https://ark.cn-beijing.volces.com",
    "deepseek": "https://api.deepseek.com",
    "relay": "",
}
#: 代理允许转发的路径（正则全匹配）。只放生成与对话，别的一律拒绝，
#: 否则这个接口就变成"拿服务端 Key 打任意上游"的通道。
PROXY_PATH_PATTERN = r"^(?:v1/|api/v3/)?(images/generations|images/edits|chat/completions|responses)$"


def _mask_key(api_key: Optional[str]) -> str:
    key = (api_key or "").strip()
    if not key:
        return ""
    return f"****{key[-4:]}" if len(key) > 8 else "****"


def _normalize_base(base_url: str) -> str:
    return (base_url or "").strip().rstrip("/")


def _slot_rows(db: Session, tenant_id: int) -> Dict[str, Dict[str, Any]]:
    """{slot: {provider, base_url, api_key, model, updated_at}}（含明文 Key，仅服务端内部用）"""
    rows = db.query(AIStudioServerConfig).filter(
        AIStudioServerConfig.tenant_id == tenant_id,
        AIStudioServerConfig.deleted_at.is_(None),
    ).all()
    out: Dict[str, Dict[str, Any]] = {}
    for row in rows:
        slot = (row.slot or "image").strip().lower()
        out[slot] = {
            "provider": (row.provider or "relay").strip().lower(),
            "base_url": row.base_url or "",
            # 入库是密文（enc:v1:…），历史明文行原样返回；解密失败返回空=未配置
            "api_key": decrypt_secret(row.api_key),
            "model": row.model or "",
            "updated_at": row.updated_at,
        }
    return out


def list_server_config(db: Session, user) -> Dict[str, Any]:
    """下发给前端：说明每个用途槽位是否已托管，Key 只回显尾号，绝不回明文。"""
    tenant_id = getattr(user, "tenant_id", 0) or 0
    configs = _slot_rows(db, tenant_id)

    slots = []
    for slot in SERVER_SLOTS:
        item = configs.get(slot) or {}
        provider = item.get("provider") or ""
        slots.append({
            "slot": slot,
            "label": SLOT_LABELS.get(slot, slot),
            "provider": provider,
            "configured": bool(item.get("api_key")),
            "base_url": item.get("base_url") or DEFAULT_PROVIDER_BASE.get(provider, ""),
            "model": item.get("model") or "",
            "key_hint": _mask_key(item.get("api_key")),
            "updated_at": item["updated_at"].isoformat() if item.get("updated_at") else None,
        })

    # 兼容旧的按 provider 消费的前端：把已配置槽位折叠成 provider 视图
    providers = []
    for provider in SERVER_PROVIDERS:
        hit = next((s for s in slots if s["provider"] == provider and s["configured"]), None)
        providers.append({
            "provider": provider,
            "configured": hit is not None,
            "base_url": hit["base_url"] if hit else DEFAULT_PROVIDER_BASE.get(provider, ""),
            "key_hint": hit["key_hint"] if hit else "",
            "updated_at": hit["updated_at"] if hit else None,
        })

    return {
        "slots": slots,
        "providers": providers,
        "managed": any(s["configured"] for s in slots),
    }


def upsert_server_config(
    db: Session,
    user,
    slot: Optional[str] = None,
    provider: Optional[str] = None,
    base_url: Optional[str] = None,
    api_key: Optional[str] = None,
    model: Optional[str] = None,
) -> Dict[str, Any]:
    """管理员保存某个用途的托管配置。

    - slot 缺省视为 image（兼容旧前端只传 provider 的调用）
    - api_key 传空 = 保留原值（只改地址/模型时不用重输 Key）
    - provider 传空 = 保留原值
    """
    slot = (slot or "image").strip().lower()
    if slot not in SERVER_SLOTS:
        raise AIStudioError(f"不支持的用途：{slot}")
    provider = (provider or "").strip().lower()
    if provider and provider not in SERVER_PROVIDERS:
        raise AIStudioError(f"不支持的提供方：{provider}")

    tenant_id = getattr(user, "tenant_id", 0) or 0
    # 注意：唯一键 (tenant_id, slot) 不区分 deleted_at —— 软删的行仍占着键位。
    # 所以这里**不过滤 deleted_at**：查到软删行就复活它，否则再插会撞 Duplicate entry。
    row = db.query(AIStudioServerConfig).filter(
        AIStudioServerConfig.tenant_id == tenant_id,
        AIStudioServerConfig.slot == slot,
    ).order_by(AIStudioServerConfig.deleted_at.isnot(None)).first()
    if row is None:
        row = AIStudioServerConfig(tenant_id=tenant_id, slot=slot, provider=provider or "relay", base_url="", api_key="", model="")
        db.add(row)
    else:
        row.deleted_at = None

    if provider:
        row.provider = provider
    if base_url is not None:
        row.base_url = _normalize_base(base_url)
    # 尾号提示必须取自明文：库里是密文，直接 mask 密文会回出无意义的 ****Idc=
    plain_key = api_key.strip() if api_key else decrypt_secret(row.api_key)
    if api_key:
        # 加密入库；明文只在内存里短暂存在
        row.api_key = encrypt_secret(api_key.strip())
    if model is not None:
        row.model = model.strip()
    row.updated_by = getattr(user, "id", None)
    db.commit()
    db.refresh(row)

    return {
        "slot": row.slot,
        "label": SLOT_LABELS.get(row.slot, row.slot),
        "provider": row.provider,
        "configured": bool(row.api_key),
        "base_url": row.base_url or DEFAULT_PROVIDER_BASE.get(row.provider, ""),
        "model": row.model or "",
        "key_hint": _mask_key(plain_key),
    }


def resolve_proxy_target(db: Session, tenant_id: int, target_key: str) -> Optional[Dict[str, str]]:
    """代理转发前查上游：返回 {base_url, api_key, model, provider}；未配置返回 None。

    优先级：
    1. **settings 文档**（新模型的唯一真源）：按槽位找到 activeProfileId 等指向的 profile，
       取该 profile 的 baseUrl / model 与 secrets_map 里对应版本的 Key。
    2. 旧的 `ai_studio_server_config`（按用途槽位的三要素）：仅为兼容保留，
       等前端全部切到 settings 后即可下线。

    target_key 先按槽位解释（image/generation/planner/planning/editor/editing），
    未命中再按提供方兜底（兼容旧链接 `/proxy/relay/v1/...`）。
    """
    key = (target_key or "").strip().lower()

    try:
        from services.ai_studio_settings_service import (
            resolve_proxy_target as _settings_target,
        )
        hit = _settings_target(db, tenant_id, key)
        if hit:
            return {
                "base_url": hit["base_url"],
                "api_key": hit["api_key"],
                "model": hit.get("model") or "",
                "provider": hit.get("provider") or "",
            }
    except Exception as exc:  # 配置读取异常不能把代理整体打挂
        logger.warning("[图片工作台] 读取 settings 配置失败，回退旧托管表: %s", exc)

    configs = _slot_rows(db, tenant_id)

    item = configs.get(key)
    if item and item.get("api_key"):
        base = item.get("base_url") or DEFAULT_PROVIDER_BASE.get(item.get("provider", ""), "")
        if base:
            return {
                "base_url": _normalize_base(base),
                "api_key": item["api_key"],
                "model": item.get("model") or "",
                "provider": item.get("provider") or "",
            }

    # 提供方兜底：优先 image 槽位，其次按 SERVER_SLOTS 顺序
    for slot in SERVER_SLOTS:
        candidate = configs.get(slot)
        if not candidate or not candidate.get("api_key"):
            continue
        if (candidate.get("provider") or "") != key:
            continue
        base = candidate.get("base_url") or DEFAULT_PROVIDER_BASE.get(key, "")
        if not base:
            continue
        return {
            "base_url": _normalize_base(base),
            "api_key": candidate["api_key"],
            "model": candidate.get("model") or "",
            "provider": key,
        }
    return None
