"""
config.py
=========
Configurações centrais: conexão com o banco, parâmetros da extração no
TabNet/DATASUS e mapeamentos auxiliares (código IBGE -> UF -> Região).

Credenciais do banco podem ser sobrescritas por variáveis de ambiente.
"""

import os

# ---------------------------------------------------------------------------
# 1) BANCO DE DADOS (PostgreSQL — também acessível pelo DBeaver)
# ---------------------------------------------------------------------------
DB = {
    "use_database": os.getenv("USE_DATABASE", "true").lower() == "true",
    "host":     os.getenv("DB_HOST", "localhost"),
    "port": int(os.getenv("DB_PORT", "5432")),
    "name":     os.getenv("DB_NAME", "iesb"),
    "user":     os.getenv("DB_USER", "data_iesb"),
    "password": os.getenv("DB_PASSWORD", "iesb"),
    "schema":   os.getenv("DB_SCHEMA", "public"),
}

TABLE_NAME = os.getenv("TABLE_NAME", "producao_ambulatorial_sia")


def sqlalchemy_url() -> str:
    """URL de conexão usada pelo SQLAlchemy."""
    return (
        f"postgresql+psycopg2://{DB['user']}:{DB['password']}"
        f"@{DB['host']}:{DB['port']}/{DB['name']}"
    )


# ---------------------------------------------------------------------------
# 2) PARÂMETROS DA EXTRAÇÃO NO TABNET
# ---------------------------------------------------------------------------
# Produção Ambulatorial (SIA/SUS) - Por local de atendimento - a partir de 2008
TABNET = {
    "url": "http://tabnet.datasus.gov.br/cgi/deftohtm.exe?sia/cnv/qabr.def",
    "linha": "Município",
    "coluna": "Subgrupo proced.",
    "conteudos": ["Qtd. aprovada", "Valor aprovado"],
    "ano_mes_inicio": (2024, 1),
    "ano_mes_fim":    (2026, 1),
    "exibir_linhas_zeradas": True,
    "separador": ";",
    "pasta_saida": os.path.join(os.path.dirname(__file__), "data", "raw"),
}

MESES_PT = {
    1: "Jan", 2: "Fev", 3: "Mar", 4: "Abr", 5: "Mai", 6: "Jun",
    7: "Jul", 8: "Ago", 9: "Set", 10: "Out", 11: "Nov", 12: "Dez",
}


def gerar_lista_competencias():
    """Retorna [(2024,1), ..., (2026,1)] respeitando início/fim."""
    (ai, mi), (af, mf) = TABNET["ano_mes_inicio"], TABNET["ano_mes_fim"]
    comps, ano, mes = [], ai, mi
    while (ano, mes) <= (af, mf):
        comps.append((ano, mes))
        mes += 1
        if mes > 12:
            mes, ano = 1, ano + 1
    return comps


# ---------------------------------------------------------------------------
# 3) MAPEAMENTOS IBGE: código do município -> UF -> Região
# ---------------------------------------------------------------------------
UF_POR_CODIGO = {
    "11": "RO", "12": "AC", "13": "AM", "14": "RR", "15": "PA", "16": "AP",
    "17": "TO", "21": "MA", "22": "PI", "23": "CE", "24": "RN", "25": "PB",
    "26": "PE", "27": "AL", "28": "SE", "29": "BA", "31": "MG", "32": "ES",
    "33": "RJ", "35": "SP", "41": "PR", "42": "SC", "43": "RS", "50": "MS",
    "51": "MT", "52": "GO", "53": "DF",
}

REGIAO_POR_UF = {
    "RO": "Norte", "AC": "Norte", "AM": "Norte", "RR": "Norte",
    "PA": "Norte", "AP": "Norte", "TO": "Norte",
    "MA": "Nordeste", "PI": "Nordeste", "CE": "Nordeste", "RN": "Nordeste",
    "PB": "Nordeste", "PE": "Nordeste", "AL": "Nordeste", "SE": "Nordeste",
    "BA": "Nordeste",
    "MG": "Sudeste", "ES": "Sudeste", "RJ": "Sudeste", "SP": "Sudeste",
    "PR": "Sul", "SC": "Sul", "RS": "Sul",
    "MS": "Centro-Oeste", "MT": "Centro-Oeste", "GO": "Centro-Oeste",
    "DF": "Centro-Oeste",
}


def uf_de_codigo_municipio(cod_municipio: str):
    """Recebe '120040' e devolve ('AC', 'Norte')."""
    cod = "".join(ch for ch in str(cod_municipio) if ch.isdigit())
    uf = UF_POR_CODIGO.get(cod[:2])
    return uf, (REGIAO_POR_UF.get(uf) if uf else None)
