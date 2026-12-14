"""Sistemas de coordenadas.

- IFC local do bloco tipo: (x, y, z), z para cima, metros.
- Cena three.js: Y para cima. Um ponto IFC (x, y, z) vai para (x - cx, z, -(y - cy)),
  onde (cx, cy) é o centro local do bloco (config "centro_local_ifc").
- UTM SIRGAS (E, N) e cota real: cada torre tem ponto de inserção (E, N), ângulo e cota de piso.
"""
from __future__ import annotations

import math

import numpy as np


def matriz_ifcopenshell(m) -> np.ndarray:
    """A matriz de transformação do ifcopenshell vem em column-major: reshape(4,4).T."""
    return np.asarray(m, dtype=float).reshape(4, 4).T


def ifc_para_cena(pontos: np.ndarray, centro: tuple[float, float]) -> np.ndarray:
    """Converte pontos IFC (N,3) para a cena three.js (N,3)."""
    p = np.asarray(pontos, dtype=float).reshape(-1, 3)
    cx, cy = centro
    return np.column_stack([p[:, 0] - cx, p[:, 2], -(p[:, 1] - cy)])


def cena_para_ifc(pontos: np.ndarray, centro: tuple[float, float]) -> np.ndarray:
    p = np.asarray(pontos, dtype=float).reshape(-1, 3)
    cx, cy = centro
    return np.column_stack([p[:, 0] + cx, -p[:, 2] + cy, p[:, 1]])


def local_para_utm(pontos: np.ndarray, centro: tuple[float, float], torre: dict) -> np.ndarray:
    """Ponto IFC local do bloco tipo -> (E, N, cota) da torre.

    O ângulo (graus, anti-horário a partir do leste) gira o eixo X local do bloco.
    O ponto de inserção (E, N) da torre é o centro do bloco, ou a origem do IFC quando
    `referencia` = "origem_ifc" (caso do QD24: bloco do DWG de implantação inserido na origem do modelo).
    A cota soma a cota de piso da arquitetura da torre, descontando `z_piso_local` (cota do piso do
    térreo no IFC).
    """
    p = np.asarray(pontos, dtype=float).reshape(-1, 3)
    cx, cy = (0.0, 0.0) if torre.get("referencia") == "origem_ifc" else centro
    a = math.radians(float(torre.get("angulo", 0.0)))
    dx, dy = p[:, 0] - cx, p[:, 1] - cy
    e = torre["E"] + dx * math.cos(a) - dy * math.sin(a)
    n = torre["N"] + dx * math.sin(a) + dy * math.cos(a)
    z = torre.get("cota_arquitetura", 0.0) + p[:, 2] - float(torre.get("z_piso_local", 0.0))
    return np.column_stack([e, n, z])


def pavimento_por_cota(z: float, pavimentos: list[dict], folga: float = 0.15) -> str:
    """Nome do pavimento que contém a cota relativa z.

    A folga padrão (0,15 m) faz o que está na espessura da laje de piso pertencer ao pavimento de cima.
    """
    nome = pavimentos[0]["nome"]
    for pav in pavimentos:
        if z + folga >= pav["elevacao"]:
            nome = pav["nome"]
        else:
            break
    return nome


def indice_pavimento(nome: str, pavimentos: list[dict]) -> int:
    for i, p in enumerate(pavimentos):
        if p["nome"] == nome:
            return i
    return -1
