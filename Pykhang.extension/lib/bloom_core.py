# -*- coding: utf-8 -*-
"""Pure Bloom helpers for connector classification, DuctType shape matching, and SystemType fallback."""
from __future__ import unicode_literals

_VALID_DUCT_SHAPES = ("Round", "Rectangular", "Oval")

# Keywords from Microdesk BloomCommand (13 Revit UI languages) plus shape stems.
_DUCT_FAMILY_KEYWORDS = {
    "Round": (
        "round duct", "rund", "gaine circulaire", "condotto circolare",
        "丸型ダクト", "kanał okrągły", "воздуховод круглого сечения",
        "원형 덕트", "conducto redondo", "duto redondo", "圆形风管",
        "kulaté potrubí", "round",
    ),
    "Rectangular": (
        "rectangular duct", "rechteck", "gaine rectangulaire",
        "condotto rettangolare", "角型ダクト", "kanał prostokątny",
        "воздуховод прямоугольного сечения", "직사각형 덕트",
        "conducto rectangular", "duto retangular", "矩形风管",
        "hranaté potrubí", "rectangular",
    ),
    "Oval": (
        "oval duct", "oval", "gaine ovale", "condotto ovale",
        "楕円型ダクト", "kanał owalny", "воздуховод овального сечения",
        "타원 덕트", "conducto oval", "duto oval", "椭圆形风管",
        "oválné potrubí",
    ),
}

# Classification enum tokens and Microdesk RBS_SYSTEM_CLASSIFICATION_PARAM tokens.
_SYSTEM_CLASSIFICATION_TOKENS = {
    "SupplyAir": (
        "supplyair", "supply air", "zuluft", "soufflage", "aria di mandata",
        "給気", "powietrze nawiewane", "приточный воздух", "공급 공기",
        "suministro de aire", "suprimento de ar", "送风", "進氣", "přívod vzduchu",
    ),
    "ReturnAir": (
        "returnair", "return air", "umluft", "reprise", "aria di ritorno",
        "還気", "powietrze recyrkulac.", "рециркулирующий воздух", "순환 공기",
        "aire de retorno", "ar de retorno", "回风", "回氣", "zpětný vzduch",
    ),
    "ExhaustAir": (
        "exhaustair", "exhaust air", "abluft", "extraction d'air", "aria di scarico",
        "排気", "powietrze zwracane", "отработанный воздух", "배기",
        "aire viciado", "ar de exaustão", "排风", "排出氣", "odváděný vzduch",
    ),
    "SupplyHydronic": (
        "supplyhydronic", "hydronic supply", "vorlauf", "alimentation hydraulique",
        "mandata di sistema idronico", "温水循環(往)", "zasilanie wody",
        "приточная жидкость", "순환수 공급", "suministro hidrónico",
        "suprimento hidrônico", "循环供水", "循環供水", "přívod teplé vody",
    ),
    "ReturnHydronic": (
        "returnhydronic", "hydronic return", "rücklauf", "retour hydraulique",
        "ritorno di sistema idronico", "温水循環(還)", "zwrot wody",
        "обратная жидкость", "순환수 순환", "retorno hidrónico",
        "retorno hidrônico", "循环回水", "循環回水", "zpětné vedení teplé vody",
    ),
    "Sanitary": (
        "sanitary", "abwasser", "sanitaire", "acque reflue", "排水",
        "sanitarny", "канализация", "위생", "sanitario", "sanitário",
        "卫生设备", "衛生設施", "sanitární",
    ),
    "DomesticHotWater": (
        "domestichotwater", "domestic hot water", "warmwasser", "eau chaude sanitaire",
        "acqua calda sanitaria", "屋内給湯", "domowa woda gorąca",
        "горячее водоснабжение (внутренние сети)", "주택용 온수",
        "agua caliente doméstica", "água quente residencial", "家用热水",
        "家用熱水", "teplá voda v domácnosti",
    ),
    "DomesticColdWater": (
        "domesticcoldwater", "domestic cold water", "kaltwasser", "eau froide sanitaire",
        "acqua fredda sanitaria", "屋内給水", "domowa woda zimna",
        "холодное водоснабжение (внутренние сети)", "주택용 냉수",
        "agua fría doméstica", "água fria residencial", "家用冷水",
        "studená voda v domácnosti",
    ),
    "FireProtectWet": (
        "fireprotectwet", "fire protection wet", "brandschutz - nass",
        "système sous eau de protection contre les incendies",
        "protezione antincendio a umido", "湿式防火", "mokra ochrona ppoż.",
        "водяная система пожаротушения", "습식 방화",
        "protección contra incendios húmeda", "proteção contra incêndio a água",
        "湿式消防系统", "濕式防火", "požární ochrana – vodní prostředky",
    ),
    "FireProtectDry": (
        "fireprotectdry", "fire protection dry", "brandschutz - trocken",
        "système sous air de protection contre les incendies",
        "protezione antincendio a secco", "乾式防火", "sucha ochrona ppoż.",
        "газовая система пожаротушения", "건식 방화",
        "protección contra incendios seca", "proteção contra incêndio a seco",
        "干式消防系统", "požární ochrana – suché prostředky",
    ),
    "FireProtectPreaction": (
        "fireprotectpreaction", "fire protection pre-action",
        "brandschutz - vorgesteuert",
        "système à préaction de protection contre les incendies",
        "protezione antincendio preattiva", "予作動式防火",
        "ochrona ppoż. przedprocesowa", "дренчерная система пожаротушения",
        "준비 작동식 방화", "protección contra incendios preventiva",
        "pré-ação de proteção contra incêndio", "预作用消防系统",
        "預動防火", "požární ochrana – předběžná opatření",
    ),
    "FireProtectOther": (
        "fireprotectother", "fire protection other", "brandschutz - andere",
        "autre système de protection contre les incendies",
        "altra protezione antincendio", "その他の防火", "inna ochrona ppoż.",
        "другие системы пожаротушения", "다른 방화",
        "protección contra incendios de otro tipo", "outra proteção contra incêndio",
        "其他消防系统", "其他防火", "požární ochrana – ostatní",
    ),
    "Vent": (
        "vent", "belüftung", "aération", "ventilazione", "排気",
        "wentylacyjny", "вентиляционное отверстие", "통기", "ventilación",
        "ventilação", "通气管", "通風口", "průduch",
    ),
    "OtherPipe": (
        "otherpipe", "other", "sonstige", "autre", "altro", "その他",
        "inne", "прочее", "기타", "otro", "outro", "其他", "ostatní",
    ),
}


def enum_name(value):
    if value is None:
        return ""
    to_string = getattr(value, "ToString", None)
    text = to_string() if to_string else value
    return "{}".format(text).strip()


def classify_connector(domain_name, shape_name):
    """Map connector (Domain, Shape) to target MEP element kind or None."""
    domain = enum_name(domain_name)
    shape = enum_name(shape_name)
    if domain == "DomainPiping":
        return "pipe"
    if domain == "DomainHvac":
        return "duct"
    if domain == "DomainCableTrayConduit":
        if shape == "Round":
            return "conduit"
        if shape == "Rectangular":
            return "cable_tray"
    return None


def choose_duct_type_id(duct_types, target_shape, invalid_id=None):
    """Pick DuctType matching target_shape via API Shape first, then Microdesk FamilyName keywords."""
    if not duct_types:
        return invalid_id

    shape_key = enum_name(target_shape)
    if shape_key not in _VALID_DUCT_SHAPES:
        return duct_types[0][0]

    for type_id, item_shape, _family_name, _type_name in duct_types:
        if enum_name(item_shape) == shape_key:
            return type_id

    keywords = _DUCT_FAMILY_KEYWORDS[shape_key]
    for candidate_text in (lambda row: row[2], lambda row: row[3]):
        for row in duct_types:
            item_shape = enum_name(row[1])
            if item_shape in _VALID_DUCT_SHAPES:
                continue
            text = enum_name(candidate_text(row)).lower()
            if any(keyword in text for keyword in keywords):
                return row[0]

    if all(enum_name(row[1]) not in _VALID_DUCT_SHAPES for row in duct_types):
        return duct_types[0][0]
    return invalid_id


def choose_system_type_id(system_types, connector_system_type, invalid_id=None):
    """Pick MechanicalSystemType / PipingSystemType matching connector system classification, or first."""
    if not system_types:
        return invalid_id

    sys_key = enum_name(connector_system_type)
    tokens = _SYSTEM_CLASSIFICATION_TOKENS.get(sys_key)
    if tokens:
        enum_token = tokens[0]
        display_tokens = tokens[1:]
        for sys_id, classification, param_text, _name in system_types:
            if enum_name(classification).lower() == enum_token or enum_name(param_text).lower() in display_tokens:
                return sys_id

        for sys_id, classification, param_text, _name in system_types:
            combined = "{} {}".format(enum_name(classification), enum_name(param_text)).lower()
            if any(token in combined for token in display_tokens):
                # Keep "other" / "vent" from swallowing "fire protection other" / "preventiva".
                if sys_key in ("OtherPipe", "Vent") and ("fire" in combined or "preven" in combined):
                    continue
                return sys_id

    return system_types[0][0]
