import { type ReactNode, useEffect, useMemo, useState } from "react";
import { type Connection, fetchSystem, type SystemInfo } from "../brain";
import { type Disk, formatNetwork, formatUsage, groupDisks } from "../format";
import { Icon } from "./Icon";

/** Above this, a disk is shown as nearly full. */
const NEARLY_FULL_PERCENT = 85;

function DiskUsage({ disk }: { disk: Disk }) {
  const name = disk.mountPoints.join(", ");
  return (
    <li className={disk.percent > NEARLY_FULL_PERCENT ? "disk disk-full" : "disk"}>
      <div className="disk-text">
        <span className="mono disk-name" title={name} translate="no">
          {name}
        </span>
        <span className="disk-usage">{formatUsage(disk.used, disk.total)}</span>
      </div>
      <div
        className="disk-track"
        role="meter"
        aria-label={`Space used on ${name}`}
        aria-valuemin={0}
        aria-valuemax={100}
        aria-valuenow={disk.percent}
        aria-valuetext={`${disk.percent}%`}
      >
        <div className="disk-bar" style={{ transform: `scaleX(${disk.percent / 100})` }} />
      </div>
    </li>
  );
}

function Details({ system }: { system: SystemInfo }) {
  const { distribution, kernel, cpu, memory } = system;
  const rows: [string, ReactNode][] = [];
  if (distribution.name) {
    rows.push(["Distro", [distribution.name, distribution.version].filter(Boolean).join(" ")]);
  }
  if (kernel) rows.push(["Kernel", <span className="mono">{kernel}</span>]);
  const processor = [cpu.model, cpu.threads && `${cpu.threads} threads`].filter(Boolean);
  if (processor.length > 0) rows.push(["CPU", processor.join(" · ")]);
  if (memory.used_bytes !== null && memory.total_bytes !== null) {
    rows.push(["Memory", formatUsage(memory.used_bytes, memory.total_bytes)]);
  }
  if (system.network) rows.push(["Network", formatNetwork(system.network)]);
  const disks = groupDisks(system.filesystems);
  return (
    <>
      <dl className="details">
        {rows.map(([name, value]) => (
          <div key={name}>
            <dt>{name}</dt>
            <dd>{value}</dd>
          </div>
        ))}
      </dl>
      {disks.length > 0 && (
        <ul className="disks">
          {disks.map((disk) => (
            <DiskUsage key={disk.mountPoints[0]} disk={disk} />
          ))}
        </ul>
      )}
    </>
  );
}

function Skeleton() {
  return (
    <div role="status">
      <span className="visually-hidden">Loading system details…</span>
      <div className="details" aria-hidden="true">
        {["60%", "80%", "90%", "55%", "45%"].map((width) => (
          <div key={width}>
            <span className="skeleton" />
            <span className="skeleton" style={{ width }} />
          </div>
        ))}
      </div>
      <div className="disks" aria-hidden="true">
        {[0, 1].map((key) => (
          <div key={key} className="disk">
            <div className="disk-text">
              <span className="skeleton" style={{ width: "30%" }} />
              <span className="skeleton" style={{ width: "35%" }} />
            </div>
            <div className="disk-track" />
          </div>
        ))}
      </div>
    </div>
  );
}

export function SystemPanel({ connection }: { connection: Connection | null }) {
  const [system, setSystem] = useState<SystemInfo | null>(null);
  const [failed, setFailed] = useState(false);
  const [refreshes, setRefreshes] = useState(0);
  // A new object for each load. Until it is the finished one, loading is under way.
  const current = useMemo(() => ({ connection, refreshes }), [connection, refreshes]);
  const [finished, setFinished] = useState<object | null>(null);
  const loading = connection !== null && finished !== current;

  useEffect(() => {
    if (!current.connection) return;
    let cancelled = false;
    fetchSystem(current.connection).then(
      (result) => {
        if (cancelled) return;
        setSystem(result);
        setFailed(false);
        setFinished(current);
      },
      () => {
        if (cancelled) return;
        setFailed(true);
        setFinished(current);
      },
    );
    return () => {
      cancelled = true;
    };
  }, [current]);

  return (
    <section className="card" aria-labelledby="system-title" aria-busy={loading}>
      <div className="card-header">
        <h2 id="system-title">System</h2>
        <button
          type="button"
          className="button-icon"
          aria-label="Refresh system details"
          disabled={!connection}
          onClick={() => {
            if (!loading) setRefreshes((count) => count + 1);
          }}
        >
          <Icon name="refresh" size={14} className={loading ? "spin" : undefined} />
        </button>
      </div>
      {failed && !loading && (
        <p className="card-empty" role="alert">
          {system
            ? "Couldn’t refresh these details, so they may be out of date."
            : "Couldn’t read the system details. Use the refresh button to try again."}
        </p>
      )}
      {system ? <Details system={system} /> : !failed || loading ? <Skeleton /> : null}
    </section>
  );
}
