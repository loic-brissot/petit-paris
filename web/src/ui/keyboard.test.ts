import { describe, expect, it } from "vitest";
import { readKeys } from "../render/camera";
import { CAMERA_KEYS, defaultLayout, labelFor } from "./keyboard";

describe("physical keys", () => {
  it("pans with the WASD positions, whatever the layout prints on them", () => {
    expect(readKeys(new Set(["KeyW"])).fw).toBe(1);
    expect(readKeys(new Set(["KeyS"])).fw).toBe(-1);
    expect(readKeys(new Set(["KeyA"])).rt).toBe(-1);
    expect(readKeys(new Set(["KeyD"])).rt).toBe(1);
    expect(readKeys(new Set(["ArrowUp", "ArrowDown"])).fw).toBe(0);
  });

  it("rotates, tilts and zooms", () => {
    expect(readKeys(new Set(["KeyQ"])).rot).toBe(-1);
    expect(readKeys(new Set(["KeyE"])).rot).toBe(1);
    expect(readKeys(new Set(["KeyR"])).tilt).toBe(1);
    expect(readKeys(new Set(["KeyF"])).tilt).toBe(-1);
    expect(readKeys(new Set(["key:+"])).zm).toBe(-1);
    expect(readKeys(new Set(["NumpadSubtract"])).zm).toBe(1);
  });

  it("ignores the characters of letters: a typed Z does nothing on its own", () => {
    expect(readKeys(new Set(["key:z"]))).toEqual({
      fw: 0,
      rt: 0,
      zm: 0,
      rot: 0,
      tilt: 0,
    });
  });
});

describe("labels", () => {
  it("prints ZQSD on AZERTY and WASD on QWERTY", () => {
    const az = ["KeyW", "KeyA", "KeyS", "KeyD"].map((c) =>
      labelFor(c, "azerty"),
    );
    expect(az).toEqual(["Z", "Q", "S", "D"]);
    const qw = ["KeyW", "KeyA", "KeyS", "KeyD"].map((c) =>
      labelFor(c, "qwerty"),
    );
    expect(qw).toEqual(["W", "A", "S", "D"]);
    expect(labelFor("KeyQ", "azerty")).toBe("A");
  });

  it("defaults from the language and lists every camera key", () => {
    expect(defaultLayout("fr")).toBe("azerty");
    expect(defaultLayout("en")).toBe("qwerty");
    expect(CAMERA_KEYS).toHaveLength(8);
  });
});
