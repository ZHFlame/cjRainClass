from __future__ import annotations

import asyncio
import json
import logging
import ssl
import time
import uuid
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlparse

import truststore
from websockets.asyncio.client import connect

from app.config import Settings
from app.services.classroom import fetch_presentation
from app.services.yuketang.classroom import as_timestamp_ms, normalize_timeline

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
        self._slides: list[dict[str, Any]] = []
        self._slide_index = 0
        self._timeline: list[dict[str, Any]] = []
        self._unlocked: dict[str, dict[str, Any]] = {}
        self._active_problem: dict[str, Any] | None = None
        self._submitted: dict[str, dict[str, Any]] = {}
        self._version = 0
        self._subscribers: set[asyncio.Queue[dict[str, Any]]] = set()
        self._task: asyncio.Task[None] | None = None
        self._closed = False
        self._last_access = time.monotonic()
        self._ws: Any = None

    # ---------- lifecycle ----------

    def start(self) -> None:
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(
                self._run(), name=f"classroom-{self.credentials.lesson_id}"
            )

    async def stop(self) -> None:
        self._closed = True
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

    async def restart(self, credentials: RoomCredentials) -> None:
        self.credentials = credentials
        self._closed = False
        self.status = "connecting"
        self.error = ""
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
                    await ws.send(
                        json.dumps(
                            {
                                "op": "hello",
                                "userid": self.credentials.ykt_uid,
                                "role": "student",
                                "auth": self.credentials.lesson_token,
                                "lessonid": self.credentials.lesson_id,
                            },
                            ensure_ascii=False,
                        )
                    )
                    self.status = "live"
                    self.error = ""
                    self._bump()
                    backoff = 1.0
                    async for raw in ws:
                        await self._handle_message(raw)
                        if self.lesson_finished or self._closed:
                            break
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001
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
        self._bump()

    def _handle_unlock(self, data: dict[str, Any]) -> None:
        problem = data.get("problem")
        if not isinstance(problem, dict):
            return
        problem_id = problem.get("prob") or problem.get("sid")
        if problem_id is None:
            return
        self._unlock_problem(
            str(problem_id),
            limit=problem.get("limit"),
            dt=problem.get("dt"),
        )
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
        slide = self._slides[index - 1]
        problem = slide.get("problem")
        if problem and str(problem.get("problemId")) in self._unlocked:
            meta = self._unlocked[str(problem.get("problemId"))]
            self._active_problem = self._build_active_problem(meta)
        else:
            self._active_problem = None

    async def _load_presentation(self, presentation_id: str) -> None:
        if presentation_id == self._presentation_id and self._slides:
            return
        try:
            data = await asyncio.to_thread(
                fetch_presentation,
                self.credentials.account_id,
                presentation_id,
                self.credentials.bearer_token,
            )
        except Exception as exc:  # noqa: BLE001
            self.error = f"PPT 加载失败：{exc}"
            log.warning("课堂 PPT 加载失败 lesson=%s: %s", self.credentials.lesson_id, exc)
            self._bump()
            return
        self._presentation = data
        self._presentation_id = presentation_id
        self._slides = list(data.get("slides") or [])
        if self._slide_index:
            self._set_slide(self._slide_index)
        self._bump()

    def _find_problem(self, problem_id: str) -> dict[str, Any] | None:
        for slide in self._slides:
            problem = slide.get("problem")
            if problem and str(problem.get("problemId")) == str(problem_id):
                return problem
        return None

    def _unlock_problem(self, problem_id: str, *, limit: Any, dt: Any) -> None:
        problem = self._find_problem(problem_id)
        meta: dict[str, Any] = {
            "problemId": problem_id,
            "limit": _int_or_none(limit) or 0,
            "dt": as_timestamp_ms(dt),
            "extended_seconds": 0,
            "deadline_ms": None,
            "problem": problem,
        }
        limit_seconds = meta["limit"]
        if limit_seconds > 0:
            start = meta["dt"] or _now_ms()
            meta["deadline_ms"] = start + limit_seconds * 1000
        self._unlocked[problem_id] = meta
        if self._slide_index and self._slides:
            current = self._slides[self._slide_index - 1].get("problem")
            if current and str(current.get("problemId")) == problem_id:
                self._active_problem = self._build_active_problem(meta)

    def _build_active_problem(self, meta: dict[str, Any]) -> dict[str, Any] | None:
        problem = meta.get("problem") or self._find_problem(str(meta.get("problemId")))
        if not problem:
            return None
        deadline = meta.get("deadline_ms")
        now = _now_ms()
        return {
            **problem,
            "limit": meta.get("limit") or 0,
            "dt": meta.get("dt"),
            "deadline_ms": deadline,
            "remaining_ms": max(0, int(deadline) - now) if deadline else None,
            "late": bool(deadline and now > int(deadline)),
            "extended_seconds": meta.get("extended_seconds") or 0,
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

    def mark_submitted(self, problem_id: str, *, late: bool, success: bool) -> None:
        self._submitted[str(problem_id)] = {
            "late": late,
            "success": success,
            "at": datetime.now(UTC).isoformat(),
        }
        if self._active_problem and str(self._active_problem.get("problemId")) == str(problem_id):
            self._active_problem["submitted"] = self._submitted[str(problem_id)]
        self._bump()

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
        base = (
            f"/api/accounts/{self.credentials.account_id}"
            f"/lessons/{self.credentials.lesson_id}/classroom/slides"
        )
        slides = [
            {
                "index": slide.get("index"),
                "image_url": f"{base}/{slide.get('index')}/image",
                "thumbnail_url": f"{base}/{slide.get('index')}/image?thumb=1",
                "has_problem": bool(slide.get("problem")),
            }
            for slide in self._slides
        ]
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
            "presentation_id": self._presentation_id,
            "presentation_title": self._presentation.get("title") or "",
            "slide_index": self._slide_index,
            "total_slides": len(self._slides),
            "slides": slides,
            "active_problem": active,
            "unlocked_problems": self.unlocked_problems(),
            "timeline": self._timeline[-100:],
            "server_time_ms": _now_ms(),
            "updated_at": datetime.now(UTC).isoformat(),
        }

    def slide_image_url(self, index: int, *, thumb: bool = False) -> str | None:
        for slide in self._slides:
            if int(slide.get("index") or 0) == int(index):
                url = slide.get("thumbnail") if thumb else slide.get("image")
                return str(url) if url else None
        return None

    def slide_image_urls(self) -> list[str]:
        urls: list[str] = []
        for slide in self._slides:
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

    async def ensure(self, credentials: RoomCredentials) -> ClassroomRoom:
        async with self._lock:
            room = self._rooms.get(credentials.key)
            if room is None:
                room = ClassroomRoom(self, credentials)
                self._rooms[credentials.key] = room
                room.start()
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
