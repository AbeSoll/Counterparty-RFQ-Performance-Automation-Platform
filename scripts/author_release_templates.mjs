// Developer-only authoring. Uses the supplied public specification, never an
// operational workbook. Run a copy beside the bundled node_modules junction.
import fs from 'node:fs/promises';
import path from 'node:path';
import { Workbook, SpreadsheetFile } from '@oai/artifact-tool';

const [specPath, outputRoot] = process.argv.slice(2);
if (!specPath || !outputRoot) throw new Error('Expected specification and new output directory.');
const spec = JSON.parse(await fs.readFile(specPath, 'utf8'));
if (spec.schema_version !== 1 || spec.workbooks.length !== 2) throw new Error('Unsupported template specification.');
await fs.mkdir(outputRoot, {recursive: false});
let rendered = 0;
for (const item of spec.workbooks) {
  const wb = Workbook.create();
  for (const name of Object.keys(item.sheets)) wb.worksheets.add(name);
  for (const [name, cells] of Object.entries(item.sheets)) {
    const sheet = wb.worksheets.getItem(name);
    const daily = name === 'TemplateByDay' || name === 'FlexiblePrototype';
    const summary = name === 'Live_Summary' || name === 'RFQ_Report_Data';
    const area = daily ? 'A1:AD136' : summary ? 'A1:Q23' : 'A1:H8';
    sheet.getRange(area).format.font = {name: 'Arial', size: 10, color: '#172B3A'};
    sheet.getRange(area).format.rowHeight = 23;
    sheet.getRange(area).format.columnWidth = 16;
    sheet.getRange(area).format.verticalAlignment = 'center';
    sheet.showGridLines = false;
    if (daily) {
      sheet.getRange('A1').format.font = {name: 'Arial', size: 14, bold: true, color: '#172B3A'};
      sheet.getRange('A16:AD16').format = {fill: '#21485B',font:{color:'#FFFFFF',bold:true},rowHeight:32};
      sheet.getRange('A16:AD16').format.wrapText = true;
      sheet.getRange('A16:AD16').format.horizontalAlignment = 'center';
      sheet.getRange('C:C').format.columnWidth = 17;
      sheet.getRange('E:E').format.columnWidth = 17;
      sheet.getRange('A:A').format.columnWidth = 8;
      sheet.getRange('B:B').format.columnWidth = 8;
      sheet.getRange('L:L').format.columnWidth = 15;
      sheet.getRange('Q:R').format.columnWidth = 23;
      sheet.getRange('H17:R136').format.fill = '#FFF9E9';
      sheet.getRange('S17:T136').format.fill = '#F0F5F8';
      sheet.getRange('W17:W136').format.fill = '#F0F5F8';
      sheet.getRange('I17:O136').setNumberFormat('0.00');
      sheet.getRange('S17:T136').setNumberFormat('0.00');
      sheet.getRange('Q17:R136').setNumberFormat('dd/mm/yyyy hh:mm:ss');
      sheet.getRange('W17:W136').setNumberFormat('[h]:mm:ss');
      sheet.getRange('D6:R6').setNumberFormat('[h]:mm:ss');
      sheet.getRange('D4:R5').setNumberFormat('0.00');
      sheet.getRange('C17:C136').setNumberFormat('dd-mmm-yyyy');
      sheet.freezePanes.freezeRows(16);
    } else if (summary) {
      sheet.getRange('A1').format.font = {name:'Arial',size:14,bold:true,color:'#172B3A'};
      sheet.getRange('A:A').format.columnWidth = 23;
      sheet.getRange('B:B').format.columnWidth = 24;
      sheet.getRange('C:D').format.columnWidth = 23;
      sheet.getRange('E:E').format.columnWidth = 20;
      sheet.getRange('F:Q').format.columnWidth = 17;
      sheet.getRange('A8:Q8').format = {fill:'#21485B',font:{color:'#FFFFFF',bold:true},rowHeight:38,wrapText:true};
      sheet.getRange('A8:Q8').format.horizontalAlignment = 'center';
      sheet.getRange('C9:D23').setNumberFormat('0.00');
      sheet.getRange('E9:E23').setNumberFormat('[h]:mm:ss');
      sheet.getRange('F9:K23').setNumberFormat('0');
      sheet.getRange('L9:N23').setNumberFormat('0.00');
      sheet.getRange('O9:O23').setNumberFormat('0');
      sheet.getRange('P9:Q23').setNumberFormat('0.0');
      for (let r=10;r<=23;r+=2) sheet.getRange(`A${r}:Q${r}`).format.fill='#F0F5F8';
      sheet.freezePanes.freezeRows(8);
    } else {
      sheet.getRange('A1').format.font={name:'Arial',size:14,bold:true,color:'#172B3A'};
      sheet.getRange('A:A').format.columnWidth=74;
    }
    for (const [ref, [kind, value]] of Object.entries(cells)) {
      const cell=sheet.getRange(ref);
      if(kind==='f') cell.formulas=[['='+value]];
      else cell.values=[[kind==='n' ? Number(value) : value]];
    }
    if(name==='Live_Summary') sheet.getRange('A7:Q7').merge();
  }
  wb.recalculate();
  for (const name of Object.keys(item.sheets)) {
    const daily=name==='TemplateByDay'||name==='FlexiblePrototype';
    const compact=name==='Live_Summary'||name==='RFQ_Report_Data';
    const blob=await wb.render({sheetName:name,range:daily?'A1:W34':compact?'A1:G23':'A1:H8',scale:1.3,format:'png'});
    await fs.writeFile(path.join(outputRoot,`${item.filename.replace('.xlsx','')}-${name}.png`),new Uint8Array(await blob.arrayBuffer()));
    rendered++;
  }
  const xlsx=await SpreadsheetFile.exportXlsx(wb);
  await xlsx.save(path.join(outputRoot,item.filename));
}
console.log(JSON.stringify({workbooks:2,rendered,source:'public specification only'}));
