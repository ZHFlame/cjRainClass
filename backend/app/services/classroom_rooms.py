from __future__ import annotations

import asyncio
import json
import logging
import re
import ssl
import time
import uuid
from collections import OrderedDict
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from urllib.parse import quote, urlencode, urlparse

import truststore
from websockets.asyncio.client import connect

from app.config import Settings
from app.services.classroom import fetch_presentation
from app.services.classroom_trace import get_trace
from app.services.yuketang.classroom import (
    PROBLEM_TYPE_LABELS,
    as_timestamp_ms,
    normalize_timeline,
    sanitize_problem,
)

log = logging.getLogger("rainclass.classroom_room")

_WS_TLS = truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)


@dataclass(frozen=True, slots=True)
class RoomCredentials:
    account_id: int
    user_id: int
    lesson_id: str
    classroom_id: str
    course_name: str
    classroom_name: str
    ykt_uid: str
    bearer_token: str
    lesson_token: str
    source: int = 21

    @property
    def key(self) -> tuple[int, str]:
        return (self.account_id, self.lesson_id)


def _now_ms() -> int:
    return int(time.time() * 1000)


def _int_or_none(value: Any) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _merge_option_positions(target: dict[str, Any], source: dict[str, Any]) -> None:
    """把课件里的选项坐标合并到 WS 推送的题目数据里。

    老师发布题目时，WS 消息里的 options 通常没有 shape 坐标；必须从已经
    加载的课件页补上，前端才能按视觉位置排列选项。
    """
    source_options = {
        str(option.get("key")): option
        for option in source.get("options") or []
        if isinstance(option, dict)
    }
    for option in target.get("options") or []:
        if not isinstance(option, dict):
            continue
        origin = source_options.get(str(option.get("key")))
        if not origin:
            continue
        for field in ("left", "top", "width", "height"):
            if field in origin and field not in option:
                option[field] = origin[field]


class ClassroomRoom:
    def __init__(self, manager: ClassroomManager, credentials: RoomCredentials):
        self.manager = manager
        self.credentials = credentials
        self.instance_id = uuid.uuid4().hex
        self.status = "connecting"
        self.error = ""
        self.lesson_finished = False
        self._presentation: dict[str, Any] = {
            "title": "",
            "width": 1280,
            "height": 720,
            "slides": [],
        }
        self._presentation_id = ""
        self._presentation_revision = 0
        # 老师可能在一节课里打开多个课件；保留所有已见课件的幻灯片，
        # 便于学生分别查看和下载，而不是只能看到当前正在播放的那一个。
        self._presentations: OrderedDict[str, dict[str, Any]] = OrderedDict()
        self._presentation_order: list[str] = []
        self._presentation_revisions: dict[str, int] = {}
        self._presentation_slide_index: dict[str, int] = {}
        self._slides: list[dict[str, Any]] = []
        self._slide_index = 0
        self._timeline: list[dict[str, Any]] = []
        self._initialized = False
        self._notified_problems: set[str] = set()
        self._notify_tasks: set[asyncio.Task[None]] = set()
        self._unlocked: dict[str, dict[str, Any]] = {}
        self._active_problem: dict[str, Any] | None = None
        self._submitted: dict[str, dict[str, Any]] = {}
        self._version = 0
        self._subscribers: set[asyncio.Queue[dict[str, Any]]] = set()
        self._task: asyncio.Task[None] | None = None
        self._closed = False
        self._last_access = time.monotonic()
        self._ws: Any = None
        self.trace = get_trace(manager.settings, credentials.account_id, credentials.lesson_id)

    # ---------- lifecycle ----------

    def start(self) -> None:
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(
                self._run(), name=f"classroom-{self.credentials.lesson_id}"
            )

    async def stop(self) -> None:
        self._closed = True
        for task in list(self._notify_tasks):
            task.cancel()
        self._notify_tasks.clear()
        if self._ws is not None:
            try:
                await self._ws.close()
            except Exception:  # noqa: BLE001
                pass
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except (asyncio.CancelledError, Exception):  # noqa: BLE001
                pass
            self._task = None
        self._bump()

    async def restart(
        self, credentials: RoomCredentials, *, reset_presentation: bool = False
    ) -> None:
        self.credentials = credentials
        self._closed = False
        self.status = "connecting"
        self.error = ""
        if reset_presentation:
            self._presentation_id = ""
            self._presentation_revision = 0
            self._presentation = {
                "title": "",
                "width": 1280,
                "height": 720,
                "slides": [],
            }
            self._presentations.clear()
            self._presentation_order.clear()
            self._presentation_revisions.clear()
            self._presentation_slide_index.clear()
            self._slides = []
            self._slide_index = 0
            self._active_problem = None
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except (asyncio.CancelledError, Exception):  # noqa: BLE001
                pass
        self._task = None
        self.start()

    def touch(self) -> None:
        self._last_access = time.monotonic()

    @property
    def idle_seconds(self) -> float:
        return time.monotonic() - self._last_access

    # ---------- websocket ----------

    def _ws_url(self) -> str:
        if self.manager.settings.upstream_ws_url:
            return self.manager.settings.upstream_ws_url
        parsed = urlparse(self.manager.settings.upstream_base_url)
        scheme = "wss" if parsed.scheme == "https" else "ws"
        return f"{scheme}://{parsed.netloc}/wsapp/"

    async def _run(self) -> None:
        backoff = 1.0
        first = True
        while not self._closed and not self.lesson_finished:
            self.status = "connecting" if first else "reconnecting"
            first = False
            self._bump()
            try:
                ssl_context = _WS_TLS if self._ws_url().startswith("wss://") else None
                async with connect(
                    self._ws_url(),
                    ssl=ssl_context,
                    proxy=True if self.manager.settings.classroom_ws_proxy else None,
                    user_agent_header="Android",
                    open_timeout=15,
                    ping_interval=20,
                    ping_timeout=20,
                    close_timeout=8,
                    max_size=8 * 1024 * 1024,
                ) as ws:
                    self._ws = ws
                    if self.trace:
                        self._trace_handshake(ws)
                    hello = {
                        "op": "hello",
                        "userid": self.credentials.ykt_uid,
                        "role": "student",
                        "auth": self.credentials.lesson_token,
                        "lessonid": self.credentials.lesson_id,
                    }
                    if self.trace:
                        self.trace.ws("open", {"url": self._ws_url()})
                        self.trace.ws("send", hello)
                    await ws.send(json.dumps(hello, ensure_ascii=False))
                    self.status = "live"
                    self.error = ""
                    self._bump()
                    backoff = 1.0
                    try:
                        async for raw in ws:
                            if self.trace:
                                self.trace.ws("recv", raw)
                            await self._handle_message(raw)
                            if self.lesson_finished or self._closed:
                                break
                    finally:
                        if self.trace:
                            try:
                                close_code = ws.close_code
                                close_reason = ws.close_reason or ""
                            except Exception:  # noqa: BLE001
                                close_code = None
                                close_reason = ""
                            self.trace.ws(
                                "close",
                                {"code": close_code, "reason": close_reason},
                            )
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001
                if self.trace:
                    self.trace.ws(
                        "error",
                        {"stage": "connect_or_receive", "message": str(exc)},
                    )
                self.status = "reconnecting"
                self.error = f"课堂连接中断：{exc}"
                log.warning("课堂 WS 断开 lesson=%s: %s", self.credentials.lesson_id, exc)
                self._bump()
            finally:
                self._ws = None
            if self._closed or self.lesson_finished:
                break
            await asyncio.sleep(backoff)
            backoff = min(30.0, backoff * 2)

    def _trace_handshake(self, ws: Any) -> None:
        if not self.trace:
            return
        try:
            request = getattr(ws, "request", None)
            response = getattr(ws, "response", None)
            request_headers = getattr(request, "headers", None)
            response_headers = getattr(response, "headers", None)
            self.trace.ws(
                "handshake",
                {
                    "path": getattr(request, "path", None),
                    "request_headers": dict(request_headers) if request_headers else {},
                    "status": getattr(response, "status_code", None),
                    "response_headers": dict(response_headers) if response_headers else {},
                    "subprotocol": getattr(ws, "subprotocol", None),
                    "remote_address": getattr(ws, "remote_address", None),
                },
            )
        except Exception:  # noqa: BLE001
            self.trace.note("ws_handshake_trace_error", "无法记录 WS 握手")

    async def _handle_message(self, raw: str | bytes) -> None:
        try:
            data = json.loads(raw)
        except (TypeError, ValueError):
            return
        if not isinstance(data, dict):
            return
        op = data.get("op")
        if not op:
            return
        if op == "hello":
            await self._handle_hello(data)
        elif op == "unlockproblem":
            self._handle_unlock(data)
        elif op == "extendtime":
            self._handle_extend(data)
        elif op == "showpresentation":
            await self._handle_show_presentation(data)
        elif op in ("slide", "slidenav"):
            self._handle_slide(data, op)
        elif op == "showfinished":
            self._append_timeline_event(data.get("event"))
            self._bump()
        elif op == "lessonfinished":
            self._append_timeline_event(data.get("event"))
            self.lesson_finished = True
            self.status = "ended"
            self._bump()
        elif op in ("callpaused", "locationcheckinext", "locationcheckinend"):
            self._append_timeline_event(data.get("event"))
            self._bump()

    async def _handle_hello(self, data: dict[str, Any]) -> None:
        if data.get("message") == "lesson finished":
            self.lesson_finished = True
            self.status = "ended"
            self._bump()
            return

        timeline = normalize_timeline(data.get("timeline"))
        target_presentation = data.get("presentation")
        target_slide = data.get("slideindex")
        for event in reversed(timeline):
            if event.get("type") == "slide" and event.get("pres"):
                target_presentation = event.get("pres")
                target_slide = event.get("si")
                break
        for event in timeline:
            if event.get("pres"):
                self._remember_presentation(str(event["pres"]))
        if target_presentation:
            await self._load_presentation(str(target_presentation))
        for event in timeline:
            if event.get("type") == "problem" and event.get("prob"):
                self._unlock_problem(
                    str(event["prob"]),
                    limit=event.get("limit"),
                    dt=event.get("dt"),
                )
        self._merge_timeline(timeline)
        if target_slide is not None:
            self._set_slide(target_slide)
        self.status = "live"
        self.error = ""
        # 首次 hello 里的历史题不触发“新题”通知，避免进课堂时被旧题刷屏。
        self._initialized = True
        self._notified_problems.update(self._unlocked)
        self._bump()

    def _handle_unlock(self, data: dict[str, Any]) -> None:
        problem = data.get("problem")
        if not isinstance(problem, dict):
            return
        raw_problem = (
            problem.get("problem")
            if isinstance(problem.get("problem"), dict)
            else problem
        )
        problem_id = (
            problem.get("prob")
            or problem.get("sid")
            or problem.get("problemId")
            or raw_problem.get("prob")
            or raw_problem.get("sid")
            or raw_problem.get("problemId")
        )
        if problem_id is None:
            return
        problem_data = sanitize_problem({**raw_problem, "problemId": str(problem_id)})
        if problem_data and not (
            problem_data.get("body")
            or problem_data.get("options")
            or problem_data.get("blanks")
        ):
            problem_data = None
        self._unlock_problem(
            str(problem_id),
            limit=problem.get("limit") or raw_problem.get("limit"),
            dt=problem.get("dt") or raw_problem.get("dt"),
            problem_data=problem_data,
        )
        if self._initialized and str(problem_id) not in self._notified_problems:
            self._notified_problems.add(str(problem_id))
            self._schedule_problem_notification(str(problem_id))
        self._merge_timeline(
            [
                {
                    "type": "problem",
                    "title": "题目发布",
                    "dt": as_timestamp_ms(problem.get("dt")),
                    "si": self._slide_index or None,
                    "limit": problem.get("limit"),
                    "prob": str(problem_id),
                    "pres": self._presentation_id or None,
                }
            ]
        )
        self._bump()

    def _handle_extend(self, data: dict[str, Any]) -> None:
        problem = data.get("problem")
        if not isinstance(problem, dict):
            return
        problem_id = problem.get("prob") or problem.get("sid")
        try:
            extend = int(problem.get("extend") or 0)
        except (TypeError, ValueError):
            return
        if extend <= 0:
            return
        meta = self._unlocked.get(str(problem_id)) if problem_id is not None else None
        if meta is None and self._active_problem is not None:
            meta = self._unlocked.get(str(self._active_problem.get("problemId")))
        if meta and meta.get("deadline_ms") is not None:
            meta["deadline_ms"] = int(meta["deadline_ms"]) + extend * 1000
            meta["extended_seconds"] = int(meta.get("extended_seconds") or 0) + extend
            if (
                self._active_problem
                and self._active_problem.get("problemId") == meta.get("problemId")
            ):
                self._active_problem = self._build_active_problem(meta)
        self._bump()

    async def _handle_show_presentation(self, data: dict[str, Any]) -> None:
        presentation_id = data.get("presentation")
        if presentation_id:
            self._remember_presentation(str(presentation_id))
            await self._load_presentation(str(presentation_id))
        timeline = normalize_timeline(data.get("timeline"))
        for event in timeline:
            if event.get("type") == "problem" and event.get("prob"):
                self._unlock_problem(
                    str(event["prob"]),
                    limit=event.get("limit"),
                    dt=event.get("dt"),
                )
        self._merge_timeline(timeline)
        if data.get("slideindex") is not None:
            self._set_slide(data.get("slideindex"))
        self._bump()

    def _handle_slide(self, data: dict[str, Any], op: str) -> None:
        index = data.get("slideindex")
        if op == "slidenav" and isinstance(data.get("slide"), dict):
            index = data["slide"].get("si")
        if index is not None:
            self._set_slide(index)
            self._bump()

    # ---------- state ----------

    def _set_slide(self, value: Any) -> None:
        try:
            index = int(value)
        except (TypeError, ValueError):
            return
        if not self._slides:
            return
        # PPT 索引从 1 开始；兼容上游返回 0 的情况。
        if index < 1:
            index = 1
        index = min(index, len(self._slides))
        self._slide_index = index
        slide = self._slide_by_index(index)
        problem = slide.get("problem") if slide else None
        if problem and str(problem.get("problemId")) in self._unlocked:
            meta = self._unlocked[str(problem.get("problemId"))]
            self._active_problem = self._build_active_problem(meta)
        else:
            self._active_problem = None

    def _slide_by_index(self, index: int) -> dict[str, Any] | None:
        for slide in self._slides:
            try:
                if int(slide.get("index")) == int(index):
                    return slide
            except (TypeError, ValueError):
                continue
        return None

    def _remember_presentation(self, presentation_id: str) -> None:
        if not presentation_id:
            return
        if presentation_id not in self._presentation_order:
            self._presentation_order.append(presentation_id)

    def presentation_ids(self) -> list[str]:
        return list(self._presentation_order)

    def _presentation_sources(self) -> list[tuple[str, dict[str, Any]]]:
        """返回已加载课件；兼容测试/旧状态里直接设置 _slides 的情况。"""
        sources: list[tuple[str, dict[str, Any]]] = []
        seen: set[str] = set()
        for presentation_id in self._presentation_order:
            data = self._presentations.get(presentation_id)
            if data is not None:
                sources.append((presentation_id, data))
                seen.add(presentation_id)
        current_id = self._presentation_id or "__current__"
        if current_id not in seen and self._slides:
            sources.append(
                (
                    current_id,
                    {
                        "title": self._presentation.get("title") or "",
                        "width": self._presentation.get("width") or 1280,
                        "height": self._presentation.get("height") or 720,
                        "slides": self._slides,
                    },
                )
            )
        return sources

    async def _fetch_presentation_data(
        self, presentation_id: str, *, force: bool = False
    ) -> dict[str, Any] | None:
        if not force and presentation_id in self._presentations:
            return self._presentations[presentation_id]
        try:
            data = await asyncio.to_thread(
                fetch_presentation,
                self.credentials.account_id,
                presentation_id,
                self.credentials.bearer_token,
                self.credentials.lesson_id,
            )
        except Exception as exc:  # noqa: BLE001
            self.error = f"PPT 加载失败：{exc}"
            log.warning(
                "课堂 PPT 加载失败 lesson=%s presentation=%s: %s",
                self.credentials.lesson_id,
                presentation_id,
                exc,
            )
            self._bump()
            return None
        self._remember_presentation(presentation_id)
        self._presentations[presentation_id] = data
        self._presentation_revisions[presentation_id] = (
            self._presentation_revisions.get(presentation_id, 0) + 1
        )
        return data

    async def ensure_presentation(self, presentation_id: str) -> dict[str, Any] | None:
        """按需加载老师打开过的其他课件；不会改变当前正在播放的课件。"""
        if presentation_id not in self._presentation_order:
            return None
        return await self._fetch_presentation_data(presentation_id)

    async def _load_presentation(self, presentation_id: str, *, force: bool = False) -> None:
        if (
            presentation_id == self._presentation_id
            and self._slides
            and not force
        ):
            return
        previous_id = self._presentation_id
        if previous_id and self._slide_index:
            self._presentation_slide_index[previous_id] = self._slide_index
        data = await self._fetch_presentation_data(presentation_id, force=force)
        if data is None:
            return
        self._presentation = data
        self._presentation_id = presentation_id
        self._presentation_revision = self._presentation_revisions.get(presentation_id, 0)
        self._slides = list(data.get("slides") or [])
        self._slide_index = 0
        self._active_problem = None
        self.error = ""
        restore = self._presentation_slide_index.get(presentation_id)
        if restore:
            self._set_slide(restore)
        self._bump()

    async def refresh_presentation(self) -> None:
        """用户点击“重试课件”时强制重新拉取当前 PPT。"""
        if not self._presentation_id:
            return
        await self._load_presentation(self._presentation_id, force=True)

    def _presentation_slide_entries(self, presentation_id: str) -> list[dict[str, Any]]:
        data = self._presentations.get(presentation_id)
        if data is None and presentation_id == (self._presentation_id or "__current__"):
            data = {"slides": self._slides}
        if not data:
            return []
        base = (
            f"/api/accounts/{self.credentials.account_id}"
            f"/lessons/{self.credentials.lesson_id}/classroom/slides"
        )
        revision = self._presentation_revisions.get(presentation_id, 0)
        query = f"?v={revision}"
        if presentation_id and presentation_id != "__current__":
            query += f"&p={quote(presentation_id, safe='')}"
        return [
            {
                "index": slide.get("index"),
                "image_url": f"{base}/{slide.get('index')}/image{query}",
                "thumbnail_url": f"{base}/{slide.get('index')}/image{query}&thumb=1",
                "has_problem": bool(slide.get("problem")),
            }
            for slide in data.get("slides") or []
        ]

    def presentation_payload(self, presentation_id: str) -> dict[str, Any] | None:
        data = self._presentations.get(presentation_id)
        if data is None:
            return None
        return {
            "id": presentation_id,
            "title": str(data.get("title") or ""),
            "width": int(data.get("width") or 1280),
            "height": int(data.get("height") or 720),
            "slide_count": len(data.get("slides") or []),
            "revision": self._presentation_revisions.get(presentation_id, 0),
            "slides": self._presentation_slide_entries(presentation_id),
        }

    def presentation_list(self) -> list[dict[str, Any]]:
        ids = list(self._presentation_order)
        current_id = self._presentation_id or "__current__"
        if current_id not in ids:
            ids.append(current_id)
        result: list[dict[str, Any]] = []
        for presentation_id in ids:
            data = self._presentations.get(presentation_id)
            if data is None and presentation_id == current_id:
                data = {
                    "title": self._presentation.get("title") or "",
                    "width": self._presentation.get("width") or 1280,
                    "height": self._presentation.get("height") or 720,
                    "slides": self._slides,
                }
            loaded = data is not None
            result.append(
                {
                    "id": presentation_id,
                    "title": str((data or {}).get("title") or ""),
                    "active": presentation_id == current_id,
                    "loaded": loaded,
                    "width": int((data or {}).get("width") or 1280),
                    "height": int((data or {}).get("height") or 720),
                    "slide_count": len((data or {}).get("slides") or []),
                    "revision": self._presentation_revisions.get(presentation_id, 0),
                    "slides": self._presentation_slide_entries(presentation_id),
                }
            )
        return result

    def _find_problem(self, problem_id: str) -> dict[str, Any] | None:
        for _presentation_id, data in self._presentation_sources():
            for slide in data.get("slides") or []:
                problem = slide.get("problem")
                if problem and str(problem.get("problemId")) == str(problem_id):
                    return problem
        return None

    def _problem_location(self, problem_id: str) -> tuple[str | None, int | None]:
        for presentation_id, data in self._presentation_sources():
            for slide in data.get("slides") or []:
                problem = slide.get("problem")
                if problem and str(problem.get("problemId")) == str(problem_id):
                    index = slide.get("index")
                    return presentation_id, int(index) if index is not None else None
        return None, None

    def _problem_slide_index(self, problem_id: str) -> int | None:
        return self._problem_location(problem_id)[1]

    def _unlock_problem(
        self,
        problem_id: str,
        *,
        limit: Any,
        dt: Any,
        problem_data: dict[str, Any] | None = None,
    ) -> None:
        slide_problem = self._find_problem(problem_id)
        if problem_data is not None and slide_problem is not None:
            _merge_option_positions(problem_data, slide_problem)
        problem = problem_data or slide_problem
        presentation_id, slide_index = self._problem_location(problem_id)
        meta: dict[str, Any] = {
            "problemId": problem_id,
            "limit": _int_or_none(limit) or 0,
            "dt": as_timestamp_ms(dt),
            "extended_seconds": 0,
            "deadline_ms": None,
            "problem": problem,
            "presentation_id": presentation_id or self._presentation_id or None,
            "slide_index": slide_index or self._slide_index or None,
        }
        limit_seconds = meta["limit"]
        if limit_seconds > 0:
            start = meta["dt"] or _now_ms()
            meta["deadline_ms"] = start + limit_seconds * 1000
        self._unlocked[problem_id] = meta
        if self._slide_index and self._slides:
            current_slide = self._slide_by_index(self._slide_index)
            current = current_slide.get("problem") if current_slide else None
            if current and str(current.get("problemId")) == problem_id:
                self._active_problem = self._build_active_problem(meta)

    def _build_active_problem(self, meta: dict[str, Any]) -> dict[str, Any] | None:
        problem = meta.get("problem") or self._find_problem(str(meta.get("problemId")))
        if not problem:
            return None
        deadline = meta.get("deadline_ms")
        now = _now_ms()
        presentation_id = meta.get("presentation_id")
        slide_index = meta.get("slide_index")
        if presentation_id is None or slide_index is None:
            location_id, location_index = self._problem_location(
                str(problem["problemId"])
            )
            presentation_id = presentation_id or location_id
            slide_index = slide_index or location_index
        return {
            **problem,
            "limit": meta.get("limit") or 0,
            "dt": meta.get("dt"),
            "deadline_ms": deadline,
            "remaining_ms": max(0, int(deadline) - now) if deadline else None,
            "late": bool(deadline and now > int(deadline)),
            "extended_seconds": meta.get("extended_seconds") or 0,
            "presentation_id": presentation_id,
            "slide_index": slide_index,
            "submitted": self._submitted.get(str(problem["problemId"])),
        }

    def _merge_timeline(self, events: list[dict[str, Any]]) -> None:
        seen = {
            (event.get("type"), event.get("dt"), event.get("problemId"), event.get("si"))
            for event in self._timeline
        }
        for event in events:
            if event.get("type") == "slide":
                continue
            key = (event.get("type"), event.get("dt"), event.get("prob"), event.get("si"))
            if key not in seen:
                self._timeline.append(
                    {
                        "type": event.get("type"),
                        "code": event.get("code"),
                        "title": event.get("title"),
                        "dt": event.get("dt"),
                        "si": event.get("si"),
                        "limit": event.get("limit"),
                        "problemId": event.get("prob"),
                        "presentationId": event.get("pres"),
                    }
                )
                seen.add(key)
        self._timeline = self._timeline[-200:]

    def _append_timeline_event(self, raw: Any) -> None:
        if not isinstance(raw, dict):
            return
        self._merge_timeline(
            [
                {
                    "type": "event",
                    "code": raw.get("code"),
                    "title": raw.get("title"),
                    "dt": raw.get("dt"),
                }
            ]
        )

    def mark_submitted(
        self,
        problem_id: str,
        *,
        late: bool,
        success: bool,
        answer: Any = None,
    ) -> None:
        self._submitted[str(problem_id)] = {
            "late": late,
            "success": success,
            "at": datetime.now(UTC).isoformat(),
            "answer": answer,
        }
        if self._active_problem and str(self._active_problem.get("problemId")) == str(problem_id):
            self._active_problem["submitted"] = self._submitted[str(problem_id)]
        self._bump()

    # ---------- preview / notifications ----------

    def preview_problems(self) -> list[dict[str, Any]]:
        """课件里出现的全部题目，包括尚未发布的题；不包含答案。"""
        result: dict[str, dict[str, Any]] = {}
        for presentation_id, data in self._presentation_sources():
            for slide in data.get("slides") or []:
                problem = slide.get("problem")
                if not isinstance(problem, dict):
                    continue
                problem_id = str(problem.get("problemId"))
                if not problem_id or problem_id in result:
                    continue
                meta = self._unlocked.get(problem_id)
                if meta:
                    item = self._build_active_problem(meta) or dict(problem)
                else:
                    item = dict(problem)
                item["presentation_id"] = presentation_id
                item["slide_index"] = slide.get("index")
                item["published"] = bool(meta)
                item["submitted"] = self._submitted.get(problem_id)
                result[problem_id] = item
        # 老师单独推送、但不属于任何课件页的题，也要出现在收件箱里。
        for problem_id, meta in self._unlocked.items():
            if problem_id in result:
                continue
            item = self._build_active_problem(meta)
            if item is None:
                continue
            item["slide_index"] = item.get("slide_index")
            item["published"] = True
            item["submitted"] = self._submitted.get(problem_id)
            result[problem_id] = item
        return list(result.values())

    def _notification_url(self) -> str:
        params = urlencode(
            {
                "classroom_id": self.credentials.classroom_id,
                "course_name": self.credentials.course_name,
                "classroom_name": self.credentials.classroom_name,
            }
        )
        return (
            f"/classroom/{self.credentials.account_id}/"
            f"{quote(self.credentials.lesson_id, safe='')}?{params}"
        )

    def _notify_problem_sync(self, problem_id: str) -> None:
        from app.db.session import SessionLocal
        from app.services.notifications import notify_user

        meta = self._unlocked.get(problem_id)
        problem = (meta or {}).get("problem") or {}
        type_label = PROBLEM_TYPE_LABELS.get(int(problem.get("problemType") or 0), "课堂题")
        text = re.sub(r"<[^>]+>", "", str(problem.get("body") or "")).strip()
        text = re.sub(r"\s+", " ", text)[:90]
        title = f"{self.credentials.course_name or '课堂'} 有新题"
        body = f"{type_label}：{text}" if text else f"{type_label}已发布，点击进入作答。"
        try:
            with SessionLocal() as db:
                notify_user(
                    db,
                    self.credentials.user_id,
                    type="classroom_problem",
                    title=title,
                    body=body,
                    url=self._notification_url(),
                    related_account_id=self.credentials.account_id,
                    tag=f"classroom-problem-{self.credentials.account_id}-{problem_id}",
                )
        except Exception:  # noqa: BLE001
            log.exception(
                "课堂新题通知失败 lesson=%s problem=%s",
                self.credentials.lesson_id,
                problem_id,
            )

    def _schedule_problem_notification(self, problem_id: str) -> None:
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        task = loop.create_task(asyncio.to_thread(self._notify_problem_sync, problem_id))
        self._notify_tasks.add(task)
        task.add_done_callback(self._notify_tasks.discard)

    def _bump(self) -> None:
        self._version += 1
        snapshot = self.snapshot()
        for queue in list(self._subscribers):
            if queue.full():
                try:
                    queue.get_nowait()
                except asyncio.QueueEmpty:
                    pass
            try:
                queue.put_nowait(snapshot)
            except asyncio.QueueFull:
                pass

    def problem_for_answer(self, problem_id: str) -> dict[str, Any] | None:
        meta = self._unlocked.get(str(problem_id))
        if meta is None:
            return None
        return self._build_active_problem(meta)

    def unlocked_problems(self) -> list[dict[str, Any]]:
        result: list[dict[str, Any]] = []
        for problem_id in self._unlocked:
            active = self.problem_for_answer(problem_id)
            if active is not None:
                result.append(active)
        return result

    def snapshot(self) -> dict[str, Any]:
        slides = self._presentation_slide_entries(
            self._presentation_id or "__current__"
        )
        presentations = self.presentation_list()
        active = None
        if self._active_problem:
            problem_id = str(self._active_problem.get("problemId"))
            meta = self._unlocked.get(problem_id)
            if meta:
                active = self._build_active_problem(meta)
            else:
                active = dict(self._active_problem)
            if active and self._active_problem.get("submitted"):
                active["submitted"] = self._active_problem["submitted"]
        latest_problem_id = next(reversed(self._unlocked), None) if self._unlocked else None
        return {
            "instance_id": self.instance_id,
            "version": self._version,
            "status": "ended" if self.lesson_finished else self.status,
            "connection": self.status,
            "error": self.error,
            "lesson_finished": self.lesson_finished,
            "account_id": self.credentials.account_id,
            "lesson_id": self.credentials.lesson_id,
            "classroom_id": self.credentials.classroom_id,
            "course_name": self.credentials.course_name,
            "classroom_name": self.credentials.classroom_name,
            "source": self.credentials.source,
            "trace_enabled": self.trace is not None,
            "presentation_id": self._presentation_id,
            "presentation_title": self._presentation.get("title") or "",
            "presentation_count": len(presentations),
            "presentations": presentations,
            "width": self._presentation.get("width") or 1280,
            "height": self._presentation.get("height") or 720,
            "slide_index": self._slide_index,
            "total_slides": len(self._slides),
            "slides": slides,
            "active_problem": active,
            "unlocked_problems": self.unlocked_problems(),
            "preview_problems": self.preview_problems(),
            "latest_problem_id": latest_problem_id,
            "timeline": self._timeline[-100:],
            "server_time_ms": _now_ms(),
            "updated_at": datetime.now(UTC).isoformat(),
        }

    def slide_image_url(
        self,
        index: int,
        *,
        thumb: bool = False,
        presentation_id: str | None = None,
    ) -> str | None:
        target_id = presentation_id or self._presentation_id or "__current__"
        data = self._presentations.get(target_id)
        if data is None and target_id == (self._presentation_id or "__current__"):
            data = {"slides": self._slides}
        if not data:
            return None
        for slide in data.get("slides") or []:
            if int(slide.get("index") or 0) == int(index):
                url = slide.get("thumbnail") if thumb else slide.get("image")
                return str(url) if url else None
        return None

    def slide_image_urls(self, presentation_id: str | None = None) -> list[str]:
        target_id = presentation_id or self._presentation_id or "__current__"
        data = self._presentations.get(target_id)
        if data is None and target_id == (self._presentation_id or "__current__"):
            data = {"slides": self._slides}
        if not data:
            return []
        urls: list[str] = []
        for slide in data.get("slides") or []:
            url = slide.get("image") or slide.get("thumbnail")
            if url:
                urls.append(str(url))
        return urls

    @asynccontextmanager
    async def subscribe(self):
        queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=8)
        self._subscribers.add(queue)
        try:
            await queue.put(self.snapshot())
            yield queue
        finally:
            self._subscribers.discard(queue)


class ClassroomManager:
    def __init__(self, settings: Settings):
        self.settings = settings
        self._rooms: dict[tuple[int, str], ClassroomRoom] = {}
        self._lock = asyncio.Lock()
        self._cleanup_task: asyncio.Task[None] | None = None
        self._closed = False

    async def start(self) -> None:
        self._closed = False
        if self._cleanup_task is None:
            self._cleanup_task = asyncio.create_task(self._cleanup_loop())

    async def ensure(
        self, credentials: RoomCredentials, *, force: bool = False
    ) -> ClassroomRoom:
        async with self._lock:
            room = self._rooms.get(credentials.key)
            if room is None:
                room = ClassroomRoom(self, credentials)
                self._rooms[credentials.key] = room
                room.start()
            elif force:
                await room.restart(credentials, reset_presentation=True)
            elif (
                room.credentials.bearer_token != credentials.bearer_token
                or room.credentials.lesson_token != credentials.lesson_token
            ):
                await room.restart(credentials)
            room.touch()
            return room

    async def get(self, account_id: int, lesson_id: str) -> ClassroomRoom | None:
        return self._rooms.get((account_id, lesson_id))

    async def stop(self) -> None:
        self._closed = True
        if self._cleanup_task is not None:
            self._cleanup_task.cancel()
            try:
                await self._cleanup_task
            except (asyncio.CancelledError, Exception):  # noqa: BLE001
                pass
            self._cleanup_task = None
        for room in list(self._rooms.values()):
            await room.stop()
        self._rooms.clear()

    async def _cleanup_loop(self) -> None:
        while not self._closed:
            await asyncio.sleep(60)
            idle_limit = self.settings.classroom_idle_seconds
            stale = [
                key
                for key, room in self._rooms.items()
                if room.idle_seconds > idle_limit and not room._subscribers
            ]
            for key in stale:
                room = self._rooms.pop(key, None)
                if room:
                    await room.stop()
                    log.info("课堂房间空闲关闭 account=%s lesson=%s", *key)
