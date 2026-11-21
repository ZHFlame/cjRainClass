from __future__ import annotations

from typing import Any

# 雨课堂题目类型：1 单选/判断，2 多选，3 投票，4 填空，5 简答。
PROBLEM_TYPE_LABELS = {
    1: "单选题",
    2: "多选题",
    3: "投票题",
    4: "填空题",
    5: "简答题",
}


def as_timestamp_ms(value: Any) -> int | None:
    try:
        number = int(value)
    except (TypeError, ValueError):
        return None
    if number <= 0:
        return None
    # 兼容极少数返回秒级时间戳的接口。
    if number < 10_000_000_000:
        number *= 1000
    return number


def sanitize_problem(raw: Any) -> dict[str, Any] | None:
    """只保留答题所需的字段，绝不把正确答案/解析带到浏览器。"""
    if not isinstance(raw, dict):
        return None
    problem_id = raw.get("problemId") or raw.get("problem_id") or raw.get("id")
    if problem_id in (None, ""):
        return None
    try:
        problem_type = int(raw.get("problemType") or raw.get("type") or 0)
    except (TypeError, ValueError):
        problem_type = 0

    options: list[dict[str, str]] = []
    for option in raw.get("options") or []:
        if not isinstance(option, dict):
            continue
        key = option.get("key")
        value = option.get("value")
        if key in (None, ""):
            continue
        options.append({"key": str(key), "value": str(value or "")})

    blanks: list[dict[str, Any]] = []
    for blank in raw.get("blanks") or []:
        if not isinstance(blank, dict):
            continue
        blanks.append(
            {
                "num": int(blank.get("num") or len(blanks) + 1),
                "score": int(blank.get("score") or 0),
                "caseSensitive": bool(blank.get("caseSensitive")),
                "fuzzyMatch": bool(blank.get("fuzzyMatch")),
            }
        )

    return {
        "problemId": str(problem_id),
        "problemType": problem_type,
        "body": str(raw.get("body") or ""),
        "score": int(raw.get("score") or 0),
        "options": options,
        "blanks": blanks,
        "pollingCount": raw.get("pollingCount"),
        "dt": as_timestamp_ms(raw.get("dt")),
    }


def normalize_presentation(data: Any) -> dict[str, Any]:
    if not isinstance(data, dict):
        return {"title": "", "width": 1280, "height": 720, "slides": []}
    slides: list[dict[str, Any]] = []
    for position, raw in enumerate(data.get("slides") or [], start=1):
        if not isinstance(raw, dict):
            continue
        try:
            index = int(raw.get("index") or position)
        except (TypeError, ValueError):
            index = position
        if index <= 0:
            index = position
        cover = raw.get("coverAlt") or raw.get("cover") or ""
        thumbnail = raw.get("thumbnail") or cover
        slides.append(
            {
                "index": index,
                "image": str(cover),
                "thumbnail": str(thumbnail),
                "problem": sanitize_problem(raw.get("problem")),
            }
        )
    try:
        width = int(data.get("width") or 1280)
        height = int(data.get("height") or 720)
    except (TypeError, ValueError):
        width, height = 1280, 720
    return {
        "title": str(data.get("title") or ""),
        "width": width,
        "height": height,
        "slides": slides,
    }


def normalize_timeline(events: Any) -> list[dict[str, Any]]:
    if not isinstance(events, list):
        return []
    result: list[dict[str, Any]] = []
    for raw in events:
        if not isinstance(raw, dict):
            continue
        event_type = raw.get("type")
        if not event_type:
            continue
        result.append(
            {
                "type": str(event_type),
                "code": raw.get("code"),
                "title": str(raw.get("title") or ""),
                "dt": as_timestamp_ms(raw.get("dt")),
                "si": raw.get("si"),
                "total": raw.get("total"),
                "limit": raw.get("limit"),
                "prob": raw.get("prob"),
                "pres": raw.get("pres"),
            }
        )
    return result
