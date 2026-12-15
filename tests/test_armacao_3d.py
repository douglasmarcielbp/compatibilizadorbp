PAVS = [{"nome": "Térreo", "elevacao": 0.10}, {"nome": "2º Pav (Tipo)", "elevacao": 2.80},
        {"nome": "3º Pav", "elevacao": 5.50}, {"nome": "Cobertura", "elevacao": 32.50}]


def test_armacao_3d_ids_paineis_e_bitola():
    from pipeline import armacao_3d
    from pipeline.binario import Pacote
    q = ((0, 0, 0), (1, 0, 0), (1, 0, 2.6), (0, 0, 2.6))
    arm = {"telas": {"3º Pav": [((0, 0, 5.4), (1, 0, 5.4)), ((0, 0, 6.4), (1, 0, 6.4)), ((2, 0, 5.4), (3, 0, 5.4))]},
           "barras": {"3º Pav": [((2, 0, 5.4), (2, 0, 7.4), 8.0), ((3, 0, 5.4), (3, 0, 7.4), 10.0)]},
           "detalhe": {"P06": {"paredes": ["PAR.01", "PAR.02"], "tela_pid": [0, 0, 1], "barra_pid": [1, 1],
                               "paineis": [(q, 0), (q, 1)]}},
           "planta_do_nivel": {"3º Pav": "P06"}, "z0_do_nivel": {"3º Pav": 5.4}}
    pac = Pacote("armacao")
    armacao_3d.exportar(pac, arm, {}, (0, 0), PAVS, {})
    cam = {c["id"]: c for c in pac.camadas}
    tela, painel = cam["tela-3º Pav"], cam["tela-3º Pav-painel"]
    assert tela["lod"] == "tela-3º Pav-painel" and painel["tipo_lod"] == "painel"
    assert tela["ids"][1] == 3 * 2 and painel["ids"][1] == 2 * 2  # uint16 por fio / por painel
    assert tela["rotulos"] == ["PAR.01", "PAR.02"] and tela["pav_idx"] == 2
    assert {"barras-8,0-3º Pav", "barras-10,0-3º Pav"} <= set(cam)
    assert cam["barras-8,0-3º Pav"]["cor"] == armacao_3d.cor_bitola(8) == "#c0392b"
