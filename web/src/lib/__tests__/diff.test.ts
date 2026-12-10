import { describe, expect, it } from "vitest";
import { changeKind, wordDiff } from "@/lib/diff";

describe("wordDiff", () => {
  it("marks removed and added words and keeps shared ones", () => {
    const { original, suggested } = wordDiff("Fast cheap shoes", "Fast durable shoes");
    expect(original.find((p) => p.kind === "removed")?.text).toBe("cheap");
    expect(suggested.find((p) => p.kind === "added")?.text).toBe("durable");
    expect(original.map((p) => p.text).join("")).toBe("Fast cheap shoes");
    expect(suggested.map((p) => p.text).join("")).toBe("Fast durable shoes");
  });
  it("reports identical text as unchanged", () => {
    expect(wordDiff("same", "same").suggested.every((p) => p.kind === "same")).toBe(true);
    expect(changeKind("a", " a ")).toBe("unchanged");
  });
  it("classifies additions, removals and rewrites", () => {
    expect(changeKind("", "new")).toBe("added");
    expect(changeKind("old", "")).toBe("removed");
    expect(changeKind("old", "new")).toBe("rewritten");
  });
});
