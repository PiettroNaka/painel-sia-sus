"""
load_db.py
==========
ETL: lê os CSVs brutos do TabNet (formato <pre> separado por ";"), normaliza
para formato "tidy" e carrega na tabela do PostgreSQL.

Transformações:
  - Faz o parsing do cabeçalho/linhas/rodapé do TabNet.
  - "Despivota" (melt): de Município × Subgrupo (largo) para 1 linha por
    (competência, município, subgrupo).
  - Junta os dois conteúdos: qtd_aprovada + valor_aprovado.
  - Deriva UF e Região a partir do código IBGE do município.
  - Converte números em pt-BR ("1.234.567" / "12.345,67").
  - Descarta a coluna/linha "Total" (recalculável; evita dupla contagem).

Tabela criada (schema public):
    producao_ambulatorial_sia(
        id, competencia DATE, ano, mes, regiao, uf,
        municipio_codigo, municipio_nome,
        subgrupo_codigo, subgrupo_nome,
        qtd_aprovada BIGINT, valor_aprovado NUMERIC(18,2))

Uso:
    python load_db.py                 # lê data/raw e carrega no banco
    python load_db.py --source sample # usa a amostra sintética (data/sample)
    python load_db.py --no-db         # só gera o CSV consolidado e estatísticas
"""

import os
import re
import glob
import argparse
import datetime as dt
import unicodedata

import pandas as pd
import config


# ---------------------------------------------------------------------------
# Parsing de um arquivo bruto do TabNet
# ---------------------------------------------------------------------------
def _norm(t: str) -> str:
    t = unicodedata.normalize("NFKD", t or "")
    return "".join(c for c in t if not unicodedata.combining(c)).strip().lower()


def to_number(s: str) -> float:
    """Converte número pt-BR para float. Trata vazio/'-'/'...' como 0."""
    s = (s or "").strip().strip('"').strip()
    if s in ("", "-", "...", "."):
        return 0.0
    s = s.replace(".", "").replace(",", ".")
    try:
        return float(s)
    except ValueError:
        return 0.0


def split_codigo_nome(label: str):
    """'110020 Porto Velho' -> ('110020', 'Porto Velho'); '0101 Ações...' idem."""
    label = label.strip().strip('"').strip()
    m = re.match(r"^\s*([0-9]+)\s+(.*)$", label)
    if m:
        return m.group(1), m.group(2).strip()
    return None, label


def parse_arquivo(path: str) -> pd.DataFrame:
    """
    Lê um CSV bruto (um conteúdo, um mês) e devolve formato longo:
    colunas [municipio_codigo, municipio_nome, subgrupo_codigo,
             subgrupo_nome, valor].
    """
    with open(path, encoding="utf-8") as f:
        linhas = [ln.rstrip("\n") for ln in f]

    linha_label = _norm(config.TABNET["linha"])  # "municipio"

    # 1) localizar a linha de cabeçalho (1ª célula == rótulo da Linha)
    idx_header = None
    for i, ln in enumerate(linhas):
        bruto = ln.split(";")[0] if ";" in ln else ln
        primeira = _norm(bruto.strip().strip('"'))
        if primeira == linha_label:
            idx_header = i
            break
    if idx_header is None:
        raise ValueError(f"Cabeçalho não encontrado em {os.path.basename(path)}")

    colunas = [c.strip().strip('"').strip() for c in linhas[idx_header].split(";")]
    n_cols = len(colunas)
    subgrupos = colunas[1:]  # inclui possivelmente "Total" no final

    # 2) coletar linhas de dados (mesmo nº de campos; descartar "Total"/rodapé)
    registros = []
    for ln in linhas[idx_header + 1:]:
        if ";" not in ln:
            continue
        campos = [c.strip().strip('"').strip() for c in ln.split(";")]
        if len(campos) != n_cols:
            continue
        municipio = campos[0]
        if _norm(municipio) == "total":      # ignora linha de total geral
            continue
        cod_mun, nome_mun = split_codigo_nome(municipio)
        if cod_mun is None:                  # linha que não é município
            continue
        for sub_label, valor_str in zip(subgrupos, campos[1:]):
            if _norm(sub_label) == "total":  # ignora coluna Total
                continue
            cod_sub, nome_sub = split_codigo_nome(sub_label)
            registros.append({
                "municipio_codigo": cod_mun,
                "municipio_nome": nome_mun,
                "subgrupo_codigo": cod_sub,
                "subgrupo_nome": nome_sub,
                "valor": to_number(valor_str),
            })
    return pd.DataFrame(registros)


def parse_nome_arquivo(path: str):
    """'qtd_aprovada_202401.csv' -> ('qtd', 2024, 1)."""
    base = os.path.basename(path)
    m = re.search(r"(qtd|valor)[a-z_]*_(\d{4})(\d{2})\.csv$", base)
    if not m:
        raise ValueError(f"Nome de arquivo fora do padrão: {base}")
    return m.group(1), int(m.group(2)), int(m.group(3))


# ---------------------------------------------------------------------------
# Montagem do dataset consolidado
# ---------------------------------------------------------------------------
def montar_dataframe(pasta: str) -> pd.DataFrame:
    arquivos = sorted(glob.glob(os.path.join(pasta, "*.csv")))
    if not arquivos:
        raise FileNotFoundError(f"Nenhum CSV em {pasta}. Rode o robô ou o gerador.")

    partes_qtd, partes_val = [], []
    for arq in arquivos:
        metric, ano, mes = parse_nome_arquivo(arq)
        df = parse_arquivo(arq)
        if df.empty:
            continue
        df["ano"], df["mes"] = ano, mes
        col = "qtd_aprovada" if metric == "qtd" else "valor_aprovado"
        df = df.rename(columns={"valor": col})
        (partes_qtd if metric == "qtd" else partes_val).append(df)

    chaves = ["ano", "mes", "municipio_codigo", "municipio_nome",
              "subgrupo_codigo", "subgrupo_nome"]

    qtd = pd.concat(partes_qtd, ignore_index=True) if partes_qtd else \
        pd.DataFrame(columns=chaves + ["qtd_aprovada"])
    val = pd.concat(partes_val, ignore_index=True) if partes_val else \
        pd.DataFrame(columns=chaves + ["valor_aprovado"])

    # Junta quantidade + valor
    df = pd.merge(qtd, val, on=chaves, how="outer")
    df["qtd_aprovada"] = df.get("qtd_aprovada", 0).fillna(0).astype("int64")
    df["valor_aprovado"] = df.get("valor_aprovado", 0.0).fillna(0.0).round(2)

    # competência + UF/Região
    df["competencia"] = df.apply(
        lambda r: dt.date(int(r["ano"]), int(r["mes"]), 1), axis=1)
    ufs = df["municipio_codigo"].apply(config.uf_de_codigo_municipio)
    df["uf"] = ufs.apply(lambda x: x[0])
    df["regiao"] = ufs.apply(lambda x: x[1])

    cols = ["competencia", "ano", "mes", "regiao", "uf",
            "municipio_codigo", "municipio_nome",
            "subgrupo_codigo", "subgrupo_nome",
            "qtd_aprovada", "valor_aprovado"]
    return df[cols].sort_values(["competencia", "uf", "municipio_nome",
                                 "subgrupo_codigo"]).reset_index(drop=True)


# ---------------------------------------------------------------------------
# Carga no PostgreSQL
# ---------------------------------------------------------------------------
DDL = """
DROP TABLE IF EXISTS {schema}.{tabela};
CREATE TABLE {schema}.{tabela} (
    id               BIGSERIAL PRIMARY KEY,
    competencia      DATE        NOT NULL,
    ano              INTEGER     NOT NULL,
    mes              INTEGER     NOT NULL,
    regiao           TEXT,
    uf               TEXT,
    municipio_codigo TEXT,
    municipio_nome   TEXT,
    subgrupo_codigo  TEXT,
    subgrupo_nome    TEXT,
    qtd_aprovada     BIGINT,
    valor_aprovado   NUMERIC(18,2)
);
"""


def carregar_no_banco(df: pd.DataFrame):
    """Cria a tabela e carrega via COPY (rápido mesmo com milhões de linhas)."""
    import io
    from sqlalchemy import create_engine, text
    engine = create_engine(config.sqlalchemy_url())
    schema, tabela = config.DB["schema"], config.TABLE_NAME

    with engine.begin() as conn:
        for stmt in DDL.format(schema=schema, tabela=tabela).strip().split(";"):
            if stmt.strip():
                conn.execute(text(stmt))

    cols = ["competencia", "ano", "mes", "regiao", "uf",
            "municipio_codigo", "municipio_nome",
            "subgrupo_codigo", "subgrupo_nome",
            "qtd_aprovada", "valor_aprovado"]
    buf = io.StringIO()
    df[cols].to_csv(buf, index=False, sep=";", header=False)
    buf.seek(0)

    raw = engine.raw_connection()
    try:
        cur = raw.cursor()
        cur.copy_expert(
            f"COPY {schema}.{tabela} ({', '.join(cols)}) "
            f"FROM STDIN WITH (FORMAT csv, DELIMITER ';')", buf)
        raw.commit()
    finally:
        raw.close()

    with engine.connect() as conn:
        n = conn.execute(text(f"SELECT COUNT(*) FROM {schema}.{tabela}")).scalar()
    print(f"Carga concluída: {n} linhas em {schema}.{tabela}")


# ---------------------------------------------------------------------------
def main():
    ap = argparse.ArgumentParser(description="ETL e carga no PostgreSQL")
    ap.add_argument("--source", default="raw",
                    help="'raw' (data/raw), 'sample' (data/sample) ou um caminho")
    ap.add_argument("--no-db", action="store_true",
                    help="não grava no banco; apenas CSV consolidado + stats")
    args = ap.parse_args()

    if args.source in ("raw", "sample"):
        pasta = os.path.join(os.path.dirname(__file__), "data", args.source)
    else:
        pasta = args.source

    print(f"Lendo arquivos de: {pasta}")
    df = montar_dataframe(pasta)
    print(f"Dataset consolidado: {len(df):,} linhas, "
          f"{df['competencia'].nunique()} competências, "
          f"{df['municipio_codigo'].nunique()} municípios, "
          f"{df['subgrupo_codigo'].nunique()} subgrupos")

    saida_csv = os.path.join(os.path.dirname(__file__), "data",
                             "producao_ambulatorial_sia.csv")
    df.to_csv(saida_csv, index=False, sep=";", encoding="utf-8")
    print(f"CSV consolidado salvo em: {saida_csv}")

    if args.no_db or not config.DB["use_database"]:
        print("Modo sem banco (--no-db). Pulando carga no PostgreSQL.")
        return
    try:
        carregar_no_banco(df)
    except Exception as e:
        print(f"[ERRO ao carregar no banco] {e}")
        print("Verifique credenciais/conexão em config.py. O CSV consolidado "
              "já foi gerado e pode ser carregado manualmente.")


if __name__ == "__main__":
    main()
