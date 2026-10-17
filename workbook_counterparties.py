"""Complete, revision-bound RFQ quote sheet alongside the fixed legacy template."""
from xml.sax.saxutils import escape
from rfq_platform.domain.counterparties import session_directory, session_cps
from workbook_values import numeric


def sheet_name(session):
    return 'Quotes_' + session['date'].replace('-', '') + '_' + str(int(session.get('exercise_sequence') or 1))


def build_sheet(session, responses):
    headers = ['RFQ ID', 'RFQ date', 'Counterparty', 'Name at RFQ', 'Category at RFQ',
               'Tenor', 'Band', 'Upper strike', 'Lower strike', 'CP premium', 'CP swap ref',
               'CP arrival', 'Quote type', 'Synthetic', 'BBG premium', 'BBG swap ref',
               'BBG valuation', 'Participation', 'Category provenance', 'CP request']
    profiles = session_directory(session)
    rows = [headers]
    for cp in session_cps(session, responses):
        profile = profiles.get(cp, {})
        response = responses.get(cp, {})
        for q in response.get('quotes') or [{}]:
            benchmark = (session.get('bbg_benchmarks') or {}).get(str(q.get('tenor'))+'|'+str(q.get('band')), {})
            rows.append([session.get('session_id') or session['date']+'-'+str(session.get('exercise_sequence') or 1),
                session['date'], cp, profile.get('name', cp), profile.get('classification', 'Unclassified'),
                q.get('tenor'), q.get('band'), q.get('atm_strike'), q.get('lower_strike'),
                q.get('premium'), q.get('swap_ref'), q.get('quoted_at') or response.get('rfq_a'), q.get('quote_type'),
                ('Yes' if q.get('is_synthetic') else 'No') if q else None,
                benchmark.get('premium'), benchmark.get('swap_ref'), benchmark.get('valuation_at') or benchmark.get('timestamp'),
                'Quoted' if q else (session.get('cp_dispositions') or {}).get(cp, 'No approved quote'),
                profile.get('provenance', 'RFQ snapshot'), q.get('requested_at') or session.get('rfq_t')])
    output = []
    for index, values in enumerate(rows, 1):
        cells = []
        for col, value in enumerate(values):
            if value is None:
                continue
            ref = chr(65+col)+str(index)
            if index > 1 and col in (6, 7, 8, 9, 10, 14, 15):
                number = numeric(value)
                if number is not None:
                    cells.append(f'<c r="{ref}"><v>{number}</v></c>')
            else:
                # Inline strings never become executable Excel formulas.
                cells.append(f'<c r="{ref}" t="inlineStr"><is><t xml:space="preserve">{escape(str(value))}</t></is></c>')
        output.append(f'<row r="{index}">'+''.join(cells)+'</row>')
    return ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
            f'<dimension ref="A1:T{len(rows)}"/>'
            '<sheetViews><sheetView workbookViewId="0"><pane ySplit="1" topLeftCell="A2" activePane="bottomLeft" state="frozen"/></sheetView></sheetViews>'
            '<cols><col min="1" max="20" width="20" customWidth="1"/></cols>'
            '<sheetData>'+''.join(output)+f'</sheetData><autoFilter ref="A1:T{len(rows)}"/></worksheet>')
