# Real answers of smartctl

These are answers of `smartctl --json` from real disks. Serial numbers, other IDs of the disk, dates and everything that Tuxly doesn't look at were removed. The values were not changed.

| File | From |
|---|---|
| `sata-failing-over-usb.json`, `sata-cable-errors.json`, `nvme-errors.json`, `scsi-replaced-places.json`, `not-opened.json` | [AnalogJ/scrutiny](https://github.com/AnalogJ/scrutiny), [MIT license](LICENSE-scrutiny.txt), Copyright (c) 2020 Jason Kulatunga |
| `sata-healthy.json`, `sata-partly-read.json`, `nvme-healthy.json` | [prometheus-community/smartctl_exporter](https://github.com/prometheus-community/smartctl_exporter), [Apache License 2.0](LICENSE-smartctl_exporter.txt) |

The short answers inside `test_disk_health.py` are not real. They were written after the format in the manual of `smartctl`, for cases that none of these files has.
