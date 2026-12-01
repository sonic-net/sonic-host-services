# Healthz in sonic-host-services

DLDD owns rule evaluation, fault reconciliation, and collection of concrete
diagnostic files. The independent host Healthz service consumes
`HEALTHZ_TRANSITIONS` and owns the event catalog, aggregate component health,
acknowledgement, and archives. gNOI reads metadata through host D-Bus and streams
archives. OpenConfig fault telemetry comes separately from `FAULT_INFO`.

- [`dldd/artifacts.py`](../dldd/artifacts.py) reserves an archive ID for a selected
  fault, then collects and submits files through the host D-Bus API.
- [`host_modules/healthz.py`](../host_modules/healthz.py) owns the producer API
  and archive lifecycle. [`host_modules/healthz_catalog.py`](../host_modules/healthz_catalog.py)
  consumes transitions and stores the event and component state in SQLite.

The [SONiC Healthz HLD](https://github.com/gregoryboudreau/SONiC/blob/grboudre/dldd-hld/doc/mgmt/gnmi/gnoi_healthz_hld.md)
defines the catalog, retention, producer API, and legacy diagnostic compatibility.
`sonic-gnmi` uses the OpenConfig gNOI module at v0.4.1, whose Healthz service
version is 1.3.0. See the [pinned proto](https://github.com/openconfig/gnoi/blob/v0.4.1/healthz/healthz.proto)
and [upstream Healthz design](https://github.com/openconfig/gnoi/blob/v0.4.1/healthz/README.md).
