"""
gerar_amostra.py
================
Gera CSVs SINTÉTICOS no MESMO formato de saída do TabNet (cabeçalho de título,
linha de cabeçalho "Município";"subgrupo...";..."Total", linhas por município
e linha "Total", números em pt-BR). Serve para testar a carga no banco e o
app Streamlit SEM depender do acesso ao site do DATASUS.

NÃO substitui o robô real (get_data.py). Os dados aqui são fictícios.

Uso:  python gerar_amostra.py
Saída: data/sample/qtd_aprovada_AAAAMM.csv e valor_aprovado_AAAAMM.csv
"""

import os
import math
import random

import config

random.seed(42)
DEST = os.path.join(os.path.dirname(__file__), "data", "sample")

MUNICIPIOS = [
    ("110020", "Porto Velho"), ("120040", "Rio Branco"),
    ("130260", "Manaus"),      ("230440", "Fortaleza"),
    ("261160", "Recife"),      ("292740", "Salvador"),
    ("310620", "Belo Horizonte"), ("330455", "Rio de Janeiro"),
    ("355030", "São Paulo"),   ("410690", "Curitiba"),
    ("431490", "Porto Alegre"),("520870", "Goiânia"),
    ("510340", "Cuiabá"),      ("530010", "Brasília"),
]

SUBGRUPOS = [
    "0101 Ações coletivas/individuais em saúde",
    "0202 Diagnóstico em laboratório clínico",
    "0204 Diagnóstico por radiologia",
    "0301 Consultas/atendimentos/acompanhamentos",
    "0303 Tratamentos clínicos",
    "0304 Tratamento em oncologia",
    "0305 Terapia renal substitutiva",
    "0307 Tratamentos odontológicos",
]

# "Porte" relativo de cada município (afeta a escala dos números)
PORTE = {cod: 0.3 + 2.5 * (i / len(MUNICIPIOS)) for i, (cod, _) in enumerate(MUNICIPIOS)}


def fmt_int(n: int) -> str:
    """1234567 -> '1.234.567' (separador de milhar pt-BR)."""
    return f"{n:,}".replace(",", ".")


def fmt_valor(v: float) -> str:
    """12345.67 -> '12.345,67' (pt-BR)."""
    return f"{v:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


def valor_celula(cod_mun, idx_sub, ano, mes, is_valor):
    """Quantidade aprovada (ou valor R$) com tendência e sazonalidade."""
    base = 1500 * PORTE[cod_mun] * (1.0 + 0.25 * idx_sub)
    t = (ano - 2024) * 12 + (mes - 1)            # meses desde jan/2024
    tendencia = 1.0 + 0.012 * t                  # leve crescimento
    sazonal = 1.0 + 0.15 * math.sin(2 * math.pi * (mes - 1) / 12)
    ruido = random.uniform(0.85, 1.15)
    qtd = base * tendencia * sazonal * ruido
    # ~8% de células zeradas (para exercitar "exibir linhas zeradas")
    if random.random() < 0.08:
        qtd = 0
    qtd = int(round(qtd))
    if is_valor:
        preco_medio = 18.5 + 6 * idx_sub        # R$ por procedimento
        return round(qtd * preco_medio, 2)
    return qtd


def gerar_arquivo(conteudo_slug, is_valor, ano, mes):
    linhas = []
    titulo_conteudo = "Valor aprovado" if is_valor else "Quantidade aprovada"
    linhas.append("Produção Ambulatorial do SUS - por local de atendimento")
    linhas.append("Subgrupo proced. segundo Município")
    linhas.append(f"Conteúdo: {titulo_conteudo}")
    linhas.append(f"Período: {config.MESES_PT[mes]}/{ano}")

    # Cabeçalho
    header = ['"Município"'] + [f'"{s}"' for s in SUBGRUPOS] + ['"Total"']
    linhas.append(";".join(header))

    totais_coluna = [0.0] * len(SUBGRUPOS)
    for cod, nome in MUNICIPIOS:
        celulas, total_linha = [], 0.0
        for i in range(len(SUBGRUPOS)):
            v = valor_celula(cod, i, ano, mes, is_valor)
            total_linha += v
            totais_coluna[i] += v
            celulas.append(fmt_valor(v) if is_valor else fmt_int(int(v)))
        tot = fmt_valor(total_linha) if is_valor else fmt_int(int(total_linha))
        linha = [f'"{cod} {nome}"'] + [f'"{c}"' for c in celulas] + [f'"{tot}"']
        linhas.append(";".join(linha))

    # Linha Total
    gt = sum(totais_coluna)
    tot_cols = [fmt_valor(t) if is_valor else fmt_int(int(t)) for t in totais_coluna]
    tot_geral = fmt_valor(gt) if is_valor else fmt_int(int(gt))
    linhas.append(";".join(['"Total"'] + [f'"{c}"' for c in tot_cols] + [f'"{tot_geral}"']))

    linhas.append("Fonte: Ministério da Saúde - Sistema de Informações Ambulatoriais do SUS (SIA/SUS)")

    nome_arq = f"{conteudo_slug}_{ano}{mes:02d}.csv"
    with open(os.path.join(DEST, nome_arq), "w", encoding="utf-8") as f:
        f.write("\n".join(linhas))
    return nome_arq


def main():
    os.makedirs(DEST, exist_ok=True)
    n = 0
    for (ano, mes) in config.gerar_lista_competencias():
        gerar_arquivo("qtd_aprovada", False, ano, mes)
        gerar_arquivo("valor_aprovado", True, ano, mes)
        n += 2
    print(f"Gerados {n} arquivos sintéticos em {DEST}")


if __name__ == "__main__":
    main()
