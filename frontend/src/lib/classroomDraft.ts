export interface ProblemDraft {
  choice: string[];
  text: string;
  updatedAt: number;
}

type DraftMap = Record<string, ProblemDraft>;

const PREFIX = "ykt-classroom-draft";

function storageKey(accountId: number, lessonId: string) {
  return `${PREFIX}:${accountId}:${lessonId}`;
}

export function loadDrafts(accountId: number, lessonId: string): DraftMap {
  try {
    const raw = window.localStorage.getItem(storageKey(accountId, lessonId));
    if (!raw) return {};
    const parsed = JSON.parse(raw) as DraftMap;
    if (!parsed || typeof parsed !== "object") return {};
    return parsed;
  } catch {
    return {};
  }
}

export function saveDrafts(accountId: number, lessonId: string, drafts: DraftMap) {
  try {
    window.localStorage.setItem(
      storageKey(accountId, lessonId),
      JSON.stringify(drafts),
    );
  } catch {
    // 隐私模式/配额不足时草稿退化为内存态，不影响答题。
  }
}

export function saveDraft(
  accountId: number,
  lessonId: string,
  problemId: string,
  patch: Partial<ProblemDraft>,
): DraftMap {
  const drafts = loadDrafts(accountId, lessonId);
  const previous = drafts[problemId] || { choice: [], text: "", updatedAt: 0 };
  const next: ProblemDraft = {
    ...previous,
    ...patch,
    updatedAt: Date.now(),
  };
  if (!next.choice.length && !next.text.trim()) {
    delete drafts[problemId];
  } else {
    drafts[problemId] = next;
  }
  saveDrafts(accountId, lessonId, drafts);
  return drafts;
}

export function removeDraft(
  accountId: number,
  lessonId: string,
  problemId: string,
): DraftMap {
  const drafts = loadDrafts(accountId, lessonId);
  delete drafts[problemId];
  saveDrafts(accountId, lessonId, drafts);
  return drafts;
}

export function draftCount(drafts: DraftMap): number {
  return Object.keys(drafts).length;
}
