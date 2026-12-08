import { beforeEach, describe, expect, it, vi } from "vitest";

import {
  CHAT_WIDE_MODE_CHANGE_EVENT,
  getChatWideModePreference,
  setChatWideModePreference,
} from "./chatLayoutPreference";

describe("chatLayoutPreference", () => {
  beforeEach(() => {
    localStorage.removeItem("AIArb_chat_wide_mode");
    vi.restoreAllMocks();
  });

  it("defaults to normal width", () => {
    expect(getChatWideModePreference()).toBe(false);
  });

  it("persists and clears wide mode", () => {
    setChatWideModePreference(true);
    expect(getChatWideModePreference()).toBe(true);

    setChatWideModePreference(false);
    expect(getChatWideModePreference()).toBe(false);
    expect(localStorage.getItem("AIArb_chat_wide_mode")).toBeNull();
  });

  it("notifies the mounted chat when the preference changes", () => {
    const listener = vi.fn();
    window.addEventListener(CHAT_WIDE_MODE_CHANGE_EVENT, listener);

    setChatWideModePreference(true);

    expect(listener).toHaveBeenCalledOnce();
    window.removeEventListener(CHAT_WIDE_MODE_CHANGE_EVENT, listener);
  });

  it("does not throw when storage is unavailable", () => {
    vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => {
      throw new Error("denied");
    });

    expect(() => setChatWideModePreference(true)).not.toThrow();
  });
});
