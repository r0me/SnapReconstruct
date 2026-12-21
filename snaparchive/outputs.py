"""PDFs and spreadsheets made from an archive."""
import csv
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import urllib.parse
import zipfile
from xml.sax.saxutils import escape, quoteattr

import snapreconstruct as sr

from . import chats as chats_mod
from .library import ArchiveError, warn

MEDIA_PER_PDF = 300
MESSAGES_PER_PDF = 2500


# --- PDF --------------------------------------------------------------------

def find_browser():
    """Any Chrome-family browser can print a page to PDF. Edge is part of
    Windows, so most people need to install nothing."""
    names = ['google-chrome', 'google-chrome-stable', 'chromium', 'chromium-browser',
             'microsoft-edge', 'brave-browser', 'chrome', 'msedge']
    places = [os.environ.get('SNAPARCHIVE_BROWSER')]
    if sys.platform == 'darwin':
        for app in ('Google Chrome', 'Microsoft Edge', 'Chromium', 'Brave Browser'):
            places += [f'{root}/Applications/{app}.app/Contents/MacOS/{app}'
                       for root in ('', os.path.expanduser('~'))]
    elif sys.platform.startswith('win'):
        for var in ('PROGRAMFILES', 'PROGRAMFILES(X86)', 'LOCALAPPDATA'):
            root = os.environ.get(var)
            if root:
                places += [os.path.join(root, *p) for p in (
                    ('Google', 'Chrome', 'Application', 'chrome.exe'),
                    ('Microsoft', 'Edge', 'Application', 'msedge.exe'),
                    ('BraveSoftware', 'Brave-Browser', 'Application', 'brave.exe'))]
    for path in places + [shutil.which(n) for n in names]:
        if path and os.path.isfile(path):
            return path
    return None


def _print_page(browser, archive, query, target):
    page = pathlib.Path(archive.path, 'index.html').as_uri() + '?' + urllib.parse.urlencode(query)
    os.makedirs(os.path.dirname(target), exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='snaparchive_', ignore_cleanup_errors=True) \
            if sys.version_info >= (3, 10) else tempfile.TemporaryDirectory() as tmp:
        out = os.path.join(tmp, 'page.pdf')
        cmd = [browser, '--headless', '--disable-gpu', '--no-first-run', '--no-pdf-header-footer',
               '--allow-file-access-from-files', '--disable-background-networking', '--disable-component-update',
               '--host-resolver-rules=MAP * ~NOTFOUND',      # printing needs no internet
               '--user-data-dir=' + os.path.join(tmp, 'profile'),
               '--virtual-time-budget=20000', '--print-to-pdf=' + out]
        if hasattr(os, 'geteuid') and os.geteuid() == 0:
            cmd.append('--no-sandbox')       # Chrome refuses to start as root otherwise
        try:
            p = subprocess.run(cmd + [page], capture_output=True, stdin=subprocess.DEVNULL, timeout=600)
        except (OSError, subprocess.TimeoutExpired) as e:
            return str(e)
        if not os.path.isfile(out) or not os.path.getsize(out):
            lines = p.stderr.decode(errors='replace').strip().splitlines()
            return lines[-1] if lines else 'the browser wrote no PDF'
        shutil.move(out, target)
    return None


def pdf_jobs(main, archive, parts, chats_with=None):
    """(what to print, file name) for every PDF."""
    if 'stats' in parts:
        yield {'print': 'stats', 'title': 'Statistics'}, 'stats.pdf'
    for style in ('media', 'pictures'):
        if style not in parts:
            continue
        start = 0
        years = {}
        for n, m in enumerate(main['media']):      # sorted by date, so years are runs
            years.setdefault((m.get('date') or '')[:4] or 'undated', []).append(n)
        for year, numbers in years.items():
            count = -(-len(numbers) // MEDIA_PER_PDF)
            for k in range(count):
                start = numbers[0] + k * MEDIA_PER_PDF
                end = min(start + MEDIA_PER_PDF, numbers[-1] + 1)
                part = f'_part{k + 1}' if count > 1 else ''
                query = {'print': 'media', 'from': start, 'to': end, 'title': year}
                if style == 'pictures':
                    query['plain'] = 1
                yield query, f'{style}/{year}{part}.pdf'
    if 'chats' in parts:
        taken = set()
        for number, chat in enumerate(main['chats']):
            if chats_with and not {chat['user'].lower(), chat['title'].lower()} & chats_with:
                continue
            name = chats_mod.unique(chats_mod.safe_name(chat['title']) + '.pdf', taken)[:-4]
            count = max(1, -(-chat['n'] // MESSAGES_PER_PDF))
            for k in range(count):
                part = f'_part{k + 1}' if count > 1 else ''
                yield ({'print': 'chat', 'chat': number, 'from': k * MESSAGES_PER_PDF,
                        'to': (k + 1) * MESSAGES_PER_PDF, 'title': chat['title']},
                       f'chats/{name}{part}.pdf')


def write_pdfs(archive, main, parts, chats_with=None, target=None):
    browser = find_browser()
    if not browser:
        raise ArchiveError('Making PDFs needs Chrome, Edge, Chromium or Brave, and none was found.\n'
                           '  You can also open index.html in any browser and print from there.')
    jobs = list(pdf_jobs(main, archive, parts, chats_with))
    if not jobs:
        raise ArchiveError('Nothing to print: no chat has that name')
    folder = os.path.abspath(target or os.path.join(archive.path, 'pdf'))
    sr.phase('Making PDFs')
    progress = sr.Progress('PDFs', len(jobs))
    failed = 0
    for query, name in jobs:
        progress.step(name)
        error = _print_page(browser, archive, query, os.path.join(folder, *name.split('/')))
        if error:
            failed += 1
            progress.interrupt(f'  ✗ {name}: {error}')
    progress.close()
    if failed:
        warn(f'{failed} of {len(jobs)} PDFs could not be made')
    return folder, failed


# --- spreadsheets -----------------------------------------------------------

def _rows(table):
    yield [table['first']] + [s['name'] for s in table['series']]
    for i, label in enumerate(table['labels']):
        yield [label] + [s['values'][i] for s in table['series']]


def _tables(stats):
    tiles = {'id': 'summary', 'title': 'Summary', 'chart': None, 'first': '',
             'labels': [n for n, _ in stats['tiles']],
             'series': [{'name': 'Total', 'values': [v for _, v in stats['tiles']]}]}
    return [tiles] + stats['tables']


def _safe_cell(value):
    """Names come from other people; a leading = would be run as a formula."""
    return "'" + value if isinstance(value, str) and value[:1] in '=+-@' and value[:1] else value


def write_csv(stats, folder):
    os.makedirs(folder, exist_ok=True)
    for table in _tables(stats):
        with open(os.path.join(folder, table['id'] + '.csv'), 'w', newline='',
                  encoding='utf-8-sig') as fh:
            csv.writer(fh).writerows([_safe_cell(c) for c in row] for row in _rows(table))
    return folder


XML = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
OFFICE = 'http://schemas.openxmlformats.org/officeDocument/2006/relationships'
PACKAGE = 'http://schemas.openxmlformats.org/package/2006'
SHEET = 'http://schemas.openxmlformats.org/spreadsheetml/2006/main'
DRAW = 'http://schemas.openxmlformats.org/drawingml/2006'


def _clean(text):
    return escape(''.join(c for c in str(text) if c >= ' ' or c == '\t'))


def _rels(entries):
    return (f'{XML}<Relationships xmlns="{PACKAGE}/relationships">' + ''.join(
        f'<Relationship Id="rId{n}" Type="{OFFICE}/{kind}" Target="{target}"/>'
        for n, (kind, target) in enumerate(entries, 1)) + '</Relationships>')


def _xlsx_chart(table, sheet):
    kind = 'lineChart' if table['chart'] == 'line' else 'barChart'
    last = len(table['labels']) + 1
    series = ''
    for n, s in enumerate(table['series']):
        col, colour = 'BC'[n], ('257DE0', 'F47230')[n]
        fill = f'<a:solidFill><a:srgbClr val="{colour}"/></a:solidFill>'
        shape = f'<a:ln w="25400">{fill}</a:ln>' if kind == 'lineChart' else fill
        series += (
            f'<c:ser><c:idx val="{n}"/><c:order val="{n}"/>'
            f"<c:tx><c:strRef><c:f>'{sheet}'!${col}$1</c:f><c:strCache><c:ptCount val=\"1\"/>"
            f'<c:pt idx="0"><c:v>{_clean(s["name"])}</c:v></c:pt></c:strCache></c:strRef></c:tx>'
            f'<c:spPr>{shape}</c:spPr>'
            + ('<c:marker><c:symbol val="none"/></c:marker>' if kind == 'lineChart'
               else '<c:invertIfNegative val="0"/>')
            + f"<c:cat><c:strRef><c:f>'{sheet}'!$A$2:$A${last}</c:f></c:strRef></c:cat>"
            f"<c:val><c:numRef><c:f>'{sheet}'!${col}$2:${col}${last}</c:f></c:numRef></c:val>"
            + ('<c:smooth val="0"/>' if kind == 'lineChart' else '') + '</c:ser>')
    sideways = table['chart'] == 'bars'
    head = (f'<c:barDir val="{"bar" if sideways else "col"}"/>' if kind == 'barChart' else '') \
        + f'<c:grouping val="{"standard" if kind == "lineChart" else "clustered"}"/><c:varyColors val="0"/>'
    tail = '<c:gapWidth val="60"/>' if kind == 'barChart' else '<c:marker val="1"/>'
    legend = ('<c:legend><c:legendPos val="b"/><c:overlay val="0"/></c:legend>'
              if len(table['series']) > 1 else '')
    return (
        f'{XML}<c:chartSpace xmlns:c="{DRAW}/chart" xmlns:a="{DRAW}/main"><c:chart><c:title><c:tx>'
        f'<c:rich><a:bodyPr/><a:p><a:r><a:rPr lang="en-US" sz="1400"/><a:t>{_clean(table["title"])}</a:t></a:r></a:p>'
        '</c:rich></c:tx><c:overlay val="0"/></c:title><c:autoTitleDeleted val="0"/>'
        f'<c:plotArea><c:layout/><c:{kind}>{head}{series}{tail}<c:axId val="1"/><c:axId val="2"/></c:{kind}>'
        f'<c:catAx><c:axId val="1"/><c:scaling><c:orientation val="{"maxMin" if sideways else "minMax"}"/></c:scaling>'
        f'<c:delete val="0"/><c:axPos val="{"l" if sideways else "b"}"/><c:tickLblPos val="nextTo"/><c:crossAx val="2"/></c:catAx>'
        '<c:valAx><c:axId val="2"/><c:scaling><c:orientation val="minMax"/></c:scaling><c:delete val="0"/>'
        f'<c:axPos val="{"b" if sideways else "l"}"/><c:majorGridlines><c:spPr><a:ln w="6350"><a:solidFill>'
        '<a:srgbClr val="E6E6E6"/></a:solidFill></a:ln></c:spPr></c:majorGridlines><c:numFmt formatCode="#,##0" sourceLinked="0"/>'
        f'<c:tickLblPos val="nextTo"/><c:crossAx val="1"/></c:valAx></c:plotArea>{legend}'
        '<c:plotVisOnly val="1"/></c:chart></c:chartSpace>')


def write_xlsx(stats, path):
    """A workbook with one sheet and one real, editable chart per table."""
    tables = _tables(stats)
    types, book, book_rels, files = '', '', [], {}
    for n, table in enumerate(tables, 1):
        name = table['title'][:31]
        rows = ''
        for r, row in enumerate(_rows(table), 1):
            cells = ''
            for c, value in enumerate(row):
                ref = f'{"ABC"[c]}{r}'
                cells += (f'<c r="{ref}"><v>{value}</v></c>' if isinstance(value, (int, float)) else
                          f'<c r="{ref}" t="inlineStr" s="{int(r == 1)}"><is><t>{_clean(value)}</t></is></c>')
            rows += f'<row r="{r}">{cells}</row>'
        drawing = '<drawing r:id="rId1"/>' if table['chart'] else ''
        files[f'xl/worksheets/sheet{n}.xml'] = (
            f'{XML}<worksheet xmlns="{SHEET}" xmlns:r="{OFFICE}"><cols><col min="1" max="1" width="28" customWidth="1"/>'
            f'<col min="2" max="3" width="20" customWidth="1"/></cols><sheetData>{rows}</sheetData>{drawing}</worksheet>')
        types += (f'<Override PartName="/xl/worksheets/sheet{n}.xml" ContentType='
                  '"application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>')
        book += f'<sheet name={quoteattr(name)} sheetId="{n}" r:id="rId{n}"/>'
        book_rels.append(('worksheet', f'worksheets/sheet{n}.xml'))
        if not table['chart']:
            continue
        height = 20 if table['chart'] != 'bars' else max(20, len(table['labels']) + 6)
        files[f'xl/worksheets/_rels/sheet{n}.xml.rels'] = _rels([('drawing', f'../drawings/drawing{n}.xml')])
        files[f'xl/drawings/_rels/drawing{n}.xml.rels'] = _rels([('chart', f'../charts/chart{n}.xml')])
        files[f'xl/drawings/drawing{n}.xml'] = (
            f'{XML}<xdr:wsDr xmlns:xdr="{DRAW}/spreadsheetDrawing" xmlns:a="{DRAW}/main"><xdr:twoCellAnchor>'
            '<xdr:from><xdr:col>4</xdr:col><xdr:colOff>0</xdr:colOff><xdr:row>1</xdr:row><xdr:rowOff>0</xdr:rowOff></xdr:from>'
            f'<xdr:to><xdr:col>15</xdr:col><xdr:colOff>0</xdr:colOff><xdr:row>{height + 1}</xdr:row><xdr:rowOff>0</xdr:rowOff></xdr:to>'
            f'<xdr:graphicFrame macro=""><xdr:nvGraphicFramePr><xdr:cNvPr id="2" name={quoteattr(table["title"])}/><xdr:cNvGraphicFramePr/>'
            '</xdr:nvGraphicFramePr><xdr:xfrm><a:off x="0" y="0"/><a:ext cx="0" cy="0"/></xdr:xfrm><a:graphic>'
            f'<a:graphicData uri="{DRAW}/chart"><c:chart xmlns:c="{DRAW}/chart" xmlns:r="{OFFICE}" r:id="rId1"/></a:graphicData>'
            '</a:graphic></xdr:graphicFrame><xdr:clientData/></xdr:twoCellAnchor></xdr:wsDr>')
        files[f'xl/charts/chart{n}.xml'] = _xlsx_chart(table, name)
        types += (f'<Override PartName="/xl/drawings/drawing{n}.xml" ContentType="application/vnd.openxmlformats-officedocument.drawing+xml"/>'
                  f'<Override PartName="/xl/charts/chart{n}.xml" ContentType="application/vnd.openxmlformats-officedocument.drawingml.chart+xml"/>')
    book_rels.append(('styles', 'styles.xml'))
    main = 'application/vnd.openxmlformats-officedocument.spreadsheetml'
    files['[Content_Types].xml'] = (
        f'{XML}<Types xmlns="{PACKAGE}/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        f'<Default Extension="xml" ContentType="application/xml"/><Override PartName="/xl/workbook.xml" ContentType="{main}.sheet.main+xml"/>'
        f'<Override PartName="/xl/styles.xml" ContentType="{main}.styles+xml"/>{types}</Types>')
    files['_rels/.rels'] = _rels([('officeDocument', 'xl/workbook.xml')])
    files['xl/workbook.xml'] = f'{XML}<workbook xmlns="{SHEET}" xmlns:r="{OFFICE}"><sheets>{book}</sheets></workbook>'
    files['xl/_rels/workbook.xml.rels'] = _rels(book_rels)
    files['xl/styles.xml'] = (
        f'{XML}<styleSheet xmlns="{SHEET}"><fonts count="2"><font><sz val="11"/><name val="Calibri"/></font><font><b/><sz val="11"/>'
        '<name val="Calibri"/></font></fonts><fills count="2"><fill><patternFill patternType="none"/></fill><fill><patternFill patternType="gray125"/></fill></fills>'
        '<borders count="1"><border/></borders><cellStyleXfs count="1"><xf/></cellStyleXfs><cellXfs count="2"><xf xfId="0"/><xf fontId="1" applyFont="1" xfId="0"/></cellXfs></styleSheet>')
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with zipfile.ZipFile(path, 'w', zipfile.ZIP_DEFLATED) as zf:
        for name in sorted(files):
            zf.writestr(name, files[name])
    return path


def write_ods(stats, path):
    ns = 'urn:oasis:names:tc:opendocument:xmlns:'
    sheets = ''
    for table in _tables(stats):
        rows = ''
        for row in _rows(table):
            rows += '<table:table-row>' + ''.join(
                f'<table:table-cell office:value-type="float" office:value="{v}"><text:p>{v}</text:p></table:table-cell>'
                if isinstance(v, (int, float)) else
                f'<table:table-cell office:value-type="string"><text:p>{_clean(v)}</text:p></table:table-cell>'
                for v in row) + '</table:table-row>'
        sheets += f'<table:table table:name={quoteattr(table["title"])}>{rows}</table:table>'
    mime = 'application/vnd.oasis.opendocument.spreadsheet'
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with zipfile.ZipFile(path, 'w', zipfile.ZIP_DEFLATED) as zf:
        zf.writestr('mimetype', mime, zipfile.ZIP_STORED)      # must be first and uncompressed
        zf.writestr('META-INF/manifest.xml', (
            f'{XML}<manifest:manifest xmlns:manifest="{ns}manifest:1.0" manifest:version="1.2">'
            f'<manifest:file-entry manifest:full-path="/" manifest:media-type="{mime}"/>'
            '<manifest:file-entry manifest:full-path="content.xml" manifest:media-type="text/xml"/></manifest:manifest>'))
        zf.writestr('content.xml', (
            f'{XML}<office:document-content xmlns:office="{ns}office:1.0" xmlns:table="{ns}table:1.0" xmlns:text="{ns}text:1.0" '
            f'office:version="1.2"><office:body><office:spreadsheet>{sheets}</office:spreadsheet></office:body></office:document-content>'))
    return path
