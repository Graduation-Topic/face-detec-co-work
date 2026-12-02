"""
database.py - 混合架構資料庫模組 (Hybrid Database Module)

- PostgreSQL 直連 (psycopg 3)：用於高效能資料查詢、原生 SQL 多表 JOIN (event + users)、
  批次清理與事務控制。
- Supabase SDK (Client)：保留雲端擴充能力 (例如 Storage 疲勞截圖上傳、Realtime 即時推播)。
- 具備優雅降級能力：若未設定 Direct Connection URL，自動降級走 Supabase REST API。
"""

import os
import threading
import time
import uuid as uuid_lib
from contextlib import contextmanager
from datetime import datetime, timezone
from dataclasses import dataclass
from typing import Any, Dict, Iterator, List, Optional

# PostgreSQL 原生連線驅動
import psycopg
from psycopg import sql
from psycopg.rows import DictRow, dict_row

# Supabase 官方 SDK
try:
    from supabase import create_client
except ImportError:
    create_client = None  # type: ignore


# ========== 環境變數載入 ==========

if os.environ.get("RENDER") != "true":
    try:
        from dotenv import load_dotenv
        load_dotenv()
    except ImportError:
        pass

SUPABASE_DIRECT_CONNECTION_URL = os.environ.get("SUPABASE_DIRECT_CONNECTION_URL", "").strip()
SUPABASE_PROJECT_URL = os.environ.get("SUPABASE_PROJECT_URL", "").strip()
SUPABASE_PUBLISHABLE_KEY = os.environ.get("SUPABASE_PUBLISHABLE_KEY", "").strip()

# 初始化 Supabase SDK Client（供 Storage / Realtime / 降級查詢使用）
supabase: Optional[Any] = None
if SUPABASE_PROJECT_URL and SUPABASE_PUBLISHABLE_KEY and create_client is not None:
    try:
        supabase = create_client(SUPABASE_PROJECT_URL, SUPABASE_PUBLISHABLE_KEY)
    except Exception as _sdk_err:
        print(f"[Supabase SDK] 初始化失敗 (非致命): {_sdk_err}")


def is_direct_db_configured() -> bool:
    """是否已設定 PostgreSQL Direct Connection URL"""
    return bool(SUPABASE_DIRECT_CONNECTION_URL)


_db_thread_local = threading.local()


def _create_pg_connection() -> psycopg.Connection[DictRow]:
    """建立相容 Supabase PgBouncer (port 6543) 與直連 (port 5432) 的 psycopg 連線"""
    if not SUPABASE_DIRECT_CONNECTION_URL:
        raise RuntimeError("SUPABASE_DIRECT_CONNECTION_URL 未設定")
    return psycopg.Connection[DictRow].connect(
        SUPABASE_DIRECT_CONNECTION_URL,
        row_factory=dict_row,
        connect_timeout=8,
        prepare_threshold=None,
        autocommit=True,
    )


def _connect_dict() -> psycopg.Connection[DictRow]:
    """相容舊介面：建立單次連線"""
    return _create_pg_connection()


def _get_reusable_connection() -> psycopg.Connection[DictRow]:
    """取得目前執行緒快取的長駐連線，大幅省去每次重建 SSL 的延遲"""
    conn: Optional[psycopg.Connection[DictRow]] = getattr(_db_thread_local, "conn", None)
    last_used: float = getattr(_db_thread_local, "last_used", 0.0)

    if conn is not None:
        if conn.closed:
            conn = None
        elif time.monotonic() - last_used > 45.0:
            # 閒置超過 45 秒時先輕量探測，若已被雲端關閉則無感重連
            try:
                conn.execute("SELECT 1")
            except Exception:
                try:
                    conn.close()
                except Exception:
                    pass
                conn = None

    if conn is None:
        conn = _create_pg_connection()
        _db_thread_local.conn = conn

    _db_thread_local.last_used = time.monotonic()
    return conn


@contextmanager
def _db_cursor() -> Iterator[psycopg.Cursor[DictRow]]:
    """借用執行緒長駐連線並提供 Cursor（autocommit 模式免去額外 COMMIT 網路往返）"""
    conn = _get_reusable_connection()
    try:
        with conn.cursor() as cursor:
            yield cursor
        _db_thread_local.last_used = time.monotonic()
    except (psycopg.OperationalError, psycopg.InterfaceError):
        try:
            conn.close()
        except Exception:
            pass
        _db_thread_local.conn = None
        raise


def _is_valid_uuid(value: Any) -> bool:
    try:
        uuid_lib.UUID(str(value).strip())
        return True
    except (ValueError, TypeError, AttributeError):
        return False


def _response_rows(response: Any) -> List[Dict[str, Any]]:
    rows = response.data
    if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
        raise RuntimeError("Supabase returned an unexpected table response")
    return rows


# ========== 資料模型 (Dataclass) ==========

@dataclass
class User:
    uuid: str
    user_id: str
    user_name: str
    hash_password: str
    role: str
    is_active: bool = True
    manager_id: Optional[str] = None
    line_token: Optional[str] = None
    line_user_id: Optional[str] = None
    line_notify_enabled: bool = True
    line_notify_all: bool = True
    discord_webhook: Optional[str] = None
    telegram_chat_id: Optional[str] = None
    created_at: Optional[Any] = None
    updated_at: Optional[Any] = None

    @classmethod
    def from_row(cls, row: Dict[str, Any]) -> "User":
        return cls(
            uuid=str(row.get("uuid") or row.get("id") or ""),
            user_id=str(row.get("userID") or row.get("username") or row.get("user_id") or ""),
            user_name=str(row.get("userName") or row.get("display_name") or row.get("user_name") or ""),
            hash_password=str(row.get("hash_password") or row.get("password_hash") or ""),
            role=str(row.get("role") or "driver"),
            is_active=bool(row.get("is_active", True)),
            manager_id=str(row["manager_id"]) if row.get("manager_id") else None,
            line_token=row.get("line_token"),
            line_user_id=row.get("line_user_id"),
            line_notify_enabled=bool(row.get("line_notify_enabled", True)),
            line_notify_all=bool(row.get("line_notify_all", True)),
            discord_webhook=row.get("discord_webhook"),
            telegram_chat_id=row.get("telegram_chat_id"),
            created_at=row.get("created_at"),
            updated_at=row.get("updated_at"),
        )

    # 相容舊版呼叫的屬性
    @property
    def id(self) -> str:
        return self.uuid

    @property
    def username(self) -> str:
        return self.user_id

    @property
    def display_name(self) -> str:
        return self.user_name

    @property
    def password_hash(self) -> str:
        return self.hash_password

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.uuid,
            "uuid": self.uuid,
            "username": self.user_id,
            "userID": self.user_id,
            "display_name": self.user_name or self.user_id,
            "userName": self.user_name or self.user_id,
            "role": self.role,
            "is_active": self.is_active,
            "manager_id": self.manager_id,
            "line_token": self.line_token,
            "line_user_id": self.line_user_id,
            "has_line": bool(self.line_user_id and self.line_user_id.strip()),
            "line_notify_enabled": self.line_notify_enabled,
            "line_notify_all": self.line_notify_all,
            "discord_webhook": self.discord_webhook,
            "telegram_chat_id": self.telegram_chat_id,
            "has_discord": bool(self.discord_webhook and self.discord_webhook.strip()),
            "has_telegram": bool(self.telegram_chat_id and self.telegram_chat_id.strip()),
            "created_at": str(self.created_at) if self.created_at else None,
            "updated_at": str(self.updated_at) if self.updated_at else None,
        }


@dataclass
class AlertEvent:
    data: Dict[str, Any]

    @classmethod
    def from_row(cls, row: Dict[str, Any]) -> "AlertEvent":
        return cls(data=dict(row))

    def to_dict(self) -> Dict[str, Any]:
        row = dict(self.data)
        row["is_escalated"] = bool(row.get("is_escalated"))
        row["is_new_escalation"] = bool(row.get("is_new_escalation"))
        if "created_at" in row and isinstance(row["created_at"], datetime):
            row["created_at"] = row["created_at"].isoformat()
        if "client_timestamp" in row and isinstance(row["client_timestamp"], datetime):
            row["client_timestamp"] = row["client_timestamp"].isoformat()
        return row


# ========== 資料庫連線測試與初始化 ==========

def init_db() -> None:
    """驗證資料庫表格可用性並自動建立查詢索引"""
    if is_direct_db_configured():
        with _db_cursor() as cursor:
            cursor.execute("SELECT uuid FROM public.users LIMIT 1")
            cursor.execute("SELECT id FROM public.event LIMIT 1")
            try:
                cursor.execute(
                    "CREATE INDEX IF NOT EXISTS idx_event_created_at ON public.event (created_at DESC)"
                )
                cursor.execute(
                    "CREATE INDEX IF NOT EXISTS idx_event_uuid_created_at ON public.event (uuid, created_at DESC)"
                )
            except Exception:
                pass
    elif supabase:
        supabase.table("users").select("*").limit(1).execute()
        supabase.table("event").select("*").limit(1).execute()
    else:
        raise RuntimeError("未設定 SUPABASE_DIRECT_CONNECTION_URL 與 SUPABASE_PROJECT_URL 於 .env 中。")


# ========== 使用者操作 (User Operations) ==========

_user_notification_columns_ensured = False
_users_cache_lock = threading.Lock()
_users_cache_rows: Optional[List[User]] = None
_users_cache_time: float = 0.0
_USERS_CACHE_TTL_SEC = 10.0


def invalidate_users_cache() -> None:
    """清除使用者清單快取（新增/修改/刪除帳號時呼叫）"""
    global _users_cache_rows, _users_cache_time
    with _users_cache_lock:
        _users_cache_rows = None
        _users_cache_time = 0.0


def _ensure_user_notification_columns():
    """冪等檢查並自動建立 discord_webhook 與 telegram_chat_id 欄位"""
    global _user_notification_columns_ensured
    if _user_notification_columns_ensured or not is_direct_db_configured():
        return
    try:
        with _db_cursor() as cursor:
            cursor.execute("""
                ALTER TABLE public.users 
                ADD COLUMN IF NOT EXISTS discord_webhook text,
                ADD COLUMN IF NOT EXISTS telegram_chat_id text;
            """)
        _user_notification_columns_ensured = True
    except Exception:
        pass

USER_COLUMNS_SQL = sql.SQL("""
    uuid, "userID", "userName", hash_password, role, is_active, manager_id,
    line_token, line_user_id, line_notify_enabled, line_notify_all,
    discord_webhook, telegram_chat_id, created_at, updated_at
""")

USER_COLUMNS_SQL_FALLBACK = sql.SQL("""
    uuid, "userID", "userName", hash_password, role, is_active, manager_id,
    line_token, line_user_id, line_notify_enabled, line_notify_all, created_at, updated_at
""")

def get_user_by_username(username: str) -> Optional[User]:
    """依帳號名稱查詢已啟用的使用者"""
    if is_direct_db_configured():
        with _db_cursor() as cursor:
            cursor.execute(
                sql.SQL("""
                SELECT {USER_COLUMNS_SQL}
                FROM public.users
                WHERE "userID" = %s
                  AND is_active = TRUE
                LIMIT 1
                """).format(USER_COLUMNS_SQL=USER_COLUMNS_SQL),
                (username,),
            )
            rows = cursor.fetchall()
        return User.from_row(rows[0]) if rows else None
    elif supabase:
        try:
            res = supabase.table("users").select("*").eq("userID", username).eq("is_active", True).limit(1).execute()
            rows = _response_rows(res)
            if rows:
                return User.from_row(rows[0])
        except Exception:
            pass
        res = supabase.table("users").select("*").eq("username", username).limit(1).execute()
        rows = _response_rows(res)
        return User.from_row(rows[0]) if rows else None
    return None


def get_user_by_id(user_id: Any) -> Optional[User]:
    """依 UUID 查詢使用者"""
    uid_str = str(user_id).strip()
    if is_direct_db_configured():
        # 優先查快取，命中則零網路延遲
        with _users_cache_lock:
            if _users_cache_rows is not None and (time.monotonic() - _users_cache_time) < _USERS_CACHE_TTL_SEC:
                for u in _users_cache_rows:
                    if u.uuid == uid_str or u.user_id == uid_str:
                        return u

        with _db_cursor() as cursor:
            if _is_valid_uuid(uid_str):
                cursor.execute(
                    sql.SQL("""
                    SELECT {USER_COLUMNS_SQL}
                    FROM public.users
                    WHERE uuid = %s::uuid
                    LIMIT 1
                    """).format(USER_COLUMNS_SQL=USER_COLUMNS_SQL),
                    (uid_str,),
                )
            else:
                cursor.execute(
                    sql.SQL("""
                    SELECT {USER_COLUMNS_SQL}
                    FROM public.users
                    WHERE "userID" = %s
                    LIMIT 1
                    """).format(USER_COLUMNS_SQL=USER_COLUMNS_SQL),
                    (uid_str,),
                )
            rows = cursor.fetchall()
        return User.from_row(rows[0]) if rows else None
    elif supabase:
        try:
            res = supabase.table("users").select("*").eq("uuid", uid_str).limit(1).execute()
            rows = _response_rows(res)
            if rows:
                return User.from_row(rows[0])
        except Exception:
            pass
        res = supabase.table("users").select("*").eq("id", user_id).limit(1).execute()
        rows = _response_rows(res)
        return User.from_row(rows[0]) if rows else None
    return None


def _filter_users(
    users: List[User],
    role: Optional[str] = None,
    manager_id: Optional[str] = None,
    include_inactive: bool = False,
) -> List[User]:
    result: List[User] = []
    for u in users:
        if not include_inactive and not u.is_active:
            continue
        if role and u.role != role:
            continue
        if manager_id and u.manager_id != manager_id:
            continue
        result.append(u)
    return result


def list_users(
    role: Optional[str] = None,
    manager_id: Optional[Any] = None,
    include_inactive: bool = False,
) -> List[User]:
    """列出使用者（內建 10 秒快取與執行緒連線複用，支援依角色與所屬主管篩選）"""
    global _users_cache_rows, _users_cache_time
    mgr_str = str(manager_id).strip() if manager_id else None

    with _users_cache_lock:
        if _users_cache_rows is not None and (time.monotonic() - _users_cache_time) < _USERS_CACHE_TTL_SEC:
            return _filter_users(_users_cache_rows, role=role, manager_id=mgr_str, include_inactive=include_inactive)

    all_users: List[User] = []
    if is_direct_db_configured():
        query = sql.SQL("""
            SELECT {USER_COLUMNS_SQL}
            FROM public.users
            ORDER BY created_at ASC
        """).format(USER_COLUMNS_SQL=USER_COLUMNS_SQL)
        with _db_cursor() as cursor:
            cursor.execute(query)
            rows = cursor.fetchall()
        all_users = [User.from_row(row) for row in rows]
    elif supabase:
        res = supabase.table("users").select("*").order("created_at", desc=False).execute()
        all_users = [User.from_row(r) for r in _response_rows(res)]
    else:
        return []

    with _users_cache_lock:
        _users_cache_rows = all_users
        _users_cache_time = time.monotonic()

    return _filter_users(all_users, role=role, manager_id=mgr_str, include_inactive=include_inactive)


def create_user(
    username: str,
    password_hash: str,
    display_name: Optional[str] = None,
    role: str = "driver",
    manager_id: Optional[Any] = None,
    line_token: Optional[str] = None,
    line_user_id: Optional[str] = None,
) -> User:
    """建立新使用者"""
    d_name = display_name or username
    mgr_val = str(manager_id).strip() if manager_id else None
    l_tok = str(line_token).strip() if line_token else None
    l_uid = str(line_user_id).strip() if line_user_id else None

    if is_direct_db_configured():
        with _db_cursor() as cursor:
            cursor.execute(
                sql.SQL("""
                INSERT INTO public.users ("userID", "userName", hash_password, role, is_active, manager_id, line_token, line_user_id)
                VALUES (%s, %s, %s, %s, TRUE, %s, %s, %s)
                RETURNING {USER_COLUMNS_SQL}
                """).format(USER_COLUMNS_SQL=USER_COLUMNS_SQL),
                (username, d_name, password_hash, role, mgr_val, l_tok, l_uid),
            )
            row = cursor.fetchone()
        if row is None:
            raise RuntimeError("PostgreSQL did not return the created user")
        invalidate_users_cache()
        return User.from_row(row)
    elif supabase:
        payload = {
            "userID": username,
            "userName": d_name,
            "hash_password": password_hash,
            "role": role,
            "is_active": True,
        }
        if mgr_val:
            payload["manager_id"] = mgr_val
        if l_tok:
            payload["line_token"] = l_tok
        if l_uid:
            payload["line_user_id"] = l_uid
        res = supabase.table("users").insert(payload).execute()
        rows = _response_rows(res)
        if not rows:
            raise RuntimeError("Supabase did not return the created user")
        invalidate_users_cache()
        return User.from_row(rows[0])
    raise RuntimeError("資料庫連線尚未設定")


def update_user(
    user_id: Any,
    display_name: Optional[str] = None,
    role: Optional[str] = None,
    manager_id: Optional[Any] = None,
    password_hash: Optional[str] = None,
    is_active: Optional[bool] = None,
    line_token: Optional[str] = None,
    line_user_id: Optional[str] = None,
    line_notify_enabled: Optional[bool] = None,
    line_notify_all: Optional[bool] = None,
    discord_webhook: Optional[str] = None,
    telegram_chat_id: Optional[str] = None,
) -> Optional[User]:
    """更新使用者資料（總管理員修改全部帳號資料 / 使用者修改個人設定）"""
    _ensure_user_notification_columns()
    uid_str = str(user_id).strip()
    if is_direct_db_configured():
        set_clauses: List[sql.Composable] = [sql.SQL("updated_at = NOW()")]
        params: List[Any] = []
        if display_name is not None:
            set_clauses.append(sql.SQL('"userName" = %s'))
            params.append(display_name)
        if role is not None:
            set_clauses.append(sql.SQL("role = %s"))
            params.append(role)
        if manager_id is not None:
            # 支援傳入空字串或 None 清除主管
            mgr_val = str(manager_id).strip() if (manager_id and str(manager_id).strip()) else None
            set_clauses.append(sql.SQL("manager_id = %s"))
            params.append(mgr_val)
        if password_hash is not None:
            set_clauses.append(sql.SQL("hash_password = %s"))
            params.append(password_hash)
        if is_active is not None:
            set_clauses.append(sql.SQL("is_active = %s"))
            params.append(bool(is_active))
        if line_token is not None:
            tok_val = str(line_token).strip() if (line_token and str(line_token).strip()) else None
            set_clauses.append(sql.SQL("line_token = %s"))
            params.append(tok_val)
        if line_user_id is not None:
            uid_val = str(line_user_id).strip() if (line_user_id and str(line_user_id).strip()) else None
            set_clauses.append(sql.SQL("line_user_id = %s"))
            params.append(uid_val)
        if line_notify_enabled is not None:
            set_clauses.append(sql.SQL("line_notify_enabled = %s"))
            params.append(bool(line_notify_enabled))
        if line_notify_all is not None:
            set_clauses.append(sql.SQL("line_notify_all = %s"))
            params.append(bool(line_notify_all))
        if discord_webhook is not None:
            dc_val = str(discord_webhook).strip() if (discord_webhook and str(discord_webhook).strip()) else None
            set_clauses.append(sql.SQL("discord_webhook = %s"))
            params.append(dc_val)
        if telegram_chat_id is not None:
            tg_val = str(telegram_chat_id).strip() if (telegram_chat_id and str(telegram_chat_id).strip()) else None
            set_clauses.append(sql.SQL("telegram_chat_id = %s"))
            params.append(tg_val)

        params.append(uid_str)
        where_uuid = (
            sql.SQL("WHERE uuid = %s::uuid")
            if _is_valid_uuid(uid_str)
            else sql.SQL("WHERE uuid::text = %s")
        )
        query = sql.SQL("""
            UPDATE public.users
            SET {set_clauses}
            {where_uuid}
            RETURNING {USER_COLUMNS_SQL}
        """).format(
            set_clauses=sql.SQL(", ").join(set_clauses),
            where_uuid=where_uuid,
            USER_COLUMNS_SQL=USER_COLUMNS_SQL,
        )
        with _db_cursor() as cursor:
            cursor.execute(query, tuple(params))
            row = cursor.fetchone()
        invalidate_users_cache()
        return User.from_row(row) if row else None
    elif supabase:
        patch: Dict[str, Any] = {}
        if display_name is not None:
            patch["userName"] = display_name
        if role is not None:
            patch["role"] = role
        if manager_id is not None:
            patch["manager_id"] = str(manager_id).strip() if (manager_id and str(manager_id).strip()) else None
        if password_hash is not None:
            patch["hash_password"] = password_hash
        if is_active is not None:
            patch["is_active"] = bool(is_active)
        if line_token is not None:
            patch["line_token"] = str(line_token).strip() if (line_token and str(line_token).strip()) else None
        if line_user_id is not None:
            patch["line_user_id"] = str(line_user_id).strip() if (line_user_id and str(line_user_id).strip()) else None
        if line_notify_enabled is not None:
            patch["line_notify_enabled"] = bool(line_notify_enabled)
        if line_notify_all is not None:
            patch["line_notify_all"] = bool(line_notify_all)
        if discord_webhook is not None:
            patch["discord_webhook"] = str(discord_webhook).strip() if (discord_webhook and str(discord_webhook).strip()) else None
        if telegram_chat_id is not None:
            patch["telegram_chat_id"] = str(telegram_chat_id).strip() if (telegram_chat_id and str(telegram_chat_id).strip()) else None
        res = supabase.table("users").update(patch).eq("uuid", uid_str).execute()
        rows = _response_rows(res)
        invalidate_users_cache()
        return User.from_row(rows[0]) if rows else None
    return None


def delete_user(user_id: Any) -> bool:
    """永久刪除使用者資料。"""
    uid_str = str(user_id).strip()
    if is_direct_db_configured():
        with _db_cursor() as cursor:
            if _is_valid_uuid(uid_str):
                cursor.execute(
                    "DELETE FROM public.users WHERE uuid = %s::uuid",
                    (uid_str,),
                )
            else:
                cursor.execute(
                    "DELETE FROM public.users WHERE uuid::text = %s",
                    (uid_str,),
                )
            deleted = cursor.rowcount > 0
        if deleted:
            invalidate_users_cache()
        return deleted
    elif supabase:
        response = (
            supabase.table("users")
            .delete()
            .eq("uuid", uid_str)
            .select("uuid")
            .execute()
        )
        deleted = bool(response.data)
        if deleted:
            invalidate_users_cache()
        return deleted
    return False


# ========== 警報事件操作 (Alert Events) ==========

_last_purge_time: float = 0.0
_PURGE_INTERVAL_SEC = 600.0
_alerts_cache_lock = threading.Lock()
_alerts_cache: Dict[str, Any] = {}  # key -> (monotonic_time, fetched_limit, List[AlertEvent])
_ALERTS_CACHE_TTL_SEC = 4.0


def invalidate_alerts_cache() -> None:
    """清除近期警告快取（寫入或清理警告時立即呼叫）"""
    with _alerts_cache_lock:
        _alerts_cache.clear()


def insert_event(data: Dict[str, Any]) -> AlertEvent:
    """插入一筆警報紀錄"""
    event_data = dict(data)
    event_data.setdefault("created_at", datetime.now(timezone.utc).isoformat())

    # 確保 uuid 正確設定
    driver_uuid = event_data.pop("user_id", None) or event_data.get("uuid")
    if driver_uuid:
        event_data["uuid"] = str(driver_uuid)

    if is_direct_db_configured():
        columns = list(event_data)
        placeholders = sql.SQL(", ").join(sql.Placeholder() for _ in columns)
        with _db_cursor() as cursor:
            cursor.execute(
                sql.SQL("INSERT INTO event ({}) VALUES ({}) RETURNING *").format(
                    sql.SQL(", ").join(sql.Identifier(column) for column in columns),
                    placeholders,
                ),
                [event_data[column] for column in columns],
            )
            row = cursor.fetchone()
        if row is None:
            raise RuntimeError("PostgreSQL did not return the inserted alert event")
        invalidate_alerts_cache()
        return AlertEvent.from_row(row)
    elif supabase:
        res = supabase.table("event").insert(event_data).execute()
        rows = _response_rows(res)
        if not rows:
            raise RuntimeError("Supabase did not return the inserted alert event")
        invalidate_alerts_cache()
        return AlertEvent.from_row(rows[0])
    raise RuntimeError("資料庫連線尚未設定")


def list_recent_alerts(limit: int, driver_ids: Optional[List[Any]] = None) -> List[AlertEvent]:
    """查詢近期警告事件（使用 uuid 索引、長駐連線與 4 秒短快取）"""
    if driver_ids is not None and not driver_ids:
        return []

    cache_key = (
        "ALL"
        if driver_ids is None
        else "|".join(sorted(str(d).strip() for d in driver_ids))
    )

    with _alerts_cache_lock:
        cached = _alerts_cache.get(cache_key)
        if cached is not None:
            c_time, c_limit, c_rows = cached
            if c_limit >= limit and (time.monotonic() - c_time) < _ALERTS_CACHE_TTL_SEC:
                return c_rows[:limit]

    fetch_n = max(limit, 100)
    results: List[AlertEvent] = []

    if is_direct_db_configured():
        where_sql: sql.Composable = sql.SQL("")
        params: List[Any] = []
        if driver_ids is not None:
            str_ids = [str(d).strip() for d in driver_ids]
            if all(_is_valid_uuid(d) for d in str_ids):
                where_sql = sql.SQL("WHERE event.uuid = ANY(%s::uuid[])")
                params.append(str_ids)
            else:
                where_sql = sql.SQL("WHERE event.uuid::text IN ({})").format(
                    sql.SQL(", ").join(sql.Placeholder() for _ in str_ids)
                )
                params.extend(str_ids)

        query = sql.SQL("""
            SELECT
                event.id,
                event.uuid,
                event.session_id,
                event.score,
                event.level,
                event.reason,
                event.client_count,
                event.window_count,
                event.is_escalated,
                event.is_new_escalation,
                event.client_timestamp,
                event.created_at,
                users."userID" AS user_id,
                users."userName" AS user_name
            FROM public.event AS event
            LEFT JOIN public.users AS users ON users.uuid = event.uuid
            {where_sql}
            ORDER BY event.created_at DESC
            LIMIT %s
        """).format(
            where_sql=where_sql,
        )
        params.append(fetch_n)

        with _db_cursor() as cursor:
            cursor.execute(query, tuple(params))
            rows = cursor.fetchall()
        results = [AlertEvent.from_row(row) for row in rows]
    elif supabase:
        query = supabase.table("event").select("*, users:uuid(userID, userName)")
        if driver_ids is not None:
            query = query.in_("uuid", [str(d) for d in driver_ids])
        res = query.order("created_at", desc=True).limit(fetch_n).execute()
        for r in _response_rows(res):
            item = dict(r)
            users_info = item.pop("users", None)
            if isinstance(users_info, dict):
                item["user_id"] = users_info.get("userID")
                item["user_name"] = users_info.get("userName")
            results.append(AlertEvent.from_row(item))

    with _alerts_cache_lock:
        _alerts_cache[cache_key] = (time.monotonic(), fetch_n, results)

    return results[:limit]


def purge_old_alerts(force: bool = False) -> int:
    """清理過期警報資料（預設每 10 分鐘最多執行一次，避免拖慢警告寫入速度）"""
    global _last_purge_time
    now_mono = time.monotonic()
    if not force and (now_mono - _last_purge_time) < _PURGE_INTERVAL_SEC:
        return 0
    _last_purge_time = now_mono

    from config import Config

    cutoff = datetime.now(timezone.utc).timestamp() - (
        Config.ALERT_RETENTION_DAYS * 24 * 60 * 60
    )
    cutoff_iso = datetime.fromtimestamp(cutoff, timezone.utc).isoformat()

    if is_direct_db_configured():
        with _db_cursor() as cursor:
            cursor.execute("DELETE FROM event WHERE created_at < %s", (cutoff_iso,))
            deleted = cursor.rowcount
            cursor.execute(
                """
                DELETE FROM event
                WHERE id IN (
                    SELECT id
                    FROM event
                    ORDER BY created_at DESC
                    OFFSET %s
                )
                """,
                (Config.ALERT_MAX_DB_RECORDS,),
            )
            deleted += cursor.rowcount
        if deleted > 0:
            invalidate_alerts_cache()
        return deleted
    elif supabase:
        old_rows = supabase.table("event").select("id").lt("created_at", cutoff_iso).execute()
        deleted = 0
        for row in _response_rows(old_rows):
            supabase.table("event").delete().eq("id", row["id"]).execute()
            deleted += 1

        rows = (
            supabase.table("event")
            .select("id")
            .order("created_at", desc=True)
            .range(Config.ALERT_MAX_DB_RECORDS, 1000000)
            .execute()
        )
        for row in _response_rows(rows):
            supabase.table("event").delete().eq("id", row["id"]).execute()
            deleted += 1
        return deleted
    return 0
