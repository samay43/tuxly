import type { Filesystem, NetworkConnection } from "./brain";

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

const NETWORK_TYPES: Record<string, string> = {
  wifi: "Wi-Fi",
  ethernet: "Ethernet",
  wireguard: "VPN",
  tun: "VPN",
};

/** "Wi-Fi (Home), Ethernet" */
export function formatNetwork(network: NetworkConnection[]): string {
  if (network.length === 0) return "Not connected";
  return network
    .map(({ type, state, name }) => {
      const label = NETWORK_TYPES[type] ?? type;
      return `${label}${name ? ` (${name})` : ""}${state === "connecting" ? " connecting…" : ""}`;
    })
    .join(", ");
}

export function formatDuration(ms: number): string {
  return ms < 100
    ? `${wholeNumber.format(ms)}${NBSP}ms`
    : `${seconds.format(ms / 1000)}${NBSP}s`;
}

export function capitalize(text: string): string {
  return text.charAt(0).toUpperCase() + text.slice(1);
}

/** Whatever has no shape of its own, apart from the normal space, tab and new line. */
const INVISIBLE = /(?![ \t\n])[\p{Cc}\p{Cf}\p{Z}\p{Default_Ignorable_Code_Point}\u2800]/gu;
/** Accents and the like, which the browser draws on top of the letter before them. */
const MARKS = /\p{M}{3,}/gu;
/** Marks that fit any letter. No language needs three of them, but Hindi needs three of its own. */
const GENERAL_MARK = /\p{Script=Inherited}/gu;
/** Burmese and Tibetan have up to five. */
const MANY_MARKS = 6;
/** In columns. Wider than the gaps in a list of packages. */
const WIDE_GAP = 80;

function codeOf(char: string): string {
  return `[U+${char.codePointAt(0)!.toString(16).toUpperCase().padStart(4, "0")}]`;
}

/**
 * Text that the user decides about, with everything shown that could hide or disguise a part of
 * it: invisible characters, ones that turn the direction around, piles of accents that cover the
 * lines around them, and gaps that push the rest away.
 */
export function revealHidden(text: string): string {
  return text
    .replace(INVISIBLE, codeOf)
    .replace(MARKS, (marks) => {
      const chars = [...marks];
      const general = marks.match(GENERAL_MARK)?.length ?? 0;
      return general >= 3 || chars.length >= MANY_MARKS ? chars.map(codeOf).join("") : marks;
    })
    .replace(/[ \t]{10,}/g, (gap) => {
      const width = gap.length + 7 * (gap.split("\t").length - 1);
      return width < WIDE_GAP ? gap : ` [gap of ${gap.length} characters] `;
    });
}

const time = new Intl.DateTimeFormat(undefined, { dateStyle: "medium", timeStyle: "short" });

/** A time from the brain, in the user's own time zone. */
export function formatTime(iso: string): string {
  return time.format(new Date(iso));
}

/** "1 line" or "38 lines". */
export function countLines(text: string): string {
  const lines = text.replace(/\n$/, "").split("\n").length;
  return lines === 1 ? "1 line" : `${wholeNumber.format(lines)} lines`;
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
