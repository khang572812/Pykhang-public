# -*- coding: utf-8 -*-
"""Template-preserving XLSX writer. Pure Python 2.7/3; no Excel dependency.

Patch the two template sheets, copy every other ZIP member unchanged, and
publish only a complete workbook. DOM preserves namespace declarations used
by Excel's mc:Ignorable attributes (ElementTree can silently discard them).
"""
from __future__ import unicode_literals
import copy
import hashlib
import pk_resources
import duct_stiffening as stiffening
import json
import math
import os
import posixpath
import re
import tempfile
import zipfile
from xml.dom import minidom

try:
    text = unicode
except NameError:
    text = str

NS = 'http://schemas.openxmlformats.org/spreadsheetml/2006/main'
REL = 'http://schemas.openxmlformats.org/officeDocument/2006/relationships'
PKG = 'http://schemas.openxmlformats.org/package/2006/relationships'
CONTENT = 'application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml'
DATA = 'Data_Revit'
REFERENCE = 'Minh_hoa_mau'
HEADERS = ['STT', 'Số lượng', 'TYPE', 'SIZE', 'L/R (mm)', 'THK (mm)',
           'Đầu A', 'Đầu B', 'EI', 'Ghi chú chế tạo', 'Tuyến', 'ElementId',
           'Family / Type', 'Trạng thái', 'Góc (độ)', 'Độ lệch (mm)',
           'Chiều dài (mm)', 'Bán kính trong (mm)', 'W (mm)', 'H (mm)',
           'Mã dữ liệu', 'Hình học đầu nối']


def template_path():
    return pk_resources.DUCT_ORDER_TEMPLATE


def children(node, name):
    return [n for n in node.childNodes if n.nodeType == n.ELEMENT_NODE
            and (n.localName or n.tagName) == name]


def first(node, name):
    found = children(node, name)
    return found[0] if found else None


def add(node, name, attrs=None, value=None):
    doc = node if node.nodeType == node.DOCUMENT_NODE else node.ownerDocument
    result = doc.createElementNS(node.namespaceURI or NS, name)
    for key, item in (attrs or {}).items():
        result.setAttribute(key, text(item))
    if value is not None:
        result.appendChild(doc.createTextNode(text(value)))
    node.appendChild(result)
    return result


def xml(doc):
    return doc.toxml(encoding='UTF-8')


def column(number):
    result = ''
    while number:
        number, remainder = divmod(number-1, 26)
        result = chr(65+remainder)+result
    return result


def column_index(address):
    value = 0
    for char in re.match(r'[A-Z]+', address).group(0):
        value = value*26+ord(char)-64
    return value


class Sheet(object):
    def __init__(self, document):
        self.doc = document
        self.root = document.documentElement
        self.data = first(self.root, 'sheetData')
        self.rows = {int(r.getAttribute('r')): r for r in children(self.data, 'row')}

    def row(self, number, prototype=None):
        if number not in self.rows:
            row = prototype.cloneNode(True) if prototype is not None else self.doc.createElementNS(NS, 'row')
            row.setAttribute('r', text(number))
            for cell in children(row, 'c'):
                cell.setAttribute('r', re.sub(r'\d+$', text(number), cell.getAttribute('r')))
            before = next((self.rows[k] for k in sorted(self.rows) if k > number), None)
            if before is None:
                self.data.appendChild(row)
            else:
                self.data.insertBefore(row, before)
            self.rows[number] = row
        return self.rows[number]

    def cell(self, address):
        number = int(re.search(r'\d+$', address).group(0))
        row = self.row(number)
        for cell in children(row, 'c'):
            if cell.getAttribute('r') == address:
                return cell
        cell = self.doc.createElementNS(NS, 'c')
        cell.setAttribute('r', address)
        before = next((c for c in children(row, 'c') if column_index(c.getAttribute('r')) > column_index(address)), None)
        if before is None:
            row.appendChild(cell)
        else:
            row.insertBefore(cell, before)
        return cell

    def put(self, address, value='', formula=None, style=None):
        cell = self.cell(address)
        while cell.firstChild:
            cell.removeChild(cell.firstChild)
        if cell.hasAttribute('t'):
            cell.removeAttribute('t')
        if style is not None:
            cell.setAttribute('s', text(style))
        if formula is not None:
            add(cell, 'f', value=formula)
            if not isinstance(value, (int, float)):
                cell.setAttribute('t', 'str')
            add(cell, 'v', value=value)
        elif isinstance(value, (int, float)):
            if math.isnan(float(value)) or math.isinf(float(value)):
                raise ValueError('Giá trị Excel phải là số hữu hạn.')
            add(cell, 'v', value=repr(value))
        elif value != '' and value is not None:
            cell.setAttribute('t', 'inlineStr')
            string = add(cell, 'is')
            add(string, 't', {'xml:space': 'preserve'}, value)
        return cell


def new_sheet():
    doc = minidom.parseString(('<worksheet xmlns="'+NS+'" xmlns:r="'+REL+'">'
        '<dimension ref="A1:A1"/><sheetViews><sheetView workbookViewId="0" showGridLines="0">'
        '<pane ySplit="1" topLeftCell="A2" activePane="bottomLeft" state="frozen"/>'
        '</sheetView></sheetViews><sheetFormatPr defaultRowHeight="18"/><cols/>'
        '<sheetData/></worksheet>').encode('utf-8'))
    return Sheet(doc)


def table_sheet(rows, widths):
    sheet = new_sheet()
    for i, values in enumerate(rows, 1):
        sheet.row(i).setAttribute('ht', '30' if i == 1 else '24')
        sheet.row(i).setAttribute('customHeight', '1')
        for j, value in enumerate(values, 1):
            sheet.put(column(j)+text(i), value, style=18 if i == 1 else 138)
    for i, width in enumerate(widths, 1):
        add(first(sheet.root, 'cols'), 'col', {'min':i,'max':i,'width':width,'customWidth':1})
    last = column(max(len(row) for row in rows))+text(len(rows))
    first(sheet.root, 'dimension').setAttribute('ref', 'A1:'+last)
    add(sheet.root, 'autoFilter', {'ref':'A1:'+last})
    return sheet


def stiffening_sheet():
    """Editable lookup table read by the 'Tăng cứng (tra cứu)' formulas of Data_Revit."""
    sheet = new_sheet()
    sheet.put('A1', 'TRA CỨU TĂNG CỨNG ỐNG GIÓ (ỐNG THẲNG CHỮ NHẬT)', style=18)
    sheet.put('A2', 'Sửa trực tiếp bảng dưới theo hồ sơ dự án; ghi chú trong Data_Revit, Detail và DHCT tự cập nhật. '
                    'Biên tính bằng mm nguyên và bao gồm cả hai đầu; ô "đến" để trống = không giới hạn. '
                    'Nhóm "Chống cháy" = dòng có cấp EI. Muốn dùng cho mọi lần xuất: thêm sheet này vào file mẫu duct_order.xlsx.',
              style=138)
    add(add(sheet.root, 'mergeCells', {'count': 2}), 'mergeCell', {'ref': 'A1:G1'})
    add(first(sheet.root, 'mergeCells'), 'mergeCell', {'ref': 'A2:G3'})
    for j, header in enumerate(stiffening.HEADERS, 1):
        sheet.put(column(j)+'4', header, style=18)
    for i, rule in enumerate(stiffening.DEFAULT_RULES, stiffening.FIRST_ROW):
        for j, value in enumerate(rule, 1):
            sheet.put(column(j)+text(i), '' if value is None else value, style=138)
    for i in range(1, stiffening.LAST_ROW+1):
        sheet.row(i).setAttribute('ht', '42' if i == 2 else '22')
        sheet.row(i).setAttribute('customHeight', '1')
    for i, width in enumerate(stiffening.WIDTHS, 1):
        add(first(sheet.root, 'cols'), 'col', {'min':i,'max':i,'width':width,'customWidth':1})
    first(sheet.root, 'dimension').setAttribute('ref', 'A1:G'+text(stiffening.LAST_ROW))
    pane = first(first(first(sheet.root, 'sheetViews'), 'sheetView'), 'pane')
    pane.setAttribute('ySplit', '4')
    pane.setAttribute('topLeftCell', 'A5')
    return sheet


def key_for(group):
    from duct_order import PART_FIELDS
    data = [group.get(field, '') for field in PART_FIELDS]
    return hashlib.sha256(json.dumps(data, ensure_ascii=False, separators=(',', ':')).encode('utf-8')).hexdigest()[:24]


def whole_mm(value):
    """Round display dimensions half away from zero; retain measured geometry."""
    if value in ('', None):
        return ''
    value=float(value)
    if math.isnan(value) or math.isinf(value):
        raise ValueError('Kích thước hiển thị phải là số hữu hạn.')
    return int(math.copysign(math.floor(abs(value)+.5),value))


def size_text(value):
    return re.sub(r'\d+(?:\.\d+)?',lambda m:text(whole_mm(m.group(0))),value)


def raw_values(group):
    measure = 'R'+text(whole_mm(group['radius'])) if group.get('radius') else whole_mm(group.get('length', ''))
    route_label = group.get('tuyen') or ', '.join(text(v) for v in group.get('routes', ()))
    return [group['number'], group['quantity'], group['code'], size_text(group['size']), measure,
            group['thickness'], group['joint_a'], group['joint_b'], group.get('ei', ''),
            notes_text(group), route_label,
            ', '.join(text(v) for v in group.get('ids', ())), group.get('family_type', ''),
            group.get('status', ''), group.get('angle', ''), group.get('offset', ''),
            group.get('length', ''), group.get('radius', ''), group.get('width', ''),
            group.get('height', ''), key_for(group), group.get('geometry_signature', '')]


def shift_ref(value, extra):
    # Used only for range attributes / print names, never arbitrary formula text.
    return re.sub(r'(\$?[A-Z]+\$?)(\d+)', lambda m: m.group(1)+text(
        int(m.group(2))+extra if int(m.group(2)) >= 62 else int(m.group(2))), value)


def _order_entries(groups):
    from duct_order import UNKNOWN_ROUTE
    entries, current, route_no = [], None, 0
    for idx, group in enumerate(groups):
        title = (group.get('tuyen') or '').strip() or UNKNOWN_ROUTE
        if title != current:
            current = title
            route_no += 1
            entries.append(('header', 'TUYẾN {} - {}'.format(route_no, title), None))
        entries.append(('group', idx, group))
    return entries


def prepare_order(sheet, groups):
    entries = _order_entries(groups)
    count = max(45, len(entries))
    extra = count-45
    prototype = sheet.rows[18].cloneNode(True)
    # Insert before the template footer. The original table has a sample
    # Access Door separator at row 58; replace it with an ordinary data row.
    if extra:
        for old in sorted(sheet.rows, reverse=True):
            if old >= 62:
                row = sheet.rows.pop(old)
                row.setAttribute('r', text(old+extra))
                for cell in children(row, 'c'):
                    cell.setAttribute('r', re.sub(r'\d+$', text(old+extra), cell.getAttribute('r')))
                sheet.rows[old+extra] = row
    merges = first(sheet.root, 'mergeCells')
    for merge in list(children(merges, 'mergeCell')):
        ref = merge.getAttribute('ref')
        a, b = ref.split(':') if ':' in ref else (ref, ref)
        if 17 <= int(re.search(r'\d+', a).group()) <= 61 and column_index(a) >= 7:
            merges.removeChild(merge)
            continue
        if extra:
            ref = shift_ref(ref, extra)
            # Contract specification columns span the whole ordering table.
            if column_index(a) <= 6 and int(re.search(r'\d+', b).group()) == 61:
                ref = re.sub(r'61$', text(61+extra), ref)
            merge.setAttribute('ref', ref)
    merges.setAttribute('count', text(len(children(merges, 'mergeCell'))))
    for i in range(count):
        row = 17+i
        if row == 58 or row not in sheet.rows:
            if row in sheet.rows:
                sheet.data.removeChild(sheet.rows.pop(row))
            sheet.row(row, prototype)
        # Retain the template grid for later manual entry, but do not print
        # dozens of empty ordering rows on small exports.
        sheet.row(row).setAttribute('hidden', '1' if i >= max(1,len(entries)) else '0')
        for c in range(1, 19):
            sheet.put(column(c)+text(row), '')
        if i >= len(entries):
            continue
        kind, info, group = entries[i]
        if kind == 'header':
            sheet.row(row).setAttribute('ht', '30')
            sheet.row(row).setAttribute('customHeight', '1')
            sheet.put('H'+text(row), info)
            continue
        # The corporate form uses 12 pt Times in a narrow notes column.
        # Reserve enough wrapped lines; a 15 pt/40-character estimate clips
        # turning-vane and direction notes in native Excel print output.
        sheet.row(row).setAttribute('ht',text(min(409,max(30,18*math.ceil(len(full_notes(group))/30.0)))))
        sheet.row(row).setAttribute('customHeight','1')
        detail = info+3
        values = raw_values(group)
        code = '-'.join(v for v in (group.get('ei', ''), group['code']) if v)+'-'
        for dest, source, cached in [('G','B',group['number']),('I','E',values[3]),
                ('J','F',values[4]),('N','C',group['quantity']),('O','G',group['thickness']),
                ('Q','H',joint_text(group)),('R','I',full_notes(group))]:
            sheet.put(dest+text(row), cached, "'Detail'!{}{}".format(source, detail))
        sheet.put('H'+text(row), code,
            'IF(\'Detail\'!M{0}="","",\'Detail\'!M{0}&"-")&\'Detail\'!D{0}&"-"'.format(detail))
        sheet.put('L'+text(row), 'Cái')
        sheet.put('P'+text(row), '', 'IF($T$2="","",TEXT($T$2,"dd/mm/yyyy"))')
    for address, value in {'A4':'   CÔNG TRÌNH :', 'A5':'   HỢP ĐỒNG :',
            'A6':'   HẠNG MỤC :', 'P2':'', 'G16':'', 'U1':'', 'U2':'',
            'B12':'BẢN THỬ — xem sheet Kiểm tra'}.items():
        sheet.put(address, value)
    sheet.put('T1', '', 'IF(U1="","",DATE(YEAR(TODAY()),MONTH(TODAY()),U1))')
    sheet.put('T2', '', 'IF(OR(T1="",U2=""),"",T1+U2)')
    sheet.put('Q5', '', 'IF(T1="","",TEXT(T1,"DD/MM/YYYY"))')
    sheet.put('Q6', '', 'IF(T2="","",TEXT(T2,"DD/MM/YYYY"))')
    sheet.put('N'+text(63+extra), sum(g['quantity'] for g in groups),
              'SUM(N17:N{})'.format(61+extra))
    first(sheet.root, 'dimension').setAttribute('ref', 'A1:V'+text(85+extra))
    setup = first(sheet.root, 'pageSetup')
    setup.setAttribute('fitToWidth', '1')
    setup.setAttribute('fitToHeight', '0')
    view = first(first(sheet.root, 'sheetViews'), 'sheetView')
    view.setAttribute('topLeftCell', 'A1')
    view.setAttribute('view', 'normal')
    for selection in children(view, 'selection'):
        selection.setAttribute('activeCell', 'A1')
        selection.setAttribute('sqref', 'A1')
    return extra


def joint_text(group):
    a, b = group['joint_a'], group['joint_b']
    return a if a == b else '{}-{}'.format(a, b)


def full_notes(group):
    """Fabrication note including the stiffening found in the lookup sheet (cached value)."""
    return stiffening.notes_value(notes_text(group), group.get('_stiffening', ''))


def notes_text(group):
    if group.get('code')=='CNNC' and not group.get('status','').startswith(('CHỜ BỔ SUNG','NGOÀI PHẠM VI')):
        return 'bẻ mí 40mm'
    if group.get('code')=='CNC' and group.get('geometry_signature','').startswith('mitered;'):
        return 'gắn cánh hướng dòng'
    return group.get('notes','')


def prepare_detail(sheet, groups, note_style, raw_count=None):
    prototype = sheet.rows[3].cloneNode(True)
    # All old detail records and shared formula runs belong to the old order.
    for number in list(sheet.rows):
        if number >= 3:
            sheet.data.removeChild(sheet.rows.pop(number))
    sheet.put('I2', 'Ghi chú', style=18)
    sheet.put('Q2', 'Mã dữ liệu', style=18)
    for col in children(first(sheet.root,'cols'),'col'):
        if col.getAttribute('min') == '17' and col.getAttribute('max') == '17':
            col.setAttribute('hidden','1')
    sheet.put('J1', '')
    end = max(2, (len(groups) if raw_count is None else raw_count)+1)
    for i, group in enumerate(groups, 3):
        sheet.row(i, prototype)
        for c in range(1, 21):
            sheet.put(column(c)+text(i), '')
        sheet.put('Q'+text(i), key_for(group), style=138)
        values = raw_values(group)
        match = "MATCH($Q{},'Data_Revit'!$U$2:$U${},0)".format(i, end)
        def lookup(source):
            return "INDEX('Data_Revit'!${0}$2:${0}${1},{2})".format(source, end, match)
        for dest, source, index in [('B','A',0),('C','B',1),('D','C',2),('E','D',3),
                ('F','E',4),('G','F',5),('M','I',8),('O','S',18),('P','T',19)]:
            expr = lookup(source)
            # Deliberate blank guards keep blank length/radius as blank, not 0.
            sheet.put(dest+text(i), values[index], 'IF({0}="","",{0})'.format(expr))
        sheet.put('A'+text(i), group['code'], 'UPPER(D{})'.format(i))
        a, b = lookup('G'), lookup('H')
        sheet.put('H'+text(i), joint_text(group),
                  'IF({0}={1},{0},{0}&"-"&{1})'.format(a, b))
        note = lookup('J')
        sheet.put('I'+text(i), full_notes(group),
            'IF({0}="","",{0})'.format(note),style=note_style)
        sheet.row(i).setAttribute('ht',text(min(409,max(15.75,15*math.ceil(len(full_notes(group))/26.0)))))
        sheet.row(i).setAttribute('customHeight','1')
        sheet.put('N'+text(i), '{}x{}'.format(group.get('width',''),group.get('height','')),
                  'IF(OR(O{0}="",P{0}=""),"",O{0}&"x"&P{0})'.format(i))
    sheet.put('C1', sum(g['quantity'] for g in groups),
              'SUM(C3:C{})'.format(len(groups)+2) if groups else '0')
    first(sheet.root, 'dimension').setAttribute('ref', 'A1:Q'+text(max(3,len(groups)+2)))
    filt = first(sheet.root, 'autoFilter')
    filt.setAttribute('ref', 'B2:Q'+text(max(2,len(groups)+2)))
    drawing = first(sheet.root, 'drawing')
    if drawing is not None:
        sheet.root.removeChild(drawing)
    return drawing


def write(path, groups, issues, model, selected_count, template=None):
    supplemental=[item['data'] for item in issues if item.get('data')]
    data_rows=list(groups)+supplemental
    template = os.path.abspath(template or template_path())
    path = os.path.abspath(path)
    if os.path.normcase(os.path.realpath(path)) == os.path.normcase(os.path.realpath(template)):
        raise ValueError('Hãy lưu thành file đơn mới, không ghi đè Excel Template gốc.')
    if os.path.exists(path) and hasattr(os.path, 'samefile') and os.path.samefile(path, template):
        raise ValueError('File đích trỏ tới Excel Template gốc.')
    if not os.path.isfile(template):
        raise ValueError('Không tìm thấy file mẫu: '+template)
    if len(data_rows) > 1048490:
        raise ValueError('Đơn vượt giới hạn dòng Excel.')
    with zipfile.ZipFile(template, 'r') as source:
        wb = minidom.parseString(source.read('xl/workbook.xml'))
        rels = minidom.parseString(source.read('xl/_rels/workbook.xml.rels'))
        content = minidom.parseString(source.read('[Content_Types].xml'))
        sheets = first(wb.documentElement, 'sheets')
        by_rel = {r.getAttribute('Id'):r.getAttribute('Target') for r in children(rels.documentElement,'Relationship')}
        paths = {}
        for s in children(sheets, 'sheet'):
            target = by_rel[s.getAttribute('r:id')]
            paths[s.getAttribute('name')] = target.lstrip('/') if target.startswith('/') else posixpath.normpath('xl/'+target)
        if 'DHCT' not in paths or 'Detail' not in paths or any(n in paths for n in (DATA,'Kiểm tra',REFERENCE)):
            raise ValueError('Template cần DHCT, Detail và chưa có các sheet dữ liệu xuất.')
        order_sheet = Sheet(minidom.parseString(source.read(paths['DHCT'])))
        detail_sheet = Sheet(minidom.parseString(source.read(paths['Detail'])))
        styles = minidom.parseString(source.read('xl/styles.xml'))
        formats = first(styles.documentElement,'cellXfs')
        note_style = len(children(formats,'xf'))
        wrapped = children(formats,'xf')[139].cloneNode(True)
        alignment = first(wrapped,'alignment')
        alignment.setAttribute('wrapText','1')
        alignment.setAttribute('horizontal','left')
        formats.appendChild(wrapped)
        formats.setAttribute('count',text(note_style+1))
        if 17 not in order_sheet.rows or 63 not in order_sheet.rows or 3 not in detail_sheet.rows:
            raise ValueError('Bố cục template không khớp vùng đặt hàng đã cấu hình.')
        # Stiffening rules: the template's own lookup sheet when it has one, else a default sheet.
        # Cached values use the default rules; Excel recalculates on open (fullCalcOnLoad).
        own_rules = stiffening.SHEET in paths
        cache_rules = [] if own_rules else stiffening.DEFAULT_RULES
        for g in data_rows:
            g['_stiffening'] = stiffening.lookup(cache_rules, g.get('code'), g.get('ei', ''),
                                                 g.get('width'), g.get('length'))
        extra = prepare_order(order_sheet, groups)
        drawing = prepare_detail(detail_sheet, groups, note_style, len(data_rows))
        patches = {paths['DHCT']:xml(order_sheet.doc), paths['Detail']:xml(detail_sheet.doc), 'xl/styles.xml':xml(styles)}
        raw = table_sheet([HEADERS]+[raw_values(g) for g in data_rows],
                         [8,10,10,28,14,12,12,12,10,55,12,35,50,45,12,14,16,20,12,12,30,45])
        for i,width in [(24,25),(25,55)]:
            add(first(raw.root,'cols'),'col',{'min':i,'max':i,'width':width,'customWidth':1})
        add(first(raw.root,'cols'),'col',{'min':23,'max':23,'width':28,'customWidth':1})
        raw.put('W1', 'Tăng cứng (tra cứu)', style=18)
        for i,g in enumerate(data_rows,2):
            raw.put('W'+text(i), g['_stiffening'], stiffening.lookup_formula(i), style=note_style)
            raw.put('J'+text(i), full_notes(g), stiffening.notes_formula(notes_text(g), 'W'+text(i)), style=note_style)
            raw.row(i).setAttribute('ht',text(min(409,max(24,15*math.ceil(len(full_notes(g))/50.0)))))
        raw.put('X1', 'Model', style=18)
        raw.put('Y1', model, style=138)
        raw.put('X2', 'Phần tử được chọn', style=18)
        raw.put('Y2', selected_count, style=138)
        raw.put('X3', 'Nguồn tôn', style=18)
        raw.put('Y3', 'MEP Config của dự án', style=138)
        raw.put('X4', 'Đưa vào DHCT', style=18)
        raw.put('Y4', sum(g['quantity'] for g in groups), style=138)
        raw.put('X5', 'Chờ bổ sung (Data_Revit)', style=18)
        raw.put('Y5', sum(1 for item in issues if item.get('pending') and item.get('data')), style=138)
        raw.put('X6', 'Ngoài phạm vi (Data_Revit)', style=18)
        raw.put('Y6', sum(1 for item in issues if item.get('data') and not item.get('pending')), style=138)
        first(raw.root,'dimension').setAttribute('ref','A1:Y'+text(max(6,len(data_rows)+1)))
        check_rows = [['ElementId','Nội dung cần kiểm tra']]+[[item.get('id',''),item['message']] for item in issues]
        if not issues:
            check_rows.append(['','Không có cảnh báo trong phạm vi kiểm tra của bản thử.'])
        check_rows.extend([['','Data_Revit giữ cả đối tượng chờ bổ sung/ngoài phạm vi. Chỉ các dòng đủ thông tin được đưa lên Detail/DHCT; xem Trạng thái và ElementId.'],
            ['','Thông tin đầu đơn, nhãn hiệu và khối lượng đã cấp để người lập điền.'],
            ['','Ghi chú quy cách cố định ở cuối DHCT là nội dung template; cần duyệt với MEP Config.']])
        checks = table_sheet(check_rows,[24,100])
        for i,row in enumerate(check_rows[1:],2):
            checks.put('B'+text(i),row[1],style=note_style)
            checks.row(i).setAttribute('ht',text(min(409,max(24,15*math.ceil(len(row[1])/95.0)))))
        pending = [(DATA,raw,False,None),('Kiểm tra',checks,False,None)]
        if not own_rules:
            pending.append((stiffening.SHEET, stiffening_sheet(), False, None))
        if drawing is not None:
            ref = new_sheet()
            add(first(ref.root,'cols'),'col',{'min':1,'max':30,'width':12,'customWidth':1})
            ref.put('A1','HÌNH MINH HỌA TỪ TEMPLATE — KHÔNG PHẢI BẢN VẼ CỦA ĐƠN NÀY',style=18)
            first(ref.root,'dimension').setAttribute('ref','A1:AD45')
            add(add(ref.root,'mergeCells',{'count':1}),'mergeCell',{'ref':'A1:AD1'})
            ref.root.appendChild(ref.doc.importNode(drawing,True))
            original_rel_path = posixpath.join(posixpath.dirname(paths['Detail']),'_rels',posixpath.basename(paths['Detail'])+'.rels')
            detail_rels = minidom.parseString(source.read(original_rel_path))
            ref_rels = minidom.parseString(('<Relationships xmlns="'+PKG+'"/>').encode('utf-8'))
            for relation in list(children(detail_rels.documentElement,'Relationship')):
                if relation.getAttribute('Id') == drawing.getAttribute('r:id'):
                    ref_rels.documentElement.appendChild(ref_rels.importNode(relation,True))
                    detail_rels.documentElement.removeChild(relation)
            patches[original_rel_path] = xml(detail_rels)
            pending.append((REFERENCE,ref,True,ref_rels))
        sheet_id = max(int(s.getAttribute('sheetId')) for s in children(sheets,'sheet'))
        used_rels = set(by_rel)
        member_number = 1
        for name, sheet, hidden, sheet_rels in pending:
            while 'xl/worksheets/sheet{}.xml'.format(member_number) in source.namelist() or 'xl/worksheets/sheet{}.xml'.format(member_number) in patches:
                member_number += 1
            member = 'xl/worksheets/sheet{}.xml'.format(member_number)
            rel_number = 1
            while 'rId'+text(rel_number) in used_rels:
                rel_number += 1
            rid = 'rId'+text(rel_number)
            used_rels.add(rid)
            sheet_id += 1
            attrs = {'name':name,'sheetId':sheet_id,'r:id':rid}
            if hidden:
                attrs['state'] = 'hidden'
            add(sheets,'sheet',attrs)
            add(rels.documentElement,'Relationship',{'Id':rid,'Type':REL+'/worksheet','Target':'worksheets/sheet{}.xml'.format(member_number)})
            add(content.documentElement,'Override',{'PartName':'/'+member,'ContentType':CONTENT})
            patches[member] = xml(sheet.doc)
            if sheet_rels is not None:
                patches['xl/worksheets/_rels/sheet{}.xml.rels'.format(member_number)] = xml(sheet_rels)
        names = first(wb.documentElement,'definedNames')
        if names is not None:
            for name in children(names,'definedName'):
                if name.getAttribute('name') == '_xlnm.Print_Area' and name.firstChild and 'DHCT!' in name.firstChild.data:
                    name.firstChild.data = shift_ref(name.firstChild.data, extra)
                if name.getAttribute('name') == '_xlnm._FilterDatabase' and name.getAttribute('localSheetId') == '1':
                    name.firstChild.data = "'Detail'!$B$2:$Q${}".format(max(2,len(groups)+2))
        calc = first(wb.documentElement,'calcPr')
        if calc is None:
            calc = add(wb.documentElement,'calcPr')
        for attr,value in [('calcMode','auto'),('fullCalcOnLoad','1'),('forceFullCalc','1')]:
            calc.setAttribute(attr,value)
        removed = set()
        for relation in list(children(rels.documentElement,'Relationship')):
            if relation.getAttribute('Type').endswith('/calcChain'):
                target = relation.getAttribute('Target')
                removed.add(target.lstrip('/') if target.startswith('/') else posixpath.normpath('xl/'+target))
                rels.documentElement.removeChild(relation)
        for override in list(children(content.documentElement,'Override')):
            if override.getAttribute('PartName').lstrip('/') in removed:
                content.documentElement.removeChild(override)
        patches.update({'xl/workbook.xml':xml(wb),'xl/_rels/workbook.xml.rels':xml(rels),'[Content_Types].xml':xml(content)})
        # Clear the checked workshop in the copied drawing, preserving objects.
        drawing_node = first(order_sheet.root,'drawing')
        if drawing_node is not None:
            order_rel_path = posixpath.join(posixpath.dirname(paths['DHCT']),'_rels',posixpath.basename(paths['DHCT'])+'.rels')
            order_rels = minidom.parseString(source.read(order_rel_path))
            for relation in children(order_rels.documentElement,'Relationship'):
                if relation.getAttribute('Id') == drawing_node.getAttribute('r:id'):
                    member = posixpath.normpath(posixpath.dirname(paths['DHCT'])+'/'+relation.getAttribute('Target'))
                    shapes = minidom.parseString(source.read(member))
                    for anchor in list(shapes.documentElement.childNodes):
                        if anchor.nodeType != anchor.ELEMENT_NODE:
                            continue
                        for props in anchor.getElementsByTagNameNS('*','cNvPr'):
                            if props.getAttribute('name').startswith('Rectangle'):
                                for node in anchor.getElementsByTagNameNS('*','t'):
                                    while node.firstChild:
                                        node.removeChild(node.firstChild)
                    patches[member] = xml(shapes)
        handle, staging = tempfile.mkstemp(prefix='.pykhang-order-',suffix='.xlsx',dir=os.path.dirname(path))
        os.close(handle)
        try:
            with zipfile.ZipFile(staging,'w',zipfile.ZIP_DEFLATED) as output:
                for entry in source.infolist():
                    if entry.filename not in removed:
                        output.writestr(copy.copy(entry), patches.pop(entry.filename) if entry.filename in patches else source.read(entry.filename))
                for member,data in patches.items():
                    output.writestr(member,data)
            if os.path.exists(path):
                if hasattr(os,'replace'):
                    os.replace(staging,path)
                else:
                    from System.IO import File
                    File.Replace(staging,path,None)
            else:
                os.rename(staging,path)
        finally:
            if os.path.exists(staging):
                os.remove(staging)
