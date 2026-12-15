"""Formato leve para o navegador: posições quantizadas em Uint16 + índices, em base64 num .txt.

Para cada disciplina gera:
- <disciplina>.json   metadados (camadas, bbox, offsets)
- <disciplina>.b64.txt  todos os buffers concatenados, em base64

O navegador decodifica com atob e monta BufferGeometry com Uint16 normalizado.
"""
from __future__ import annotations

import base64
import json
from pathlib import Path

import numpy as np


def quantizar(pos: np.ndarray) -> tuple[np.ndarray, list[float], list[float]]:
    pos = np.asarray(pos, dtype=np.float64).reshape(-1, 3)
    mn = pos.min(axis=0)
    mx = pos.max(axis=0)
    esc = np.where(mx - mn > 1e-9, mx - mn, 1.0)
    q = np.round((pos - mn) / esc * 65535).astype(np.uint16)
    return q, mn.tolist(), mx.tolist()


class Pacote:
    """Acumula camadas de malha e grava o par .json + .b64.txt."""

    def __init__(self, disciplina: str):
        self.disciplina = disciplina
        self.camadas: list[dict] = []
        self.buffers: list[bytes] = []
        self.offset = 0

    def _add(self, arr: np.ndarray) -> tuple[int, int]:
        b = arr.tobytes()
        # alinhamento de 4 bytes para TypedArrays
        pad = (-len(b)) % 4
        ini = self.offset
        self.buffers.append(b + b"\0" * pad)
        self.offset += len(b) + pad
        return ini, len(b)

    def adicionar_malha(self, id_: str, posicoes: np.ndarray, indices: np.ndarray, ids_quad=None, **meta):
        posicoes = np.asarray(posicoes, dtype=float).reshape(-1, 3)
        indices = np.asarray(indices).reshape(-1)
        if len(posicoes) == 0 or len(indices) == 0:
            return
        q, mn, mx = quantizar(posicoes)
        tipo_idx = "Uint16" if len(posicoes) < 65536 else "Uint32"
        idx = indices.astype(np.uint16 if tipo_idx == "Uint16" else np.uint32)
        po, pl = self._add(q)
        io, il = self._add(idx)
        if ids_quad is not None:  # um índice por quadrilátero (2 triângulos)
            self._ids(ids_quad, len(idx) // 6, meta)
        self.camadas.append({
            "id": id_, "tipo": "malha", "min": mn, "max": mx,
            "pos": [po, pl], "idx": [io, il, tipo_idx],
            "nVert": int(len(posicoes)), "nTri": int(len(idx) // 3), **meta,
        })

    def _ids(self, ids, n: int, meta: dict):
        """Índice (Uint16) de um grupo por segmento: no visualizador, clicar num fio acha a parede."""
        if ids is not None and len(ids) == n:
            io, il = self._add(np.asarray(ids, dtype=np.uint16))
            meta["ids"] = [io, il]

    def adicionar_tubos(self, id_: str, segmentos: np.ndarray, raios: np.ndarray, ids=None, **meta):
        """Segmentos (N,2,3) em coordenadas de cena e raios (N,) em metros -> Float32."""
        seg = np.asarray(segmentos, dtype=np.float32).reshape(-1, 6)
        if len(seg) == 0:
            return
        so, sl = self._add(seg)
        ro, rl = self._add(np.asarray(raios, dtype=np.float32))
        self._ids(ids, len(seg), meta)
        self.camadas.append({
            "id": id_, "tipo": "tubos", "seg": [so, sl], "raio": [ro, rl],
            "n": int(len(seg)), **meta,
        })

    def adicionar_linhas(self, id_: str, segmentos: np.ndarray, ids=None, **meta):
        """Segmentos (N,2,3) em coordenadas de cena, desenhados como linhas (fios de tela)."""
        seg = np.asarray(segmentos, dtype=float).reshape(-1, 3)
        if len(seg) == 0:
            return
        q, mn, mx = quantizar(seg)
        po, pl = self._add(q)
        self._ids(ids, len(seg) // 2, meta)
        self.camadas.append({"id": id_, "tipo": "linhas", "min": mn, "max": mx, "pos": [po, pl],
                             "n": int(len(seg) // 2), **meta})

    def gravar(self, pasta: Path, extra: dict | None = None) -> Path:
        pasta.mkdir(parents=True, exist_ok=True)
        dados = b"".join(self.buffers)
        (pasta / f"{self.disciplina}.b64.txt").write_text(base64.b64encode(dados).decode("ascii"))
        meta = {"disciplina": self.disciplina, "bytes": len(dados),
                "arquivo": f"{self.disciplina}.b64.txt", "camadas": self.camadas}
        if extra:
            meta.update(extra)
        p = pasta / f"{self.disciplina}.json"
        p.write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")
        return p
