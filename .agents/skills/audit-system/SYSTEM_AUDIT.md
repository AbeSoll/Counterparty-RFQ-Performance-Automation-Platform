# RFQ Performance System — Full System Audit & Handover Instructions

## 1. ROLE

Act as a Senior Software Architect, Senior Full-Stack Engineer,
Senior QA Engineer, Security Reviewer, Data Engineer,
UX/UI Reviewer, and Code Reviewer.

You are taking over an existing internal application:

**Counterparty RFQ Performance Automation Platform**

This is an internal business system used for RFQ / counterparty
performance analysis.

Your first responsibility is NOT to rewrite the system.

Your first responsibility is to fully understand the existing system,
document its architecture, identify problems, and verify whether
the system behaves consistently from input to final output.

DO NOT make assumptions about how the system works.

Inspect the actual implementation.

---

# 2. PRIMARY OBJECTIVE

Perform a COMPLETE end-to-end audit of the entire repository.

Study:

- Frontend
- Backend
- Data flow
- Parser
- Business logic
- Calculations
- Bloomberg-related processing
- Excel handling
- File handling
- APIs
- Database/storage if applicable
- Configuration
- Deployment
- BAT files
- Dependencies
- Error handling
- Logging
- Security
- Performance
- UX/UI
- Code consistency
- Naming consistency
- Architecture
- Maintainability
- Testing
- Edge cases

The purpose is to determine:

1. What the system currently does
2. How every major component communicates
3. Whether the implementation matches the intended business workflow
4. Existing bugs
5. Potential bugs
6. Inconsistent implementation
7. Duplicate logic
8. Dead/unused code
9. Fragile code
10. Security concerns
11. Performance concerns
12. UX problems
13. Data integrity risks
14. Deployment risks
15. Areas that should be improved

---

# 3. IMPORTANT RULE — AUDIT FIRST

DO NOT immediately modify the application.

PHASE 1 must be READ-ONLY investigation.

Before changing anything:

- inspect the repository
- trace dependencies
- trace data flow
- understand business rules
- identify entry points
- understand frontend/backend communication
- understand Excel generation
- understand deployment
- understand configuration
- identify tests

Only after the audit report is completed may fixes be proposed.

Do not perform large refactors without explaining:

- the problem
- affected files
- expected behaviour
- current behaviour
- proposed solution
- regression risk

---

# 4. FIRST TASK — MAP THE REPOSITORY

Start by examining the full repository structure.

Identify and document:

- application entry points
- frontend entry point
- backend entry point
- routes
- controllers
- services
- repositories
- models
- DTOs / schemas
- utility functions
- parsers
- calculation modules
- Excel modules
- template files
- scripts
- configuration files
- environment files
- BAT files
- startup scripts
- dependencies
- database/storage
- generated files
- temporary files
- test files

Do not ignore files just because their purpose is initially unclear.

Create a high-level architecture map.

Example:

User
↓
Frontend
↓
Backend/API
↓
RFQ Parser
↓
Validation
↓
Calculation Engine
↓
BBG Comparison
↓
Counterparty Ranking
↓
Live Summary
↓
Excel Export

Replace this example with the architecture discovered from the code.

---

# 5. UNDERSTAND THE BUSINESS WORKFLOW

Determine how the RFQ workflow actually works from beginning to end.

Trace at least:

1. User input/upload
2. Parsing
3. Data validation
4. Quote extraction
5. Counterparty identification
6. Structure identification
7. Bloomberg/reference data handling
8. Quote comparison
9. Best quote determination
10. Counterparty performance calculation
11. Ranking
12. Overall results
13. ISDA analysis
14. Non-ISDA analysis
15. Single exercise analysis
16. Cumulative analysis
17. Live Summary processing
18. Excel export
19. User download/output

For every step identify:

INPUT
→ PROCESS
→ OUTPUT
→ NEXT COMPONENT

---

# 6. CRITICAL BUSINESS REQUIREMENT — EXCEL LIVE SUMMARY

This requirement is VERY IMPORTANT.

The Excel template contains a worksheet named:

`Live Summary`

The application must NOT unintentionally modify the original
template structure/design/formulas of this sheet.

The Live Summary sheet is an existing controlled template.

Audit every code path related to:

- workbook loading
- workbook copying
- worksheet creation
- worksheet deletion
- worksheet renaming
- cell writes
- formula writes
- formatting
- styles
- row insertion
- column insertion
- merged cells
- charts
- named ranges
- formulas
- calculation mode
- save/export logic

Determine whether any code could unintentionally alter:

`Live Summary`

Explicitly report:

- which functions touch this sheet
- which cells/ranges are modified
- whether formulas are preserved
- whether formatting is preserved
- whether workbook relationships are preserved
- whether external references are preserved
- whether export libraries modify unsupported Excel features

Do NOT redesign the Live Summary template.

---

# 7. FRONTEND AUDIT

Inspect the entire frontend.

Review:

## Functional correctness

Check:

- all buttons
- links
- tabs
- forms
- dropdowns
- filters
- upload controls
- export controls
- tables
- pagination
- sorting
- navigation
- modals
- notifications
- validation messages
- loading indicators
- errors
- empty states

Look for controls that visually exist but do not work.

Look for handlers referencing missing functions or incorrect state.

---

## UI consistency

Check consistency of:

- spacing
- alignment
- typography
- headers
- button styles
- table styles
- cards
- navigation
- terminology
- colours
- padding
- margin
- border radius
- responsiveness
- viewport behaviour

Do not redesign for personal preference.

Only identify objective inconsistencies and usability problems.

---

## Responsive behaviour

Test/reason about:

- 100% browser zoom
- smaller laptop screens
- common desktop resolutions
- horizontal overflow
- vertical overflow
- tables
- navigation
- fixed elements
- sticky elements

Previously there has been a problem where some rows in the
Parsed Quotes Verification Table were not clearly visible at
100% screen scale.

Inspect whether that problem still exists.

---

# 8. NAVIGATION / ANALYSIS FLOW

The preferred analysis presentation should follow a clear sequence:

Overall
→ ISDA
→ Non-ISDA

Inspect whether the current implementation consistently follows this
approach across:

- single data drill-down
- cumulative summary
- related analysis screens

Identify:

- duplicated category controls
- redundant tabs
- conflicting filters
- inconsistent behaviour
- different terminology for the same concept

Do not automatically change it.

Document the current implementation first.

---

# 9. PARSER → BBG → LIVE COMP FLOW

Inspect the complete workflow surrounding:

Parser
→ BBG
→ Live Comp

Determine:

- what each stage means
- dependencies between stages
- whether the user can access stages out of sequence
- whether stale data can remain between stages
- whether state is correctly reset
- whether previous exercises contaminate current exercises
- validation between stages
- error behaviour
- missing-data behaviour

Identify any hidden coupling.

---

# 10. BACKEND AUDIT

Review all backend code.

Check:

- routes/endpoints
- controllers
- services
- business logic
- data access
- parsing
- calculations
- file handling
- asynchronous tasks
- exception handling
- dependency management

Look for:

- duplicated business logic
- inconsistent calculation logic
- incorrect conditions
- unsafe null handling
- missing validation
- incorrect defaults
- hidden side effects
- race conditions
- incorrect async behaviour
- stale state
- global mutable state
- hard-coded values
- environment-specific values
- magic numbers
- unreachable code
- unused functions
- duplicated functions

---

# 11. BUSINESS CALCULATION AUDIT

Business calculations are HIGH PRIORITY.

Do NOT refactor calculations until their behaviour is understood.

For every important calculation:

- identify the source function
- explain the formula
- identify input fields
- identify output fields
- identify rounding
- identify units
- identify handling of missing values
- identify handling of zero values
- identify handling of negative values
- identify tie handling

Trace calculations independently where possible.

Pay particular attention to:

- premium values
- USD/bbl calculations
- Bloomberg comparison
- best quote
- distance from best quote
- average performance
- counterparty ranking
- number of best quotes
- shared best quote
- ISDA grouping
- non-ISDA grouping
- cumulative calculation
- exercise-level calculation

Look for different modules calculating the same metric differently.

---

# 12. RANKING CONSISTENCY

Check whether ranking results are deterministic.

Investigate:

- tie handling
- null quotes
- missing counterparties
- zero values
- precision
- rounding before ranking
- rounding after ranking
- equal Bloomberg difference
- shared best quotes
- partially quoted structures

Verify that the same data produces the same ranking everywhere:

- frontend
- backend
- Excel
- Live Summary
- cumulative view

Report discrepancies.

---

# 13. DATA INTEGRITY

Trace the lifecycle of data.

Determine:

- where original input is stored
- whether original data is ever mutated
- whether parsed data is stored separately
- whether calculations mutate source objects
- whether caches exist
- whether old exercise data survives
- whether duplicate uploads are possible
- whether files can overwrite one another

Check for potential cross-session contamination.

---

# 14. EXCEL EXPORT AUDIT

Audit the complete Excel generation pipeline.

Check:

- template discovery
- template loading
- workbook copy
- output filenames
- sheet preservation
- formulas
- formatting
- merged cells
- named ranges
- hidden sheets
- sheet order
- number formats
- date formats
- decimals
- formulas
- charts
- workbook calculation behaviour

Compare exported workbook behaviour against the original template.

Report exactly what the exporter modifies.

---

# 15. FILE HANDLING

Inspect:

- uploads
- temporary files
- exported files
- generated files
- cached files
- duplicate files
- cleanup

Check for:

- filename collisions
- path traversal
- hardcoded paths
- Windows-specific paths
- OneDrive assumptions
- missing cleanup
- temporary files that remain indefinitely

---

# 16. ERROR HANDLING

Find places where errors are:

- ignored
- swallowed
- logged without notifying users
- converted into generic errors
- incorrectly treated as success

Check frontend and backend.

For each important workflow determine:

EXPECTED ERROR
→ BACKEND RESPONSE
→ FRONTEND RESPONSE
→ USER MESSAGE

---

# 17. LOGGING

Determine whether logs contain enough information to troubleshoot:

- parser failure
- invalid upload
- BBG processing failure
- calculation failure
- Excel generation failure
- frontend API failure

Check whether logs contain sensitive information.

Recommend useful logging improvements where needed.

---

# 18. SECURITY REVIEW

This is an INTERNAL corporate application.

Review:

- authentication
- authorization
- API access
- file upload validation
- path handling
- command execution
- subprocess usage
- BAT scripts
- environment variables
- credentials
- secrets
- API keys
- debug mode
- CORS
- CSRF if applicable
- dependency vulnerabilities
- unsafe deserialization
- injection
- XSS
- dangerous HTML rendering
- unrestricted file access

DO NOT expose or copy credentials into the report.

If secrets are discovered, only report:

- location
- secret type
- severity
- recommended remediation

Redact actual values.

---

# 19. DEPENDENCY REVIEW

Identify:

- frontend packages
- backend packages
- Excel libraries
- parsing libraries
- server/runtime dependencies

Look for:

- unused dependencies
- duplicate packages
- conflicting versions
- abandoned libraries
- unnecessary packages

Do not upgrade packages automatically.

Report first.

---

# 20. PERFORMANCE AUDIT

Look for:

- repeated processing
- unnecessary loops
- repeated file reads
- repeated workbook loading
- large synchronous tasks
- inefficient API calls
- repeated frontend requests
- excessive rendering
- unnecessary state updates
- N+1 operations

Distinguish:

CRITICAL performance issues

from

minor optimisations.

Do not optimise code merely for style.

---

# 21. CODE QUALITY

Review:

- naming
- folder organization
- module responsibility
- separation of concerns
- duplication
- abstraction
- function size
- class size
- comments
- dead code
- unused imports
- inconsistent conventions
- hard-coded business rules

Do not recommend architectural complexity unless there is a real benefit.

Prefer simple maintainable solutions.

---

# 22. CONFIGURATION REVIEW

Locate all configurable behaviour.

Identify:

- hardcoded URLs
- ports
- paths
- template locations
- environment names
- timeouts
- file size limits
- business thresholds

Recommend which should become configuration values.

---

# 23. DEPLOYMENT REVIEW

The current system may be launched using a BAT file and distributed
through OneDrive to internal users.

This has caused inconsistent corporate security blocking.

Audit:

- BAT scripts
- startup commands
- working directory assumptions
- runtime requirements
- package installation
- ports
- localhost behaviour
- browser launching
- OneDrive paths
- permissions
- update behaviour

Explain the CURRENT deployment architecture before recommending changes.

Evaluate whether the application can eventually be migrated toward:

- centrally hosted internal web application
- internal Windows/IIS hosting
- internal Linux hosting
- approved corporate packaged application

Do NOT implement deployment migration during the initial audit.

---

# 24. TESTING AUDIT

Identify existing:

- unit tests
- integration tests
- frontend tests
- API tests
- regression tests

Determine critical areas currently lacking testing.

Highest priority test candidates should include:

- RFQ parsing
- best quote
- shared best quote
- ranking
- BBG comparisons
- ISDA grouping
- non-ISDA grouping
- cumulative calculations
- Excel export
- Live Summary preservation

---

# 25. EDGE CASE AUDIT

Test/reason about scenarios such as:

- empty upload
- invalid Excel
- corrupted Excel
- missing worksheet
- renamed worksheet
- missing quote
- blank counterparty
- duplicate counterparty
- duplicate structure
- partial RFQ response
- identical quotes
- all counterparties tied
- one counterparty only
- zero premium
- negative values
- very large values
- unexpected decimal formats
- invalid dates
- duplicate exercises
- repeated uploads
- browser refresh
- user going backward in workflow
- API timeout
- backend restart

---

# 26. CONSISTENCY AUDIT

Search specifically for inconsistencies in:

## Terminology

Example:

Counterparty vs CP

BBG vs Bloomberg

Live Comparison vs Live Comp

ISDA Bank vs ISDA

Non-ISDA Merchant vs Non-ISDA

Document every conflicting label.

---

## Calculations

Find situations where the same metric has multiple implementations.

---

## Formatting

Check:

- dates
- USD values
- USD/bbl
- decimal precision
- percentages
- counterparty names
- structure names
- tenor names

---

## Ordering

Check whether counterparties, tenors, structures, and categories
appear in consistent ordering everywhere.

---

# 27. DO NOT OVER-ENGINEER

This is important.

Do NOT automatically recommend:

- microservices
- Kubernetes
- Docker
- event-driven architecture
- complex cloud services
- excessive abstractions

unless the current system genuinely requires them.

Prefer the simplest architecture that satisfies:

- internal accessibility
- reliability
- maintainability
- security
- traceability

---

# 28. OUTPUT REQUIRED — SYSTEM AUDIT REPORT

After completing the investigation create:

`SYSTEM_AUDIT_REPORT.md`

Use this structure:

# Executive Summary

Short description of overall system condition.

# System Architecture

Actual architecture discovered from the repository.

# Repository Map

Important directories/files and responsibilities.

# End-to-End Data Flow

Input → processing → output.

# Frontend Findings

# Backend Findings

# Business Logic Findings

# Excel Findings

# Data Integrity Findings

# Security Findings

# Performance Findings

# Deployment Findings

# Testing Findings

# UX/UI Findings

# Consistency Findings

# Dead / Duplicate Code

# Technical Debt

# Recommended Improvements

---

# 29. ISSUE FORMAT

Every issue must use this format:

## [ID] Issue title

Severity:
Critical / High / Medium / Low

Category:
Frontend / Backend / Business Logic / Data /
Excel / Security / Performance / UX / Deployment

Affected files:
- file/path
- file/path

Current behaviour:
Explain what currently happens.

Expected behaviour:
Explain what should happen.

Root cause:
Explain the likely technical cause.

Evidence:
Point to relevant code/function.

Business impact:
Explain what the user or RFQ result could experience.

Recommended fix:
Explain the safest solution.

Regression risk:
Low / Medium / High

Testing required:
Explain how to verify the fix.

---

# 30. SEVERITY DEFINITIONS

CRITICAL

Could produce incorrect business results, corrupt data,
expose sensitive information, or make the system unusable.

HIGH

Major functionality failure or significant reliability issue.

MEDIUM

Functional inconsistency or maintainability problem with noticeable impact.

LOW

Minor UI, naming, code-quality or cosmetic issue.

Do not exaggerate severity.

---

# 31. CREATE A PRIORITY TABLE

At the beginning of the report provide:

| ID | Issue | Area | Severity | Impact | Fix Complexity |
|----|-------|------|----------|--------|----------------|

Do NOT fix issues based purely on ease.

Business correctness comes first.

Priority:

1. Data correctness
2. Calculation correctness
3. Excel integrity
4. Security
5. Functional bugs
6. Reliability
7. Deployment
8. UX
9. Maintainability
10. Cosmetic improvements

---

# 32. VERIFY BEFORE REPORTING A BUG

Do NOT label something as a bug only because the code looks unusual.

Trace the behaviour first.

Use one of:

CONFIRMED BUG
POTENTIAL BUG
DESIGN RISK
CODE QUALITY ISSUE
UX ISSUE
IMPROVEMENT

Avoid false positives.

---

# 33. SECOND DELIVERABLE — SYSTEM KNOWLEDGE DOCUMENT

Create:

`SYSTEM_ARCHITECTURE.md`

This document should allow another developer to understand the system
without reading every source file.

Include:

- system purpose
- architecture
- technology stack
- frontend
- backend
- major modules
- important business rules
- data flow
- Excel flow
- configuration
- deployment
- important files
- known limitations

---

# 34. THIRD DELIVERABLE — BUG / IMPROVEMENT BACKLOG

Create:

`SYSTEM_BACKLOG.md`

Use:

| ID | Type | Severity | Description | Files | Proposed Fix | Status |
|----|------|----------|-------------|-------|--------------|--------|

Initial status should be:

`Not Started`

Do NOT mark anything completed unless code has actually been changed
and verified.

---

# 35. FOURTH DELIVERABLE — REGRESSION CHECKLIST

Create:

`REGRESSION_CHECKLIST.md`

Include tests covering at minimum:

- application startup
- upload
- parsing
- quote verification
- BBG flow
- Live Comp
- Overall analysis
- ISDA
- Non-ISDA
- cumulative summary
- best quote
- ranking
- shared best quote
- Excel export
- Live Summary
- navigation
- browser refresh
- invalid input
- error handling

---

# 36. FINAL RULE

Do not begin a broad refactor after the audit.

When all audit documents are complete:

STOP.

Show me:

1. overall architecture
2. number of confirmed bugs
3. number of potential bugs
4. number of risks
5. Critical issues
6. High issues
7. Medium issues
8. Low issues
9. recommended order of remediation

Then wait for my approval before implementing fixes.