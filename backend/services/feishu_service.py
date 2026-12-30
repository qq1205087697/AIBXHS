import httpx
import json
import time
from typing import List, Dict, Any, Optional
from config import get_settings

settings = get_settings()

FEISHU_API_BASE = "https://open.feishu.cn/open-apis"

# 缓存token
_access_token: str = ""
_token_expire_time: float = 0

# 开发机器人专用应用 token 缓存（与全局应用隔离）
_dev_access_token: str = ""
_dev_token_expire_time: float = 0


async def _request_access_token(app_id: str, app_secret: str) -> tuple[str, float]:
    """调用飞书接口获取 tenant_access_token，返回 (token, 过期时间戳)"""
    if not app_id or not app_secret:
        raise ValueError("飞书App ID或App Secret未配置")

    async with httpx.AsyncClient() as client:
        response = await client.post(
            f"{FEISHU_API_BASE}/auth/v3/tenant_access_token/internal",
            json={
                "app_id": app_id,
                "app_secret": app_secret,
            }
        )

        data = response.json()
        if data.get("code") == 0:
            # token有效期提前5分钟过期
            return data["tenant_access_token"], time.time() + (data["expire"] - 300)
        else:
            raise Exception(f"获取token失败: {data.get('msg')}")


async def get_access_token() -> str:
    """获取飞书访问令牌"""
    global _access_token, _token_expire_time
    
    # 如果token未过期，直接返回
    if _access_token and time.time() < _token_expire_time:
        return _access_token
    
    _access_token, _token_expire_time = await _request_access_token(
        settings.FEISHU_APP_ID, settings.FEISHU_APP_SECRET
    )
    return _access_token


async def get_dev_access_token() -> str:
    """获取开发机器人专用应用的访问令牌（优先 FEISHU_DEV_APP_ID/SECRET，留空回退全局应用）"""
    global _dev_access_token, _dev_token_expire_time

    if _dev_access_token and time.time() < _dev_token_expire_time:
        return _dev_access_token

    app_id = (settings.FEISHU_DEV_APP_ID or "").strip() or (settings.FEISHU_APP_ID or "").strip()
    app_secret = (settings.FEISHU_DEV_APP_SECRET or "").strip() or (settings.FEISHU_APP_SECRET or "").strip()
    _dev_access_token, _dev_token_expire_time = await _request_access_token(app_id, app_secret)
    return _dev_access_token


async def fetch_inventory_from_feishu() -> List[Dict[str, Any]]:
    """从飞书多维表获取库存数据"""
    try:
        if not settings.FEISHU_INVENTORY_BASE_TOKEN or not settings.FEISHU_INVENTORY_TABLE_ID:
            print("飞书库存表配置未设置，使用模拟数据")
            return get_mock_inventory_data()
        
        token = await get_access_token()
        
        async with httpx.AsyncClient() as client:
            response = await client.post(
                f"{FEISHU_API_BASE}/bitable/v1/apps/{settings.FEISHU_INVENTORY_BASE_TOKEN}/tables/{settings.FEISHU_INVENTORY_TABLE_ID}/records/search",
                json={
                    "filter": {
                        "conjunction": "and",
                        "conditions": []
                    },
                    "page_size": 500
                },
                headers={
                    "Authorization": f"Bearer {token}",
                    "Content-Type": "application/json"
                }
            )
            
            data = response.json()
            if data.get("code") == 0:
                records = data.get("data", {}).get("items", [])
                
                # 转换飞书数据格式为应用需要的格式
                return [
                    {
                        "id": record["record_id"],
                        "asin": record["fields"].get("ASIN") or record["fields"].get("asin", ""),
                        "name": record["fields"].get("商品名称") or record["fields"].get("name", ""),
                        "currentStock": int(record["fields"].get("当前库存") or record["fields"].get("currentStock", 0)),
                        "safetyStock": int(record["fields"].get("安全库存") or record["fields"].get("safetyStock", 0)),
                        "daysRemaining": int(record["fields"].get("可售天数") or record["fields"].get("daysRemaining", 0)),
                        "status": record["fields"].get("状态") or record["fields"].get("status", "normal"),
                        "category": record["fields"].get("预警类型") or record["fields"].get("category", "normal"),
                        "suggestion": record["fields"].get("AI建议") or record["fields"].get("suggestion", "")
                    }
                    for record in records
                ]
            else:
                raise Exception(f"获取库存数据失败: {data.get('msg')}")
                
    except Exception as e:
        print(f"从飞书获取库存数据失败: {e}")
        print("使用模拟数据作为fallback")
        return get_mock_inventory_data()


async def fetch_reviews_from_feishu() -> List[Dict[str, Any]]:
    """从飞书多维表获取差评数据"""
    try:
        if not settings.FEISHU_REVIEW_BASE_TOKEN or not settings.FEISHU_REVIEW_TABLE_ID:
            print("飞书差评表配置未设置，使用模拟数据")
            return get_mock_review_data()
        
        token = await get_access_token()
        
        async with httpx.AsyncClient() as client:
            response = await client.post(
                f"{FEISHU_API_BASE}/bitable/v1/apps/{settings.FEISHU_REVIEW_BASE_TOKEN}/tables/{settings.FEISHU_REVIEW_TABLE_ID}/records/search",
                json={
                    "filter": {
                        "conjunction": "and",
                        "conditions": []
                    },
                    "page_size": 500
                },
                headers={
                    "Authorization": f"Bearer {token}",
                    "Content-Type": "application/json"
                }
            )
            
            data = response.json()
            if data.get("code") == 0:
                records = data.get("data", {}).get("items", [])
                
                return [
                    {
                        "id": record["record_id"],
                        "asin": record["fields"].get("ASIN") or record["fields"].get("asin", ""),
                        "productName": record["fields"].get("商品名称") or record["fields"].get("productName", ""),
                        "rating": int(record["fields"].get("评分") or record["fields"].get("rating", 5)),
                        "originalText": record["fields"].get("原文") or record["fields"].get("originalText", ""),
                        "translatedText": record["fields"].get("翻译") or record["fields"].get("translatedText", ""),
                        "keyPoints": record["fields"].get("核心诉求", "").split(",") if record["fields"].get("核心诉求") else record["fields"].get("keyPoints", []),
                        "date": record["fields"].get("评论日期") or record["fields"].get("date", ""),
                        "status": record["fields"].get("处理状态") or record["fields"].get("status", "new"),
                        "author": record["fields"].get("评论者") or record["fields"].get("author", "Anonymous")
                    }
                    for record in records
                ]
            else:
                raise Exception(f"获取差评数据失败: {data.get('msg')}")
                
    except Exception as e:
        print(f"从飞书获取差评数据失败: {e}")
        print("使用模拟数据作为fallback")
        return get_mock_review_data()


async def update_feishu_record(
    base_token: str,
    table_id: str,
    record_id: str,
    fields: Dict[str, Any]
) -> Dict[str, Any]:
    """更新飞书多维表中的记录"""
    try:
        token = await get_access_token()
        
        async with httpx.AsyncClient() as client:
            response = await client.put(
                f"{FEISHU_API_BASE}/bitable/v1/apps/{base_token}/tables/{table_id}/records/{record_id}",
                json={"fields": fields},
                headers={
                    "Authorization": f"Bearer {token}",
                    "Content-Type": "application/json"
                }
            )
            
            data = response.json()
            if data.get("code") == 0:
                return data.get("data", {})
            else:
                raise Exception(f"更新记录失败: {data.get('msg')}")
                
    except Exception as e:
        print(f"更新飞书记录失败: {e}")
        raise


async def send_text_to_user_by_open_id(open_id: str, text_content: str) -> bool:
    """以应用机器人身份给指定飞书用户（open_id）发送私聊文本消息"""
    if not open_id:
        raise ValueError("飞书用户 open_id 为空")
    token = await get_access_token()
    async with httpx.AsyncClient(timeout=15.0) as client:
        response = await client.post(
            f"{FEISHU_API_BASE}/im/v1/messages",
            params={"receive_id_type": "open_id"},
            json={
                "receive_id": open_id,
                "msg_type": "text",
                "content": json.dumps({"text": text_content}, ensure_ascii=False),
            },
            headers={
                "Authorization": f"Bearer {token}",
                "Content-Type": "application/json",
            },
        )
        data = response.json()
        if data.get("code") == 0:
            return True
        raise Exception(f"飞书私聊消息发送失败: code={data.get('code')} msg={data.get('msg')}")


# 通讯录姓名 -> open_id 缓存（避免每次提醒都全量拉取）
_CONTACT_CACHE: Dict[str, Any] = {"expires_at": 0.0, "by_name": {}, "error": "", "error_at": 0.0}
_CONTACT_CACHE_TTL = 300
_CONTACT_ERROR_TTL = 60
_MAX_CONTACT_USERS = 3000
_MAX_CONTACT_DEPARTMENTS = 200


async def _fetch_department_users(client: httpx.AsyncClient, token: str, department_id: str) -> List[Dict[str, Any]]:
    users: List[Dict[str, Any]] = []
    page_token = ""
    while True:
        params = {
            "department_id": department_id,
            "department_id_type": "open_department_id",
            "user_id_type": "open_id",
            "page_size": 50,
        }
        if page_token:
            params["page_token"] = page_token
        response = await client.get(
            f"{FEISHU_API_BASE}/contact/v3/users/find_by_department",
            params=params,
            headers={"Authorization": f"Bearer {token}"},
        )
        data = response.json()
        if data.get("code") != 0:
            raise Exception(f"获取飞书通讯录用户失败: code={data.get('code')} msg={data.get('msg')}")
        payload = data.get("data") or {}
        users.extend(payload.get("items") or [])
        page_token = payload.get("page_token") or ""
        if not payload.get("has_more") or not page_token:
            break
    return users


async def _fetch_child_departments(client: httpx.AsyncClient, token: str, department_id: str) -> List[str]:
    children: List[str] = []
    page_token = ""
    while True:
        params = {
            "department_id_type": "open_department_id",
            "page_size": 50,
        }
        if page_token:
            params["page_token"] = page_token
        response = await client.get(
            f"{FEISHU_API_BASE}/contact/v3/departments/{department_id}/children",
            params=params,
            headers={"Authorization": f"Bearer {token}"},
        )
        data = response.json()
        if data.get("code") != 0:
            raise Exception(f"获取飞书部门列表失败: code={data.get('code')} msg={data.get('msg')}")
        payload = data.get("data") or {}
        for item in payload.get("items") or []:
            dept_id = item.get("open_department_id") or item.get("department_id")
            if dept_id:
                children.append(str(dept_id))
        page_token = payload.get("page_token") or ""
        if not payload.get("has_more") or not page_token:
            break
    return children


async def _load_contact_users() -> List[Dict[str, Any]]:
    """遍历部门树拉取全部飞书用户（用于按姓名查找）"""
    token = await get_access_token()
    all_users: List[Dict[str, Any]] = []
    visited = set()
    queue = ["0"]
    async with httpx.AsyncClient(timeout=20.0) as client:
        while queue and len(visited) < _MAX_CONTACT_DEPARTMENTS and len(all_users) < _MAX_CONTACT_USERS:
            department_id = queue.pop(0)
            if department_id in visited:
                continue
            visited.add(department_id)
            all_users.extend(await _fetch_department_users(client, token, department_id))
            queue.extend(await _fetch_child_departments(client, token, department_id))
    return all_users


async def _load_bot_chat_members() -> List[Dict[str, Any]]:
    """兜底：从机器人所在群的成员中收集 姓名->open_id（无通讯录权限时使用）"""
    token = await get_access_token()
    members: List[Dict[str, Any]] = []
    chats = await list_bot_chats()
    async with httpx.AsyncClient(timeout=20.0) as client:
        for chat in chats:
            page_token = ""
            while True:
                params = {"member_id_type": "open_id", "page_size": 50}
                if page_token:
                    params["page_token"] = page_token
                response = await client.get(
                    f"{FEISHU_API_BASE}/im/v1/chats/{chat['chat_id']}/members",
                    params=params,
                    headers={"Authorization": f"Bearer {token}"},
                )
                data = response.json()
                if data.get("code") != 0:
                    break
                payload = data.get("data") or {}
                for item in payload.get("items") or []:
                    if item.get("name") and item.get("member_id"):
                        members.append({"name": item.get("name"), "open_id": item.get("member_id")})
                page_token = payload.get("page_token") or ""
                if not payload.get("has_more") or not page_token:
                    break
    return members


async def find_feishu_open_id_by_name(name: str) -> Optional[str]:
    """按飞书通讯录姓名查找 open_id（带 5 分钟缓存）

    优先走通讯录接口（需 contact:contact.base:readonly 等权限）；
    未授权时兜底从机器人所在群成员中按姓名匹配。
    """
    key = (name or "").strip()
    if not key:
        return None

    now_ts = time.time()
    if _CONTACT_CACHE["expires_at"] > now_ts:
        return _CONTACT_CACHE["by_name"].get(key)
    if _CONTACT_CACHE["error"] and now_ts - _CONTACT_CACHE["error_at"] < _CONTACT_ERROR_TTL:
        raise Exception(_CONTACT_CACHE["error"])

    try:
        users = await _load_contact_users()
    except Exception as contact_error:  # noqa: BLE001 无通讯录权限时用群成员兜底
        try:
            users = await _load_bot_chat_members()
        except Exception:
            _CONTACT_CACHE["error"] = str(contact_error)
            _CONTACT_CACHE["error_at"] = now_ts
            raise Exception(str(contact_error))

    by_name: Dict[str, str] = {}
    for item in users:
        for n in (item.get("name"), item.get("en_name")):
            n = (n or "").strip() if isinstance(n, str) else ""
            if n and item.get("open_id"):
                by_name.setdefault(n, item["open_id"])
    _CONTACT_CACHE.update(expires_at=now_ts + _CONTACT_CACHE_TTL, by_name=by_name, error="")
    return by_name.get(key)


async def list_bot_chats(page_size: int = 50) -> List[Dict[str, Any]]:
    """获取机器人当前所在/可用的飞书群列表"""
    token = await get_access_token()
    async with httpx.AsyncClient(timeout=15.0) as client:
        response = await client.get(
            f"{FEISHU_API_BASE}/im/v1/chats",
            params={"page_size": page_size},
            headers={"Authorization": f"Bearer {token}"},
        )
        data = response.json()
        if data.get("code") != 0:
            raise Exception(f"获取飞书群列表失败: code={data.get('code')} msg={data.get('msg')}")
        items = (data.get("data") or {}).get("items") or []
        return [
            {
                "chat_id": item.get("chat_id"),
                "name": item.get("name") or item.get("chat_id"),
                "chat_mode": item.get("chat_mode"),
            }
            for item in items
            if item.get("chat_id")
        ]


def get_mock_inventory_data() -> List[Dict[str, Any]]:
    """模拟库存数据"""
    return [
        {
            "id": "1",
            "asin": "B08XQH7X1Y",
            "name": "无线蓝牙耳机 Pro Max",
            "currentStock": 12,
            "safetyStock": 50,
            "daysRemaining": 5,
            "status": "danger",
            "category": "out_of_stock",
            "suggestion": "建议立即补货，并临时提高售价20%，同时降低广告预算30%以减少订单量。"
        },
        {
            "id": "2",
            "asin": "B09G1V8K2P",
            "name": "手机壳套装 透明款",
            "currentStock": 580,
            "safetyStock": 200,
            "daysRemaining": 90,
            "status": "warning",
            "category": "overstock",
            "suggestion": "库存积压严重！建议：1. 打8折促销；2. 绑定爆款做买一送一；3. 报名LD秒杀活动。"
        },
        {
            "id": "3",
            "asin": "B08Y1Z2X3W",
            "name": "智能运动手环 黑色",
            "currentStock": 42,
            "safetyStock": 100,
            "daysRemaining": 8,
            "status": "danger",
            "category": "out_of_stock",
            "suggestion": "库存即将告罄！建议紧急空运补货，并适当提价15%。"
        },
    ]


def get_mock_review_data() -> List[Dict[str, Any]]:
    """模拟差评数据"""
    return [
        {
            "id": "1",
            "asin": "B08XQH7X1Y",
            "productName": "无线蓝牙耳机 Pro Max",
            "rating": 2,
            "originalText": "The sound quality is good but the battery life is terrible. Only lasts 2 hours when fully charged.",
            "translatedText": "音质不错，但电池续航太差了。充满电后只能用2小时。",
            "keyPoints": ["电池续航问题", "需要改进电池容量", "音质满意"],
            "date": "2026-04-22 14:30:00",
            "status": "new",
            "author": "John Smith"
        },
        {
            "id": "2",
            "asin": "B09G1V8K2P",
            "productName": "手机壳套装 透明款",
            "rating": 1,
            "originalText": "Terrible product! It broke after 3 days. The material is very cheap.",
            "translatedText": "糟糕的产品！3天后就坏了。材质非常廉价。",
            "keyPoints": ["材质质量差", "易损坏", "需要更换供应商"],
            "date": "2026-04-21 09:15:00",
            "status": "processing",
            "author": "Maria Garcia"
        },
        {
            "id": "3",
            "asin": "B08Y1Z2X3W",
            "productName": "智能运动手环 黑色",
            "rating": 3,
            "originalText": "The bracelet is okay, but the heart rate monitor is not accurate.",
            "translatedText": "手环还可以，但心率监测不准确。",
            "keyPoints": ["心率监测不准确", "需要校准算法"],
            "date": "2026-04-20 18:45:00",
            "status": "resolved",
            "author": "Tom Brown"
        },
    ]
