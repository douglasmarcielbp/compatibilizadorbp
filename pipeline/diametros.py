"""Cálculo de diâmetro a partir da área de seção dos IFC de instalações."""
from __future__ import annotations

import math

COMERCIAIS_MM = [16, 20, 25, 32, 40, 50, 63, 75, 100, 110, 150]
COMERCIAIS_HID = [16, 20, 25, 32, 40, 50, 63, 75, 100, 150]


def arredondar_comercial(d_mm: float, serie=COMERCIAIS_MM) -> int:
    return min(serie, key=lambda c: abs(c - d_mm))


def diametro_hidro(area: float) -> int:
    """No IFC hidrossanitário, GrossCrossSectionArea não está em m².

    Ø = √(4A/π)·1000/3,28084, arredondado ao comercial.
    """
    d = math.sqrt(4 * area / math.pi) * 1000 / 3.28084
    return arredondar_comercial(d, COMERCIAIS_HID)


def diametro_eletrica(area_m2: float) -> int:
    """No IFC elétrico, CrossSectionArea está em m²: Ø = √(4A/π)·1000."""
    d = math.sqrt(4 * area_m2 / math.pi) * 1000
    return arredondar_comercial(d)


def corrigir_pead(d_mm: int) -> int:
    """PEAD vem como 111 no modelo; o comercial é 110."""
    return 110 if d_mm in (111, 112) else d_mm
