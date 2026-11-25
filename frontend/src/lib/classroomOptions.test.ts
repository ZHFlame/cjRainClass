import { describe, expect, it } from "vitest";
import {
  isTwoColumnLayout,
  orderOptionsByPosition,
} from "./classroomOptions";
import type { ClassroomOption } from "../types";

function option(
  key: string,
  value: string,
  left: number,
  top: number,
): ClassroomOption {
  return { key, value, left, top };
}

describe("classroom option layout", () => {
  it("orders column-major two-column options by visual row", () => {
    const options = [
      option("A", "一直增大", 180, 338),
      option("B", "先增大后减小", 180, 405),
      option("C", "一直减小", 567, 345),
      option("D", "先减小后增大", 567, 409),
    ];
    expect(orderOptionsByPosition(options).map((item) => item.key)).toEqual([
      "A",
      "C",
      "B",
      "D",
    ]);
    expect(isTwoColumnLayout(options)).toBe(true);
  });

  it("keeps vertical options unchanged", () => {
    const options = [
      option("A", "甲", 120, 220),
      option("B", "乙", 120, 290),
      option("C", "丙", 120, 360),
      option("D", "丁", 120, 430),
    ];
    expect(orderOptionsByPosition(options).map((item) => item.key)).toEqual([
      "A",
      "B",
      "C",
      "D",
    ]);
    expect(isTwoColumnLayout(options)).toBe(false);
  });

  it("leaves options without positions in API order", () => {
    const options: ClassroomOption[] = [
      { key: "A", value: "甲" },
      { key: "B", value: "乙" },
    ];
    expect(orderOptionsByPosition(options).map((item) => item.key)).toEqual([
      "A",
      "B",
    ]);
  });
});
