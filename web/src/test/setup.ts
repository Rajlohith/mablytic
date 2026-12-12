import "@testing-library/jest-dom/vitest";
import { afterEach } from "vitest";
import { cleanup } from "@testing-library/react";

// Newer Node versions expose their own experimental `localStorage` global. Without
// --localstorage-file it is undefined or throws, and it shadows jsdom's working one,
// which broke every test that touched storage. Use whatever works, else an in-memory
// Storage, so the suite behaves the same on any Node version.
function memoryStorage(): Storage {
  const data = new Map<string, string>();
  return {
    get length() { return data.size; },
    clear: () => data.clear(),
    getItem: (key: string) => (data.has(String(key)) ? data.get(String(key))! : null),
    key: (index: number) => Array.from(data.keys())[index] ?? null,
    removeItem: (key: string) => { data.delete(String(key)); },
    setItem: (key: string, value: string) => { data.set(String(key), String(value)); },
  };
}

function ensureStorage(name: "localStorage" | "sessionStorage") {
  let usable = false;
  try {
    const store = (globalThis as Record<string, unknown>)[name] as Storage | undefined;
    if (store && typeof store.clear === "function") {
      store.setItem("__probe__", "1");
      store.removeItem("__probe__");
      usable = true;
    }
  } catch {
    usable = false;
  }
  if (!usable) {
    const fallback = memoryStorage();
    for (const target of new Set([globalThis, window])) {
      Object.defineProperty(target, name, { value: fallback, configurable: true, writable: true });
    }
  }
}

ensureStorage("localStorage");
ensureStorage("sessionStorage");

afterEach(() => {
  cleanup();
  localStorage.clear();
});

// jsdom lacks these; the app only needs harmless stand-ins.
window.scrollTo = () => undefined;
