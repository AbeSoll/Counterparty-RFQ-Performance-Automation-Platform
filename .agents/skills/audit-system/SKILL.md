---
name: audit-system
description: Full repository audit, system architecture documentation, regression verification, and backlog execution for the Counterparty RFQ Performance Automation Platform.
---

# RFQ Performance System Audit & Backlog Execution Skill

This skill governs the complete end-to-end audit, architectural mapping, regression checklist, and phased remediation backlog for the Counterparty RFQ Performance Automation Platform.

## Core Documents

1. **[SYSTEM_AUDIT.md](file:///c:/Users/soleh/Documents/GitHub/Counterparty-RFQ-Performance-Automation-Platform/.agents/skills/audit-system/SYSTEM_AUDIT.md)**: Master audit specification and handover rules.
2. **[SYSTEM_AUDIT_REPORT.md](file:///c:/Users/soleh/Documents/GitHub/Counterparty-RFQ-Performance-Automation-Platform/SYSTEM_AUDIT_REPORT.md)**: Comprehensive 20-section audit report covering architecture, calculations, Excel handling, security, and findings.
3. **[SYSTEM_ARCHITECTURE.md](file:///c:/Users/soleh/Documents/GitHub/Counterparty-RFQ-Performance-Automation-Platform/SYSTEM_ARCHITECTURE.md)**: Architectural reference document with system topology, domain entities, dual-schema workflow, and data flows.
4. **[SYSTEM_BACKLOG.md](file:///c:/Users/soleh/Documents/GitHub/Counterparty-RFQ-Performance-Automation-Platform/SYSTEM_BACKLOG.md)**: Prioritized remediation backlog tracking issues BCK-01 through BCK-16.
5. **[REGRESSION_CHECKLIST.md](file:///c:/Users/soleh/Documents/GitHub/Counterparty-RFQ-Performance-Automation-Platform/REGRESSION_CHECKLIST.md)**: 10-phase operational regression test protocol.

## Execution Directives

- Maintain 100% test suite pass rate (`pytest`).
- Zero regressions in financial precision, calculation arithmetic, and ranking rules.
- Strict preservation of the `Live Summary` worksheet contract in master Excel workbooks.
- Verify all fixes before updating statuses in `SYSTEM_BACKLOG.md`.
