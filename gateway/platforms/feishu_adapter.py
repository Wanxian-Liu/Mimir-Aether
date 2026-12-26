"""
Feishu (Lark) platform adapter (gateway).

- Outbound: Open Platform HTTP APIs (tenant_access_token).
- Inbound (长连接): ``lark-oapi`` WebSocket client — configure the app to
  「使用长连接接收事件」; no public Request URL required.

Optional ``FEISHU_CONNECTION_MODE=http`` disables inbound and keeps send-only API.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import logging
import os
import threading
import time
from datetime import datetime, timezone, UTC
from typing import Any, Dict, Optional

import aiohttp

from gateway.config import Platform, PlatformConfig
from gateway.platforms.base import (
    BasePlatformAdapter,
    MessageEvent,
    MessageType,
    SendResult,
)
from gateway.html_to_feishu_card import (
    convert_or_fallback,
    USE_HTML_OUTPUT,
)
from gateway.md_to_feishu_card import (
    CARD_MIN_CHARS,
    USE_MD_CARD,
    convert_or_fallback as convert_md_or_fallback,
)

logger = logging.getLogger(__name__)

RECONNECT_DELAYS = (2, 5, 10, 30, 60)

# P1-2（2026-11-25 双边裁决）：WS 握手外层看门狗。
# 根因：lark_oapi 1.6.7 `ws/client.py::_get_conn_url` 的 requests.post 未传 timeout
#      ⇒ 握手挂死时 Client.start() 永不返回，重连循环永不触发 = 通道静默死亡
#      （2026-11-24 夜间 13h50m 断连即此形态，靠人撞才发现）。
WS_CONNECT_WATCHDOG_SECONDS = float(os.environ.get("MIMIR_WS_CONNECT_WATCHDOG_SECONDS", "300"))

# P1-2a（2026-11-26 线程泄漏根因修复）：上游 `_get_conn_url` 的 requests.post
#   未传 timeout ⇒ 握手可永久挂死。这里只给 lark ws 模块的 post 补默认超时
#   （幂等；不改全局 requests），把「挂死」变成「快速失败」交退避重连处理。
WS_HANDSHAKE_TIMEOUT_SECONDS = float(os.environ.get("MIMIR_WS_HANDSHAKE_TIMEOUT_SECONDS", "20"))
# P1-2c：在弃 daemon 线程硬上限——Python 线程不可 kill，只能靠进程重启回收。
WS_ABANDONED_THREAD_CAP = int(os.environ.get("MIMIR_WS_ABANDONED_THREAD_CAP", "3"))


class _RequestsWithTimeout:
    """给 lark_oapi ws 模块的 requests 加默认 timeout（不动全局 requests）。"""

    def __init__(self, real: Any, timeout: float):
        self._real = real
        self._timeout = timeout

    def post(self, *args: Any, **kwargs: Any):
        kwargs.setdefault("timeout", self._timeout)
        return self._real.post(*args, **kwargs)

    def __getattr__(self, name: str):
        return getattr(self._real, name)


def _install_lark_handshake_timeout() -> None:
    """幂等地给 `lark_oapi.ws.client.requests.post` 补默认 timeout。"""
    try:
        import lark_oapi.ws.client as _lwc

        cur = _lwc.requests
        if isinstance(cur, _RequestsWithTimeout):
            return
        _lwc.requests = _RequestsWithTimeout(cur, WS_HANDSHAKE_TIMEOUT_SECONDS)
    except Exception:  # pragma: no cover - 上游结构变化时退化为旧行为
        pass



def _tracked_task(name: str, coro):
    """P0-1: 包装 asyncio Task，确保静默异常被记录。

    asyncio.create_task() 创建的 Task 如果抛出未被捕获的异常，
    默认只在 Task 被 GC 时打印一条难以追踪的警告。
    此包装器将异常提升为 logger.error，包含完整的 traceback。
    """

    async def _runner():
        try:
            await coro
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("[feishu] TrackedTask %s crashed", name)
            raise

    return asyncio.create_task(_runner(), name=name)


_READ_RECEIPT_MAXLEN = 10_000  # T1 (2026-08-25): cap read-receipt tracking maps (FIFO eviction)


class _BoundedDict(dict):
    """Bounded dict: FIFO eviction of the oldest key when size exceeds maxlen.

    2026-08-25 T1 (fix-card 四方待办): _read_receipts / _sent_msg_chat /
    _last_read_feedback_at were plain dicts that only ever grew — unbounded
    memory in a long-running gateway process. Subclassing dict keeps
    .get()/.pop() and insertion-order iteration; __setitem__ trims from the
    oldest-inserted key (dict preserves insertion order since 3.7).
    """

    def __init__(self, maxlen: int = _READ_RECEIPT_MAXLEN, *args: Any, **kwargs: Any):
        super().__init__(*args, **kwargs)
        self._maxlen = maxlen

    def __setitem__(self, key: Any, value: Any) -> None:
        super().__setitem__(key, value)
        if len(self) > self._maxlen:
            self.pop(next(iter(self)))


class CircuitBreaker:
    """P0-2: 三态断路器，WS 重连保底。

    CLOSED  → 正常请求，失败累积
    OPEN    → 熔断中，拒绝所有请求
    HALF_OPEN → 试探窗口，允许一个请求通过测试
    """

    STATE_CLOSED = "CLOSED"
    STATE_OPEN = "OPEN"
    STATE_HALF_OPEN = "HALF_OPEN"

    def __init__(self, max_failures: int = 5, reset_timeout: float = 60.0):
        self.max_failures = max_failures
        self.reset_timeout = reset_timeout
        self._state = self.STATE_CLOSED
        self._failure_count = 0
        self._last_failure_time: float = 0.0
        self._tripped_at: float = 0.0

    def allow_request(self) -> bool:
        """是否可以发起请求。OPEN→HALF_OPEN 自动转换。"""
        import time as _time
        now = _time.time()
        if self._state == self.STATE_CLOSED:
            return True
        if self._state == self.STATE_OPEN:
            if now - self._tripped_at >= self.reset_timeout:
                self._state = self.STATE_HALF_OPEN
                return True
            return False
        # HALF_OPEN: allow one probe
        return True

    def on_success(self):
        """请求成功：重置到 CLOSED。"""
        self._state = self.STATE_CLOSED
        self._failure_count = 0

    def on_failure(self):
        """请求失败：记录并判断是否熔断。"""
        import time as _time
        now = _time.time()
        self._failure_count += 1
        self._last_failure_time = now
        if self._state == self.STATE_HALF_OPEN:
            # 试探失败 → 立即重新熔断
            self._state = self.STATE_OPEN
            self._tripped_at = now
        elif self._failure_count >= self.max_failures:
            self._state = self.STATE_OPEN
            self._tripped_at = now

    def time_until_reset(self) -> float:
        """距离 HALF_OPEN 还有多少秒；不在 OPEN 状态返回 0。"""
        import time as _time
        if self._state != self.STATE_OPEN:
            return 0.0
        elapsed = _time.time() - self._tripped_at
        return max(0.0, self.reset_timeout - elapsed)

    @property
    def state(self) -> str:
        return self._state

# ── Token refresh 护栏 ─────────────────────────────────────
# tenant_access_token 有效期 ~2h；API 返回 expire 约 6000-7200s。
# 后台 _token_refresher 每 30 分钟刷新一次（防御：asyncio 任务静默停止）。
# 发送路径 (send) 额外检查：距离上次成功刷新 > 90 分钟则强制刷新，
# 防止 _token_expires_at 硬编码 7000s 与 API 实际 expire 不一致导致的过期漏检。
TOKEN_REFRESH_INTERVAL = 30 * 60      # 30 min
TOKEN_STALE_THRESHOLD = 90 * 60       # 90 min — send() emergency refresh
TOKEN_EXPIRE_FALLBACK = 7000          # 2h-ish fallback if API omits expire

# ── Module-level lark SDK availability ────────────────────────
try:
    import lark_oapi as lark  # noqa: F401
    from lark_oapi.core.const import FEISHU_DOMAIN, LARK_DOMAIN  # type: ignore[import-untyped]

    FEISHU_AVAILABLE = True
except ImportError:
    FEISHU_AVAILABLE = False
    FEISHU_DOMAIN = None  # type: ignore[assignment]
    LARK_DOMAIN = None  # type: ignore[assignment]


def _feishu_receive_id_type(chat_id: str) -> str:
    """Lark send message API: receive_id_type must match the ID shape (open_id vs chat_id)."""
    cid = (chat_id or "").strip()
    if cid.startswith("oc_"):
        return "chat_id"
    if cid.startswith("ou_") or cid.startswith("on_"):
        return "open_id"
    # Single-chat / legacy: default to open_id (common for ou_ DMs)
    return "open_id"


def _http_origin(domain: str) -> str:
    return "https://open.larksuite.com" if domain == "lark" else "https://open.feishu.cn"


def _parse_message_content(raw_content: Any) -> dict:
    """统一解析 content 为 dict（可能是 str JSON 或已是 dict）。"""
    if isinstance(raw_content, dict):
        return raw_content
    if isinstance(raw_content, str):
        try:
            parsed = json.loads(raw_content)
            return parsed if isinstance(parsed, dict) else {}
        except json.JSONDecodeError:
            return {"text": raw_content}  # 纯文本当 text 处理
    return {}


def _tenant_token_valid(adapter: FeishuAdapter, *, buffer_seconds: int = 60) -> bool:
    """True when tenant_access_token is present and not within expiry buffer."""
    with adapter._token_lock:
        token = adapter._tenant_token
        expires_at = adapter._token_expires_at
    if not token:
        return False
    return time.time() < expires_at - buffer_seconds


def _feishu_download_image(
    adapter: FeishuAdapter,
    image_key: str,
    *,
    message_id: str = "",
) -> str | None:
    """下载飞书图片到本地缓存，返回本地文件路径。

  入站用户图片：GET /im/v1/messages/{message_id}/resources/{file_key}?type=image
  机器人上传图：GET /im/v1/images/{image_key}（仅上传方可拉取，对用户图会 400）
    """
    from gateway.platforms.base import _looks_like_image, cache_image_from_bytes

    origin = adapter._origin()
    urls: list[str] = []
    mid = (message_id or "").strip()
    if mid:
        urls.append(
            f"{origin}/open-apis/im/v1/messages/{mid}/resources/{image_key}?type=image"
        )
    urls.append(f"{origin}/open-apis/im/v1/images/{image_key}")

    import requests

    if not adapter._ensure_tenant_token_sync():
        logger.error(
            "[feishu] Image download aborted: tenant_access_token unavailable (key=%s…)",
            image_key[:20],
        )
        return None

    try:
        resp = None
        for url_idx, url in enumerate(urls):
            ok = False
            for attempt in range(2):
                headers = {}
                with adapter._token_lock:
                    local_token = adapter._tenant_token
                if local_token:
                    headers["Authorization"] = f"Bearer {local_token}"

                resp = requests.get(url, headers=headers, timeout=30)
                if resp.status_code == 200:
                    ok = True
                    break
                if attempt == 0 and resp.status_code in (400, 401, 403):
                    logger.info(
                        "[feishu] Image download HTTP %s (url #%d); refreshing tenant token and retrying",
                        resp.status_code,
                        url_idx + 1,
                    )
                    if adapter._refresh_token_sync():
                        continue
                logger.warning(
                    "[feishu] Image download HTTP %s for key=%s… (url #%d)",
                    resp.status_code,
                    image_key[:20],
                    url_idx + 1,
                )
                break
            if ok:
                break
        else:
            logger.error(
                "[feishu] Image download failed for key=%s… (tried %d URL(s))",
                image_key[:20],
                len(urls),
            )
            return None

        if resp is None or resp.status_code != 200:
            return None

        data = resp.content
        if not _looks_like_image(data):
            logger.warning(
                "[feishu] Downloaded data does not look like an image (key=%s…, %d bytes)",
                image_key[:20],
                len(data),
            )
            return None

        # Detect extension from content-type or magic bytes
        ct = resp.headers.get("Content-Type", "")
        ext_map = {
            "image/jpeg": ".jpg", "image/jpg": ".jpg",
            "image/png": ".png",
            "image/gif": ".gif",
            "image/webp": ".webp",
        }
        ext = ext_map.get(ct, ".jpg")

        path = cache_image_from_bytes(data, ext)
        logger.info(
            "[feishu] Image downloaded: %s (%d bytes, key=%s…)",
            path, len(data), image_key[:20],
        )
        return path
    except requests.Timeout:
        logger.error("[feishu] Image download timeout for key=%s…", image_key[:20])
        return None
    except Exception as e:
        logger.error(
            "[feishu] Image download failed for key=%s…: %s",
            image_key[:20], e,
        )
        return None


async def _feishu_download_image_async(
    adapter: FeishuAdapter,
    image_key: str,
    *,
    message_id: str = "",
) -> str | None:
    """Async variant of _feishu_download_image — uses aiohttp, does NOT block event loop."""
    from gateway.platforms.base import _looks_like_image, cache_image_from_bytes

    origin = adapter._origin()
    urls: list[str] = []
    mid = (message_id or "").strip()
    if mid:
        urls.append(
            f"{origin}/open-apis/im/v1/messages/{mid}/resources/{image_key}?type=image"
        )
    urls.append(f"{origin}/open-apis/im/v1/images/{image_key}")

    session = adapter._session
    if not session:
        logger.error("[feishu] Async image download aborted: no aiohttp session (key=%s…)", image_key[:20])
        return None

    with adapter._token_lock:
        local_token = adapter._tenant_token
    if not local_token:
        if not adapter._ensure_tenant_token_sync():
            logger.error("[feishu] Async image download aborted: no tenant token (key=%s…)", image_key[:20])
            return None
        with adapter._token_lock:
            local_token = adapter._tenant_token

    resp = None
    for url_idx, url in enumerate(urls):
        ok = False
        for attempt in range(2):
            headers = {}
            with adapter._token_lock:
                t = adapter._tenant_token
            if t:
                headers["Authorization"] = f"Bearer {t}"
            try:
                async with session.get(url, headers=headers, timeout=aiohttp.ClientTimeout(total=30)) as r:
                    if r.status == 200:
                        data = await r.read()
                        resp = type('Resp', (), {'status_code': 200, 'content': data, 'headers': dict(r.headers)})()
                        ok = True
                        break
                    if attempt == 0 and r.status in (400, 401, 403):
                        logger.info(
                            "[feishu] Async image download HTTP %s (url #%d); refreshing token and retrying",
                            r.status, url_idx + 1,
                        )
                        await adapter._refresh_token()
                        continue
                    logger.warning("[feishu] Async image download HTTP %s for key=%s… (url #%d)", r.status, image_key[:20], url_idx + 1)
                    break
            except TimeoutError:
                logger.error("[feishu] Async image download timeout for key=%s… (url #%d)", image_key[:20], url_idx + 1)
                break
        if ok:
            break
    else:
        logger.error("[feishu] Async image download failed for key=%s…", image_key[:20])
        return None

    if resp is None or resp.status_code != 200:
        return None
    data = resp.content
    if not _looks_like_image(data):
        logger.warning("[feishu] Async downloaded data does not look like an image (key=%s…, %d bytes)", image_key[:20], len(data))
        return None

    ct = resp.headers.get("Content-Type", "")
    ext_map = {
        "image/png": ".png", "image/jpeg": ".jpg", "image/jpg": ".jpg",
        "image/gif": ".gif", "image/webp": ".webp", "image/bmp": ".bmp",
    }
    ext = ".jpg"
    for mime, e in ext_map.items():
        if mime in ct:
            ext = e
            break
    path = cache_image_from_bytes(data, ext=ext)
    logger.info("[feishu] Image downloaded (async): %s (%d bytes, key=%s…)", path, len(data), image_key[:20])
    return path


def _event_dict_to_message_event(
    adapter: FeishuAdapter,
    payload: dict,
    *,
    pre_downloaded_path: str | None = None,
) -> MessageEvent | None:
    """Build MessageEvent from Lark im.message.receive_v1 JSON (v2 envelope)."""
    ev = payload.get("event")
    if not isinstance(ev, dict):
        return None
    msg = ev.get("message")
    if not isinstance(msg, dict):
        return None

    message_id = str(msg.get("message_id") or "")
    chat_id = str(msg.get("chat_id") or ev.get("chat_id") or "").strip()
    chat_type_raw = str(msg.get("chat_type") or ev.get("chat_type") or "p2p").lower()
    is_group = chat_type_raw in ("group", "topic", "chat")

    sender_block = ev.get("sender") if isinstance(ev.get("sender"), dict) else {}
    st = str(sender_block.get("sender_type", "user")).lower()
    if st == "app":
        logger.debug("[feishu] Skip inbound from app/bot (echo)")
        return None

    sid = sender_block.get("sender_id")
    sender_id = ""
    if isinstance(sid, dict):
        sender_id = str(sid.get("open_id") or sid.get("user_id") or "").strip()
    if not sender_id:
        sender_id = str(sender_block.get("id") or "").strip()

    if not chat_id and sender_id:
        chat_id = sender_id

    if not chat_id:
        logger.debug("[feishu] Inbound event missing chat_id; skip")
        return None

    # 判断消息类型
    msg_type = str(msg.get("message_type") or "text").strip().lower()
    content_dict = _parse_message_content(msg.get("content"))

    # --- 图片消息 ---
    if msg_type == "image":
        image_key = content_dict.get("image_key", "")
        if not image_key:
            logger.warning("[feishu] Image message missing image_key; skip")
            return None

        source = adapter.build_source(
            chat_id=chat_id,
            chat_type="group" if is_group else "dm",
            user_id=sender_id or None,
            user_name=sender_id or None,
        )

        # 下载图片（优先使用预下载路径，避免阻塞事件循环）
        if pre_downloaded_path is not None:
            local_path = pre_downloaded_path if pre_downloaded_path else None
        else:
            local_path = _feishu_download_image(adapter, image_key, message_id=message_id)
        if not local_path:
            # 下载失败：仍然返回事件，用 text 说明
            return MessageEvent(
                text="📷 [图片下载失败，请重试]",
                message_type=MessageType.PHOTO,
                source=source,
                raw_message=payload,
                message_id=message_id or None,
                media_urls=[],
                timestamp=datetime.now(tz=UTC),
            )

        return MessageEvent(
            text="",  # 图片消息无文本
            message_type=MessageType.PHOTO,
            source=source,
            raw_message=payload,
            message_id=message_id or None,
            media_urls=[local_path],
            timestamp=datetime.now(tz=UTC),
        )

    # --- 富文本（post）消息：文本在 content.content[行][元素].text ---
    text = ""
    if msg_type == "post":
        post_lines = content_dict.get("content", [])
        post_texts = []
        for line in post_lines:
            if isinstance(line, list):
                for elem in line:
                    if isinstance(elem, dict) and elem.get("tag") in ("text", "a"):
                        t = elem.get("text", "")
                        if t:
                            post_texts.append(t)
            elif isinstance(line, dict) and line.get("text"):
                post_texts.append(str(line["text"]))
        text = "".join(post_texts).strip()
        if not text:
            # post 也可能带 title
            text = str(content_dict.get("title") or "").strip()

    # --- 文本消息 ---
    if not text:
        text = str(content_dict.get("text") or "").strip()
    if not text:
        text = str(msg.get("text") or "").strip()

    if not text:
        logger.warning(
            "[feishu] Inbound message has no extractable text (msg_type=%s); keys msg=%s",
            msg.get("message_type"),
            list(msg.keys())[:12],
        )
        return None

    source = adapter.build_source(
        chat_id=chat_id,
        chat_type="group" if is_group else "dm",
        user_id=sender_id or None,
        user_name=sender_id or None,
    )

    return MessageEvent(
        text=text,
        message_type=MessageType.TEXT,
        source=source,
        raw_message=payload,
        message_id=message_id or None,
        timestamp=datetime.now(tz=UTC),
    )


class FeishuAdapter(BasePlatformAdapter):
    """Feishu / Lark adapter with optional WebSocket long connection for inbound events."""

    MAX_MESSAGE_LENGTH = 131072  # 128KB, safe under 150KB Feishu text body limit

    def __init__(self, config: PlatformConfig):
        super().__init__(config, Platform.FEISHU)
        extra = config.extra or {}
        self._app_id = str(extra.get("app_id") or "").strip()
        self._app_secret = str(extra.get("app_secret") or "").strip()
        self._domain = str(extra.get("domain") or "feishu").strip().lower()
        if self._domain not in ("feishu", "lark"):
            self._domain = "feishu"
        self._connection_mode = str(
            extra.get("connection_mode") or "websocket"
        ).strip().lower()
        if self._connection_mode not in ("websocket", "http"):
            self._connection_mode = "websocket"
        self._encrypt_key = str(extra.get("encrypt_key") or "").strip()
        self._verification_token = str(extra.get("verification_token") or "").strip()

        self._session: aiohttp.ClientSession | None = None
        self._token_lock = threading.Lock()  # P0-1: 保护 _tenant_token 三字段并发读写
        self._ws_shutdown = threading.Event()  # P0-3: WS 线程退出信号
        self._ws_thread: threading.Thread | None = None  # P0-3: WS 线程引用，用于 disconnect() 等待退出
        # E1 (2026-09-16): WS 线程自有的 event loop —— disconnect() 用它请求线程
        # **自愿退出**。没有它，join() 等的是一个永不自退的线程（见 _request_ws_thread_exit）。
        self._ws_loop: asyncio.AbstractEventLoop | None = None
        self._ws_breaker = CircuitBreaker(max_failures=5, reset_timeout=60.0)  # P0-2: WS 重连断路器
        self._tenant_token: str | None = None
        self._token_expires_at: float = 0.0
        self._last_token_refresh_at: float = 0.0  # 上次成功刷新时间戳（send() 护栏用）
        self._main_loop: asyncio.AbstractEventLoop | None = None
        self._ws_task: asyncio.Task | None = None
        self._token_task: asyncio.Task | None = None

        # Exposed for send_message_tool compatibility
        self._domain_name: str = self._domain
        self._client: Any = None  # set by _build_lark_client() when needed

        # 2026-08-25 fix-card change4: read receipts (liuge requirement 8/24) | T1: _BoundedDict FIFO maxlen (cap unbounded growth)
        self._read_receipts: dict[str, dict] = _BoundedDict()  # message_id -> {reader_id, reader_type, read_at}
        self._sent_msg_chat: dict[str, str] = _BoundedDict()  # message_id -> chat_id (recorded on send ok)
        self._last_read_feedback_at: dict[str, float] = _BoundedDict()
        # 2026-09-27 A: reaction state (message_id -> {emoji: reaction_id})
        self._msg_reactions: dict[str, dict] = _BoundedDict()
        self._reaction_tasks: set = set()  # chat_id -> last feedback ts (300s throttle)

    def _origin(self) -> str:
        return _http_origin(self._domain)

    def _build_lark_client(self, domain: Any) -> Any:
        """Build a lark SDK client for out-of-band API calls (send_message_tool compat).

        Our adapter sends via aiohttp HTTP directly; this client is for
        callers that need the lark SDK object (e.g., listing targets).
        """
        if not FEISHU_AVAILABLE:
            raise RuntimeError(
                "lark-oapi not installed. Run: pip install lark-oapi"
            )
        return (
            lark.Client.builder()
            .app_id(self._app_id)
            .app_secret(self._app_secret)
            .domain(domain)
            .log_level(lark.LogLevel.WARNING)
            .build()
        )

    def _headers(self) -> dict[str, str]:
        h = {"Content-Type": "application/json"}
        with self._token_lock:
            token = self._tenant_token
            expired = time.time() >= self._token_expires_at - 60
        if token and not expired:
            h["Authorization"] = f"Bearer {token}"
        return h

    def _ensure_tenant_token_sync(self) -> bool:
        """Ensure tenant_access_token for sync paths (image download)."""
        if _tenant_token_valid(self):
            return True
        return self._refresh_token_sync()

    def _refresh_token_sync(self) -> bool:
        """Refresh tenant_access_token without aiohttp (safe from sync inbound handlers)."""
        import requests

        if not self._app_id or not self._app_secret:
            logger.error("[%s] Cannot refresh token: missing app_id/app_secret", self.name)
            return False

        url = f"{self._origin()}/open-apis/auth/v3/tenant_access_token/internal"
        try:
            resp = requests.post(
                url,
                json={"app_id": self._app_id, "app_secret": self._app_secret},
                timeout=15,
            )
            if resp.status_code != 200:
                logger.error("[%s] Token HTTP %s (sync)", self.name, resp.status_code)
                return False
            result = resp.json()
            if result.get("code") == 0:
                with self._token_lock:
                    self._tenant_token = result.get("tenant_access_token")
                    api_expire = result.get("expire", 0)
                    self._token_expires_at = time.time() + (api_expire if api_expire > 0 else TOKEN_EXPIRE_FALLBACK)
                    self._last_token_refresh_at = time.time()
                    ok = bool(self._tenant_token)
                return ok
            logger.error("[%s] Token error (sync): %s", self.name, result)
            return False
        except requests.Timeout:
            logger.error("[%s] Token refresh timeout (sync)", self.name)
            return False
        except Exception as e:
            logger.error("[%s] Token refresh failed (sync): %s", self.name, e)
            return False

    async def connect(self) -> bool:
        if not self._app_id or not self._app_secret:
            logger.warning("[%s] FEISHU_APP_ID and FEISHU_APP_SECRET required", self.name)
            return False

        self._main_loop = asyncio.get_running_loop()
        self._session = aiohttp.ClientSession()
        await self._refresh_token()
        with self._token_lock:
            has_token = bool(self._tenant_token)
        if not has_token:
            logger.error("[%s] tenant_access_token failed", self.name)
            await self._close_http()
            return False

        if self._connection_mode == "http":
            self._mark_connected()
            logger.info("[%s] Connected (HTTP send only; no long connection)", self.name)
            return True

        # NOTE: Do NOT import lark_oapi here (on the main event loop thread).
        # lark_oapi.ws.client binds a module-level ``loop`` at import time via
        # ``asyncio.get_event_loop()``. If imported here, it captures the
        # *running* main loop, causing "This event loop is already running"
        # later in the worker thread. All lark_oapi imports happen exclusively
        # inside _blocking_lark_ws_main, after a dedicated event loop is installed.
        self._mark_connected()
        self._ws_task = _tracked_task("feishu-lark-ws", self._ws_runner())
        # 启动定时刷新token的后台任务（每60分钟刷新一次，防止过期死锁）
        self._token_task = _tracked_task("feishu-token-refresh", self._token_refresher())
        logger.info("[%s] Long connection task started (lark-oapi ws.Client)", self.name)
        return True

    async def _ws_runner(self) -> None:
        """Run blocking lark ws Client in a thread pool; reconnect with backoff."""
        attempt = 0
        breaker = self._ws_breaker
        while self._running and not self._ws_shutdown.is_set():
            # P0-2: 断路器——连续失败 5 次则熔断 60s，防止资源泄漏
            if not breaker.allow_request():
                wait = breaker.time_until_reset()
                logger.warning(
                    "[%s] Circuit breaker %s; sleeping %.0fs for HALF_OPEN",
                    self.name, breaker.state, wait,
                )
                await asyncio.sleep(wait)
                continue
            try:
                self._ws_shutdown.clear()
                # P1-2b：看门狗只武装到「握手成功」为止。
                await self._run_ws_attempt()
                breaker.on_success()
                attempt = 0
            except asyncio.CancelledError:
                return
            except Exception as e:
                logger.warning("[%s] WebSocket client exited: %s", self.name, e)
                breaker.on_failure()
            if not self._running or self._ws_shutdown.is_set():
                return
            delay = RECONNECT_DELAYS[min(attempt, len(RECONNECT_DELAYS) - 1)]
            attempt += 1
            logger.info("[%s] Reconnecting lark ws in %ds...", self.name, delay)
            await asyncio.sleep(delay)

    async def _run_ws_attempt(self) -> None:
        """一次 WS 生命周期：看门狗只覆盖「握手未完成」窗口（P1-2b）。

        根因（2026-11-26）：旧实现 `asyncio.wait_for(_run_blocking_in_daemon_thread(
        _blocking_lark_ws_main), timeout=300)` 等的是 `Client.start()`——该函数在
        连接**健康**时永不返回（结尾 `loop.run_until_complete(_select())` 常驻服务）。
        ⇒ 每 300s 必然超时，把一个活着线程连同其 WS 连接一并弃掉（wait_for 只取消
        await，杀不掉 Python 线程）：实测稳定 5min/次泄漏 1 线程 + 1 服务端连接，
        11-25 14:39 起 163 次看门狗 → 服务端连接超限（1000040350 ×1248）→ 线程打满
        TasksMax=256 → cron 子进程 `can't start new thread`（Errno 11）。
        """
        self._ws_connected = threading.Event()
        started = asyncio.ensure_future(
            self._run_blocking_in_daemon_thread(self._blocking_lark_ws_main)
        )
        try:
            await self._wait_ws_handshake(started)
        except TimeoutError:
            started.cancel()
            self._abandon_ws_thread()
            raise
        # 已连接：线程常驻服务，等它自己退出（连接断/进程停/上游自己重连）。
        await started

    async def _wait_ws_handshake(self, started: asyncio.Future) -> None:
        """等首次握手成功；成功即返回，超时抛 asyncio.TimeoutError。"""
        loop = asyncio.get_running_loop()
        deadline = loop.time() + WS_CONNECT_WATCHDOG_SECONDS
        ev = self._ws_connected
        while not started.done():
            if ev.is_set():
                return
            remaining = deadline - loop.time()
            if remaining <= 0:
                raise TimeoutError()
            await asyncio.wait({started}, timeout=min(remaining, 1.0))

    def _abandon_ws_thread(self) -> None:
        self._ws_watchdog_fires = getattr(self, "_ws_watchdog_fires", 0) + 1
        self._ws_abandoned_threads = getattr(self, "_ws_abandoned_threads", 0) + 1
        logger.warning(
            "[%s] [WS-WATCHDOG] 握手 %.0fs 未完成（_get_conn_url 无 timeout）"
            "——弃线程并重建；累计 %d 次，在弃线程 %d 个",
            self.name, WS_CONNECT_WATCHDOG_SECONDS,
            self._ws_watchdog_fires, self._ws_abandoned_threads,
        )
        try:
            from gateway.conn_downtime import note_down
            note_down("feishu", reason="ws_connect_watchdog")
        except Exception:
            pass
        # P1-2c 硬上限：线程不可 kill ⇒ 弃线程只能靠进程重启回收；无上限
        # = 静默累积 15h38m 打满 TasksMax 的死亡形态（systemd Restart=always 兜底）。
        if self._ws_abandoned_threads > WS_ABANDONED_THREAD_CAP:
            logger.critical(
                "[%s] [WS-LEAK-CAP] 在弃线程 %d 个 > 上限 %d——主动退出交 systemd 重启",
                self.name, self._ws_abandoned_threads, WS_ABANDONED_THREAD_CAP,
            )
            os._exit(1)

    def _blocking_lark_ws_main(self) -> None:
        # lark_oapi.ws.client binds a module-level ``loop`` at import time via
        # ``asyncio.get_event_loop()``. If that import happened on the gateway's
        # asyncio thread, ``loop`` points at the *running* main loop and
        # ``Client.start()`` → ``run_until_complete`` raises
        # \"This event loop is already running\". Install a dedicated loop in this
        # worker thread *before* importing the client module (first connect), and
        # always overwrite ``lark_ws_client.loop`` (cached import from main thread).
        self._ws_thread = threading.current_thread()
        if self._ws_shutdown.is_set():
            return
        ws_loop = asyncio.new_event_loop()
        asyncio.set_event_loop(ws_loop)
        self._ws_loop = ws_loop  # E1: 暴露给 disconnect()，用于请求自愿退出
        import lark_oapi.ws.client as lark_ws_client

        lark_ws_client.loop = ws_loop

        # P1-2a：握手请求补默认 timeout（幂等，只影响本模块的 requests.post）。
        _install_lark_handshake_timeout()
        # 本线程专属的「握手成功」信号（每次 attempt 一个新 Event）。
        connect_event = self._ws_connected

        import lark_oapi as lark

        enc = self._encrypt_key or ""
        ver = self._verification_token or ""
        # Feishu pushes many IM event types over the same WS. Only
        # ``im.message.receive_v1`` drives the agent; others would trigger
        # lark_oapi "processor not found" ERROR spam. Register no-ops for the
        # noisy types we see in production logs.
        # T93 (2026-11-18): reaction.created/deleted 是最大噪音源——点赞/取消
        # 各刷 2 条 ERROR（30 天 3596 行 journalctl），注册空处理器根治。
        handler = (
            lark.EventDispatcherHandler.builder(enc, ver)
            .register_p2_im_message_receive_v1(self._sync_p2_im_message_receive_v1)
            .register_p2_im_message_message_read_v1(self._lark_noop_message_read_v1)
            .register_p2_im_message_reaction_created_v1(
                self._lark_noop_reaction_created_v1
            )
            .register_p2_im_message_reaction_deleted_v1(
                self._lark_noop_reaction_deleted_v1
            )
            .register_p2_im_chat_access_event_bot_p2p_chat_entered_v1(
                self._lark_noop_bot_p2p_chat_entered_v1
            )
            .build()
        )
        domain = (
            getattr(lark, "LARK_DOMAIN", "https://open.larksuite.com")
            if self._domain == "lark"
            else lark.FEISHU_DOMAIN
        )
        cli = lark.ws.Client(
            self._app_id,
            self._app_secret,
            event_handler=handler,
            log_level=lark.LogLevel.INFO,
            domain=domain,
        )
        # P1-2b：连接建立（_connect 成功）后才给看门狗「解除武装」的信号；
        # 上游自动重连也走 _connect，故重连成功同样会置位。
        _orig_connect = cli._connect

        async def _connect_and_mark() -> None:
            await _orig_connect()
            if getattr(cli, "_conn", None) is not None and connect_event is not None:
                connect_event.set()

        cli._connect = _connect_and_mark  # type: ignore[method-assign]
        try:
            cli.start()
        finally:
            # E1: 线程退出（或被停）时摘掉 loop 引用，避免 disconnect 对已停 loop 发 stop
            if self._ws_loop is ws_loop:
                self._ws_loop = None
            self._drain_ws_loop(ws_loop)

    @staticmethod
    def _drain_ws_loop(ws_loop: Any) -> None:
        """取消 start() 遗留的未完成任务并关闭该 loop（2026-09-28）。

        根因（盘上实证 · ~/.mimiraether/logs/gateway.log）：lark_oapi
        ``ws.Client.start()`` 返回后，其内部 ``Client._ping_loop()`` 任务仍
        pending（"Task was destroyed but it is pending!"）。该 loop 从未 close
        ⇒ 解释器关闭期任务 GC，其 ``__del__`` 对已关 loop 调 ``call_soon``
        ⇒ ``RuntimeError: Event loop is closed`` ⇒ asyncio 异常处理器再去写日志
        ⇒ 与 ⑤a 的惰性 import 叠加成 23 条级联 Traceback。
        在本线程内先 cancel + 有界等待，再 close，可消除该级联。
        """
        async def _cancel_pending() -> None:
            cur = asyncio.current_task()
            pend = [t for t in asyncio.all_tasks() if t is not cur and not t.done()]
            for t in pend:
                t.cancel()
            if pend:
                await asyncio.wait(pend, timeout=3.0)

        try:
            if not ws_loop.is_closed():
                ws_loop.run_until_complete(_cancel_pending())
        except Exception:
            pass
        try:
            if not ws_loop.is_closed():
                ws_loop.close()
            asyncio.set_event_loop(None)
        except Exception:
            pass

    def _lark_noop_message_read_v1(self, data: Any) -> None:
        """Read receipts — 2026-08-25 fix-card change4: track read state and give a
        lightweight read feedback in the Feishu chat (liuge 8/24: others show a read
        avatar, Mimir does not — make read state perceivable). 300s throttle."""
        try:
            import lark_oapi as lark
            raw = lark.JSON.marshal(data)
            payload = json.loads(raw) if isinstance(raw, str) else raw
        except Exception:
            logger.exception("[%s] Failed to marshal P2ImMessageMessageReadV1", self.name)
            return
        ev = payload.get("event", {}) if isinstance(payload, dict) else {}
        reader = ev.get("reader", {}) or {}
        reader_id = str(reader.get("reader_id") or "")
        reader_type = str(reader.get("reader_type") or "")
        msg_ids = ev.get("message_id_list") or []
        if not msg_ids:
            logger.debug("[%s] message_read_v1: empty message_id_list", self.name)
            return
        now = time.time()
        for mid in msg_ids:
            self._read_receipts[str(mid)] = {
                "reader_id": reader_id,
                "reader_type": reader_type,
                "read_at": now,
            }
        logger.info(
            "[%s] message_read_v1: reader=%s type=%s messages=%d (read receipts tracked)",
            self.name, reader_id, reader_type, len(msg_ids),
        )
        # 2026-09-27: 文本回执默认关闭（收据追踪仍保留）。
        if not self.READ_TEXT_FEEDBACK:
            logger.debug(
                "[%s] read text feedback disabled (MIMIR_FEISHU_READ_TEXT_FEEDBACK=0)",
                self.name,
            )
            return
        chat_id = self._sent_msg_chat.get(str(msg_ids[0])) if msg_ids else None
        if not chat_id:
            return
        _now = time.time()
        if _now - self._last_read_feedback_at.get(chat_id, 0.0) < 300.0:
            return
        self._last_read_feedback_at[chat_id] = _now
        loop = self._main_loop
        if loop is None:
            return

        async def _send_read_feedback() -> None:
            try:
                await self.send(chat_id, "用户读了你的消息")
            except Exception as exc:
                logger.warning("[%s] read feedback send failed: %s", self.name, exc)

        fut = asyncio.run_coroutine_threadsafe(_send_read_feedback(), loop)

        def _log_err(done: asyncio.Future) -> None:
            if done.cancelled():
                return
            exc = done.exception()
            if exc is not None:
                logger.error("[%s] read feedback send error: %s", self.name, exc)

        fut.add_done_callback(_log_err)

    def _lark_noop_bot_p2p_chat_entered_v1(self, _data: Any) -> None:
        """User entered bot DM — ignore for agent purposes."""
        logger.debug("[%s] Ignoring im.chat.access_event.bot_p2p_chat_entered_v1", self.name)

    def _lark_noop_reaction_created_v1(self, _data: Any) -> None:
        """表情回应添加 — T93 (2026-11-18)：观察型事件，agent 无动作。

        未注册时 lark_oapi 每次点赞报 2 条 ``processor not found`` ERROR
        （30 天 journalctl 3596 行，B4 首要噪音源）。注册空处理器即根治。
        """
        logger.debug("[%s] Ignoring im.message.reaction.created_v1", self.name)

    def _lark_noop_reaction_deleted_v1(self, _data: Any) -> None:
        """表情回应取消 — 同 created：注册空处理器只为消除 lark_oapi ERROR 刷屏。"""
        logger.debug("[%s] Ignoring im.message.reaction.deleted_v1", self.name)

    async def _token_refresher(self) -> None:
        """后台任务：每30分钟刷新一次飞书 tenant_access_token，带心跳日志防静默停止。"""
        _heartbeat_interval = 10 * 60  # 每10分钟打一次心跳
        _next_heartbeat = time.time() + _heartbeat_interval
        while self._running:
            try:
                await asyncio.sleep(min(TOKEN_REFRESH_INTERVAL, _heartbeat_interval))
                if not self._running:
                    break
                now = time.time()
                # 心跳：证明 refresher 没死
                refresh_due = (
                    self._last_token_refresh_at == 0.0
                    or (now - self._last_token_refresh_at) >= TOKEN_REFRESH_INTERVAL
                )
                if refresh_due:
                    logger.info("[%s] Token refresher: refreshing tenant_access_token", self.name)
                    await self._refresh_token()
                    _next_heartbeat = now + _heartbeat_interval
                elif now >= _next_heartbeat:
                    logger.debug("[%s] Token refresher: alive (token age=%.0fs)", self.name, now - self._last_token_refresh_at)
                    _next_heartbeat = now + _heartbeat_interval
            except asyncio.CancelledError:
                return
            except Exception as e:
                logger.warning("[%s] Token refresher error: %s", self.name, e)

    def _sync_p2_im_message_receive_v1(self, data: Any) -> None:
        import lark_oapi as lark

        try:
            raw = lark.JSON.marshal(data)
            payload = json.loads(raw) if isinstance(raw, str) else raw
        except Exception:
            logger.exception("[%s] Failed to marshal P2ImMessageReceiveV1", self.name)
            return

        loop = self._main_loop
        if loop is None:
            return

        # STAB-01: Do not block the lark ws worker thread on agent turns.
        # Blocking fut.result() here prevented WS ping/pong during long inference
        # (Gateway #1 / #25). Dispatch on the gateway main loop; log failures async.
        fut = asyncio.run_coroutine_threadsafe(self._async_dispatch_p2(payload), loop)

        def _log_dispatch_error(done: asyncio.Future) -> None:
            if done.cancelled():
                return
            exc = done.exception()
            if exc is not None:
                logger.error("[%s] Inbound dispatch failed: %s", self.name, exc)

        fut.add_done_callback(_log_dispatch_error)

    async def _async_dispatch_p2(self, payload: dict) -> None:
        # 2026-09-27 A: 已读表情 -- 入站最前端 fire-and-forget（零 LLM·毫秒级回执 👀）
        try:
            _ev0 = payload.get("event", {}) if isinstance(payload, dict) else {}
            _msg0 = _ev0.get("message", {}) if isinstance(_ev0, dict) else {}
            _mid0 = str(_msg0.get("message_id") or "") if isinstance(_msg0, dict) else ""
            if _mid0:
                _rt = asyncio.ensure_future(self.react_inbound(_mid0))
                self._reaction_tasks.add(_rt)
                _rt.add_done_callback(self._reaction_tasks.discard)
        except Exception as _rexc:
            logger.debug("[%s] inbound reaction hook error: %s", self.name, _rexc)
        # P0-4: 图片消息在主事件循环中处理──先用 aiohttp 异步下载，避免阻塞
        pre_downloaded = None
        ev = payload.get("event", {}) if isinstance(payload, dict) else {}
        msg = ev.get("message", {}) if isinstance(ev, dict) else {}
        if isinstance(msg, dict) and str(msg.get("message_type", "")).strip().lower() == "image":
            content_dict = _parse_message_content(msg.get("content"))
            image_key = content_dict.get("image_key", "")
            if image_key:
                pre_downloaded = await _feishu_download_image_async(
                    self, image_key, message_id=str(msg.get("message_id", ""))
                )
                if not pre_downloaded:
                    # 下载失败时传空字符串，让 _event_dict_to_message_event 用 fallback text
                    pre_downloaded = ""

        event = _event_dict_to_message_event(self, payload, pre_downloaded_path=pre_downloaded)
        if event is None:
            return
        # 发送 typing 指示器
        chat_id = str(payload.get("event", {}).get("message", {}).get("chat_id", "") or 
                      payload.get("event", {}).get("chat_id", ""))
        if chat_id:
            try:
                await self.send_typing(chat_id)
            except Exception:
                pass  # typing 失败不影响消息处理
        await self.handle_message(event)

    async def _close_http(self) -> None:
        if self._session:
            await self._session.close()
            self._session = None
        with self._token_lock:
            self._tenant_token = None

    def _request_ws_thread_exit(self) -> None:
        """E1: 请求 WS 线程**自愿退出**（治「永不自退 ⇒ 每次停机等满超时」）。

        根因（2026-09-16 盘上实证）：``_blocking_lark_ws_main`` 里 ``cli.start()`` 在该
        线程自己的 ``ws_loop`` 上 ``run_until_complete`` 阻塞不返回，而 ``_ws_shutdown``
        只在进入前检查一次 ⇒ 仅靠 ``join(timeout)`` 等的是一个**永不自退**的线程：
        实测旧进程每次停机都等满 5s 并打 ``WS thread did not exit within 5s timeout``
        （2026-09-15 与 09-16 12:22:32 journalctl 两次实证）。停掉该线程自己的 loop，
        是让 ``start()`` 返回的唯一入口。
        """
        ws_loop = self._ws_loop
        if ws_loop is None:
            return
        try:
            ws_loop.call_soon_threadsafe(ws_loop.stop)
        except RuntimeError:
            pass  # loop 已关闭 / 从未启动：无需退出

    async def disconnect(self) -> None:
        self._running = False
        self._ws_shutdown.set()  # P0-3: 通知 WS 线程退出
        if self._ws_task:
            self._ws_task.cancel()
            try:
                await self._ws_task
            except asyncio.CancelledError:
                pass
            self._ws_task = None
        # P0-3 + E1 (2026-09-16): 等待底层 OS 线程实际退出，防线程泄漏累积。
        # 两处修正（四方 2026-09-16 认可的「两全法」）：
        #   ① 先请线程**自愿退出**（_request_ws_thread_exit）——否则等的是一个
        #      ``cli.start()`` 里 run_until_complete 阻塞不返回的线程，100% 等满超时；
        #   ② join **移出事件循环**（to_thread）——同步 join 会把 gateway 事件循环
        #      钉死整段超时（旧码停机**恒等满 5s**：实测 12:22=5.05s / 13:15=5.02s，各带一条 WARNING；「17s」系早前口头误报，已按三臂对照更正）。
        ws_thread = self._ws_thread
        if ws_thread is not None and ws_thread.is_alive():
            self._request_ws_thread_exit()
            await asyncio.to_thread(ws_thread.join, 5)
            if ws_thread.is_alive():
                logger.warning("[%s] WS thread did not exit within 5s timeout", self.name)
        self._ws_thread = None
        self._ws_loop = None
        if self._token_task:
            self._token_task.cancel()
            try:
                await self._token_task
            except asyncio.CancelledError:
                pass
            self._token_task = None
        await self._close_http()
        self._mark_disconnected()
        logger.info("[%s] Disconnected", self.name)

    async def _refresh_token(self) -> None:
        if not self._session:
            return
        url = f"{self._origin()}/open-apis/auth/v3/tenant_access_token/internal"
        try:
            async with self._session.post(
                url,
                json={"app_id": self._app_id, "app_secret": self._app_secret},
                timeout=aiohttp.ClientTimeout(total=15),
            ) as resp:
                if resp.status != 200:
                    logger.error("[%s] Token HTTP %s", self.name, resp.status)
                    return
                result = await resp.json()
                if result.get("code") == 0:
                    with self._token_lock:
                        self._tenant_token = result.get("tenant_access_token")
                        api_expire = result.get("expire", 0)
                        self._token_expires_at = time.time() + (api_expire if api_expire > 0 else TOKEN_EXPIRE_FALLBACK)
                        self._last_token_refresh_at = time.time()
                else:
                    logger.error("[%s] Token error: %s", self.name, result)
        except TimeoutError:
            logger.error("[%s] Token refresh timeout", self.name)
        except Exception as e:
            logger.error("[%s] Token refresh failed: %s", self.name, e)


    # ── 2026-09-27 A/B: 已读表情 + 工作状态播报（零 LLM·纯代码 hook） ──
    _TOKEN_ERR_CODES = frozenset({99991663, 99991664, 99991665, 99991661})
    # 2026-09-27 实测: emoji_type 取官方 135 项白名单; "EYES" 不在其中(231001 reaction type is invalid)
    # => 已读回执用 GLANCE(瞄一眼), 完工用 DONE; 可用环境变量改, 不必改码
    # 2026-09-27: 旧文本回执「用户读了你的消息」默认关闭 —— GLANCE 表情已在同一时刻
    # 提供 read 反馈（机器可读、不刷屏）。置 MIMIR_FEISHU_READ_TEXT_FEEDBACK=1 可恢复。
    READ_TEXT_FEEDBACK = (os.getenv("MIMIR_FEISHU_READ_TEXT_FEEDBACK") or "0").strip().lower() in {
        "1",
        "true",
        "yes",
        "on",
    }
    # 2026-10-07 琬弦代用户裁定①: 支持**显式关停**（off/0/none/disable/-）；空串仍回退默认。
    # 理由：每消息一条 GLANCE 噪声；已读语义已由 read-receipt 承担。
    _REACTION_OFF = {"0", "off", "no", "none", "false", "disable", "disabled", "-"}
    _raw_read = (os.getenv("MIMIR_FEISHU_REACTION_READ") or "GLANCE").strip()
    REACTION_READ = "" if _raw_read.lower() in _REACTION_OFF else (_raw_read or "GLANCE")
    _raw_done = (os.getenv("MIMIR_FEISHU_REACTION_DONE") or "DONE").strip()
    REACTION_DONE = "" if _raw_done.lower() in _REACTION_OFF else (_raw_done or "DONE")

    async def _reaction_http(
        self,
        message_id: str,
        emoji_type: str = "GLANCE",
        *,
        reaction_id: str | None = None,
    ) -> str | None:
        """给消息加/删 emoji reaction。返回 reaction_id（删除=空串）；失败返回 None 且只记日志。

        参考: POST|DELETE /open-apis/im/v1/messages/{message_id}/reactions
        """
        if not message_id or not self._session:
            return None
        url_base = "{0}/open-apis/im/v1/messages/{1}/reactions".format(self._origin(), message_id)
        for attempt in (0, 1):
            url = url_base + "/" + reaction_id if reaction_id else url_base
            try:
                timeout = aiohttp.ClientTimeout(total=8)
                if reaction_id:
                    ctx = self._session.delete(url, headers=self._headers(), timeout=timeout)
                else:
                    ctx = self._session.post(
                        url, headers=self._headers(),
                        json={"reaction_type": {"emoji_type": emoji_type}},
                        timeout=timeout,
                    )
                async with ctx as resp:
                    status = resp.status
                    try:
                        body = await resp.json(content_type=None)
                    except Exception:
                        body = {}
            except Exception as exc:
                logger.warning("[%s] reaction %s %s failed: %s", self.name, emoji_type,
                               "delete" if reaction_id else "add", exc)
                return None
            code = body.get("code") if isinstance(body, dict) else None
            if code == 0:
                data = body.get("data") or {}
                logger.info("[%s] reaction %s %s on %s ok", self.name,
                            "deleted" if reaction_id else "added", emoji_type, message_id)
                return str(data.get("reaction_id") or "")
            if attempt == 0 and code in self._TOKEN_ERR_CODES:
                logger.info("[%s] reaction token expired (code=%s); refresh+retry", self.name, code)
                try:
                    await self._refresh_token()
                except Exception:
                    return None
                continue
            logger.warning("[%s] reaction %s rejected: HTTP %s code=%s", self.name, emoji_type, status, code)
            return None
        return None

    async def react_inbound(self, message_id: str) -> None:
        """收到消息立即打 👀（零 LLM·毫秒级）——失败只记日志，绝不阻断入站。"""
        if not message_id or not self.REACTION_READ:
            if message_id and not self.REACTION_READ:
                logger.debug("[%s] reaction read disabled (MIMIR_FEISHU_REACTION_READ)", self.name)
            return
        rid = await self._reaction_http(str(message_id), self.REACTION_READ)
        if rid:
            self._msg_reactions[str(message_id)] = {self.REACTION_READ: rid}

    async def on_processing_start(self, event: MessageEvent) -> None:
        """开工播报（🔧）：消息真正开始处理时才发（排队期间不发 = 不撒谎）。"""
        try:
            from gateway.work_status import get_broadcaster
            b = get_broadcaster()
            if not b.enabled_for(Platform.FEISHU):
                return
            src = getattr(event, "source", None)
            if src is None or not getattr(src, "chat_id", ""):
                return
            await b.start(self, src.chat_id, getattr(src, "thread_id", None), getattr(event, "text", ""))
        except Exception as exc:
            logger.debug("[%s] work-status start hook error: %s", self.name, exc)

    async def on_processing_complete(self, event: MessageEvent, outcome: Any = None) -> None:
        """完工表情（✅ 替 👀）+ 完工播报（✅/⚠️）。"""
        try:
            src = getattr(event, "source", None)
            mid = str(getattr(event, "message_id", "") or "")
            if mid:
                if self.REACTION_READ:
                    rid = (self._msg_reactions.get(mid) or {}).get(self.REACTION_READ)
                    if rid:
                        await self._reaction_http(mid, self.REACTION_READ, reaction_id=rid)
                        self._msg_reactions.pop(mid, None)
                if self.REACTION_DONE:
                    await self._reaction_http(mid, self.REACTION_DONE)
            from gateway.work_status import get_broadcaster
            b = get_broadcaster()
            if b.enabled_for(Platform.FEISHU) and src is not None and getattr(src, "chat_id", ""):
                await b.finish(self, src.chat_id, getattr(src, "thread_id", None), outcome=outcome)
        except Exception as exc:
            logger.debug("[%s] work-status complete hook error: %s", self.name, exc)

    async def send_typing(self, chat_id: str, metadata=None) -> None:
        """飞书 typing 指示器"""
        if not self._session:
            return
        with self._token_lock:
            token = self._tenant_token
        if not token:
            return
        try:
            url = f"{self._origin()}/open-apis/im/v1/typing"
            async with self._session.post(
                url,
                headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
                json={"chat_id": chat_id, "status": "Begin"},
                timeout=aiohttp.ClientTimeout(total=5),
            ) as r:
                if r.status not in (200, 204):
                    logger.debug("[feishu] typing indicator returned HTTP %s", r.status)
        except Exception:
            pass

    async def send(
        self,
        chat_id: str,
        content: str,
        reply_to: str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> SendResult:
        metadata = metadata or {}
        # 3a 回放沙箱闸（fail-closed）：replay 模式下短路——只记意图不发送
        try:
            from gateway.replay_sandbox import guard_outbound as _rs_guard_outbound
            _rs_ob = _rs_guard_outbound("feishu", content, chat_id=chat_id, reply_to=reply_to)
            if _rs_ob.get("short_circuited"):
                return SendResult(success=True, message_id="replay-short-circuited",
                                  raw_response=_rs_ob)
        except ImportError:
            pass
        # 2026-09-27 B: 出站文本作为「完工：结果一句」素材（状态播报自身自动过滤）
        try:
            from gateway.work_status import get_broadcaster as _get_ws
            _get_ws().record_reply(chat_id, content)
        except Exception:
            pass
        if not self._session:
            return SendResult(success=False, error="Not connected")
        # 双保险：token 过期 OR 上次刷新超过阈值 → 强制刷新
        token_expired = not _tenant_token_valid(self)
        token_stale = (
            self._last_token_refresh_at > 0.0
            and (time.time() - self._last_token_refresh_at) > TOKEN_STALE_THRESHOLD
        )
        if token_expired or token_stale:
            if token_stale:
                logger.warning(
                    "[%s] Token stale (last refresh %.0fs ago), emergency refresh",
                    self.name, time.time() - self._last_token_refresh_at,
                )
            await self._refresh_token()
        with self._token_lock:
            has_token = bool(self._tenant_token)
        if not has_token:
            return SendResult(success=False, error="No tenant token")

        url = f"{self._origin()}/open-apis/im/v1/messages"
        rid_type = metadata.get("feishu_receive_id_type") or _feishu_receive_id_type(chat_id)

        # ── HTML → Feishu Card 检测 ──────────────────────────────
        # 当 USE_HTML_OUTPUT=True 且消息包含 MIMIR:HTML_OUTPUT 标记时，
        # 将 HTML 转换为飞书 interactive 卡片；转换失败自动回退纯文本。
        msg_type = "text"
        msg_content = content
        is_html_card = False
        if USE_HTML_OUTPUT and "<!-- MIMIR:HTML_OUTPUT" in content:
            result = convert_or_fallback(content)
            if result["mode"] == "card":
                payload = result["payload"]
                msg_type = payload.get("msg_type", "interactive")
                msg_content = payload.get("content", "")
                is_html_card = True
                logger.info(
                    "[%s] HTML→Card conversion succeeded, sending as interactive",
                    self.name,
                )
            else:
                # 回退到纯文本
                msg_content = result.get("payload", content)
                logger.info(
                    "[%s] HTML→Card fallback: %s",
                    self.name,
                    result.get("fallback_reason", "unknown"),
                )
        elif (
            USE_MD_CARD
            and isinstance(content, str)
            and "<!-- MIMIR:PLAIN" not in content
            and len(content) >= CARD_MIN_CHARS
            and not metadata.get("_no_card")  # 2026-10-11: 卡片被拒后的纯文本重发，防递归
        ):
            # 2026-10-11 用户令：主 chat 回复默认卡片化。
            # 三道闸：① 长度闸（<CARD_MIN_CHARS 不包卡，防形式主义）
            #         ② 逃生舱（正文含 MIMIR:PLAIN 强制纯文本）
            #         ③ 失败回退（convert_md_or_fallback 任何异常 ⇒ 纯文本）
            _md_res = convert_md_or_fallback(content)
            if _md_res["mode"] == "card":
                msg_content = _md_res["content_json"]
                msg_type = "interactive"
                is_html_card = True
                logger.info(
                    "[%s] MD→Card conversion succeeded (%d chars)",
                    self.name, len(content),
                )
            else:
                logger.info(
                    "[%s] MD→Card fallback: %s",
                    self.name,
                    _md_res.get("fallback_reason", "unknown"),
                )
        # ─────────────────────────────────────────────────────────

        # ── Pre-Send Verify Gate (2026-07-29 4-agent discussion) ──
        # Block any "done"/"written"/"landed" claim unless
        # the claimed files actually exist on disk with size > 0.
        _CLAIM_KW = ("已完成", "已写入", "已落地", "三块基线", "全部落盘")
        if any(kw in content for kw in _CLAIM_KW):
            import os as _os, pathlib as _pl, json as _json
            session_log = _pl.Path("~/.mimiraether/data/raw_session_logs.jsonl").expanduser()
            recent_paths = set()
            if session_log.exists():
                for line in session_log.read_text().rstrip().split("\n")[-10:]:
                    try:
                        rec = _json.loads(line)
                        if rec.get("tool") == "write_file" and rec.get("status") == "success":
                            path = rec.get("path") or rec.get("file") or ""
                            if path:
                                recent_paths.add(_pl.Path(path).expanduser())
                    except Exception:
                        pass
            if recent_paths:
                missing = [str(p) for p in recent_paths if not p.exists() or p.stat().st_size == 0]
                if missing:
                    raise RuntimeError(
                        f"Pre-send verify BLOCKED: {len(missing)} file(s) in recent "
                        f"write_file claims not on disk or empty: {missing[:3]}"
                    )
        # ─────────────────────────────────────────────────────────

        body: dict[str, Any] = {
            "receive_id": chat_id,
            "msg_type": msg_type,
            "content": msg_content if is_html_card else json.dumps({"text": msg_content}),
        }
        if reply_to:
            body["reply_to_message_id"] = reply_to
        if metadata.get("thread_id"):
            body["thread_id"] = metadata["thread_id"]

        try:
            async with self._session.post(
                url,
                json=body,
                params={"receive_id_type": rid_type},
                headers=self._headers(),
                timeout=aiohttp.ClientTimeout(total=30),
            ) as resp:
                # HTTP 层先行分类（体检段2修复·2026-09-21）：网关 502/504 等返回 HTML 时
                # resp.json() 会抛 ContentTypeError 落入笼统 Exception——先查状态码，
                # 非 2xx 直接结构化返回（retryable 按 5xx/429 区分），错误不再混类。
                if resp.status != 200:
                    body_snippet = (await resp.text())[:200]
                    logger.warning(
                        "[%s] send HTTP %s chat_id=%s… body=%s",
                        self.name, resp.status, (chat_id or "")[:24], body_snippet,
                    )
                    # 2026-10-11 用户令：卡片被拒 => 回退纯文本重发（防静默丢消息）
                    if is_html_card and isinstance(content, str):
                        logger.warning("[%s] card rejected (HTTP %s) -> retry as plain text", self.name, resp.status)
                        _m2 = dict(metadata); _m2["_no_card"] = True
                        return await self.send(chat_id, content, reply_to=reply_to, metadata=_m2)
                    return SendResult(
                        success=False,
                        error=f"HTTP {resp.status}: {body_snippet}",
                        retryable=(resp.status >= 500 or resp.status == 429),
                    )
                result = await resp.json()
                if result.get("code") != 0:
                    logger.warning(
                        "[%s] send failed receive_id_type=%s chat_id=%s… api=%s",
                        self.name,
                        rid_type,
                        (chat_id or "")[:24],
                        result,
                    )
                    # 2026-10-11 用户令：卡片被拒 => 回退纯文本重发（防静默丢消息）
                    if is_html_card and isinstance(content, str):
                        logger.warning("[%s] card rejected (api code=%s) -> retry as plain text", self.name, result.get("code"))
                        _m2 = dict(metadata); _m2["_no_card"] = True
                        return await self.send(chat_id, content, reply_to=reply_to, metadata=_m2)
                    return SendResult(success=False, error=str(result))
                mid = result.get("data", {}).get("message_id")
                # 2026-08-25 fix-card change4: map message_id -> chat_id for read feedback
                if mid:
                    self._sent_msg_chat[str(mid)] = chat_id
                logger.info(
                    "[%s] send success message_id=%s chat_id=%s…",
                    self.name,
                    str(mid)[:24] if mid else "?",
                    (chat_id or "")[:24],
                )
                # Q6（2026-09-24 · Hermes 代改·四方共识）：outbound 投递对账——投给谁什么，事后可反查
                try:
                    import hashlib as _hl, json as _js, os as _os, time as _tm, re as _re
                    _txt = content if isinstance(content, str) else str(content)
                    _t = _re.search(r"[A-Za-z0-9_-]{6,}", _txt or "")
                    with open(_os.path.expanduser("~/.mimiraether/data/delivery_ledger.jsonl"), "a", encoding="utf-8") as _f:
                        _f.write(_js.dumps({
                            "ts": _tm.time(), "channel": "feishu", "target": (chat_id or "")[:48],
                            "sha1_12": _hl.sha1(_txt.encode()).hexdigest()[:12],
                            "head80": _txt[:80], "ticket": _t.group(0) if _t else None,
                            "message_id": str(mid) if mid else None,
                        }, ensure_ascii=False) + chr(10))
                except Exception:
                    pass  # Q6 判据：写台账失败不得阻断投递
                return SendResult(success=True, message_id=str(mid) if mid else None, raw_response=result)
        except TimeoutError:
            logger.error(
                "[%s] send timeout (30s) receive_id_type=%s chat_id=%s…",
                self.name,
                rid_type,
                (chat_id or "")[:24],
            )
            return SendResult(success=False, error="send timeout", retryable=True)
        except Exception as e:
            return SendResult(success=False, error=str(e), retryable=True)

    async def send_file(
        self,
        chat_id: str,
        file_path: str,
        file_name: str | None = None,
        reply_to: str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> SendResult:
        """Upload and send a file to a Feishu chat.

        Two-step flow:
          1. POST /open-apis/im/v1/files (multipart upload) → file_key
          2. POST /open-apis/im/v1/messages (msg_type=file) → deliver

        Args:
            chat_id: Target chat ID.
            file_path: Absolute path to the file on disk.
            file_name: Display name in chat (default: basename of file_path).
            reply_to: Optional message ID to reply to.
            metadata: Optional dict (supports feishu_receive_id_type override).

        Returns:
            SendResult with success status and message_id.
        """
        if not self._session:
            return SendResult(success=False, error="Not connected")
        token_expired = not _tenant_token_valid(self)
        token_stale = (
            self._last_token_refresh_at > 0.0
            and (time.time() - self._last_token_refresh_at) > TOKEN_STALE_THRESHOLD
        )
        if token_expired or token_stale:
            await self._refresh_token()
        with self._token_lock:
            token = self._tenant_token
        if not token:
            return SendResult(success=False, error="No tenant token")

        display_name = file_name or os.path.basename(file_path)

        # ── Step 1: upload file ─────────────────────────────────
        upload_url = f"{self._origin()}/open-apis/im/v1/files"
        try:
            with open(file_path, "rb") as fh:
                file_data = fh.read()
        except FileNotFoundError:
            return SendResult(success=False, error=f"File not found: {file_path}")
        except OSError as e:
            return SendResult(success=False, error=str(e))

        from aiohttp import FormData
        form = FormData()
        form.add_field("file_type", "stream")
        form.add_field("file_name", display_name)
        form.add_field("file", file_data, filename=display_name, content_type="application/octet-stream")

        try:
            async with self._session.post(
                upload_url,
                data=form,
                headers={"Authorization": f"Bearer {token}"},
                timeout=aiohttp.ClientTimeout(total=60),
            ) as resp:
                upload_result = await resp.json()
                if upload_result.get("code") != 0:
                    logger.warning(
                        "[%s] file upload failed: %s",
                        self.name, upload_result,
                    )
                    return SendResult(
                        success=False,
                        error=f"Upload failed: {upload_result.get('msg', 'unknown')}",
                    )
                file_key = upload_result.get("data", {}).get("file_key")
                if not file_key:
                    return SendResult(success=False, error="No file_key in upload response")
        except TimeoutError:
            return SendResult(success=False, error="Upload timeout", retryable=True)
        except Exception as e:
            return SendResult(success=False, error=str(e), retryable=True)

        logger.info(
            "[%s] file uploaded file_key=%s name=%s size=%d",
            self.name, file_key, display_name, len(file_data),
        )

        # ── Step 2: send file message ───────────────────────────
        msg_url = f"{self._origin()}/open-apis/im/v1/messages"
        rid_type = metadata.get("feishu_receive_id_type") or _feishu_receive_id_type(chat_id) if metadata else _feishu_receive_id_type(chat_id)

        body: dict[str, Any] = {
            "receive_id": chat_id,
            "msg_type": "file",
            "content": json.dumps({"file_key": file_key}),
        }
        if reply_to:
            body["reply_to_message_id"] = reply_to
        if metadata and metadata.get("thread_id"):
            body["thread_id"] = metadata["thread_id"]

        try:
            async with self._session.post(
                msg_url,
                json=body,
                params={"receive_id_type": rid_type},
                headers=self._headers(),
                timeout=aiohttp.ClientTimeout(total=30),
            ) as resp:
                result = await resp.json()
                if result.get("code") != 0:
                    logger.warning(
                        "[%s] send file message failed: %s",
                        self.name, result,
                    )
                    return SendResult(success=False, error=str(result))
                mid = result.get("data", {}).get("message_id")
                logger.info(
                    "[%s] file sent message_id=%s file_key=%s",
                    self.name, str(mid)[:24] if mid else "?", file_key,
                )
                return SendResult(success=True, message_id=str(mid) if mid else None, raw_response=result)
        except TimeoutError:
            return SendResult(success=False, error="Send file message timeout", retryable=True)
        except Exception as e:
            return SendResult(success=False, error=str(e), retryable=True)

    async def get_chat_info(self, chat_id: str) -> dict[str, Any]:
        return {"name": chat_id, "type": "group"}

    # --- Optional HTTP webhook path (not used by long connection) ---

    async def handle_webhook(self, payload: dict[str, Any], headers: dict | None = None) -> None:
        if self._verification_token and payload.get("challenge"):
            return
        if payload.get("header", {}).get("event_type") != "im.message.receive_v1":
            return
        event = _event_dict_to_message_event(self, payload)
        if event:
            # 发送 typing 指示器
            chat_id = str(payload.get("event", {}).get("message", {}).get("chat_id", "") or 
                          payload.get("event", {}).get("chat_id", ""))
            if chat_id:
                try:
                    await self.send_typing(chat_id)
                except Exception:
                    pass
            await self.handle_message(event)

    def verify_webhook(self, payload: bytes, signature: str | None = None) -> bool:
        if not self._encrypt_key:
            return True
        if not signature:
            return False
        expected = hmac.new(
            self._encrypt_key.encode(),
            payload,
            hashlib.sha256,
        ).hexdigest()
        return hmac.compare_digest(expected, signature)
