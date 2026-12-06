import { render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { useAsync } from "@/hooks/useAsync";

function Probe({ keyValue }: { keyValue: string }) {
  const state = useAsync(async () => {
    if (keyValue === "a") return new Promise<string>((_, reject) => {
      window.setTimeout(() => reject(new Error("old failure")), 20);
    });
    return "new data";
  }, [keyValue]);
  return <output data-testid="state">{JSON.stringify({ data: state.data, error: state.error, loading: state.loading })}</output>;
}

describe("useAsync request generations", () => {
  it("does not let an older ignored-abort request overwrite newer data or loading", async () => {
    const view = render(<Probe keyValue="a" />);
    view.rerender(<Probe keyValue="b" />);
    await waitFor(() => expect(screen.getByTestId("state")).toHaveTextContent(
      JSON.stringify({ data: "new data", error: null, loading: false }),
    ));
    await new Promise((resolve) => window.setTimeout(resolve, 30));
    expect(screen.getByTestId("state")).toHaveTextContent("new data");
    expect(screen.getByTestId("state")).not.toHaveTextContent("old failure");
  });

  it("ignores an older rejection after the newer request succeeds", async () => {
    const resolveOld = vi.fn();
    function Controlled({ keyValue }: { keyValue: string }) {
      const state = useAsync(() => keyValue === "a"
        ? new Promise<string>((_, reject) => { resolveOld.mockImplementation(() => reject(new Error("stale"))); })
        : Promise.resolve("current"), [keyValue]);
      return <output data-testid="controlled">{JSON.stringify({ data: state.data, error: state.error, loading: state.loading })}</output>;
    }
    const view = render(<Controlled keyValue="a" />);
    view.rerender(<Controlled keyValue="b" />);
    await waitFor(() => expect(screen.getByTestId("controlled")).toHaveTextContent("current"));
    resolveOld();
    await Promise.resolve();
    expect(screen.getByTestId("controlled")).not.toHaveTextContent("stale");
  });
});
