"""
app.py — Aplicação Streamlit
============================
Consulta os dados de Produção Ambulatorial (SIA/SUS) e apresenta:

  3.1  Lista dos dados armazenados (com filtros e download)
  3.2  Estatísticas descritivas
  3.3  Diversos gráficos

Execução:
    streamlit run app.py

Backend de dados (escolhido automaticamente):
  • PostgreSQL local (public.producao_ambulatorial_sia), quando disponível;
  • caso contrário, DuckDB sobre o arquivo Parquet versionado
    (data/producao_ambulatorial_sia.parquet) — usado na publicação em nuvem
    (Streamlit Cloud), pois consulta o arquivo em disco sem carregar os
    ~7,8 milhões de linhas na memória.

Como a base é grande, TODOS os filtros e agregações são feitos no backend (SQL);
só os resultados (pequenos) trafegam para o app.
"""

import os
import datetime as dt

import pandas as pd
import plotly.express as px
import streamlit as st

import config

st.set_page_config(page_title="Produção Ambulatorial SIA/SUS",
                   page_icon="🏥", layout="wide")

PARQUET = os.path.join(os.path.dirname(__file__), "data",
                       "producao_ambulatorial_sia.parquet")


# ---------------------------------------------------------------------------
# Backend de dados (Postgres local OU DuckDB/Parquet)
# ---------------------------------------------------------------------------
class Backend:
    def __init__(self, kind, fonte, runner, tabela):
        self.kind = kind        # 'postgres' | 'duckdb'
        self.fonte = fonte      # rótulo exibido
        self._run = runner
        self.tabela = tabela

    def query(self, sql: str) -> pd.DataFrame:
        return self._run(sql)


@st.cache_resource(show_spinner=False)
def get_backend() -> Backend:
    # 1) Tenta PostgreSQL local
    if config.DB["use_database"]:
        try:
            from sqlalchemy import create_engine
            engine = create_engine(config.sqlalchemy_url(),
                                   pool_pre_ping=True,
                                   connect_args={"connect_timeout": 5})
            with engine.connect() as c:
                c.exec_driver_sql("SELECT 1")

            def run_pg(sql, _engine=engine):
                with _engine.connect() as c:
                    res = c.exec_driver_sql(sql)
                    return pd.DataFrame(res.fetchall(), columns=list(res.keys()))

            tabela = f'{config.DB["schema"]}.{config.TABLE_NAME}'
            return Backend("postgres",
                           f'banco {config.DB["host"]}/{config.TABLE_NAME}',
                           run_pg, tabela)
        except Exception:
            pass  # cai para o DuckDB

    # 2) DuckDB sobre o Parquet
    if not os.path.exists(PARQUET):
        raise FileNotFoundError(
            "Sem PostgreSQL e sem Parquet. Rode load_db.py e gere o "
            "data/producao_ambulatorial_sia.parquet.")
    import duckdb
    con = duckdb.connect()
    con.execute(f"CREATE VIEW pas AS "
                f"SELECT * FROM read_parquet('{PARQUET.replace(chr(92), '/')}')")

    def run_duck(sql, _con=con):
        return _con.execute(sql).fetchdf()

    return Backend("duckdb", f"Parquet ({os.path.basename(PARQUET)})",
                   run_duck, "pas")


# ---------------------------------------------------------------------------
# Helpers SQL (literais escapados → mesma query em Postgres e DuckDB)
# ---------------------------------------------------------------------------
def lit(s) -> str:
    if isinstance(s, (dt.date, dt.datetime)):
        return f"DATE '{s.isoformat()[:10]}'"
    return "'" + str(s).replace("'", "''") + "'"


def mes_label_expr(col: str) -> str:
    """Expressão 'YYYY-MM' compatível com o backend ativo."""
    if get_backend().kind == "duckdb":
        return f"strftime({col}, '%Y-%m')"
    return f"to_char({col}, 'YYYY-MM')"


@st.cache_data(show_spinner=False)
def distintos(coluna: str) -> list:
    b = get_backend()
    df = b.query(f"SELECT DISTINCT {coluna} AS v FROM {b.tabela} "
                 f"WHERE {coluna} IS NOT NULL ORDER BY 1")
    return df["v"].tolist()


@st.cache_data(show_spinner=False)
def competencias() -> list:
    b = get_backend()
    s = b.query(f"SELECT DISTINCT competencia FROM {b.tabela} ORDER BY 1")["competencia"]
    return pd.to_datetime(s).dt.date.tolist()


def montar_where(regioes, ufs, municipios, subgrupos, ini, fim) -> str:
    cond = [f"competencia BETWEEN {lit(ini)} AND {lit(fim)}"]

    def add(col, valores):
        if valores:
            cond.append(f"{col} IN ({', '.join(lit(v) for v in valores)})")

    add("regiao", regioes)
    add("uf", ufs)
    add("municipio_nome", municipios)
    add("subgrupo_nome", subgrupos)
    return " AND ".join(cond)


@st.cache_data(show_spinner="Consultando os dados...")
def consultar(sql: str) -> pd.DataFrame:
    return get_backend().query(sql)


# ---------------------------------------------------------------------------
# Formatação de números (pt-BR)
# ---------------------------------------------------------------------------
def _br(x: float, casas: int) -> str:
    return f"{x:,.{casas}f}".replace(",", "X").replace(".", ",").replace("X", ".")


def fmt_moeda(v) -> str:
    if pd.isna(v):
        return "—"
    return "R$ " + _br(float(v), 2)


def fmt_int(v) -> str:
    if pd.isna(v):
        return "—"
    return _br(float(v), 0)


def fmt_compacto(v, moeda: bool = False) -> str:
    """Notação compacta pt-BR para painéis: 10,55 bi / 7,82 mi.
    Abaixo de 1 milhão mostra o inteiro completo. Prefixo R$ opcional."""
    v = float(v)
    pre = "R$ " if moeda else ""
    a = abs(v)
    if a >= 1e9:
        return f"{pre}{_br(v / 1e9, 2)} bi"
    if a >= 1e6:
        return f"{pre}{_br(v / 1e6, 2)} mi"
    return fmt_moeda(v) if moeda else fmt_int(v)


# ---------------------------------------------------------------------------
# Filtros (sidebar) — opções vêm do backend
# ---------------------------------------------------------------------------
st.title("🏥 Produção Ambulatorial — SIA/SUS")

try:
    backend = get_backend()
    comps = competencias()
except Exception as e:
    st.error("Falha ao acessar os dados. Verifique o PostgreSQL local ou o "
             f"arquivo Parquet.\n\n{type(e).__name__}: {e}")
    st.stop()

st.caption(f"Brasil • por local de atendimento • Jan/2024 a Jan/2026 • "
           f"Fonte: {backend.fonte}")

st.sidebar.header("Filtros")
regioes = st.sidebar.multiselect("Região", distintos("regiao"))
ufs = st.sidebar.multiselect("UF", distintos("uf"))
municipios = st.sidebar.multiselect(
    "Município", distintos("municipio_nome"),
    help="A lista de municípios é grande; comece a digitar para buscar.")
subgrupos = st.sidebar.multiselect(
    "Subgrupo de procedimento", distintos("subgrupo_nome"))
ini, fim = st.sidebar.select_slider(
    "Período (competência)", options=comps, value=(comps[0], comps[-1]))

where = montar_where(regioes, ufs, municipios, subgrupos, ini, fim)
TB = backend.tabela

# ---------------------------------------------------------------------------
# Indicadores
# ---------------------------------------------------------------------------
kpi = consultar(
    f"""SELECT COUNT(*) AS n,
               COALESCE(SUM(qtd_aprovada),0) AS qtd,
               COALESCE(SUM(valor_aprovado),0) AS valor,
               COUNT(DISTINCT municipio_codigo) AS munic
        FROM {TB} WHERE {where}""").iloc[0]

c1, c2, c3, c4 = st.columns(4)
c1.metric("Registros", fmt_compacto(kpi["n"]),
          help=f"Valor exato: {fmt_int(kpi['n'])} linhas")
c2.metric("Qtd. aprovada", fmt_compacto(kpi["qtd"]),
          help=f"Valor exato: {fmt_int(kpi['qtd'])} procedimentos")
c3.metric("Valor aprovado", fmt_compacto(kpi["valor"], moeda=True),
          help=f"Valor exato: {fmt_moeda(kpi['valor'])}")
c4.metric("Municípios", fmt_int(kpi["munic"]),
          help="Municípios distintos na seleção")

aba_lista, aba_stats, aba_graf = st.tabs(
    ["📋 Dados", "📊 Estatísticas", "📈 Gráficos"])

# ---------------------------------------------------------------------------
# 3.1 — Lista dos dados
# ---------------------------------------------------------------------------
with aba_lista:
    st.subheader("3.1 — Lista dos dados armazenados")
    st.write(f"{fmt_int(kpi['n'])} linhas atendem aos filtros.")
    n = st.number_input("Linhas a exibir", 10, 50000, 500, step=100)
    lista = consultar(
        f"""SELECT competencia, ano, mes, regiao, uf,
                   municipio_codigo, municipio_nome,
                   subgrupo_codigo, subgrupo_nome,
                   qtd_aprovada, valor_aprovado
            FROM {TB} WHERE {where}
            ORDER BY competencia, uf, municipio_nome, subgrupo_codigo
            LIMIT {int(n)}""")
    st.dataframe(
        lista.style.format({"qtd_aprovada": fmt_int,
                            "valor_aprovado": fmt_moeda}),
        width='stretch', hide_index=True)
    st.download_button(
        "⬇️ Baixar esta seleção (CSV)",
        lista.to_csv(index=False, sep=";").encode("utf-8"),
        file_name="selecao_sia_sus.csv", mime="text/csv")
    st.caption("O download traz as linhas exibidas (limite acima).")

# ---------------------------------------------------------------------------
# 3.2 — Estatísticas descritivas
# ---------------------------------------------------------------------------
with aba_stats:
    st.subheader("3.2 — Estatísticas descritivas")

    st.markdown("**Medidas das variáveis numéricas**")
    medidas = consultar(
        f"""SELECT
              COUNT(*) AS n,
              AVG(qtd_aprovada)  AS q_media,  STDDEV_SAMP(qtd_aprovada) AS q_std,
              MIN(qtd_aprovada)  AS q_min,
              PERCENTILE_CONT(0.25) WITHIN GROUP (ORDER BY qtd_aprovada) AS q_25,
              PERCENTILE_CONT(0.50) WITHIN GROUP (ORDER BY qtd_aprovada) AS q_50,
              PERCENTILE_CONT(0.75) WITHIN GROUP (ORDER BY qtd_aprovada) AS q_75,
              MAX(qtd_aprovada)  AS q_max,
              AVG(valor_aprovado) AS v_media, STDDEV_SAMP(valor_aprovado) AS v_std,
              MIN(valor_aprovado) AS v_min,
              PERCENTILE_CONT(0.25) WITHIN GROUP (ORDER BY valor_aprovado) AS v_25,
              PERCENTILE_CONT(0.50) WITHIN GROUP (ORDER BY valor_aprovado) AS v_50,
              PERCENTILE_CONT(0.75) WITHIN GROUP (ORDER BY valor_aprovado) AS v_75,
              MAX(valor_aprovado) AS v_max
            FROM {TB} WHERE {where}""").iloc[0]
    desc = pd.DataFrame({
        "qtd_aprovada": [medidas.n, medidas.q_media, medidas.q_std, medidas.q_min,
                         medidas.q_25, medidas.q_50, medidas.q_75, medidas.q_max],
        "valor_aprovado": [medidas.n, medidas.v_media, medidas.v_std, medidas.v_min,
                           medidas.v_25, medidas.v_50, medidas.v_75, medidas.v_max],
    }, index=["n", "média", "desv.pad", "mín", "25%", "50% (mediana)", "75%", "máx"])
    st.dataframe(desc.style.format(lambda v: _br(v, 2)), width='stretch')

    colA, colB = st.columns(2)
    with colA:
        st.markdown("**Resumo por Região**")
        g = consultar(
            f"""SELECT regiao,
                       SUM(qtd_aprovada) AS qtd_aprovada,
                       SUM(valor_aprovado) AS valor_aprovado,
                       COUNT(DISTINCT municipio_codigo) AS municipios
                FROM {TB} WHERE {where}
                GROUP BY regiao ORDER BY valor_aprovado DESC""")
        st.dataframe(g.style.format({"qtd_aprovada": fmt_int,
                                     "valor_aprovado": fmt_moeda,
                                     "municipios": fmt_int}),
                     width='stretch', hide_index=True)
    with colB:
        st.markdown("**Resumo por Subgrupo de procedimento**")
        g2 = consultar(
            f"""SELECT subgrupo_nome,
                       SUM(qtd_aprovada) AS qtd_aprovada,
                       SUM(valor_aprovado) AS valor_aprovado
                FROM {TB} WHERE {where}
                GROUP BY subgrupo_nome ORDER BY qtd_aprovada DESC""")
        g2["ticket_médio"] = (g2["valor_aprovado"] /
                              g2["qtd_aprovada"].replace(0, pd.NA))
        st.dataframe(g2.style.format({"qtd_aprovada": fmt_int,
                                      "valor_aprovado": fmt_moeda,
                                      "ticket_médio": fmt_moeda}),
                     width='stretch', hide_index=True)

    st.markdown("**Proporção de linhas zeradas (qtd. aprovada = 0)**")
    pz = consultar(
        f"""SELECT AVG(CASE WHEN qtd_aprovada = 0 THEN 1.0 ELSE 0 END)*100 AS pz
            FROM {TB} WHERE {where}""").iloc[0]["pz"]
    st.info(f"{float(pz):.1f}% das linhas filtradas têm quantidade aprovada igual a zero.")

# ---------------------------------------------------------------------------
# 3.3 — Gráficos
# ---------------------------------------------------------------------------
with aba_graf:
    st.subheader("3.3 — Gráficos")

    serie = consultar(
        f"""SELECT competencia,
                   SUM(qtd_aprovada) AS qtd,
                   SUM(valor_aprovado) AS valor
            FROM {TB} WHERE {where}
            GROUP BY competencia ORDER BY competencia""")
    st.plotly_chart(px.line(serie, x="competencia", y="qtd", markers=True,
                            title="Quantidade aprovada por competência"),
                    width='stretch')
    st.plotly_chart(px.area(serie, x="competencia", y="valor",
                            title="Valor aprovado (R$) por competência"),
                    width='stretch')

    cg1, cg2 = st.columns(2)
    with cg1:
        top = consultar(
            f"""SELECT municipio_nome, SUM(qtd_aprovada) AS qtd_aprovada
                FROM {TB} WHERE {where}
                GROUP BY municipio_nome ORDER BY qtd_aprovada DESC LIMIT 10""")
        fig3 = px.bar(top, x="qtd_aprovada", y="municipio_nome", orientation="h",
                      title="Top 10 municípios por quantidade")
        fig3.update_yaxes(categoryorder="total ascending")
        st.plotly_chart(fig3, width='stretch')
    with cg2:
        reg = consultar(
            f"""SELECT regiao, SUM(valor_aprovado) AS valor_aprovado
                FROM {TB} WHERE {where} GROUP BY regiao""")
        st.plotly_chart(px.pie(reg, names="regiao", values="valor_aprovado",
                               hole=0.4,
                               title="Participação no valor aprovado por região"),
                        width='stretch')

    sub = consultar(
        f"""SELECT subgrupo_nome, SUM(qtd_aprovada) AS qtd_aprovada
            FROM {TB} WHERE {where}
            GROUP BY subgrupo_nome ORDER BY qtd_aprovada DESC""")
    fig5 = px.bar(sub, x="qtd_aprovada", y="subgrupo_nome", orientation="h",
                  title="Quantidade aprovada por subgrupo de procedimento")
    fig5.update_yaxes(categoryorder="total ascending")
    st.plotly_chart(fig5, width='stretch')

    hm = consultar(
        f"""SELECT subgrupo_nome,
                   {mes_label_expr('competencia')} AS comp,
                   SUM(qtd_aprovada) AS qtd
            FROM {TB} WHERE {where}
            GROUP BY subgrupo_nome, {mes_label_expr('competencia')}""")
    if not hm.empty:
        pivo = hm.pivot_table(index="subgrupo_nome", columns="comp",
                              values="qtd", fill_value=0)
        st.plotly_chart(
            px.imshow(pivo, aspect="auto", color_continuous_scale="Blues",
                      title="Mapa de calor — quantidade por subgrupo × competência"),
            width='stretch')

    disp = consultar(
        f"""SELECT municipio_nome, regiao,
                   SUM(qtd_aprovada) AS qtd,
                   SUM(valor_aprovado) AS valor
            FROM {TB} WHERE {where}
            GROUP BY municipio_nome, regiao""")
    st.plotly_chart(
        px.scatter(disp, x="qtd", y="valor", color="regiao",
                   hover_name="municipio_nome", size="valor",
                   title="Relação quantidade × valor por município"),
        width='stretch')
