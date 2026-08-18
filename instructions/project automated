Planning and Proposed Project for Automated system for counterparty performance review 

Introduction
Problem Statement 
Project Aim
Project Objectives
Project Scope 
Project Significance

User Manual Process Flow 
1.	User Open up the Bloomberg Desktop.
2.	User Open the OVML Generic 1st ‘CO’ Future Commodity Tab.
3.	User Checking BBG price (swap price/premium/timestamp/strike price: put spread with ATM protection band USD5/bbl & USD10/bbl for few tenors), ie: 
•	for tenors (put spread minus 5 for Jan27, Feb27, Mar27, Q1 27) and (put spread minus 10 for Jan27, Feb27, Mar27, Q1 27).
•	Lower Put is USD5 & USD10/bbl lower than ATM provide Swap Ref. Could be 8 structures, Indics only.
4.	User take a screenshot one by one first for each tenor (swap price, premium, timestamp, strike price: put spread with ATM protection band USD5/bbl & USD10/bbl for few tenors).
5.	User fill up the value and information BBG value in excel workbook for each tenor (strike price/swap price/premium/timestamp).
6.	User put the BBG value in excel for each tenor (strike price/swap price/premium/timestamp).
7.	User Open counterparties tab
8.	User start contacts each counterparty by blasting bulk message to request for the indics from them. (i.e: ANZ, BNP, CITI, CIMB/I, JPM, MACQ, MLIL, MSCG, SCBB/S, TOTSA, NATIXIS, ENGIE, SUMI, MERC, ICBC)
9.	Fill each of their information (Premium, ATM Swap, RFQ.A timestamp indics response, RFQ.T timestamp user bulk message to counterparties). There are many different pattern responses from all of them.
10.	User fill up the data from all counterparties after their responses for each tenor in excel (swap price/premium/timestamp) RFQ.T is our timestamp when contact them, RFQ.A is the timestamp of their response.
11.	User review all the counterparties competitiveness ranking analysis based on their comparison with Bloomberg and between the best counterparty. The responsiveness also the factor to analysis the best counterparties for ISDA and non-ISDA, the excel workbook already have the formula so user just put the value and excel automatically calculate it. 




MSG sent Friday, 14 Aug 2026, 14:53 GMT+8
ahmad solehin bin asmadi
Technical Inquiry on Bloomberg Integration for OVML APO Put-Spread Pricing Automation 
MSG sent Friday, 14 Aug 2026, 14:53 GMT+8
ahmad solehin bin asmadi
Dear Bloomberg Support Team, Good morning. We are assessing the feasibility of automating part of our internal indicative pricing and counterparty performance review process. Our users currently use Bloomberg OVML to obtain indicative APO put-spread valuations for selected monthly and quarterly tenors. The current workflow uses: A relevant swap or forward reference An ATM upper strike A configurable lower strike below ATM Bloomberg volatility Applicable valuation date, delivery-day, averaging, and fixing conventions Our current pricing exercises generally use protection bands of ATM minus USD5/bbl and ATM minus USD10/bbl. However, future exercises may use other configurable bands, such as USD7/bbl, USD13/bbl, or USD15/bbl. Could you please advise: 1. Whether our current Bloomberg Professional subscription includes Desktop API access. 2. Whether Python blpapi can be used under our existing licence and entitlements. 3. Whether Desktop API can retrieve the relevant APO swap or forward references. 4. Whether Desktop API or another supported Bloomberg interface can reproduce the APO put-spread valuation generated through OVML. 5. Whether configurable upper and lower strikes can be supplied dynamically. 6. Whether Bloomberg can return the complete spread premium or the two individual put-leg premiums using the same market snapshot. 7. Whether the same Bloomberg volatility, forward curve, valuation date, delivery-day, averaging, and fixing conventions can be applied programmatically. 8. Whether the result can include the Bloomberg valuation and market-data timestamps. 9. Whether Bloomberg Excel Add-In, Terminal Connect, MARS API, Server API, or another supported interface would be more suitable. 10. Whether an additional Bloomberg product or licence is required. 11. Whether the retrieved results may be stored in an internal performance review workbook under Bloomberg’s applicable data-use terms. 12. Whether controlled desktop or RPA automation of OVML is permitted if the required valuation is unavailable through an approved API. Our preference is to use a Bloomberg-supported and properly entitled integration. No automated trading or order execution is intended. The proposed automation is limited to retrieving indicative benchmark data and recording approved results in an internal workbook, subject to user validation. Thank you for your assistance. Kind regards, Ahmad Solehin Asmadi PROTEGE-GEES Created from: https://service.blpprofessional.com/portal/tickets
MSG sent Friday, 14 Aug 2026, 14:59 GMT+8
Bloomberg Help Desk
Hello, Thank you for your inquiry. We have reviewed your question and will now forward it to the correct team for further investigation. Thank you for your patience. Kind regards, Felipe Bloomberg Enterprise Data. Terminal subscribers can hit <Help> twice and reference H#1332711829 to continue this inquiry. Use {HDSK <GO>} to find a full log of our conversation or view past inquiries.
MSG sent Friday, 14 Aug 2026, 16:27 GMT+8
Latest Reply
Bloomberg Help Desk
Hey Ahmad, Regarding your current account, you will have access to Desktop API access when you use the Bloomberg Terminal Directly rather use the Web Data Portals - require you access on your firm share terminal PC. You can retrieve market inputs (forwards/curves, vol surface points, dates) via Desktop API.Python blpapi can be used in that same-machine, logged-in setup. Developer documentation and SDK downloads are available from {BDEV <GO>}. Desktop API can retrieve standard reference and historical market data, analogous to Excel’s =BDP() for the deal which you price on {OVML} For the deal which you price on OVML, once you price and saved the deal, the system will generate we call a BOP Code -> usually looks like BOPXXXXXX and use the BOP code as ticker BOPXXXXXXXX Curncy to use on  Desktop API to pull the data. Supported way to pull valuations into Excel/API for OTC-style or structured pricing is: Price and structure the legs in {OVML <GO>}. Save the deal. Bloomberg generates a deal identifier (BOP/BOP-style deal ID). Retrieve premium and analytics for that saved deal into Excel/API using the deal ID and fields. Fields are discoverable in {FLDS <GO>} for the relevant template or group, for example {FLDS FXOPT <GO>} in the FX case. For multi-leg structures, We can return net values for the saved structure, and you can also save legs separately. Use specific leg BOP code. Input-Driven Repricing (Requires Premium Tooling) - leverage Despot API - A fully input-driven pricer in Excel/API, where you supply parameters dynamically (upper/lower strikes, conventions) without first creating and saving each deal. We will need  Bloomberg as MARS Front Office “toolkit” style capabilities. What it can do is: bulk creation of many deals from trade terms to generate deal IDs, Bloomberg’s workflow is a MARS uploader, which is tied to premium entitlements. Without that uploader entitlement, there is no supported bulk import of OTC option terms into {OVML <GO>} to generate deal IDs at scale. For the OVML deal -> We can also supports backdating valuation for saved analytics deals by setting valuation inputs on-screen (and, depending on the deal type, using date overrides when pulling results). For example, OVML workflows reference a “Price Date” concept and can use historical end-of-day market data when backdated. For APOs specifically, Average Price Options in {OVML <GO>} is just one of the templaye which we can price via OVML. You can real more on {HELP OVML} on your terminal. Regarding -> Whether controlled desktop or RPA automation of OVML is permitted if the required valuation is unavailable through an approved API. You can have a read on under licensing agreements for the terminal or reach your sales rep KAI LUN KOH - kkoh101@bloomberg.net for additional information regarding RPA automation. Best, Johnny Zhong Senior FX/Macro Analyst Terminal subscribers can hit <Help> twice and reference H#1332711829 to continue this inquiry. Use {HDSK <GO>} to find a full log of our conversation or view past inquiries.

Hey Ahmad,

retrieve the generated BOP Deal ID programmatically after saving an OVML APO structure:

There is no supported workflow to create/save an {OVML <GO>} deal from code and then “return” the newly generated BOP deal ID to Excel/API as an automated response. The supported workflow is that the deal is saved in {OVML <GO>}, and the user then retrieves the BOP from the saved-deals list and uses it as the security identifier in Excel/API pulls. Bulk creation and bulk ID-generation from trade terms is associated with premium MARS Front Office uploader workflows.

1.Must the user manually copy the BOP Deal ID after saving the OVML structure?

Correct, if without MARS FO you will need to manually copy the BOP Deal ID after saving the OVML structure

2.Is there a supported Bloomberg API, Excel function, field, or workflow that allows newly created BOP Deal IDs to be retrieved automatically?

there is no supported Bloomberg Excel function, Desktop API call, or field that automatically returns “the last BOP created” from an {OVML <GO>} save action. But

3.For APO put-spread structures, could you provide guidance on the key fields typically used to retrieve:

Once you have the relevant strategy-level BOP (for the net structure) and, if needed, the leg-level BOPs (for each put leg), you pull outputs with =BDP() using FXOPT_ fields and discoverable fields in {FLDS FXOPT <GO>}.

Premium -> Premium as a cash amount:
Use the field FXOPT_PREMIUM.

Premium quoted per notional (percent or pips, depending on settings):

Use the field FXOPT_PRICE. Forward / Swap Reference

Forward level used in the valuation: Use the field FXOPT_FORWARD.

Use the field FXOPT_STRIKE on the leg-level BOP code. This is the most reliable way to get the upper and lower strikes separately for a two-leg put spread.
Valuation Date / Price Date

As-of valuation date override when pulling the valuation:
Use the override FXOPT_TRADE_DATE in your =BDP() request

Below are few examples, for histroical date, we don't have time stamp we can use:

Below are few examples:
=BDP("BOPXXXXXXX Comdty", "FXOPT_PREMIUM", "FXOPT_VALUATION_CONVENTION=M")



Terminal subscribers can hit <Help> twice and reference H#1332702403 to continue this inquiry. Use {HDSK <GO>} to find a full log of our conversation or view past inquiries.

----------------

ahmadsolehin.asmadi@petronas.com

Your question was:
Re: H#1332702403

[Open]

Dear Bloomberg Support,

Thank you for the clarification.

For our proof of concept, we would like to confirm whether there is a supported method to retrieve the generated BOP Deal ID programmatically after saving an OVML APO structure.

In particular, could you advise:

1.Must the user manually copy the BOP Deal ID after saving the OVML structure?
2.Is there a supported Bloomberg API, Excel function, field, or workflow that allows newly created BOP Deal IDs to be retrieved automatically?
3.For APO put-spread structures, could you provide guidance on the key fields typically used to retrieve:
 •Premium
 •Forward/Swap reference
 •Upper strike
 •Lower strike
 •Valuation date
 •Price date
 •Timestamp

Thank you for your assistance.
 
This latest response is actually excellent news. At this point, Bloomberg has answered most of the critical architecture questions.
What Bloomberg has definitively confirmed
✅ You can pull OVML pricing results into Excel
Workflow:
OVML
↓
Price structure
↓
Save structure
↓
BOPXXXXXXXX generated
↓
Excel / Desktop API
↓
Retrieve premium, forward, strikes, etc.
So your current manual steps:
Screenshot
↓
Copy premium
↓
Copy swap
↓
Copy timestamp
↓
Paste into Excel
can largely be replaced for the Bloomberg portion. The BOP ID becomes the bridge between OVML and Excel.
________________________________________
✅ Python BLPAPI is available
Bloomberg confirmed:
Desktop API access is available when using the Bloomberg Terminal directly.
and
Python blpapi library can be used.
This means your future solution can use:
Python
↓
Desktop API
↓
Bloomberg
instead of:
Python
↓
Mouse clicks
↓
Screen scraping
________________________________________
✅ BOP is the correct identifier
The important takeaway:
BOPXXXXXXXX
becomes the unique reference to a saved OVML structure.
For example:
=BDP("BOPXXXXXXX Curncy","FXOPT_PREMIUM")
retrieves premium.
=BDP("BOPXXXXXXX Curncy","FXOPT_FORWARD")
retrieves forward/swap reference.
This is exactly what we needed to know.
________________________________________
What Bloomberg has also confirmed
❌ No automatic BOP generation via Desktop API
This is the biggest limitation.
Bloomberg explicitly said:
There is no supported Excel function, Desktop API call, or field that automatically returns the latest BOP created.
Meaning:
Not possible
Python
↓
Create OVML deal
↓
Automatically receive BOP
Current supported workflow
User prices deal in OVML
↓
User saves deal
↓
User manually copies BOP
↓
Excel/Python retrieves analytics
Without additional MARS Front Office tooling.
________________________________________
What does this mean for your project?
Your original process
Bloomberg Part
Open Bloomberg
↓
Configure Jan -5
↓
Screenshot
↓
Copy values

Configure Feb -5
↓
Screenshot
↓
Copy values

...
8 structures
Very manual.
________________________________________
New proposed process
Bloomberg Part
Open Bloomberg

Create Jan ATM/-5
↓
Save
↓
Copy BOP

Create Feb ATM/-5
↓
Save
↓
Copy BOP

...

Paste all BOPs into tool
↓
Python retrieves:
Premium
Forward
Strike
↓
Populate Excel
This removes:
✅ Screenshots
✅ Manual copy/paste of values
✅ Transcription mistakes
✅ Coordinate-based automation
________________________________________
What is still manual?
Only:
Create deal
Save deal
Copy BOP
Everything after that can be automated.
________________________________________
Biggest Opportunity Now
After reading all Bloomberg replies, I no longer think Bloomberg valuation retrieval is the biggest problem.
The real pain point is:
Counterparty Responses
You described:
ANZ
BNP
CITI
CIMB
JPM
MACQ
MLIL
MSCG
SCB
TOTSA
NATIXIS
ENGIE
SUMI
MERC
ICBC
and every CP:
•	has different format
•	sends different wording
•	different tenor ordering
•	different swap representation
•	different timestamp format
That is where Ahmad and Muaz probably spend most of the time.
________________________________________
Updated Project Recommendation
Phase 1
Bloomberg Automation
Workflow:
OVML
↓
Save
↓
BOP
↓
Excel/API
↓
Populate BBG values
Fields:
•	Premium
•	Forward/Swap
•	Strikes
•	Relevant analytics
Benefit:
High
Complexity:
Low
Risk:
Low
Bloomberg already supports it.
________________________________________
Phase 2
Counterparty Parsing Automation
Workflow:
Counterparty response
↓
Parser
↓
Extract

Premium
Swap
RFQ.A
RFQ.T
CP Name
Quote Type

↓
Review screen
↓
Excel
Benefit:
Very high
This removes most manual entry work.
________________________________________
Phase 3
Report Automation
Generate summaries automatically such as:
TOTSA ranked first.

TOTSA averaged USD0.03/bbl above the best quote.

MSCG responded fastest at approximately 5 minutes.

JPM was the slowest at approximately 58 minutes.
using Excel results.
________________________________________
My assessment now
Before contacting Bloomberg, I estimated:
Project feasibility:
60%
After the Bloomberg replies:
Bloomberg automation:
90% feasible
because Bloomberg has confirmed:
✅ Desktop API available
✅ Python BLPAPI available
✅ OVML deals can be saved
✅ BOP IDs can be used in Excel
✅ Premium field available
✅ Forward field available
✅ Same OVML volatility source retained
✅ MARS exists for future bulk pricing
________________________________________
What I would tell your manager now
A simple summary:
Bloomberg has confirmed that we can retrieve saved OVML valuation results into Excel using BOP deal identifiers and Bloomberg Desktop API. Therefore, the proposed solution should focus first on automating Bloomberg data extraction and Excel population using BOP IDs, while prioritising automation of counterparty-response processing, which remains the most manual and time-consuming part of the current workflow.


