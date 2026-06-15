# Produção Ambulatorial (SIA/SUS) — Extração, Carga e Visualização

Projeto que (1) **extrai** dados de Produção Ambulatorial do SUS do TabNet/DATASUS,
(2) **carrega** em um banco PostgreSQL e (3) disponibiliza um app **Streamlit**
para consulta, estatísticas e gráficos.

**Especificação dos dados extraídos**

| Parâmetro | Valor |
|---|---|
| Sistema | Produção Ambulatorial (SIA/SUS) — *por local de atendimento*, a partir de 2008 |
| Página TabNet | `sia/cnv/qabr.def` (Brasil; é a única que oferece **Município** como linha) |
| Abrangência | Brasil por Região, UF e Município |
| Linha | Município |
| Coluna | Subgrupo proced. |
| Conteúdo | Qtd. Aprovada **e** Valor Aprovado |
| Períodos | Jan/2024 a Jan/2026 (25 meses) |
| Linhas zeradas | Exibidas |
| Separador | `;` |

---

## Estrutura

```
projeto_datasus/
├── config.py          # Configurações (banco, parâmetros do TabNet, IBGE→UF→Região)
├── get_data.py        # (1) ROBÔ de extração via Selenium
├── gerar_amostra.py   # Gera dados sintéticos p/ testar sem acessar o DATASUS
├── load_db.py         # (2) ETL: parsing dos CSVs + carga no PostgreSQL
├── app.py             # (3) Aplicação Streamlit (lista, estatísticas, gráficos)
├── requirements.txt
└── data/
    ├── raw/           # CSVs brutos baixados do TabNet
    ├── sample/        # CSVs sintéticos de exemplo
    └── producao_ambulatorial_sia.csv   # dataset consolidado (tidy)
```

## Instalação

```bash
pip install -r requirements.txt
# O robô (get_data.py) requer o Google Chrome instalado.
```

## Configuração do banco

As credenciais ficam em `config.py` e podem ser sobrescritas por variáveis de
ambiente (`DB_HOST`, `DB_PORT`, `DB_NAME`, `DB_USER`, `DB_PASSWORD`, `DB_SCHEMA`,
`TABLE_NAME`). Padrão já apontando para o servidor informado:

```
host=bigdata.dataiesb.com  port=5432  db=iesb  user=data_iesb  schema=public
tabela=producao_ambulatorial_sia
```

> **Importante (banco):** o servidor `bigdata.dataiesb.com` / usuário `data_iesb`
> é **somente leitura** (não permite criar tabela). Por isso a carga é feita em
> um **PostgreSQL local** (instalado nesta máquina), com `config.py` apontando
> para `host=localhost`, banco `iesb`, usuário `data_iesb`, senha `iesb`.

No **DBeaver**, crie uma conexão PostgreSQL com esses parâmetros (host
`localhost`, porta `5432`, db `iesb`, usuário `data_iesb`, senha `iesb`) para
inspecionar a tabela após a carga.

---

## Como executar

### 1) Extração (robô)

```bash
python get_data.py            # baixa os 25 meses x 2 conteúdos
python get_data.py --headless # sem abrir o navegador
python get_data.py --teste 2  # baixa só os 2 primeiros meses (debug)
```

Gera, em `data/raw/`, arquivos `qtd_aprovada_AAAAMM.csv` e
`valor_aprovado_AAAAMM.csv`.

> Sem acesso ao DATASUS? Gere uma base de teste com o mesmo formato:
> ```bash
> python gerar_amostra.py      # cria 50 arquivos em data/sample/
> ```

### 2) ETL + carga no banco

```bash
python load_db.py                  # lê data/raw e grava na tabela
python load_db.py --source sample  # usa a amostra sintética
python load_db.py --no-db          # só gera o CSV consolidado + stats
```

> **Base real é grande** (~7,8 milhões de linhas). O `load_db.py` gera o CSV
> consolidado `data/producao_ambulatorial_sia.csv`; para carregar no banco com
> rapidez, use o `COPY` do PostgreSQL a partir desse CSV (o `to_sql` do pandas
> é lento nesse volume):
> ```sql
> \copy public.producao_ambulatorial_sia
>   (competencia,ano,mes,regiao,uf,municipio_codigo,municipio_nome,
>    subgrupo_codigo,subgrupo_nome,qtd_aprovada,valor_aprovado)
>   FROM 'data/producao_ambulatorial_sia.csv' WITH (FORMAT csv, DELIMITER ';', HEADER true);
> ```

O ETL faz o *parsing* do formato do TabNet, "despivota" para formato **tidy**
(uma linha por competência × município × subgrupo), junta quantidade e valor,
deriva **UF** e **Região** pelo código IBGE do município, converte números em
pt-BR e descarta linhas/colunas "Total" (evitando dupla contagem).

Esquema da tabela:

```sql
producao_ambulatorial_sia(
  id BIGSERIAL PRIMARY KEY,
  competencia DATE, ano INT, mes INT,
  regiao TEXT, uf TEXT,
  municipio_codigo TEXT, municipio_nome TEXT,
  subgrupo_codigo TEXT, subgrupo_nome TEXT,
  qtd_aprovada BIGINT, valor_aprovado NUMERIC(18,2)
)
```

### 3) Aplicação Streamlit

```bash
streamlit run app.py
```

Entrega:
- **3.1 Lista** dos dados (com filtros por região/UF/município/subgrupo/período e download);
- **3.2 Estatísticas descritivas** (medidas das variáveis, resumo por região e por subgrupo, % de linhas zeradas);
- **3.3 Gráficos** (série temporal de quantidade e valor, top 10 municípios, participação por região, quantidade por subgrupo, mapa de calor subgrupo × competência e dispersão quantidade × valor).

Se o banco estiver indisponível, o app usa automaticamente o CSV consolidado
`data/producao_ambulatorial_sia.csv` como contingência.

---

## Observações técnicas

- **Robô**: a seleção das opções do formulário é feita por **texto visível**
  (Linha, Coluna, Conteúdo e Período), o que é mais resistente a mudanças de
  layout do que depender da posição fixa de cada `<option>`. Há *retries* e
  tratamento de abas. A página de referência é
  `…/deftohtm.exe?sia/cnv/qabr.def` (Brasil, com Município na linha). O
  resultado é obtido pelo link **"Copia como .CSV"** (download em latin-1).
  Caso o DATASUS altere nomes internos de campos, ajuste o `config.py`/seletores
  no topo de `get_data.py`.
- **Conteúdo (Incremento)** é um `<select multiple>` que já vem com
  "Qtd.aprovada" marcado; o robô **limpa a seleção** antes de marcar o conteúdo
  desejado — senão o TabNet recusa com *"Múltiplos conteúdos exigem coluna não ativa."*
- A aplicação Streamlit faz **todos os filtros e agregações no banco (SQL)**, pois
  a base real tem milhões de linhas; só os resultados trafegam para o app.
- O TabNet permite **um conteúdo por consulta**; por isso o robô faz duas
  passagens (quantidade e valor) e o ETL as une.
- Os dados de `gerar_amostra.py` são **fictícios**, apenas para teste do
  pipeline; não representam números reais do SUS.
