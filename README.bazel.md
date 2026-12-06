The native Bazel entry points mirror the original Python setup.py, Rust Cargo
release profile and data/debian/rules. Runtime archives are uncompressed.

| Producer | Public targets |
| --- | --- |
| Python 1.0 | `//:sonic-host-services.runtime`, `//:sonic-host-services.runtime_metadata` |
| Data 1.0.0 | `//:sonic-host-services-data.runtime`, `//:sonic-host-services-data.runtime_metadata` |
| Rust 1.0.0 | `//:sonic-host-services-rs.runtime`, `//:sonic-host-services-rs.runtime.debug_symbols`, `//:sonic-host-services-rs.runtime_metadata` |

The default `//:enable_host_service_on_start` matches Make's enabled setting.
Setting it to false changes only sonic-hostservice automatic enablement; both
settings preserve all units and the original no-start behavior.

Python scripts retain their original bodies and install as executable files with
`/usr/bin/python3`, matching the original Python package installer. Metadata keeps
the original requirements and testing extra. No intermediate wheel is created.

The original Cargo.toml and Cargo.lock remain unchanged for Cargo builds. Bazel
uses the shared sonic-rust-deps graph and its generated lock. The daemon selects the shared sysinfo 0.40.3 and procfs 0.18.0 targets to match Cargo.lock.
The public Common Rust target provides the application's Redis bindings;
Common owns its generated bindings and shared C++ runtime. The shared release
transition applies Cargo's opt-level 3 and codegen-units 16 throughout the
dependency graph. The FFI test checks the Common C ABI and shared Serde identity.

Run `bazel test //:installation_test //crates/procdockerstatsd-rs:locked_ffi_test`
and build the three metadata targets above. The original Azure pytest pipeline
remains the source Python test suite.

Formal consumption uses sonic-build-infra
`0.0.45-77ef625a4ddafc8cdc15f3cc6aee31eabac8a5de`, Common
`0.0.8-2a4ddd070edb719f2e969a880a5cfff711e64e72`, and sonic-rust-deps
`0.0.5-4064a814e8530300a7acbad4a9aff0621e2fb98e`.
Normal registry consumption selects these public sources without a local Common
or infrastructure override. Hosted CI remains a separate publication gate.

## Bazel-only merge queue

`Merge readiness` preserves the existing required PR checks, including their
configured app bindings, but requires only `Bazel queue validation` on
`gh-readonly-queue/master/*` commits. The queue check succeeds only after every
job in the existing Bazel workflow succeeds; skipped, cancelled, missing, or
failed jobs do not pass. Bazel remains optional on ordinary PRs.

The trusted reporter runs from the default branch, never from PR or queue
code. It checks both PR-head and test-merge results, preferring matching
test-merge results per producer when present, and reconciles on
check/status and relevant workflow events. Head results from producers
absent on the test-merge commit remain required. Only the event's affected PRs or queue SHA are
reconciled; there are no scheduled or full-repository scans. Manual runs
require a `pull_request` number; rerun the relevant CI workflow to retry
queue reconciliation. A read-only job resolves the publication SHAs first. Report jobs serialize
fresh evaluation and publication by destination SHA across PR-head,
test-merge, and manual events, with independent jobs for unrelated SHAs. Existing PR pipelines,
tests, coverage reporting, Semgrep, and CodeQL remain unchanged. Queue refs
do not run those legacy pipelines or scans; no coverage-app changes are needed.

### Administrator activation after merging

**Activation blocked:** GitHub Actions does not uniquely identify this reporter.
Another workflow can emit a check named `Merge readiness`. Do not replace
existing required checks or activate aggregate enforcement until a separately
trusted reporter identity is configured. This decision is deferred; the steps
below describe the intended rollout, not permission to activate it now.

PRs associated with the same event combine test-merge results conservatively.
Actions checks are bound to their workflow, and independent producers
cannot mask failures. PR reconciliation failures revoke known PR-head statuses without invalidating
independently evaluated queue commits; queue errors are isolated per SHA.
Event PR metadata and an independent associated-PR lookup identify affected
heads without repository-wide discovery, including test-merge-to-head mapping.
Queue readiness requires the latest Bazel merge-group run/attempt to complete
successfully and all configured gates to pass; unfinished or missing gates
cannot reuse an earlier run's success. Run metadata is rechecked after reading
the latest jobs. Delayed events from older executions cannot override
verified completion of the current run. A queue SHA also identified as a PR head in the event payload is blocked
because one status cannot represent both policies independently.
Revocation remains best effort if all target discovery or status writes fail.

1. Run the `Merge readiness` workflow on `master` with a `pull_request`
   number and verify its status on that PR. The new trusted workflow cannot be exercised from this fork PR.
2. In **every** branch protection and ruleset applying to `master`, replace
   the individual required-status entries with only `Merge readiness`, using
   GitHub Actions as the expected source. Keeping the old individual entries
   would make the queue wait for checks that intentionally do not run there.
3. Preserve required reviews and other non-CI protections, then enable
   **Require merge queue**. Use a status-check timeout that accommodates the
   longest existing Bazel job plus runner waiting and reporter reconciliation.
4. Exclude `refs/heads/gh-readonly-queue/master/*` from unrelated broad
   branch-lifecycle rulesets, or provide a suitable queue bypass, so GitHub can
   create, update, and delete its temporary refs.

Azure CI must honor the YAML branch filters, not an override that includes
queue refs.

Keep `PR_CHECKS` in `.github/scripts/merge_readiness.py` synchronized with
future changes to the mandatory PR policy. This is aggregate enforcement:
the original individual required-status settings must be replaced, not retained.

When adding Bazel jobs, also update `queue-validation.needs` in
`.github/workflows/bazel.yml` so the queue gate still requires all of them.

Recommended queue status-check timeout: **360 minutes**.
Only queue Bazel jobs are capped at 300 minutes, leaving time for runner
startup, the result gate, and reporter reconciliation. Ordinary PR and
branch jobs retain their existing 360-minute default.
