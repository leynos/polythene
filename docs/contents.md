# Documentation contents

This file is the index of Polythene's documentation. Every document is listed
once, with a short note on why a reader would open it. Begin with
[this index](contents.md) itself; everything else is grouped by purpose.

## Guides

- [Users' guide](users-guide.md) - how to install, configure and operate the
  `polythene` CLI, and what each command guarantees.
- [Developers' guide](developers-guide.md) - architecture, package layout,
  testing strategy, local workflow, and the quality gates.
- [Scripting standards](scripting-standards.md) - how to write the small PyPI-
  and estate-facing scripts that drive Cuprum, Cyclopts and `pathlib`.

## Design and decisions

- [Design document](polythene-design.md) - the trade-offs behind the current
  shape of the package.
- [ADR 001: adopt the shared CV-005 contract library](adrs/adr-0001-adopt-the-shared-cv005-contract-library.md)
  - why the repository checks the CV-005 contracts.
- [ADR 002: attested reconciled release pipeline](adrs/adr-0002-attested-reconciled-release-pipeline.md)
  - how releases are built, attested and reconciled against PyPI.
- [ADR 003: adopt cuprum for process execution](adrs/adr-0003-adopt-cuprum-for-process-execution.md)
  - why every external process goes through Cuprum, and the beta3 amendment.

## Vendor documentation

These are verbatim upstream imports at the pinned Cuprum release. Do not edit
them; re-vendor from the tag to refresh them.

- [Cuprum users' guide](cuprum-users-guide.md) - the reference for every Cuprum
  capability Polythene uses, at `v0.2.0-beta3`.
- [Cuprum 0.2.0 migration guide](cuprum-v0-2-0-migration-guide.md) - the beta2
  to beta3 upgrade checklist, used for this adoption.

## Evaluations and postmortems

- [Postmortem: adopting Cuprum v0.2.0-beta3](postmortems/cuprum-v0-2-0-beta3-adoption.md)
  - measurements, API evaluation, and upstream findings from the beta3
  adoption.

## Reference

- [Documentation style guide](documentation-style-guide.md) - the conventions
  every document in this repository follows.

## Execution plans

- [Adopt Cuprum v0.2.0-beta3](execplans/issue-213-adopt-cuprum-v0-2-0-beta3.md)
  - the working plan and running log for issue #213.
- [Raw measurements: Cuprum beta2 to beta3](execplans/cuprum-v0-2-0-beta3-measurements.md)
  - the per-run numbers, exact commands and host settings behind the
  postmortem's performance section.
