import { afterEach, describe, expect, it, vi } from "vitest";
import { request } from "@/api/client";

afterEach(() => {
  localStorage.clear();
  vi.restoreAllMocks();
});

describe("API tracking request security", () => {
  it("includes credentials for anonymous tracking requests", async () => {
    const fetchMock = vi.fn().mockResolvedValue({ ok: true, json: async () => ({ impression_id: "i-1" }) });
    vi.stubGlobal("fetch", fetchMock);

    await request("/impressions/", {
      method: "POST",
      body: { decision_id: "d-1", ad_id: 1 },
      auth: false,
    });

    expect(fetchMock).toHaveBeenCalledWith(
      expect.stringContaining("/impressions/"),
      expect.objectContaining({ credentials: "include" }),
    );
    const [, options] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(options.headers).not.toHaveProperty("Authorization");
  });

  it("includes the bearer token for authenticated tracking requests without exposing it elsewhere", async () => {
    const fetchMock = vi.fn().mockResolvedValue({ ok: true, json: async () => ({ click_id: 1 }) });
    vi.stubGlobal("fetch", fetchMock);
    const token = `header.${btoa(JSON.stringify({ exp: Math.floor(Date.now() / 1000) + 600 }))}.signature`;
    localStorage.setItem("mablytic_session_v4", JSON.stringify({
      token,
      user: { id: 7 },
    }));

    await request("/clicks/", {
      method: "POST",
      body: { impression_id: "i-1", ad_id: 1 },
    });

    const [, options] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(options.credentials).toBe("include");
    expect(options.headers).toMatchObject({ Authorization: `Bearer ${token}` });
  });

  it("keeps the anonymous impression request unauthenticated and reads login credentials for the later click", async () => {
    const fetchMock = vi.fn().mockResolvedValue({ ok: true, json: async () => ({ impression_id: "i-1", click_id: 1 }) });
    vi.stubGlobal("fetch", fetchMock);

    await request("/impressions/", {
      method: "POST",
      body: { decision_id: "anonymous-decision", ad_id: 1 },
    });
    const token = `header.${btoa(JSON.stringify({ exp: Math.floor(Date.now() / 1000) + 600 }))}.signature`;
    localStorage.setItem("mablytic_session_v4", JSON.stringify({ token, user: { id: 7 } }));
    await request("/clicks/", {
      method: "POST",
      body: { impression_id: "i-1", ad_id: 1 },
    });

    const firstOptions = fetchMock.mock.calls[0]![1] as RequestInit;
    const secondOptions = fetchMock.mock.calls[1]![1] as RequestInit;
    expect(firstOptions.headers).not.toHaveProperty("Authorization");
    expect(secondOptions.headers).toMatchObject({ Authorization: `Bearer ${token}` });
  });
});
