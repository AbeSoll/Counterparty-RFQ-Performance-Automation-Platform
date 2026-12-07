"""Preserve existing monthly blocks; update by date/sequence, append when needed.

The supplied GCEM layout has eight structures and fifteen CP rows per RFQ.
Only this bounded layout is supported, never a best-effort silent truncation.
"""
import re
from datetime import date, timedelta
from rfq_platform.infrastructure.safe_xml import fromstring as safe_fromstring
from xml.sax.saxutils import escape, unescape

from workbook_values import patch_cells, session_inputs, structure_blocks

CELL = re.compile(r'<c\b[^>]*?(?:/>|>.*?</c>)', re.S)
ROW = re.compile(r'<row\b[^>]*\br="(\d+)"[^>]*>.*?</row>', re.S)


def translate(formula, rows, columns=0):
    # Quoted string literals and quoted sheet names must not be translated.
    tokens = re.split(r'("(?:[^"]|"")*"|\'(?:[^\']|\'\')*\')', formula)
    def shift(m):
        fixed_col, col, fixed_row, row = m.groups()
        if not fixed_col and columns:
            number = 0
            for c in col: number = number * 26 + ord(c) - 64
            number += columns
            col = ''
            while number:
                number, digit = divmod(number-1,26)
                col = chr(65+digit)+col
        return fixed_col+col+fixed_row+str(int(row)+(0 if fixed_row else rows))
    for i in range(0,len(tokens),2):
        tokens[i] = re.sub(r'(?<![A-Za-z0-9_])([$]?)([A-Z]{1,3})([$]?)([1-9]\d*)(?![A-Za-z0-9_!\(])',shift,tokens[i])
    return ''.join(tokens)


def col_number(ref):
    value = 0
    for c in re.match('[A-Z]+',ref)[0]: value = value*26+ord(c)-64
    return value


def append_block(source, start):
    """Clone row styles/formulas/merges without resaving worksheet markup."""
    roots = {}
    for cell in CELL.findall(source):
        f = re.search(r'<f\b([^>]*)>(.*?)</f>',cell,re.S)
        if f:
            si = re.search(r'\bsi="(\d+)"',f[1])
            if si: roots[si[1]] = (re.search(r'\br="([A-Z]+\d+)"',cell)[1],unescape(f[2]))
    delta = start-17
    rows = [m[0] for m in ROW.finditer(source) if 17 <= int(m[1]) <= 136]
    if len(rows) != 120:
        raise ValueError('Monthly template must contain the complete 120-row RFQ block')
    def clone_cell(m):
        cell=m[0]; ref=re.search(r'\br="([A-Z]+)(\d+)"',cell)
        old=ref[1]+ref[2]; new=ref[1]+str(int(ref[2])+delta)
        f=re.search(r'<f\b[^>]*?(?:/>|>.*?</f>)',cell,re.S)
        if f:
            node=safe_fromstring(f[0]); formula=node.text
            if node.get('t') == 'array':
                raise ValueError('Array formula in monthly RFQ block requires a reviewed template')
            if node.get('t') == 'shared':
                master,formula=roots[node.get('si')]
                formula=translate(formula,int(ref[2])-int(re.search(r'\d+',master)[0]),col_number(old)-col_number(master))
            cell=cell[:f.start()]+'<f>'+escape(translate(formula or '',delta))+'</f>'+cell[f.end():]
            cell=re.sub(r'<v\b[^>]*?(?:/>|>.*?</v>)','',cell,flags=re.S)
        return cell.replace(f'r="{old}"',f'r="{new}"',1)
    cloned=[]
    for row in rows:
        row=CELL.sub(clone_cell,row)
        row=re.sub(r'^(<row\b[^>]*\br=")(\d+)',lambda m:m[1]+str(int(m[2])+delta),row)
        cloned.append(row)
    result=source.replace('</sheetData>',''.join(cloned)+'</sheetData>')
    merges=re.search(r'<mergeCells\b[^>]*>(.*?)</mergeCells>',result,re.S)
    if merges:
        additions=[]
        for ref in re.findall(r'<mergeCell\b[^>]*ref="([^"]+)"',merges[1]):
            numbers=list(map(int,re.findall(r'\d+',ref)))
            if min(numbers)>=17 and max(numbers)<=136:
                additions.append('<mergeCell ref="'+translate(ref,delta)+'"/>')
        body=merges[1]+''.join(additions)
        result=result[:merges.start()]+f'<mergeCells count="{len(re.findall(r"<mergeCell\b",body))}">'+body+'</mergeCells>'+result[merges.end():]
    return result


def populate_monthly(source, sessions, shared_strings, prototype, cps, offsets, *, date1904=False, retain_history=True):
    cells={}
    for cell in CELL.findall(source):
        node=safe_fromstring(cell); ref=node.get('r'); val=node.find('v')
        value=val.text if val is not None else None
        if node.get('t')=='s' and value is not None: value=shared_strings[int(value)]
        if node.get('t')=='inlineStr': value=''.join(node.itertext())
        cells[ref]=value
    starts=sorted(int(ref[1:]) for ref in cells if re.fullmatch(r'C\d+',ref) and int(ref[1:])>=17 and (int(ref[1:])-17)%120==0)
    if not starts: starts=[17]
    # Never silently replace another RFQ's monthly block during single-session sync.
    positions={}; sequences={}; vacant=[]
    for start in starts:
        value=cells.get(f'C{start}')
        if not value: vacant.append(start); continue
        try:
            day=date.fromisoformat(value[:10]).isoformat() if '-' in value else (date(1904,1,1) if date1904 else date(1899,12,30))+timedelta(days=float(value))
            day=str(day)
        except (ValueError,OverflowError):
            raise ValueError(f'Cannot identify monthly RFQ date in C{start}')
        sequences[day]=sequences.get(day,0)+1
        positions[(day,sequences[day])]=start
    old_end=max(starts)+119
    result=source
    selected_keys={(s['date'],int(s.get('exercise_sequence') or 1)) for s,_ in sessions}
    if not retain_history:
        # Scope-limited reports must not contain unrelated source prices. Keep
        # the original styled rows, but clear their inputs and CP labels so the
        # original summary COUNTIF/AVERAGEIF ranges cannot count stale sessions.
        for key,start in list(positions.items()):
            if key in selected_keys: continue
            empty={f'{col}{row}':('n',None) for row in range(start,start+120) for col in ('L','M','N','O','P','Q','R')}
            empty.update({f'{col}{row}':('n',None) for row in range(start,start+120,15) for col in ('A','C','E','H','I','J','K')})
            result=patch_cells(result,empty)
            vacant.append(start)
            del positions[key]
    for session,responses in sessions:
        key=(session['date'],int(session.get('exercise_sequence') or 1))
        start=positions.get(key)
        if start is None:
            if vacant: start=vacant.pop(0)
            else:
                start=max(starts)+120
                if start+119>1048576: raise ValueError('Excel worksheet row limit exceeded')
                result=append_block(result,start); starts.append(start)
            positions[key]=start
        blocks=[{**b,'header_row':b['header_row']+start-17} for b in structure_blocks(session,prototype)]
        result=patch_cells(result,session_inputs(session,responses,blocks,cps,offsets,date1904=date1904))
    new_end=max(starts)+119
    if new_end!=old_end:
        # Expand existing summary ranges, not their financial calculation policy.
        def summary(m):
            if int(m[1])>16: return m[0]
            return re.sub(rf'\${old_end}(?!\d)',f'${new_end}',m[0])
        result=ROW.sub(summary,result)
        result=re.sub(r'(<dimension\b[^>]*ref="[A-Z]+\d+:[A-Z]+)\d+',lambda m:m[1]+str(new_end),result)
        result=re.sub(r'\bsqref="([^"]+)"',lambda m:'sqref="'+re.sub(rf'(?<=[A-Z]){old_end}(?!\d)',str(new_end),m[1])+'"',result)
    return result,shared_strings
