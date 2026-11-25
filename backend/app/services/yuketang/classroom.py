from __future__ import annotations

import re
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


def _image_urls_from(value: Any) -> list[str]:
    """从可能出现的图片字段里提取 URL，兼容字符串/对象/数组三种形态。"""
    urls: list[str] = []

    def add(item: Any) -> None:
        if isinstance(item, str):
            text = item.strip()
            if text.startswith("//"):
                text = f"https:{text}"
            if text.startswith(("http://", "https://")):
                urls.append(text)
            return
        if isinstance(item, dict):
            for key in ("pic", "url", "src", "image", "thumb", "thumbnail"):
                if key in item:
                    add(item[key])
        elif isinstance(item, (list, tuple)):
            for child in item:
                add(child)

    add(value)
    return urls


def _option_image(option: dict[str, Any]) -> str | None:
    for key in ("pic", "image", "img", "src", "url"):
        value = option.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
        if isinstance(value, dict):
            nested = _image_urls_from(value)
            if nested:
                return nested[0]
    return None


def sanitize_problem(raw: Any) -> dict[str, Any] | None:
    """只保留答题所需的字段，绝不把正确答案/解析带到浏览器。"""
    if not isinstance(raw, dict):
        return None
    problem_id = (
        raw.get("problemId")
        or raw.get("problem_id")
        or raw.get("prob")
        or raw.get("sid")
        or raw.get("id")
    )
    if problem_id in (None, ""):
        return None
    try:
        problem_type = int(raw.get("problemType") or raw.get("type") or 0)
    except (TypeError, ValueError):
        problem_type = 0

    options: list[dict[str, Any]] = []
    for option in raw.get("options") or []:
        if not isinstance(option, dict):
            continue
        key = option.get("key")
        value = option.get("value")
        if key in (None, ""):
            continue
        item: dict[str, Any] = {"key": str(key), "value": str(value or "")}
        image = _option_image(option)
        if image:
            item["image"] = image
        options.append(item)

    blanks: list[dict[str, Any]] = []
    for blank in raw.get("blanks") or []:
        if not isinstance(blank, dict):
            continue
        try:
            num = int(blank.get("num") or len(blanks) + 1)
        except (TypeError, ValueError):
            num = len(blanks) + 1
        try:
            score = int(blank.get("score") or 0)
        except (TypeError, ValueError):
            score = 0
        blanks.append(
            {
                "num": num,
                "score": score,
                "caseSensitive": bool(blank.get("caseSensitive")),
                "fuzzyMatch": bool(blank.get("fuzzyMatch")),
            }
        )

    images: list[str] = []
    for key in ("pic", "pics", "image", "images", "attachment", "attachments"):
        images.extend(_image_urls_from(raw.get(key)))
    # 题干 HTML 里的 <img> 由前端安全渲染；这里额外提取一份，用于题图预览/灯箱。
    body = str(raw.get("body") or "")
    if "<img" in body.lower():
        for match in re.findall(r"""<img[^>]+src=["']([^"']+)["']""", body, re.I):
            if match.startswith("//"):
                match = f"https:{match}"
            if match.startswith(("http://", "https://")):
                images.append(match)
    deduped_images: list[str] = []
    for image in images:
        if image not in deduped_images:
            deduped_images.append(image)

    try:
        score = int(raw.get("score") or 0)
    except (TypeError, ValueError):
        score = 0
    result: dict[str, Any] = {
        "problemId": str(problem_id),
        "problemType": problem_type,
        "body": body,
        "score": score,
        "options": options,
        "blanks": blanks,
        "pollingCount": raw.get("pollingCount"),
        "dt": as_timestamp_ms(raw.get("dt")),
    }
    if deduped_images:
        result["images"] = deduped_images
    return result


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
