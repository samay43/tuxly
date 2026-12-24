import type { Filesystem } from "./brain";

const UNITS = ["B", "KiB", "MiB", "GiB", "TiB", "PiB"];
const NBSP = "\u00a0";

const number = new Intl.NumberFormat(undefined, { maximumFractionDigits: 1 });
const wholeNumber = new Intl.NumberFormat(undefined, { maximumFractionDigits: 0 });
const seconds = new Intl.NumberFormat(undefined, {
  minimumFractionDigits: 1,
  maximumFractionDigits: 1,
});

/** "3.5 of 8 GiB", with both numbers in the unit of the total. */
export function formatUsage(used: number, total: number): string {
  const power = total > 0 ? Math.floor(Math.log2(total) / 10) : 0;
  const index = Math.min(power, UNITS.length - 1);
  const scale = 1024 ** index;
  const format = total / scale >= 20 ? wholeNumber : number;
  return `${format.format(used / scale)} of ${format.format(total / scale)}${NBSP}${UNITS[index]}`;
}

export function formatDuration(ms: number): string {
  return ms < 100
    ? `${wholeNumber.format(ms)}${NBSP}ms`
    : `${seconds.format(ms / 1000)}${NBSP}s`;
}

export function capitalize(text: string): string {
  return text.charAt(0).toUpperCase() + text.slice(1);
}

/**
 * Text that the user decides about, with its invisible characters shown. Some of them can turn
 * the direction around or hide a part, so that a command reads like a different one.
 */
export function revealHidden(text: string): string {
  return text.replace(/[\p{Cc}\p{Cf}\p{Zl}\p{Zp}]/gu, (char) => {
    if (char === "\n" || char === "\t") return char;
    return `[U+${char.codePointAt(0)!.toString(16).toUpperCase().padStart(4, "0")}]`;
  });
}

/** "10 minutes" or "45 seconds". */
export function formatWait(seconds: number): string {
  const minutes = Math.round(seconds / 60);
  if (seconds < 60) return seconds === 1 ? "1 second" : `${wholeNumber.format(seconds)} seconds`;
  return minutes === 1 ? "1 minute" : `${minutes} minutes`;
}

export interface Disk {
  mountPoints: string[];
  used: number;
  total: number;
  percent: number;
}

/** Btrfs mounts one device in several places, all with the same numbers. Show those once. */
export function groupDisks(filesystems: Filesystem[]): Disk[] {
  const disks = new Map<string, Disk>();
  for (const filesystem of filesystems) {
    const key = `${filesystem.device} ${filesystem.total_bytes}`;
    const disk = disks.get(key);
    if (disk) {
      disk.mountPoints.push(filesystem.mount_point);
    } else {
      disks.set(key, {
        mountPoints: [filesystem.mount_point],
        used: filesystem.used_bytes,
        total: filesystem.total_bytes,
        percent: filesystem.used_percent,
      });
    }
  }
  return [...disks.values()];
}
