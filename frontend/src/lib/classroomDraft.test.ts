import { beforeEach, describe, expect, it } from "vitest";
import {
  draftCount,
  loadDrafts,
  removeDraft,
  saveDraft,
} from "./classroomDraft";

describe("classroomDraft", () => {
  beforeEach(() => {
    localStorage.clear();
  });

  it("persists and restores a draft by problem", () => {
    saveDraft(1, "l1", "p1", { choice: ["A"], text: "" });
    saveDraft(1, "l1", "p2", { choice: [], text: "简答草稿" });
    const drafts = loadDrafts(1, "l1");
    expect(drafts.p1.choice).toEqual(["A"]);
    expect(drafts.p2.text).toBe("简答草稿");
    expect(draftCount(drafts)).toBe(2);
  });

  it("removes empty drafts instead of keeping blank entries", () => {
    saveDraft(1, "l1", "p1", { choice: [], text: "x" });
    saveDraft(1, "l1", "p1", { choice: [], text: "" });
    expect(loadDrafts(1, "l1")).toEqual({});
  });

  it("removes one draft without touching others", () => {
    saveDraft(1, "l1", "p1", { choice: ["A"], text: "" });
    saveDraft(1, "l1", "p2", { choice: [], text: "b" });
    removeDraft(1, "l1", "p1");
    expect(loadDrafts(1, "l1").p1).toBeUndefined();
    expect(loadDrafts(1, "l1").p2.text).toBe("b");
  });

  it("keeps drafts isolated per lesson", () => {
    saveDraft(1, "l1", "p1", { choice: ["A"], text: "" });
    expect(loadDrafts(1, "l2")).toEqual({});
  });
});
