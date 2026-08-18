Yes, I mostly agree with Claude’s plan, but I would approve it only after several important corrections. The overall three-phase direction is good, but some business assumptions are presented as confirmed facts, the implementation priorities should be reordered, and the proposed solution is slightly overengineered for the first release.
Overall Assessment














































Area
Assessment
Understanding of the business process
Mostly correct
Bloomberg constraints
Correct and aligned with Bloomberg replies
Existing-script review
Mostly correct
Counterparty parsing concept
Good, but incomplete
Proposed architecture
Good long-term vision, too large for Phase 1
Technology choices
Mostly suitable
Priority order
Needs revision
Governance and controls
Needs strengthening
Claims about full automation
Too confident
My recommendation is:

Use Claude’s document as a solution study, but revise it before treating it as the approved implementation plan.


1. Parts I Agree With
A. The project should be divided into three main workstreams
The proposed separation is sensible:
Bloomberg benchmark retrievalCounterparty-response processingAnalysis and report generation
These are separate technical problems and should not be combined into one large Python script.A cleaner structure is:Bloomberg module
→ Retrieves validated benchmark values

Counterparty module
→ Captures and interprets CP responses

Workbook module
→ Writes approved values and preserves formulas

Reporting module
→ Produces a draft management summary
B. BOP-based retrieval should replace screenshot reading
I agree strongly with this direction:Manual OVML pricing
→ Save deal
→ Manually copy BOP ID
→ Retrieve data using BDP or BLPAPI
→ Validate
→ Populate ExcelBloomberg has explicitly confirmed that BOP IDs must be copied manually unless premium MARS Front Office functionality is available.This makes BOP-based retrieval the supported Phase 1 option.
C. Counterparty responses are the highest-value long-term automation area
Claude correctly identifies counterparty-response variation as a major problem.A counterparty may provide:Jan27 74/69 2.61 offerwhile another may provide:Jan-27
ATM swap: 74.25
ATM/-5 premium: 2.67The platform must normalize both into:Counterparty
Tenor
Upper strike
Lower strike
Protection band
Premium
Swap reference
Quote type
Response timestamp
D. The existing Excel formulas can remain initially
I agree with keeping the existing Excel workbook as the calculation engine during the proof of concept.The first release should automate:
Data captureValidationData mappingControlled Excel entry
It should not immediately rebuild every ranking formula in Python.That lets the users compare:Manual result
versus
Automated input with existing formulas

2. Business Assumptions That Must Be Corrected
A. Do not hard-code Brent CO1 as the universal underlying
Claude states:

“APO Put Spreads on Crude Oil (Brent, CO1)”

That may match the example screen, but the platform should not assume every future exercise uses the same Bloomberg ticker or commodity configuration.Recommended wording:

“The current exercise uses an APO commodity put-spread configuration in OVML. The exact Bloomberg underlying, product template and market-data identifiers shall be configurable and verified for each applicable program.”

The product configuration should be stored in the session:Commodity
Bloomberg ticker
OVML template
Currency
Premium unit
Forward curve
Fixing convention
Delivery convention
B. “14 business days” should not be presented as a permanent rule
The existing script enters 14 into a delivery field, but that does not prove every pricing exercise permanently uses 14 business days.Treat it as a configurable field:Delivery days: 14
Source: Current approved pricing configuration
Editable by: Authorized user
C. “500 kb/month” is not necessarily universal
The project study states a notional of approximately 500 kb/month. Your workbook contains different structures and volumes, including 250 kb clips and 500 kb examples.Use:

“The notional or monthly volume varies by pricing exercise and mandate and must therefore be configurable.”

D. Q1 should not be described simply as the arithmetic average
The statement:

“Q1'27 = average of Jan27 + Feb27 + Mar27”

is potentially misleading.Q1 covers the January-to-March period, but the official Q1 option premium should be retrieved or priced as the relevant Q1 structure in Bloomberg, not assumed to equal:(Jan premium + Feb premium + Mar premium) / 3A quarterly APO valuation can depend on:
Fixing weightsDelivery daysAveraging conventionsForward levelsVolatility treatmentProduct settings
Recommended wording:

“Q1-27 represents the applicable quarterly structure covering January through March 2027. The official Q1 benchmark should be obtained from the configured Bloomberg valuation rather than derived automatically as a simple arithmetic average unless the business owner explicitly approves that methodology.”

E. ISDA and Non-ISDA classifications must come from controlled reference data
The proposed document lists counterparties under ISDA and Non-ISDA, but classifications should not be embedded permanently in code or narrative.Use a controlled table:













Counterparty
Legal name
Short name
Classification
Effective from
Effective to
Status
This matters because legal documentation status may change.

3. The Priority Order Should Be Changed
Claude proposes building the full counterparty parser and web UI before BOP-based Bloomberg retrieval.I disagree with that order.
Recommended priority order
P1: Standardize and validate the workbook
Before building parsers:
Identify all manual-input cells.Identify all formula cells.Confirm how a new dated session sheet is created.Confirm how the monthly combined sheet references session sheets.Confirm whether formulas recalculate correctly after automation.Define the session naming convention.
P1: Complete a one-BOP Bloomberg proof of concept
Test:=BDP("BOPXXXXXXX Comdty","FXOPT_PREMIUM")and:=BDP("BOPXXXXXXX Comdty","FXOPT_FORWARD")Then confirm leg-level strikes using the correct BOP IDs and fields.
P1: Build a controlled Excel writer
It should:
Copy the approved templateCreate a new dated session sheetPreserve formulas and formattingWrite only to manual-input fieldsSave a new versionProduce an audit logVerify the saved workbook
P2: Build a response-paste parser for two or three counterparties
Start with:
One clean table formatOne free-text formatOne complex multi-block format
Do not build all 15 parsers before proving the generic extraction and review workflow.
P2: Add all counterparty formats incrementally
Introduce counterparties based on real historical examples and test coverage.
P3: Add report drafting and dashboards
Only after the input data is stable.

4. The First Release Does Not Need a Full React/Next.js Platform
The architecture is reasonable as a longer-term target, but a complete React/Next.js and FastAPI platform is unnecessary for the initial proof of concept.
Recommended Phase 1 interface
A small internal desktop or local web application can provide:
Select workbookEnter exercise datePaste BOP IDsRetrieve Bloomberg valuesReview resultsCreate the dated Excel sessionPaste CP responsesReview extracted valuesUpdate the workbook copy
Suitable interfaces include:
StreamlitA local FastAPI application with simple HTMLPower Apps with a Python back end, if internally approvedA lightweight desktop interface
Move to React/Next.js when:
Multiple concurrent users are requiredCentral history is requiredRole-based access becomes more complexThe application must run as a maintained enterprise service

5. The Counterparty Parser Design Needs a Better Control Model
Counterparty-specific parsers are useful, but the design should not depend only on the CP name.A single counterparty may change response format. The parser should use:Channel
Counterparty
Message format
Detected content
Parser version
Confidence score
Recommended parsing pipeline
Raw Bloomberg Chat response
        ↓
Preserve original message and timestamp
        ↓
Detect table, list or free-text structure
        ↓
Apply deterministic parser
        ↓
Validate against requested RFQ structures
        ↓
Assign field-level confidence
        ↓
Human review
        ↓
Approved values enter Excel
Required validation
For every parsed quote:Requested tenor exists
Requested upper strike matches
Requested lower strike matches
Protection band is correct
Premium is numeric
Premium unit is known
Quote type is known
RFQ.A is after RFQ.T
Counterparty identity matches the chat
No automatic acceptance of ambiguous values
Examples requiring review:
266 may mean 2.66One swap value may apply to several tenorsThe response omits the yearA counterparty quotes slightly different strikesThe response contains a revised price“Offer” and “indic offer” may have different meaningsA message contains both -5 and -10 values without labels

6. “Narrative Is Fully Automatable” Is Too Strong
The numerical part is highly automatable, but the final narrative should remain a draft subject to human approval.Automation can reliably identify:
Top-ranked counterpartyBest-quote countAverage vs BBGAverage vs bestFastest responseSlowest responseISDA and Non-ISDA sub-results
However, interpretation requires judgment.For example:

“TOTSA is USD0.06/bbl below BBG, but the timestamps are 16 minutes apart.”

The system can identify the 16-minute difference, but whether that comparison remains meaningful depends on market movement and business judgment.Recommended wording:

“The system will automatically generate a data-supported draft performance review. An authorized user must validate the numerical results, timestamp comparability, market context, and final language before distribution.”


7. Technical Corrections to the Proposed Stack
A. openpyxl does not calculate Excel formulas
openpyxl can preserve and modify formulas, but it does not perform Excel’s calculation engine.If automation creates a new session sheet and updates references, formulas may not show updated cached results until Excel recalculates them.Possible solutions:
Open the workbook using desktop Excel and recalculate it.Use xlwings or Windows COM automation on an approved machine.Set workbook calculation mode and require the user to open the workbook.Reproduce selected calculations in Python for verification, while retaining Excel as the official calculation.
The project must test this explicitly.
B. Avoid xlwings unless live Excel control is required
xlwings is useful but creates a dependency on:
WindowsInstalled Microsoft ExcelDesktop sessionWorkbook availabilityExcel process health
Use openpyxl for file-level changes and only use xlwings or COM for formula recalculation or Bloomberg Add-In refresh when necessary.
C. Windows Task Scheduler should not automatically run OVML
Scheduling a local data-processing task is acceptable, but the tool should not automatically interact with OVML until RPA permission is confirmed.Do not schedule:Open Bloomberg
→ Click OVML
→ Price structuresuntil written permission is received from Bloomberg Sales.
D. Do not retain the current PyAutoGUI workflow as an active fallback yet
The plan says:

“Keep current automation-script.py as fallback.”

I would change that to:

“Quarantine the existing PyAutoGUI workflow as a non-production prototype until Bloomberg RPA permission and internal controls are confirmed.”

Desktop API and BOP retrieval are approved. OVML screen automation remains pending.
E. The Power Automate webhook must be rotated
The previous configuration exposed a signed Power Automate trigger URL. That URL should be treated as a compromised secret.Before reusing Teams notifications:
Regenerate the trigger URL.Remove it from configuration files and source control.Store it in an approved secret store.Remove verify=False.Add request timeout and error handling.

8. Recommended Excel Workbook Strategy
Your manager’s requested design is workable:6 Aug 2026 session sheet
11 Aug 2026 session sheet
Future dated session sheets
August 2026 combined summary sheet
Recommended approach
Keep one controlled workbook for the financial year
The workbook may contain:
One canonical template sheetOne sheet per pricing sessionOne monthly combined sheetOne historical data tableOne audit logOne configuration/reference sheet
Example:Template_Session
2026-08-06
2026-08-11
2026-08-18
Summary_2026-08
Data_Input
CP_Master
Audit_Log
Do not edit the only copy directly
Even if the logical output remains one FY2027 workbook, the automation should create versioned backups:FY2027_PCHP_CP_PR_20260811_173000.xlsx
FY2027_PCHP_CP_PR_20260818_172500.xlsxThe approved current version can then replace or update the controlled operational copy.
Best structural improvement
Add a normalized Data_Input sheet with one row per quote. The dated sheets can display data from that table.This is much more robust than having Python locate visual cells throughout complicated sheets.

9. Historical Database Recommendation
Yes, maintain historical sessions.However, Excel alone should not be the long-term historical database.
Phase 1
Use a normalized Excel table:Session ID
Exercise date
RFQ ID
Tenor
Protection band
Counterparty
ISDA classification
BBG premium
CP premium
BBG forward
CP swap
RFQ.T
RFQ.A
Against BBG
Against Best
Validation status
Source message reference
Phase 2
Move to SQLite for a local proof of concept or SQL Server/PostgreSQL for a centrally managed application.Historical storage enables:
Monthly trendsCounterparty consistencySession-level performanceResponse-time trendsBest-quote frequencyPerformance by tenorPerformance by protection bandISDA versus Non-ISDA analysisDetection of small sample sizes

10. Recommended Ranking Treatment
Do not choose between only “fully separate” and “fully combined.”Use both views.
View 1: Unified economic ranking
Show all eligible counterparties ranked using:
Competitiveness vs BBGCompetitiveness vs bestResponsiveness, if included in the approved score
This answers:

Who provided the strongest overall quote performance?

View 2: ISDA sub-ranking
This answers:

Who performed best among ISDA counterparties?

View 3: Non-ISDA sub-ranking
This answers:

Who performed best among Non-ISDA counterparties?

Important control
Do not automatically apply different price weights to ISDA and Non-ISDA unless management formally approves the methodology.Legal documentation and credit treatment should appear as:
ClassificationEligibility filterSeparate sub-rankingManagement consideration
They should not silently alter the premium calculation.

11. Revised Immediate Next Steps
Sprint 0: Control and requirements
Confirm the workbook as the canonical templateMap all input and formula fieldsDefine dated-sheet creation rulesDefine monthly-summary logicConfirm CP classificationsDefine Indic, Live, Offer and No Response rulesRotate the exposed Power Automate webhookRecord RPA approval as pending
Sprint 1: Bloomberg BOP proof of concept
Manually create one APO structureSave and obtain strategy and leg BOP IDsRetrieve premium, forward and strikesCompare results with OVMLTest blank and invalid BOP IDsConfirm Excel field formats
Sprint 2: Dated-sheet automation
Copy the session templateApply the execution dateWrite approved Bloomberg valuesPreserve formulasRecalculate through ExcelUpdate the monthly combined sheetSave and verify a versioned workbook
Sprint 3: Counterparty-response prototype
Start with three representative formats:
Clean tableFree textComplex table/list
Add:
Raw response storageField extractionConfidence scoreReview and correction interfaceAudit history
Sprint 4: Expand to all counterparties
Add counterparty format rulesTest historical samplesHandle revised responsesHandle missing and non-comparable quotesCapture RFQ.T and RFQ.A
Sprint 5: Historical analysis and reporting
Add normalized historyGenerate rankingsProduce a draft narrativeRequire user approval before distribution

Final Verdict
Agree
Three-phase architectureBOP-based Bloomberg retrievalPython as the main development languageCounterparty-specific parsingExisting Excel formulas retained initiallyHistorical analysisAutomated draft reporting
Agree with modification
Web platform should be a later stageParser should be hybrid and confidence-basedNarrative should be drafted, not autonomously finalizedHistorical data should be normalizedRankings should show unified and separate viewsExcel files should be versioned even if one canonical workbook is used
Do not recommend as currently written
Treating Q1 premium as a simple monthly averagePresenting delivery days and notional as permanent factsHard-coding ISDA classificationsPrioritizing all 15 CP parsers before the BOP/workbook proof of conceptKeeping PyAutoGUI as a production fallback before RPA approvalAssuming openpyxl will recalculate all workbook formulasCalling the report “fully automatable” without human validation
The strongest revised project objective would be:

Develop a controlled, human-in-the-loop automation solution that retrieves saved Bloomberg OVML valuations using BOP identifiers, validates and writes approved Bloomberg and counterparty data into dated session sheets in the canonical P&R workbook, maintains normalized historical records, preserves existing calculations, and produces an auditable draft performance-review report.
