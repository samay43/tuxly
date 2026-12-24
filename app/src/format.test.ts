import { expect, test } from "vitest";
import type { Filesystem } from "./brain";
import { formatDuration, formatUsage, formatWait, groupDisks, revealHidden } from "./format";

const GIB = 1024 ** 3;

function filesystem(device: string, mount_point: string, total = 100): Filesystem {
  return {
    device,
    mount_point,
    type: "btrfs",
    total_bytes: total,
    used_bytes: 50,
    available_bytes: 40,
    used_percent: 56,
  };
}

test("usage is written in the unit of the total", () => {
  expect(formatUsage(5.25 * GIB, 15.5 * GIB)).toBe("5.3 of 15.5\u00a0GiB");
  expect(formatUsage(50.6 * GIB, 72 * GIB)).toBe("51 of 72\u00a0GiB");
  expect(formatUsage(0, 0)).toBe("0 of 0\u00a0B");
});

test("short checks are shown in milliseconds", () => {
  expect(formatDuration(34)).toBe("34\u00a0ms");
  expect(formatDuration(1240)).toBe("1.2\u00a0s");
});

test("one device mounted twice is one disk, with the percentage from the brain", () => {
  const disks = groupDisks([
    filesystem("/dev/a", "/"),
    filesystem("/dev/b", "/boot"),
    filesystem("/dev/a", "/home"),
  ]);
  expect(disks.map((disk) => disk.mountPoints)).toEqual([["/", "/home"], ["/boot"]]);
  expect(disks[0]?.percent).toBe(56);
});

test("characters that could disguise a command are shown", () => {
  expect(revealHidden("rm \u202etxt.exe\u200b \u001b[2J\r")).toBe(
    "rm [U+202E]txt.exe[U+200B] [U+001B][2J[U+000D]",
  );
  expect(revealHidden("- älter\t日本\n+ neu 🙂")).toBe("- älter\t日本\n+ neu 🙂");
});

test("waiting times are in words", () => {
  expect(formatWait(600)).toBe("10 minutes");
  expect(formatWait(60)).toBe("1 minute");
  expect(formatWait(5)).toBe("5 seconds");
});
