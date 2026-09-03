# RFQ Platform Requirements Validation

## Objective

Review current implementation against the following business requirements.

For each requirement provide:

- Status (Implemented / Partial / Missing)
- Evidence (file + function/class)
- Current behavior
- Gap
- Required changes
- Affected modules
- DB impact
- API impact
- UI impact
- Analytics impact
- Excel impact
- Complexity (Low/Medium/High)

---

# R1 - Different Band Per Tenor

## Current

Global bands shared across all selected tenors.

## Required

Each tenor may have its own protection band.

### Example

| Tenor | Band |
|--------|--------|
| Jan27 | 5 |
| Feb27 | 6 |
| Mar27 | 8 |
| Q127 | 10 |

### Validation Areas

- UI
- API
- Database
- Analytics
- Parser
- Excel Import
- Excel Export

---

# R2 - Multiple RFQ Sessions On Same Date

## Required

Multiple RFQ sessions can exist on the same date.

### Example

2026-09-02 S1

2026-09-02 S2

2026-09-02 S3

### Validation Areas

- Session model
- Session identifier strategy
- Analytics
- Workbook export
- Worksheet naming
- Session loading

### Deliverable

Recommend best architecture and naming convention.

---

# R3 - Ranking Must Follow Selected Sort

## Current Issue

Changing "Sort By" changes row order.

Ranking number remains based on default sort order.

## Required

Ranking number must recalculate based on active sorting selection.

### Impacted Areas

- Executive Ranking & Performance Summary (Daily)
- Cumulative Cross-Counterparty Comparison

### Deliverable

Identify root cause and recommend fix.

---

# R4 - Weighted Scoring Model

## Overall Ranking Formula

- Competitiveness vs BBG = 25%
- Competitiveness vs Best = 25%
- Responsiveness = 40%
- Insight = 10%

## Insight Rules

- Manual user input
- Stored per RFQ session
- New RFQ inherits latest insight score by default
- User may override score for current RFQ only
- Historical RFQs remain unchanged
- Cumulative score uses average insight score

### Validation Areas

- Existing FO Insight implementation
- Database model
- API
- UI
- Analytics
- Migration requirements

---

# R5 - Quarter Presets

## Required Presets

- Q1
- Q2
- Q3
- Q4

## Naming

Preset labels must remain short.

Example:

- Q1
- Q2
- Q3
- Q4

No month names in preset labels.

## Business Logic

Always generate tenor set two quarters ahead from RFQ date.

### Example

RFQ Date: Sep 2026

Preset: Q1

Output:

- Jan27
- Feb27
- Mar27
- Q127

### Example

RFQ Date: Q4 2027

Preset: Q2

Output:

- Apr28
- May28
- Jun28
- Q228

## Additional Rule

Custom tenor functionality remains unchanged.

### Validation Areas

- Preset logic
- Date algorithm
- UI
- Database
- Analytics
- Excel Import/Export

---

# Required Output

1. Validation Matrix
2. Current State Assessment
3. Gap Analysis
4. Architecture Impact
5. Database Changes
6. API Changes
7. UI Changes
8. Analytics Changes
9. Excel Changes
10. Risks
11. Recommended Implementation Order
12. Effort Estimate