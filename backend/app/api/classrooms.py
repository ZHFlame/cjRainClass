from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import Response, StreamingResponse
from sqlalchemy import select

from app.api.deps import get_current_user, get_current_user_id, require_csrf
from app.api.errors import ykt_http_error
from app.config import get_settings
from app.core.crypto import CookieCipherError, get_cipher
from app.db.models import Account, CheckinRecord, ClassroomAnswer, User
from app.db.session import SessionLocal
from app.schemas.classroom import ClassroomAnswerRequest, ClassroomJoinRequest
from app.services.accounts import AccountService
from app.services.classroom import (
    ClassroomError,
    build_pdf,
    fetch_image,
    fetch_images,
    load_credentials,
    mark_classroom_entered,
    save_credentials,
)
from app.services.classroom_rooms import ClassroomManager, RoomCredentials
from app.services.locks import account_lock
from app.services.yuketang.errors import (
    CheckinError,
    is_dynamic_qr_error,
    is_session_expired,
)
from app.services.yuketang.lesson import Lesson
from app.services.yuketang.session import open_account_session, persist_session_cookies

router = APIRouter(tags=["classrooms"])
log = logging.getLogger("rainclass.classrooms")


def _detail(code: str, message: str, **extra) -> dict:
    return {"code": code, "message": message, **extra}


def _find_record(db, user_id: int, account_id: int, lesson_id: str):
    return db.scalar(
        select(CheckinRecord).where(
            CheckinRecord.user_id == user_id,
            CheckinRecord.account_id == account_id,
            CheckinRecord.lesson_id == lesson_id,
        )
    )


def _owned_account(db, user_id: int, account_id: int) -> Account:
    account = db.scalar(
        select(Account).where(
            Account.id == account_id,
            Account.user_id == user_id,
        )
    )
    if account is None:
        raise HTTPException(status_code=404, detail="账号不存在")
    return account


def _room_credentials(
    account: Account, record: CheckinRecord, cipher
) -> RoomCredentials:
    credentials = load_credentials(record, cipher)
    if credentials is None:
        raise HTTPException(
            status_code=409,
            detail=_detail(
                "CLASSROOM_JOIN_REQUIRED",
                "课堂凭证不存在或已失效，请重新进入课堂",
            ),
        )
    bearer, lesson_token = credentials
    return RoomCredentials(
        account_id=account.id,
        user_id=record.user_id,
        lesson_id=record.lesson_id,
        classroom_id=record.classroom_id,
        course_name=record.course_name,
        classroom_name=record.classroom_name,
        ykt_uid=account.ykt_uid,
        bearer_token=bearer,
        lesson_token=lesson_token,
    )


def _join_sync(
    user_id: int, account_id: int, lesson_id: str, payload: ClassroomJoinRequest
) -> RoomCredentials:
    settings = get_settings()
    cipher = get_cipher()
    with SessionLocal() as db:
        account = _owned_account(db, user_id, account_id)

        with account_lock(account.id):
            record = _find_record(db, user_id, account_id, lesson_id)
            if record is None:
                record = CheckinRecord(
                    user_id=user_id,
                    account_id=account.id,
                    lesson_id=lesson_id,
                )
                db.add(record)
            if payload.classroom_id:
                record.classroom_id = payload.classroom_id
            if payload.course_name:
                record.course_name = payload.course_name[:255]
            if payload.classroom_name:
                record.classroom_name = payload.classroom_name[:255]

            credentials = load_credentials(record, cipher)
            if credentials is not None and not payload.refresh:
                mark_classroom_entered(record)
                db.commit()
                db.refresh(record)
                return _room_credentials(account, record, cipher)

            try:
                auth = open_account_session(account, cipher, settings)
            except CookieCipherError as exc:
                AccountService(db, cipher).mark_expired(account)
                db.commit()
                raise HTTPException(
                    status_code=409,
                    detail=_detail("COOKIE_INVALID", str(exc)),
                ) from exc
            try:
                lesson = Lesson(auth, source=payload.source)
                try:
                    lesson.checkin_lesson(lesson_id)
                except CheckinError as exc:
                    try:
                        persist_session_cookies(db, account, auth, cipher, commit=False)
                    except Exception:  # noqa: BLE001
                        pass
                    record.request_ok = False
                    record.error_code = exc.code
                    record.error_message = str(exc)
                    db.commit()
                    if is_session_expired(exc.code, exc.status):
                        AccountService(db, cipher).mark_expired(account)
                        db.commit()
                    if is_dynamic_qr_error(
                        exc.code, exc.server_msg
                    ) and payload.source != settings.dynamic_checkin_source:
                        raise HTTPException(
                            status_code=409,
                            detail=_detail(
                                "YKT_DYNAMIC_QR_REQUIRED",
                                "该课程为动态二维码，是否进行签到",
                                ykt_code=exc.code,
                                requires_dynamic_source=True,
                            ),
                        ) from exc
                    raise ykt_http_error(exc) from exc

                if not lesson.last_bearer_token or not lesson.last_lesson_token:
                    record.error_message = "签到成功但未获取到课堂凭证"
                    db.commit()
                    raise HTTPException(
                        status_code=502,
                        detail=_detail(
                            "CLASSROOM_CREDENTIALS_MISSING",
                            "签到成功但未获取到课堂凭证，请稍后重试",
                        ),
                    )

                save_credentials(
                    record,
                    cipher,
                    lesson.last_bearer_token,
                    lesson.last_lesson_token,
                )
                record.request_ok = True
                record.source = lesson.source
                record.error_code = None
                record.error_message = ""
                mark_classroom_entered(record)
                try:
                    persist_session_cookies(db, account, auth, cipher, commit=False)
                except Exception:  # noqa: BLE001
                    pass
                db.commit()
                db.refresh(record)
                return _room_credentials(account, record, cipher)
            finally:
                auth.close()


def _credentials_sync(
    user_id: int, account_id: int, lesson_id: str
) -> RoomCredentials:
    cipher = get_cipher()
    with SessionLocal() as db:
        account = _owned_account(db, user_id, account_id)
        record = _find_record(db, user_id, account_id, lesson_id)
        if record is None:
            raise HTTPException(
                status_code=409,
                detail=_detail("CLASSROOM_JOIN_REQUIRED", "请先进入课堂"),
            )
        return _room_credentials(account, record, cipher)


def _manager(request: Request) -> ClassroomManager:
    return request.app.state.classroom_manager


def _submitted_map(user_id: int, account_id: int, lesson_id: str) -> dict:
    with SessionLocal() as db:
        rows = db.scalars(
            select(ClassroomAnswer)
            .where(
                ClassroomAnswer.user_id == user_id,
                ClassroomAnswer.account_id == account_id,
                ClassroomAnswer.lesson_id == lesson_id,
            )
            .order_by(ClassroomAnswer.created_at.asc())
        ).all()
    result: dict[str, dict] = {}
    for row in rows:
        result[row.problem_id] = {
            "late": row.late,
            "success": row.success,
            "at": row.created_at.isoformat(),
            "attempt": row.attempt,
        }
    return result


def _merge_submitted(snapshot: dict, submitted: dict) -> dict:
    snapshot["submitted"] = submitted
    active = snapshot.get("active_problem")
    if active:
        active["submitted"] = submitted.get(str(active.get("problemId")))
    return snapshot


def _record_answer_sync(
    *,
    user_id: int,
    account_id: int,
    lesson_id: str,
    problem_id: str,
    problem_type: int,
    answer: str | list[str],
    late: bool,
    success: bool,
    response_code: int | None,
    response_message: str,
) -> int:
    with SessionLocal() as db:
        rows = db.scalars(
            select(ClassroomAnswer).where(
                ClassroomAnswer.account_id == account_id,
                ClassroomAnswer.lesson_id == lesson_id,
                ClassroomAnswer.problem_id == problem_id,
            )
        ).all()
        record = ClassroomAnswer(
            user_id=user_id,
            account_id=account_id,
            lesson_id=lesson_id,
            problem_id=problem_id,
            problem_type=problem_type,
            answer_json=json.dumps(answer, ensure_ascii=False),
            late=late,
            attempt=len(rows) + 1,
            success=success,
            response_code=response_code,
            response_message=response_message[:1000],
        )
        db.add(record)
        db.commit()
        db.refresh(record)
        return record.id


def _submit_answer_sync(
    account_id: int,
    bearer_token: str,
    *,
    problem_id: str,
    problem_type: int,
    result: str | list[str],
    late: bool,
    dt: int | None,
) -> dict:
    settings = get_settings()
    cipher = get_cipher()
    with SessionLocal() as db:
        account = db.get(Account, account_id)
        if account is None:
            raise ClassroomError("账号不存在", code="ACCOUNT_NOT_FOUND")
        try:
            auth = open_account_session(account, cipher, settings)
        except CookieCipherError as exc:
            raise ClassroomError(str(exc), code="COOKIE_INVALID") from exc
        try:
            data = Lesson(auth).submit_answer(
                bearer_token,
                problem_id=problem_id,
                problem_type=problem_type,
                result=result,
                late=late,
                dt=dt,
            )
            persist_session_cookies(db, account, auth, cipher)
            return data
        finally:
            auth.close()


def _clear_credentials_sync(user_id: int, account_id: int, lesson_id: str) -> None:
    with SessionLocal() as db:
        record = _find_record(db, user_id, account_id, lesson_id)
        if record is not None:
            record.bearer_token_enc = None
            record.lesson_token_enc = None
            db.commit()


def _normalize_result(payload: ClassroomAnswerRequest, active: dict) -> str | list[str]:
    problem_type = int(active.get("problemType") or 0)
    if problem_type != payload.problem_type:
        raise HTTPException(
            status_code=400,
            detail=_detail("ANSWER_TYPE_MISMATCH", "题目类型已变化，请刷新后重试"),
        )
    result = payload.result
    options = {
        str(option.get("key"))
        for option in active.get("options") or []
        if option.get("key") is not None
    }
    if problem_type in (1, 2, 3):
        if isinstance(result, str):
            result = [result]
        values = [str(item).strip() for item in result if str(item).strip()]
        if not values:
            raise HTTPException(status_code=400, detail="请选择答案")
        if not set(values).issubset(options):
            raise HTTPException(status_code=400, detail="答案选项无效")
        if problem_type in (1, 3) and len(values) != 1:
            raise HTTPException(status_code=400, detail="该题只能选择一个答案")
        return values

    if problem_type == 4:
        values = [result] if isinstance(result, str) else result
        values = [str(item) for item in values]
        if not values or not any(item.strip() for item in values):
            raise HTTPException(status_code=400, detail="请填写答案")
        blanks = active.get("blanks") or []
        if blanks and len(values) < len(blanks):
            values.extend([""] * (len(blanks) - len(values)))
        if blanks and len(values) > len(blanks):
            values = values[: len(blanks)]
        return values

    if not isinstance(result, str) or not result.strip():
        raise HTTPException(status_code=400, detail="请填写答案")
    return result


@router.post("/api/accounts/{account_id}/lessons/{lesson_id}/classroom")
async def join_classroom(
    account_id: int,
    lesson_id: str,
    payload: ClassroomJoinRequest,
    request: Request,
    user: User = Depends(require_csrf),
) -> dict:
    credentials = await asyncio.to_thread(
        _join_sync, user.id, account_id, lesson_id, payload
    )
    room = await _manager(request).ensure(credentials)
    room.touch()
    snapshot = room.snapshot()
    submitted = await asyncio.to_thread(
        _submitted_map, user.id, account_id, lesson_id
    )
    return _merge_submitted(snapshot, submitted)


@router.get("/api/accounts/{account_id}/lessons/{lesson_id}/classroom/state")
async def classroom_state(
    account_id: int,
    lesson_id: str,
    request: Request,
    user: User = Depends(get_current_user),
) -> dict:
    credentials = await asyncio.to_thread(
        _credentials_sync, user.id, account_id, lesson_id
    )
    room = await _manager(request).ensure(credentials)
    room.touch()
    snapshot = room.snapshot()
    submitted = await asyncio.to_thread(
        _submitted_map, user.id, account_id, lesson_id
    )
    return _merge_submitted(snapshot, submitted)


@router.get("/api/accounts/{account_id}/lessons/{lesson_id}/classroom/events")
async def classroom_events(
    account_id: int,
    lesson_id: str,
    request: Request,
    user_id: int = Depends(get_current_user_id),
):
    credentials = await asyncio.to_thread(
        _credentials_sync, user_id, account_id, lesson_id
    )
    room = await _manager(request).ensure(credentials)
    room.touch()

    async def stream():
        yield "retry: 3000\n\n"
        async with room.subscribe() as queue:
            while True:
                if await request.is_disconnected():
                    break
                try:
                    snapshot = await asyncio.wait_for(queue.get(), timeout=15)
                except TimeoutError:
                    yield ": ping\n\n"
                    continue
                yield f"data: {json.dumps(snapshot, ensure_ascii=False)}\n\n"

    return StreamingResponse(
        stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
            "Connection": "keep-alive",
        },
    )


@router.post("/api/accounts/{account_id}/lessons/{lesson_id}/classroom/answers")
async def submit_classroom_answer(
    account_id: int,
    lesson_id: str,
    payload: ClassroomAnswerRequest,
    request: Request,
    user: User = Depends(require_csrf),
) -> dict:
    credentials = await asyncio.to_thread(
        _credentials_sync, user.id, account_id, lesson_id
    )
    room = await _manager(request).ensure(credentials)
    room.touch()
    snapshot = room.snapshot()
    if snapshot.get("lesson_finished"):
        raise HTTPException(
            status_code=409,
            detail=_detail("CLASSROOM_ENDED", "课堂已结束，不能提交答案"),
        )
    active = snapshot.get("active_problem")
    if not active or str(active.get("problemId")) != str(payload.problem_id):
        # 允许从课堂时间线回到已经发布的题目继续作答。
        active = room.problem_for_answer(payload.problem_id)
        if not active:
            raise HTTPException(
                status_code=409,
                detail=_detail("NO_ACTIVE_PROBLEM", "当前没有可作答的题目"),
            )
    result = _normalize_result(payload, active)
    deadline_ms = active.get("deadline_ms")
    late = bool(deadline_ms and int(time.time() * 1000) > int(deadline_ms))
    problem_type = int(active.get("problemType") or payload.problem_type)

    try:
        data = await asyncio.to_thread(
            _submit_answer_sync,
            account_id,
            credentials.bearer_token,
            problem_id=str(active["problemId"]),
            problem_type=problem_type,
            result=result,
            late=late,
            dt=active.get("dt"),
        )
    except CheckinError as exc:
        await asyncio.to_thread(
            _record_answer_sync,
            user_id=user.id,
            account_id=account_id,
            lesson_id=lesson_id,
            problem_id=str(active["problemId"]),
            problem_type=problem_type,
            answer=result,
            late=late,
            success=False,
            response_code=exc.code,
            response_message=str(exc),
        )
        if is_session_expired(exc.code, exc.status):
            await asyncio.to_thread(
                _clear_credentials_sync, user.id, account_id, lesson_id
            )
            raise HTTPException(
                status_code=409,
                detail=_detail(
                    "CLASSROOM_SESSION_EXPIRED",
                    "课堂凭证已失效，请重新进入课堂",
                ),
            ) from exc
        raise HTTPException(
            status_code=502,
            detail=_detail("ANSWER_FAILED", str(exc), ykt_code=exc.code),
        ) from exc
    except ClassroomError as exc:
        raise HTTPException(
            status_code=502,
            detail=_detail(exc.code, str(exc)),
        ) from exc

    room.mark_submitted(str(active["problemId"]), late=late, success=True)
    answer_id = await asyncio.to_thread(
        _record_answer_sync,
        user_id=user.id,
        account_id=account_id,
        lesson_id=lesson_id,
        problem_id=str(active["problemId"]),
        problem_type=problem_type,
        answer=result,
        late=late,
        success=True,
        response_code=0,
        response_message=str(data.get("msg") or "答案已提交"),
    )
    return {
        "ok": True,
        "late": late,
        "message": "补交成功" if late else "答案已提交",
        "answer_id": answer_id,
    }


@router.get(
    "/api/accounts/{account_id}/lessons/{lesson_id}/classroom/slides/{index}/image"
)
async def classroom_slide_image(
    account_id: int,
    lesson_id: str,
    index: int,
    request: Request,
    thumb: int = 0,
    user: User = Depends(get_current_user),
) -> Response:
    credentials = await asyncio.to_thread(
        _credentials_sync, user.id, account_id, lesson_id
    )
    room = await _manager(request).ensure(credentials)
    room.touch()
    url = room.slide_image_url(index, thumb=bool(thumb))
    if not url:
        raise HTTPException(status_code=404, detail="PPT 页面不存在")
    try:
        content, content_type = await asyncio.to_thread(
            fetch_image, account_id, url
        )
    except ClassroomError as exc:
        raise HTTPException(
            status_code=502,
            detail=_detail(exc.code, str(exc)),
        ) from exc
    return Response(
        content=content,
        media_type=content_type,
        headers={"Cache-Control": "private, max-age=3600"},
    )


@router.get(
    "/api/accounts/{account_id}/lessons/{lesson_id}/classroom/export.pdf"
)
async def export_classroom_pdf(
    account_id: int,
    lesson_id: str,
    request: Request,
    user: User = Depends(get_current_user),
) -> Response:
    credentials = await asyncio.to_thread(
        _credentials_sync, user.id, account_id, lesson_id
    )
    room = await _manager(request).ensure(credentials)
    room.touch()
    urls = room.slide_image_urls()
    if not urls:
        raise HTTPException(status_code=409, detail="PPT 尚未加载，请稍后再试")
    try:
        images = await asyncio.to_thread(fetch_images, account_id, urls)
        pdf = await asyncio.to_thread(build_pdf, [content for content, _ in images])
    except ClassroomError as exc:
        raise HTTPException(
            status_code=502,
            detail=_detail(exc.code, str(exc)),
        ) from exc
    name = re.sub(r"[^\w\u4e00-\u9fff.-]+", "_", room.credentials.course_name)
    name = (name or "课堂").strip("._")[:60] or "课堂"
    return Response(
        content=pdf,
        media_type="application/pdf",
        headers={
            "Content-Disposition": f"attachment; filename*=UTF-8''{quote(name)}.pdf",
            "Cache-Control": "no-store",
        },
    )
