import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { setCsrfToken } from "../api";
import { ClassroomTelemetry } from "./classroomTelemetry";

describe("ClassroomTelemetry", () => {
  beforeEach(() => {
    setCsrfToken("csrf-test");
  });

  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("does not send before trace is enabled", async () => {
    const fetchMock = vi.fn().mockResolvedValue(new Response(null, { status: 200 }));
    vi.stubGlobal("fetch", fetchMock);
    const telemetry = new ClassroomTelemetry(1, "l1");
    telemetry.log("join_success", { source: 21 });
    await telemetry.flush();
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("batches events and redacts answer text", async () => {
    const fetchMock = vi.fn().mockResolvedValue(new Response(null, { status: 200 }));
    vi.stubGlobal("fetch", fetchMock);
    const telemetry = new ClassroomTelemetry(1, "l1");
    telemetry.enable();
    telemetry.log("submit_start", { problem_id: "p1", answer: "秘密" });
    await telemetry.flush();

    expect(fetchMock).toHaveBeenCalledTimes(1);
    const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(url).toBe("/api/accounts/1/lessons/l1/classroom/trace-events");
    expect((init.headers as Record<string, string>)["X-CSRF-Token"]).toBe("csrf-test");
    const body = JSON.parse(String(init.body)) as {
      session_id: string;
      events: Array<{ event: string; data: Record<string, unknown> }>;
    };
    expect(body.session_id).toBeTruthy();
    expect(body.events[0].event).toBe("submit_start");
    expect(body.events[0].data.problem_id).toBe("p1");
    expect(body.events[0].data.answer).toBe("<redacted:text len=2>");
  });
});
