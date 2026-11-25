from __future__ import annotations

import html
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


def _number(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if number != number or number in (float("inf"), float("-inf")):
        return None
    return number


def _plain_text(value: Any) -> str:
    text = re.sub(r"<[^>]+>", "", str(value or ""))
    text = html.unescape(text).replace("\u00a0", " ").replace("\u3000", " ")
    return re.sub(r"\s+", "", text)


_OPTION_LABEL_PREFIX = re.compile(r"^[A-Za-z][.、．:：]\s*")


def _option_positions(
    options: list[dict[str, Any]],
    shapes: Any,
    bullets: Any,
) -> None:
    """根据课件形状坐标给选项补上视觉位置。

    雨课堂的 PPT 选项可能是两列布局：接口 options 的顺序是列优先（A 左上、
    B 左下、C 右上、D 右下），而用户阅读时按行优先理解，于是 B/C 看起来被
    交换。前端拿到 left/top 后可以按课件位置重新排列选项，避免选错。
    """
    candidates: list[tuple[str, float, float, float, float]] = []
    if isinstance(shapes, list):
        for shape in shapes:
            if not isinstance(shape, dict):
                continue
            raw_text = shape.get("Text") or shape.get("text")
            if not isinstance(raw_text, str) or not raw_text.strip():
                continue
            text = _OPTION_LABEL_PREFIX.sub("", _plain_text(raw_text))
            left = _number(shape.get("Left"))
            if left is None:
                left = _number(shape.get("left"))
            top = _number(shape.get("Top"))
            if top is None:
                top = _number(shape.get("top"))
            if not text or left is None or top is None:
                continue
            width = _number(shape.get("Width"))
            if width is None:
                width = _number(shape.get("width"))
            height = _number(shape.get("Height"))
            if height is None:
                height = _number(shape.get("height"))
            candidates.append(
                (text, left, top, width or 0.0, height or 0.0)
            )

    for option in options:
        value_text = _plain_text(option.get("value"))
        if not value_text or not candidates:
            continue
        matches = [item for item in candidates if item[0] == value_text]
        if not matches:
            # 兼容选项文字前后还带编号、括号说明等情况。
            matches = [
                item
                for item in candidates
                if (item[0].endswith(value_text) or value_text.endswith(item[0]))
                and abs(len(item[0]) - len(value_text)) <= 6
            ]
        if not matches:
            continue
        best = min(matches, key=lambda item: len(item[0]))
        option["left"] = round(best[1], 2)
        option["top"] = round(best[2], 2)
        option["width"] = round(best[3], 2)
        option["height"] = round(best[4], 2)

    # 文字匹配失败时，用上游给出的选项气泡位置兜底；有位置总比没有好。
    bullet_map: dict[str, dict[str, Any]] = {}
    if isinstance(bullets, list):
        for bullet in bullets:
            if not isinstance(bullet, dict):
                continue
            label = str(bullet.get("label") or "").strip()
            if label:
                bullet_map.setdefault(label, bullet)
    for option in options:
        if "left" in option:
            continue
        bullet = bullet_map.get(str(option.get("key")))
        if not bullet:
            continue
        left = _number(bullet.get("left"))
        top = _number(bullet.get("top"))
        if left is None or top is None:
            continue
        option["left"] = round(left, 2)
        option["top"] = round(top, 2)
        width = _number(bullet.get("width"))
        height = _number(bullet.get("height"))
        if width is not None:
            option["width"] = round(width, 2)
        if height is not None:
            option["height"] = round(height, 2)


def sanitize_problem(raw: Any, *, shapes: Any = None) -> dict[str, Any] | None:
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

    _option_positions(options, shapes, raw.get("bullets"))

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
                "problem": sanitize_problem(
                    raw.get("problem"), shapes=raw.get("shapes")
                ),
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
