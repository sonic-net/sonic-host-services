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

Bazel reads the same Cargo.toml and Cargo.lock as Cargo. Common's Rust crate is
compiled from the rev in Cargo.lock, which must be the sonic-swss-common
module's commit; the module supplies the bindings and C++ runtime. The release
transition applies Cargo's opt-level 3 and codegen-units 16 throughout the
dependency graph. The FFI test checks the Common C ABI and shared Serde identity.

Run `bazel test //:installation_test //crates/procdockerstatsd-rs:locked_ffi_test`
and build the three metadata targets above. The original Azure pytest pipeline
remains the source Python test suite.

Formal consumption uses sonic-build-infra
`0.0.45-77ef625a4ddafc8cdc15f3cc6aee31eabac8a5de`, Common
`0.0.8-2a4ddd070edb719f2e969a880a5cfff711e64e72`.
Normal registry consumption selects these public sources without a local Common
or infrastructure override. Hosted CI remains a separate publication gate.
