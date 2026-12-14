# vps-kit

English | [简体中文](https://github.com/alieismy/vps-kit/blob/main/README.zh-CN.md)

[![CI](https://github.com/alieismy/vps-kit/actions/workflows/ci.yml/badge.svg)](https://github.com/alieismy/vps-kit/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

`vps-kit` is a command-line toolkit for Linux VPS administrators, providing 3X-UI traffic counter resets and scheduling, plus REALITY candidate discovery and verification.

The repository includes Python source, synthetic tests, offline packaging tools, and operating documentation. It does not install or upgrade 3X-UI/Xray, create proxy nodes, or change the provider's traffic billing. Traffic resets affect **3X-UI panel counters**.

> The Chinese original is `README.zh-CN.md` in the source tree. The documentation under `doc/` is in Chinese.

**[Download v0.5.0a8 Alpha](https://github.com/alieismy/vps-kit/releases/tag/v0.5.0a8)** · [Installation](#installation) · [Project status](#project-status)

## Features

1. **`traffic`: 3X-UI traffic counter resets and scheduling.** Resets the counters of one local VLESS inbound and its clients at specified billing boundaries, with configuration validation, execution records, pause/resume, installation, upgrades, and migration from known legacy scripts.
2. **`reality`: REALITY candidate discovery and verification.** The new `recommend` command takes a VPS IPv4 address and physical location, discovers and verifies candidates, then ranks those that meet the technical requirements with a preference for the same ASN (autonomous system number). See [selection policy and commands across VPS hosts](doc/reality-target-strategy.md). `discover` searches public data for candidates in the same ASN or at nearby institutions; `verify` checks DNS/ASN, TLS, and HTTP from the execution host. The original `probe` command remains available for TLS baseline checks of a specified Target/SNI pair.

| Capability | Behavior |
|---|---|
| Monthly calendar | Calculates boundaries from a day and time in an IANA timezone, retaining short-month and daylight-saving checks |
| Fixed 30-day periods | Calculates billing periods every `2592000` seconds from an immutable UTC anchor; wakes daily and resets only at an eligible boundary |
| Objects and quotas | One managed task per host, one local VLESS inbound, and 1–16 clients; checks IDs/UUIDs, the complete client set, individual quotas, and the shared inbound quota |
| Recovery policies | `stop` requires the enabled state to satisfy the contract; `quota-recovery` permits recovery only when the object's own finite quota is exhausted and the required conditions hold; `hold` keeps it disabled without resetting |
| Duplicate prevention | Persists intent before writes and sends at most one request per step in an authorized period; uncertain results block further execution and cannot be retried automatically |
| Lifecycle | Configuration plans, pause/resume, audits, whole-package upgrades, credential rotation, and file rollback |
| Legacy takeover | Accepts only reviewed VMISS r2 and VMRack 35/49 sources; forward takeover from legacy sources remains limited to official `3.7.0` |

## Scope

| Use | Requirements |
|---|---|
| Offline configuration, calendars, and synthetic tests | Python 3.11+ and IANA timezone data accessible to `zoneinfo`; also runs on Windows |
| REALITY probe | CPython/OpenSSL 3 with TLS 1.3, ALPN, X25519, and a certificate trust store; official CPython 3.11.4+ is recommended, while distribution builds are judged by actual capability checks; no OpenSSL CLI required |
| Local traffic management | Linux, root, systemd as PID 1, systemd 252+, Python 3.11+, curl, and tzdata; target operating systems are Debian 12/13 and Ubuntu 24.04 LTS |
| Panel | Exact official versions `3.7.0`, `3.10.2`, and `3.11.0`; unknown versions, custom suffixes, and `3.7.0+traffic.2` are rejected |

On Linux, system `tzdata` normally provides timezone data. Prepare suitable data in advance for Windows development environments. Missing data or an invalid name returns `TIMEZONE_DATA_OR_NAME`; the tool does not install dependencies itself. See the [CLI reference](doc/cli.md#reality-候选探针) for probe capability requirements.

## Installation

Download the [program ZIP](https://github.com/alieismy/vps-kit/releases/download/v0.5.0a8/vps-kit-0.5.0a8.zip) and [SHA256 file](https://github.com/alieismy/vps-kit/releases/download/v0.5.0a8/vps-kit-0.5.0a8.zip.sha256) from the [v0.5.0a8 prerelease](https://github.com/alieismy/vps-kit/releases/tag/v0.5.0a8). Check the digest against the release notes before extracting to a new directory. GitHub’s automatic `Source code` archives lack the manifest required for managed installation or upgrade.

The published ZIP preserves the tested build byte for byte. Its bundled documentation still describes the release candidate and links to the [previous a6 release](https://github.com/alieismy/vps-kit/releases/tag/v0.5.0a6). Use the release page above for a8. Historical a2 lacks 3.11.0 support. The a3 local `originNodeGuid` defect and the empty task inventory issue were fixed by a6, which incorporated the unpublished a4 and a5 fixes.

The Python runtime code uses only the standard library; no `pip install` is needed, and no pip console script is registered. Run the following commands from the source root. On Linux, replace `python` with `python3`.

When using the companion assets for the VMISS/VMRack first-installation manuals, download the separate [v0.5.0a6-support-r1 companion revision](https://github.com/alieismy/vps-kit/releases/tag/v0.5.0a6-support-r1). It fixes the outer tar permissions and contains the byte-for-byte original a6 program ZIP. The program version is unchanged; managed deployments do not need reinstallation or repeated activation for this revision. Companion tags are not program upgrade versions.

## Usage

Use `traffic advance-plan → prepare → apply` to move a monthly reset to an earlier time on the same local date while preserving task identity, counters, quotas, and history. `prepare` pauses scheduling. Check the new boundary after `apply` before using `resume`. The [upgrade and monthly schedule guide](doc/schedule-advance.md) covers a5/a6/a7 upgrades to a8. It also preserves the November 7, 2026 operator reports for VMISS Basic and Core on a7, recorded before their first scheduled resets.

| Goal | Entry point | What happens |
|---|---|---|
| Use the Chinese terminal menu | `python3 -B bin/vps-kit menu` from a8 or `/usr/local/bin/vps-kit menu` on a managed a8 installation ([menu guide](doc/cli.md#交互菜单)) | Compare the current SNI with REALITY candidates, inspect traffic status and history, or choose an explicit setup or timer operation. Opening the menu does not access the network or read credentials |
| Prepare a REALITY report for sharing | [Offline export](doc/cli.md#离线导出分享副本) with `python -B bin/vps-kit reality redact --from-report private.json --output share.json` | Creates a new copy without the VPS IPv4 and location fields. Review the remaining candidate names, addresses, ASNs, and times before sharing |
| Try the traffic tool | [traffic: offline walkthrough](#traffic-offline-walkthrough) | Reads synthetic repository data, with no network access or system changes |
| Check a candidate Target/SNI pair | [REALITY: candidate discovery and probing](#reality-candidate-discovery-and-probing) | Performs DNS/TCP/TLS probes and outputs JSON |
| Prepare traffic resets for your VPS | [traffic: configuration and deployment](#traffic-configuration-and-deployment) | Prepares a real configuration for staged verification and installation |
| Check the third VMRack host's schedule | [Three VMRack VPS hosts](#three-vmrack-vps-hosts) | Checks the name, timezone, 30-day period, and first boundary |
| Develop, validate, or build an offline package | [Development and packaging](#development-and-packaging) | Runs local tests or creates a new ZIP; does not publish or deploy |
| Look up all options | `python -B bin/vps-kit traffic <action> --help` | Prints help only; see the [CLI reference](doc/cli.md) for the complete action index |

### traffic: offline walkthrough

```powershell
python -B bin/vps-kit --version
python -B bin/vps-kit traffic --help
python -B bin/vps-kit traffic validate-config --config doc/fixtures/3.11.0/config.json
python -B bin/vps-kit traffic discover --config doc/fixtures/3.11.0/config.json --fixture doc/fixtures/3.11.0/panel.json
python -B bin/vps-kit traffic inspect-state --config doc/fixtures/3.11.0/config.json --state doc/fixtures/3.11.0/ledger.json
python -B bin/vps-kit traffic calendar --config doc/fixtures/3.11.0/config.json
python -B bin/vps-kit traffic units --config doc/fixtures/3.11.0/config.json
```

These commands do not read real credentials, send HTTP requests, or modify timers/services; `units` only prints unit text. The a8 download and source both report `0.5.0a8`. Subsequent output includes help, `CONFIG_VALID`, `READ_CONTRACT_PASS`, `STATE_CONTRACT_VALID`, a calendar preview, and unit text. Synthetic discovery should report `evidence_mode=SYNTHETIC`, `http_calls=0`, and `read_calls=5`. Completed periods in the sample ledger are test data only.

### traffic: configuration and deployment

Read the [3.11.0 synthetic configuration](doc/fixtures/3.11.0/config.json) for the complete JSON structure, [P1](doc/p1-contract.md) for the field contract, and the [VMRack contract](doc/vmrack-contract.md) for fixed periods. The sample `.invalid` addresses, UUIDs, host digests, and quotas must not be used directly in a real deployment.

Check the following when preparing a configuration:

- `task_id`, `host_id_sha256`, and `panel_binding_id`: stable task, host, and panel bindings.
- `panel`: the exact version, local panel URL, and loopback connection address; keep the token in a separate protected file.
- `inbound` and `clients`: the real inbound and complete client identities, quotas in bytes, and recovery policies; display names cannot replace IDs/UUIDs.
- `schedule`: monthly calendars use v1 or v2; fixed 30-day periods use `vps-kit.traffic.config/v2` with an explicit anchor and first permitted boundary.
- `provider`: provider units, metering model, reserve, and budgets for other workloads. The tool validates the declared budget relationships; it does not prove that provider metering equals panel metering.

Use the following sequence. Perform writes on the target host only after isolated acceptance and recovery preparation are complete:

1. Use `validate-config`, `calendar`, and `units` offline to check the configuration, billing boundaries, and units.
2. On the target Linux host, use `status` to check the environment, then `discover --local --token-file …` to read the bound objects. It does not select or create an inbound.
3. For initial installation or legacy takeover, use `deployment-plan → deployment-apply`; select `--activation paused` for the candidate first. See [P3](doc/p3-contract.md) and the [VMRack takeover contract](doc/vmrack-contract.md) for options and evidence files.
4. After installation, use `deployment-audit`, `check`, and `audit` to check files, panel conditions, and history. Explicitly `resume` only after the conditions are met; use `pause` for routine suspension.
5. For later configuration changes, program upgrades, and panel version changes, follow [Upgrading](#upgrading).

`execute` is the natural billing-boundary entry point, restricted by systemd invocation identity; it cannot be used to reset counters immediately by hand. Missed periods are not caught up automatically. Lost responses, late commits, or damaged history require a manual audit. File rollback preserves the ledger and counters and leaves scheduling paused; it does not mean automation has resumed. See the [CLI action table](doc/cli.md) for all side effects and options.

### REALITY: candidate discovery and probing

In a8, `reality discover` uses a VPS IPv4 address and public data to find candidates in the same ASN or at nearby universities and research facilities. Run `reality verify` on the VPS to check them. The original `probe` behavior is retained, and proxy configuration is not changed automatically. The older a6 package includes only `probe` for REALITY. See [candidate discovery and verification](doc/cli.md#reality-候选发现与验证基础版) for the full workflow, scope budgets, and exit codes.

Target is the actual `domain:port` or `IP:port` endpoint to connect to; SNI is the server name sent in the TLS handshake. Test them as a pair. A successful result for one domain cannot be applied to another IP address.

The domains below illustrate input syntax only; they are neither recommendations nor verified targets. Execution makes network connections and outputs JSON by default; redirection saves the output to a local file:

```powershell
python -B bin/vps-kit reality probe --help
python -B bin/vps-kit reality probe --target example.com:443 --sni example.com
python -B bin/vps-kit reality probe --target example.com:443 --sni example.com > probe-result.json
```

If you already have a RealiTLScanner v0.2.3 CSV, explicitly load and recheck it; `candidates.csv` is a file you supply:

```powershell
python -B bin/vps-kit reality probe --from-scanner candidates.csv --port 443 > probe-result.json
```

The probe checks each address for TLS 1.3, X25519, ALPN h2, the certificate chain, validity period, and SAN name matching. Inspect the individual results: `BASELINE_PASS` means the current baseline passed, `BASELINE_FAIL` means a definite mismatch, and `INCOMPLETE` means evidence is incomplete. Top-level `PROBE_COMPLETE` means only that the process finished. Exit codes `0/1/2` mean all baselines passed, at least one failed or incomplete result, and an input/environment/runtime error, respectively. See [result boundaries](doc/cli.md#检查与结果边界).

The `probe` command does not send HTTP requests, modify the panel or Xray, or run a scanner. After TLS passes, HTTP behavior and Xray/client connections still need verification on the actual VPS. A pass does not establish long-term stability or resistance to blocking. See the [installation and manual recheck guide](doc/cli.md#vps-安装与七地区人工复验) for candidates in seven regions and manual checks; its installation commands are pinned to `0.5.0a6`.

## Upgrading

For configuration changes, use revision+1 with `plan → prepare → apply`. For program updates, use a whole-package `--kind upgrade` transaction instead of overwriting the active directory. **A tool upgrade is not a panel upgrade**: a panel version change also requires a configuration revision and a review of fields/history; changing only the version string is insufficient.

File rollback preserves the ledger and counters and leaves scheduling paused. The [upgrade guide](doc/schedule-advance.md) covers package identity, plan confirmation, and the difference between restoring a compatible a7 release and restoring files when the previous program cannot read the history. An upgrade alone leaves the existing schedule in place. The [CLI reference](doc/cli.md#7-已有受管-traffic-的整包升级) covers the historical a6 procedure.

## Recorded requirements

### Three VMRack VPS hosts

The fixed-period requirements contain three entries. The third host's name is confirmed as **`L1.VPS.1C1G.Base`**, formerly `VMRack-18`. These are recorded requirements, not confirmation that tasks are installed or active. The first two retain their historical labels and anchors; their actual state still needs checking on site.

| Entry | Name / historical label | Reset anchor (Asia/Singapore) | UTC |
|---|---|---|---|
| 1 | VMRack-35 | 2026-11-09 09:50:00 | `2026-11-09T01:50:00Z` |
| 2 | VMRack-49 | 2026-11-20 10:35:00 | `2026-11-20T02:35:00Z` |
| 3 | **L1.VPS.1C1G.Base / VMRack-18** | **2026-11-16 10:05:00** | **`2026-11-16T02:05:00Z`** |

VMRack resets metered VPS traffic every 30 days from purchase or renewal. Use `fixed-interval` with `2592000` seconds and the provider-confirmed UTC anchor for all three hosts. For imported VMRack tasks, the tool enforces the original anchor and the earliest reset allowed at takeover. For a native installation, check the instance’s `traffic.reset_at` (Unix seconds). If the field is absent, confirm the reset time with VMRack before setting the anchor. [VMRack billing](https://www.vmrack.net/docs/vps/billing) · [Instance details](https://www.vmrack.net/developer/cloud-vps/cloud-vps-detail)

From the third host's recorded anchor, the next two boundaries fall on December 16, 2026 and January 15, 2027 at 10:05:00 Singapore time. To check the conversion, run

```powershell
python -B bin/vps-kit traffic anchor --local-time '2026-11-16 10:05:00' --timezone Asia/Singapore
```

The output should include `anchor_utc=2026-11-16T02:05:00Z` and `authorization=NOT_GRANTED`. See the [requirements supplement](doc/vmrack-contract.md#第三台-vps-需求补充2026-11-04) for the third host's v2 `schedule` example, first-period rules, and quota status. Historical values of 1000/500/500 GiB remain budget candidates; confirming the name does not verify actual quotas. This entry uses native fixed periods; unknown legacy scripts cannot be migrated automatically.

## Project status

**`0.5.0a8` is an Alpha prerelease.** The [three-stage workflow](doc/cli.md#三阶段入口) supports monthly and fixed N-day billing periods. `traffic preflight → apply → verify` reuses the existing installation and maintenance operations. These stages preserve counters and leave quota changes to the operator. The a8 menu shows the next authorized period, the actual timer wakeup and recorded history separately. Exact supported panel versions remain `3.7.0`, `3.10.2`, and `3.11.0`. See the [compatibility notes](doc/3x-ui-3.11.0-compatibility.md).

Current evidence covers source checks and synthetic tests for all three panel adapters. Linux permissions/flock/fsync, systemd/cgroup, real 3X-UI POST requests, database upgrades, natural billing boundaries, and proxy workloads still require acceptance in the target environment. Historical test records apply only to the version tested at the time; see the [compatibility notes](doc/3x-ui-3.11.0-compatibility.md) for the scope of the added 3.11.0 support.

## Development and packaging

```powershell
python -B tests/run.py
python -B tests/loopback_transport.py
python -B tests/reality_loopback.py
python -B bin/vps-kit traffic package-build --help
python -B bin/vps-kit traffic package-verify --help
```

The full offline regression suite blocks external network access and uses test doubles for panel writes and system management. The two loopback tests listen temporarily on the local host only. See [CONTRIBUTING](CONTRIBUTING.md) for test methods and CI boundaries. The packaging tool creates a manifest-bearing ZIP from a fixed file list; it does not download dependencies, publish, or deploy. Updates on managed hosts must use a whole-package transaction instead of overwriting the active directory.

To reproduce the public ZIP, build from a clean checkout of [`v0.5.0a8`](https://github.com/alieismy/vps-kit/tree/v0.5.0a8). Later documentation changes affect the ZIP digest even when the program version is unchanged. The Chinese README is available in the source repository only.

To build an offline package, run the following from the repository root. The output file must not already exist. Replace the placeholder in the verification command with the `sha256` value from the build output. The package includes synthetic examples for all three panel versions; they are not production configurations:

```powershell
python -B bin/vps-kit traffic package-build --source . --output vps-kit-0.5.0a8.zip
python -B bin/vps-kit traffic package-verify --package vps-kit-0.5.0a8.zip --expect-sha256 '<sha256 from build output>'
```

| Path | Contents |
|---|---|
| `bin/vps-kit` | Unified CLI entry point |
| `src/vps_kit/traffic/` | Configuration, scheduling, panel adapters, execution/history, deployment, and migration |
| `src/vps_kit/reality/` | Candidate input, TLS probes, and command output |
| `tests/` | Synthetic contracts, fault injection, and local loopback tests |
| `doc/` | User documentation, implementation contracts, pinned upstream evidence, and historical reviews/acceptance plans |

## Documentation

The following documents are in Chinese.

| Document | Contents |
|---|---|
| [Documentation index](doc/README.md) | User documentation, implementation contracts, and historical records |
| [CLI reference](doc/cli.md) | All commands, options, side effects, and result boundaries |
| [3X-UI compatibility notes](doc/3x-ui-3.11.0-compatibility.md) | Exact version adaptation and verification boundaries |
| [Monthly schedule guide](doc/schedule-advance.md) | Verify the candidate package, upgrade from a5/a6/a7, and check the next authorized boundary before any separate schedule change |
| [REALITY selection policy](doc/reality-target-strategy.md) | Candidate recommendation policy and commands across VPS hosts |
| [Development and contributing](CONTRIBUTING.md) | Development environment, validation entry points, and CI boundaries |
| [Changelog](CHANGELOG.md) | Version changes |

## Feedback

Report bugs and suggestions in [GitHub Issues](https://github.com/alieismy/vps-kit/issues), with a minimal, redacted reproduction. Report security vulnerabilities privately as described in [SECURITY.md](SECURITY.md). Do not publish tokens, complete production configurations, databases, or raw logs.

## License

Project code, documentation, and authorized legacy-script test materials are licensed under the [MIT License](LICENSE), attributed to `alieismy`. JSON fixtures are independently constructed synthetic data. Legacy-script fixtures are authorized, redacted compatibility-test materials; their bytes are read without executing Bash. See the [fixture notes](tests/traffic/fixtures/README.md).

This project independently implements an API client and does not distribute 3X-UI in its package. Upstream [v3.7.0](https://github.com/MHSanaei/3x-ui/blob/v3.7.0/LICENSE), [v3.10.2](https://github.com/MHSanaei/3x-ui/blob/v3.10.2/LICENSE), and [v3.11.0](https://github.com/MHSanaei/3x-ui/blob/v3.11.0/LICENSE) use GPLv3; this project's MIT declaration does not replace the upstream license. See the pinned [source evidence](doc/p1-source-evidence.json). The REALITY probe contains no SNIProbe or RealiTLScanner implementation. Reading CSV output from [RealiTLScanner v0.2.3](https://github.com/XTLS/RealiTLScanner/tree/e5e114747aa8c6dfa4b394a0782f241bf72bdce6) does not mean distributing that software; its upstream license is MPL-2.0.
