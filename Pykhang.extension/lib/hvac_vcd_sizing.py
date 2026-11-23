# -*- coding: utf-8 -*-
"""Size a newly placed round VCD without editing a shared family type."""
from pyrevit import DB
from hvac_connection_revit import ConnectionError, get_physical_connectors


DIAMETER_NAMES = ("Duct Diameter", "Diameter", "Đường kính", "D", "d", "Nominal Diameter", "Size_Diameter")
RADIUS_NAMES = ("Duct Radius", "Radius", "Bán kính", "R", "r", "Nominal Radius")


def _ports(instance):
    return get_physical_connectors(instance, domain=DB.Domain.DomainHvac)


def _matches(instance, diameter):
    ports = _ports(instance)
    return len(ports) == 2 and all(
        p.Shape == DB.ConnectorProfileType.Round and abs(p.Radius * 2 - diameter) <= 1.0 / 304.8
        for p in ports)


def _size_parameters(instance, owner, diameter, errors):
    # Connector associations also find custom family parameter names.
    mapped = {}
    for port in _ports(instance):
        info = port.GetMEPConnectorInfo()
        if info is None:
            continue
        for builtin, value in ((DB.BuiltInParameter.CONNECTOR_DIAMETER, diameter),
                               (DB.BuiltInParameter.CONNECTOR_RADIUS, diameter / 2)):
            identifier = info.GetAssociateFamilyParameterId(DB.ElementId(builtin))
            if identifier != DB.ElementId.InvalidElementId:
                mapped[identifier.Value] = value
    candidates = [(p, mapped[p.Id.Value]) for p in owner.Parameters if p.Id.Value in mapped]
    if not any(not p.IsReadOnly for p, _ in candidates):
        for names, value in ((DIAMETER_NAMES, diameter), (RADIUS_NAMES, diameter / 2)):
            for name in names:
                candidates.extend((p, value) for p in owner.GetParameters(name))
    for parameter, value in candidates:
        if parameter.IsReadOnly or parameter.StorageType != DB.StorageType.Double:
            continue
        if not DB.UnitUtils.IsMeasurableSpec(parameter.Definition.GetDataType()):
            continue
        if not DB.UnitUtils.IsValidUnit(DB.SpecTypeId.Length, parameter.GetUnitTypeId()):
            continue
        try:
            if parameter.Set(value) is False:
                errors.append("{}: Set=False".format(parameter.Definition.Name))
        except Exception as exc:
            errors.append("{}: {}".format(parameter.Definition.Name, exc))


def _size_instance(instance, diameter, errors):
    for port in _ports(instance):
        if port.Shape == DB.ConnectorProfileType.Round:
            try:
                port.Radius = diameter / 2
            except Exception as exc:
                errors.append("Connector {}: {}".format(port.Id, exc))
    _size_parameters(instance, instance, diameter, errors)
    instance.Document.Regenerate()


def set_vcd_diameter(instance, diameter):
    """Caller owns the transaction; failure rolls back its entire connection chain."""
    doc = instance.Document
    ports = _ports(instance)
    if len(ports) != 2 or any(p.Shape != DB.ConnectorProfileType.Round for p in ports):
        raise ConnectionError("VCD phải có đúng hai cổng HVAC tròn để tự đặt đường kính.")
    if _matches(instance, diameter):
        return
    errors = []
    _size_instance(instance, diameter, errors)
    if _matches(instance, diameter):
        return

    source = instance.Symbol
    size_mm = diameter * 304.8
    base_name = "D{:g}".format(round(size_mm, 3))
    symbols = [doc.GetElement(i) for i in source.Family.GetFamilySymbolIds()]
    names = {}
    for symbol in symbols:
        name = symbol.get_Parameter(DB.BuiltInParameter.SYMBOL_NAME_PARAM).AsString()
        names[name] = symbol
    # A reusable type is verified on this new instance, never edited in place.
    if base_name in names:
        target = names[base_name]
        if not target.IsActive:
            target.Activate()
        instance.Symbol = target
        doc.Regenerate()
        _size_instance(instance, diameter, errors)
        if _matches(instance, diameter):
            return
        instance.Symbol = source
        doc.Regenerate()

    name = base_name
    suffix = 2
    while name in names:
        name = "{} ({})".format(base_name, suffix)
        suffix += 1
    target = source.Duplicate(name)
    if not target.IsActive:
        target.Activate()
    instance.Symbol = target
    doc.Regenerate()
    _size_parameters(instance, target, diameter, errors)
    doc.Regenerate()
    _size_instance(instance, diameter, errors)
    if not _matches(instance, diameter):
        actual = ", ".join("{:g}".format(p.Radius * 2 * 304.8) for p in _ports(instance))
        raise ConnectionError(
            "Family VCD không cho đổi cổng sang Ø{:g} mm (cổng thực tế: {} mm). "
            "Kiểm tra tham số kích thước/formula của Family. {}".format(
                size_mm, actual, "; ".join(errors[-3:])))
