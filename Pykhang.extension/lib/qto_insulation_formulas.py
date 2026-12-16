# -*- coding: utf-8 -*-
"""Outside insulation recipes transcribed from the user's workbook, cells P6:P16.

Keep the actual cell expressions, including P10/P12's unusual parenthesization.
Every fitting is evaluated with quantity K=1; report aggregation sums instances.
Lengths are millimetres, angles degrees, and results square metres.
"""
from __future__ import unicode_literals

import math
import re

# Workbook: resources/reference/duct_insulation_formulas.xlsx
# (bản gốc: "Form tính cách nhiệt ống gió thường.xlsx").
SOURCE_BOOK = u'duct_insulation_formulas.xlsx'
SOURCE_SHEET = u'CÔNG THỨC TÍNH'
# key: title, source cell, body in mm2, lap allowance in mm2, default Q
RECIPES = {
    'straight_rect': (u'Ống thẳng chữ nhật', 'P6', '2*(W+H)*L', '2*(W+H+100)*Q*100', 1.0),
    'straight_round': (u'Ống thẳng tròn', 'P7', 'pi()*D*L', 'pi()*(D+50)*Q*100', 1.0),
    'cap': (u'Bít đầu chữ nhật', 'P9', '(W+50)*(H+50)', '', None),
    'transition': (u'Giảm chữ nhật', 'P10',
        '(W+W2)*sqrt(L**2+((H-H2)/2)**2)+(H+H2)*sqrt(L**2)+(W-W2/2)**2',
        '2*(W+H+100)*Q*100', 1.0),
    'rect_round': (u'Giảm vuông–tròn', 'P11',
        '(W+pi()*D/4)*sqrt(L**2+(H-pi()*D/4)**2)+(H+pi()*D/4)*sqrt(L**2+(W-pi()*D/4)**2)',
        '2*(W+H+100)*Q*100+pi()*(D+50)*Q*100', 1.0),
    'shoe': (u'Chân rẽ / gót giày', 'P12',
        '(W+W2)*L+H2*L+H*sqrt(W-W2)**2+L**2-W*H',
        '2*(W2+H2+100)*Q*100', 0.5),
    'elbow': (u'Co cong chữ nhật', 'P13',
        '(2*pi()*((W+R)**2-R**2)+2*pi()*H*(W+2*R))*M/360',
        '2*(W+H+100)*Q*100', 1.0),
    'square_elbow': (u'Co vuông', 'P14',
        '2*((W+R)**2-R**2)+2*(W+R)*H+2*R*H',
        '2*(W+H+100)*Q*100', 1.0),
    'fire_damper': (u'Van MFD / FD / MSD', 'P15',
        '2*(W+50+H+50)*L', '2*(W+50+H+50+100)*Q*100', 1.0),
    'damper': (u'Van NRD / VCD / MD', 'P16',
        '2*(W+H)*L', '2*(W+H+100)*Q*100', 1.0)
}
PARAMETERS = ('W', 'H', 'W2', 'H2', 'L', 'D', 'R', 'M', 'Q')


def expression(key, c_cleat=False):
    body, lap = RECIPES[key][2:4]
    return '(' + body + ('+(' + lap + ')' if lap and not c_cleat else '') + ')/1000000.0'


def evaluate(key, values, c_cleat=False):
    """Evaluate only controlled recipes; never evaluate workbook/user text as code."""
    values = dict(values)
    default_q = RECIPES[key][4]
    if default_q is not None:
        values.setdefault('Q', default_q)
    if c_cleat:
        values['Q'] = 0.0
    needed = set(re.findall(r'\b(?:W2|H2|W|H|L|D|R|M|Q)\b', expression(key, c_cleat)))
    clean = {}
    for name in needed:
        if name not in values or values[name] is None:
            raise ValueError(u'Thiếu thông số {} cho {}.'.format(name, RECIPES[key][0]))
        value = float(values[name])
        if math.isnan(value) or math.isinf(value) or value < 0:
            raise ValueError(u'Thông số {} không hợp lệ.'.format(name))
        clean[name] = value
    scope = dict(clean, pi=lambda: math.pi, sqrt=math.sqrt)
    area = eval(expression(key, c_cleat), {'__builtins__': {}}, scope)
    if area <= 0 or math.isnan(area) or math.isinf(area):
        raise ValueError(u'Công thức {} không cho diện tích dương với kích thước này.'.format(RECIPES[key][0]))
    lap = 0.0
    if RECIPES[key][3] and not c_cleat:
        lap = eval('(' + RECIPES[key][3] + ')/1000000.0', {'__builtins__': {}}, scope)
    return area, lap, values.get('Q') if default_q is not None and not c_cleat else None


def excel_expression(key, references, c_cleat=False):
    text = expression(key, c_cleat)
    for name in PARAMETERS:
        if re.search(r'\b' + name + r'\b', text):
            if name not in references:
                raise ValueError('Missing Excel reference: ' + name)
            text = re.sub(r'\b' + name + r'\b', references[name], text)
    return text.replace('**', '^').replace('sqrt(', 'SQRT(').replace('pi()', 'PI()')
