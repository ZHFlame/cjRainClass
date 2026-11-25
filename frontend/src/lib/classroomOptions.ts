import type { ClassroomOption } from "../types";

export function optionText(option: ClassroomOption) {
  return option.value.replace(/<[^>]+>/g, " ").replace(/\s+/g, " ").trim();
}

export function hasOptionPositions(options: ClassroomOption[]) {
  return (
    options.length >= 2 &&
    options.every(
      (option) => Number.isFinite(option.left) && Number.isFinite(option.top),
    )
  );
}

/**
 * 按课件中的视觉位置排序：先从上到下，同一行再从左到右。
 * 两列 PPT 的 options 顺序通常是列优先（A 左上、B 左下、C 右上、D 右下），
 * 直接竖排会让用户觉得 B/C 反了；排序后按行优先展示。
 */
export function orderOptionsByPosition(options: ClassroomOption[]) {
  if (!hasOptionPositions(options)) return options;
  return [...options].sort((left, right) => {
    const topDelta = Number(left.top) - Number(right.top);
    if (Math.abs(topDelta) > 1) return topDelta;
    return Number(left.left) - Number(right.left);
  });
}

export function isTwoColumnLayout(options: ClassroomOption[]) {
  if (!hasOptionPositions(options) || options.length < 4) return false;
  const rows: number[] = [];
  const columns: number[] = [];
  for (const option of options) {
    const top = Number(option.top);
    const left = Number(option.left);
    if (!rows.some((value) => Math.abs(value - top) < 40)) rows.push(top);
    if (!columns.some((value) => Math.abs(value - left) < 80)) columns.push(left);
  }
  return rows.length >= 2 && columns.length === 2;
}
