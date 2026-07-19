# Arquitetura de Dados — Painel de Déficit Habitacional

Documento técnico detalhando o pipeline de dados, modelo do banco DuckDB, ETL e camada de acesso.

---

## Sumário

- [Pipeline de dados](#pipeline-de-dados)
- [Fontes de dados](#fontes-de-dados)
- [Modelo de dados (DuckDB)](#modelo-de-dados-duckdb)
- [ETL: `build_db.py`](#etl-build_dbpy)
- [Camada de acesso: `src/db.py`](#camada-de-acesso-srcdbpy)
- [Performance](#performance)
- [Como consultar o banco](#como-consultar-o-banco)
- [Manutenção](#manutenção)

---

## Pipeline de dados

```
┌──────────────────────────────────────────────────────────────────────┐
│                         UMA ÚNICA VEZ (ETL)                          │
│                                                                      │
│  CSV (29 colunas, 106 MB, 13 UFs) ──────────┐                       │
│  SHP setores (30 colunas, 1.9 GB, 13 UFs) ──┤                       │
│  SHP distritos (15 colunas, 370 MB, 13 UFs)─┤                       │
│                                              ▼                       │
│                                      build_db.py                     │
│                                           │                          │
│                              ┌────────────┼────────────┐             │
│                              ▼            ▼            ▼             │
│                         csv_setores  shp_setores  shp_distritos      │
│                         (raw, dump)  (raw, dump)  (raw, dump)       │
│                              │            │            │             │
│                              └────JOIN────┘            │             │
│                                   │                   │             │
│                                   ▼                   │             │
│                               setores                 │             │
│                     (JOIN + derivadas + geom          │             │
│                      simplificada + índices)          │             │
│                                                       │             │
│                         csv_setores ──AGG─────────────┤             │
│                              │                        │             │
│                              └──────JOIN──────────────┘             │
│                                        ▼                             │
│                                    distritos                         │
│                          (agregado por CD_DIST +                      │
│                           geom + índices)                            │
│                                                                      │
│  Resultado: recursos/deficit_habitacional.duckdb (~3 GB)             │
└──────────────────────────────────────────────────────────────────────┘

┌──────────────────────────────────────────────────────────────────────┐
│                       A CADA REQUISIÇÃO                              │
│                                                                      │
│   dashboard ──► src/db.py ──► DuckDB (read_only) ──► GeoDataFrame   │
│                     │                                                │
│                     ├── listar_ufs_disponiveis()    < 0.01s          │
│                     ├── listar_cidades(uf)          < 0.02s          │
│                     ├── carregar_base_cidade()      ~0.7s (SP, 25k) │
│                     └── carregar_base_distritos()   ~0.6s            │
└──────────────────────────────────────────────────────────────────────┘
```

---

## Fontes de dados

### CSVs — Agregados preliminares por setor censitário

**Local:** `recursos/setores_agregados/Agregados_preliminares_por_setores_censitarios_<UF>.csv`

| # | Coluna | Tipo | Descrição |
|---|---|---|---|
| 1 | `CD_SETOR` | texto | Código do setor censitário (15 dígitos + 'P') |
| 2 | `AREA_KM2` | float | Área do setor em km² |
| 3-4 | `CD_REGIAO`, `NM_REGIAO` | int / texto | Código e nome da região |
| 5-6 | `CD_UF`, `NM_UF` | int / texto | Código e nome da UF |
| 7-8 | `CD_MUN`, `NM_MUN` | int / texto | Código e nome do município |
| 9-10 | `CD_DIST`, `NM_DIST` | int / texto | Código e nome do distrito |
| 11-12 | `CD_SUBDIST`, `NM_SUBDIST` | int / texto | Código e nome do subdistrito |
| 13-22 | `CD_MICRO` … `NM_CONCURB` | int / texto | Hierarquias geográficas (microrregião, mesorregião, RGI, concentração urbana) |
| **23** | **`v0001`** | int | **Total de domicílios particulares permanentes (DPP)** |
| 24 | `v0002` | int | DPP com entrevista realizada |
| **25** | **`v0003`** | int | **DPP ocupados + não ocupados fechados** (= total) |
| 26 | `v0004` | int | DPP não ocupados — uso ocasional |
| 27 | `v0005` | float | Proporção de DPP não ocupados — uso ocasional (%) |
| 28 | `v0006` | float | Proporção de DPP não ocupados — vagos (%) (calculado pelo IBGE) |
| **29** | **`v0007`** | int | **DPP ocupados** |

> **Nota:** O código do setor no CSV inclui o dígito verificador 'P' ao final (ex: `350010505000001P`). O ETL remove esse sufixo para fazer o JOIN com o shapefile.

### Shapefiles — Malha de setores censitários

**Local:** `recursos/malhas_setores_censitarios/<UF>_setores_CD2022.{shp,shx,dbf,prj,cpg}`  
**CRS:** EPSG:4674 (SIRGAS 2000)  
**Geometria:** MultiPolygon

| Colunas exclusivas do SHP | Descrição |
|---|---|
| `SITUACAO`, `CD_SIT` | Situação do setor (urbano/rural) |
| `CD_TIPO` | Tipo do setor |
| `CD_BAIRRO`, `NM_BAIRRO` | Código e nome do bairro |
| `CD_NU`, `NM_NU` | Unidade de vizinhança |
| `CD_FCU`, `NM_FCU` | Face de quadra urbana |
| `CD_AGLOM`, `NM_AGLOM` | Aglomerado |

**Colunas sobrepostas com CSV:** CD_SETOR, AREA_KM2, CD_REGIAO, NM_REGIAO, CD_UF, NM_UF, CD_MUN, NM_MUN, CD_DIST, NM_DIST, CD_SUBDIST, NM_SUBDIST, CD_RGI, NM_RGI, CD_RGINT, NM_RGINT, CD_CONCURB, NM_CONCURB.

### Shapefiles — Malha de distritos

**Local:** `recursos/malhas-distrito/<UF>_distritos_CD2022.{shp,shx,dbf,prj,cpg}`  
**CRS:** EPSG:4674 (SIRGAS 2000)  
**Geometria:** MultiPolygon  
**Colunas:** CD_REGIAO, NM_REGIAO, CD_UF, NM_UF, CD_MUN, NM_MUN, CD_DIST, NM_DIST, CD_RGINT, NM_RGINT, CD_RGI, NM_RGI, CD_CONCURB, NM_CONCURB + geometria.

---

## Modelo de dados (DuckDB)

O banco contém **5 tabelas** — 3 raw (dump integral das fontes) e 2 materializadas (otimizadas para o dashboard).

### Tabelas

| Tabela | Linhas | Origem | Função |
|---|---|---|---|
| `csv_setores` | ~340k | CSV IBGE | Raw — dump integral dos 29 campos do CSV, sem alteração |
| `shp_setores` | ~347k | SHP setores | Raw — dump integral dos 30 campos do shapefile de setores + geometria original |
| `shp_distritos` | ~8k | SHP distritos | Raw — dump integral dos 15 campos do shapefile de distritos + geometria original |
| `setores` | ~313k | JOIN csv + shp | Materializada — CSV + SHP unidos por `CD_SETOR`, geometria simplificada, colunas derivadas, índices |
| `distritos` | ~8k | AGG csv + shp | Materializada — CSV agregado por `CD_DIST` + SHP distritos, índices |

### `setores` — schema da tabela materializada

```
CD_SETOR          TEXT        -- chave (sem 'P')
─ colunas CSV (mantidas como _csv quando sobrepostas) ─
CD_REGIAO_csv, NM_REGIAO_csv, CD_UF_csv, NM_UF_csv, CD_MUN_csv, NM_MUN_csv,
CD_DIST_csv, NM_DIST_csv, CD_SUBDIST_csv, NM_SUBDIST_csv,
CD_MICRO, NM_MICRO, CD_MESO, NM_MESO, CD_RGI_csv, NM_RGI_csv,
CD_RGINT_csv, NM_RGINT_csv, CD_CONCURB_csv, NM_CONCURB_csv,
AREA_KM2_csv, v0001, v0002, v0003, v0004, v0005, v0006, v0007

─ colunas SHP exclusivas ─
SITUACAO, CD_SIT, CD_TIPO, CD_BAIRRO, NM_BAIRRO, CD_NU, NM_NU,
CD_FCU, NM_FCU, CD_AGLOM, NM_AGLOM

─ colunas SHP sobrepostas (prefixo _shp) ─
CD_REGIAO_shp, NM_REGIAO_shp, CD_UF_shp, NM_UF_shp, CD_MUN_shp,
NM_MUN_shp, CD_DIST_shp, NM_DIST_shp, CD_SUBDIST_shp, NM_SUBDIST_shp,
CD_RGI_shp, NM_RGI_shp, CD_RGINT_shp, NM_RGINT_shp, CD_CONCURB_shp,
NM_CONCURB_shp, AREA_KM2_shp

─ geometria ─
geometry              GEOMETRY  -- original (EPSG:4674)
geometry_simplificada GEOMETRY  -- simplificada (tolerância adaptativa por UF)

─ derivadas ─
dom_vagos       DOUBLE   -- v0003 - v0007
taxa_vacancia   DOUBLE   -- (v0003 - v0007) / v0003 * 100
```

### `distritos` — schema da tabela materializada

```
CD_DIST            TEXT    -- chave
─ hierarquia geográfica (do CSV, MAX por grupo) ─
CD_REGIAO, NM_REGIAO, CD_UF, NM_UF, CD_MUN, NM_MUN, NM_DIST, ...

─ variáveis agregadas (SUM) ─
v0001, v0002, v0003, v0004, v0005, v0006, v0007    -- DOUBLE

─ colunas do SHP distritos (ANY_VALUE) ─
CD_REGIAO_dist, NM_REGIAO_dist, CD_UF_dist, NM_UF_dist, ...

─ geometria ─
geometry    GEOMETRY  -- original (EPSG:4674)

─ derivadas ─
dom_vagos       DOUBLE   -- SUM(v0003) - SUM(v0007)
taxa_vacancia   DOUBLE   -- dom_vagos / SUM(v0003) * 100
```

### Convenção de nomes

| Sufixo | Significado |
|---|---|
| `_csv` | Coluna do CSV quando há sobreposição com o SHP |
| `_shp` | Coluna do SHP quando há sobreposição com o CSV |
| `_dist` | Coluna do SHP de distritos quando há sobreposição com o CSV |

A camada `src/db.py` renomeia automaticamente colunas `_csv` removendo o sufixo (ex: `NM_MUN_csv` → `NM_MUN`), mantendo o CSV como fonte canônica. As colunas `_shp` são preservadas para referência.

### Índices

| Tabela | Índice | Tipo | Colunas |
|---|---|---|---|
| `setores` | `idx_setores_ufmun` | B-tree | `(NM_UF_csv, NM_MUN_csv)` |
| `setores` | `idx_setores_cdsetor` | B-tree | `CD_SETOR` |
| `setores` | `idx_setores_cddist` | B-tree | `CD_DIST_csv` |
| `setores` | `idx_setores_geom` | **R-tree espacial** | `geometry_simplificada` |
| `distritos` | `idx_distritos_ufmun` | B-tree | `(NM_UF, NM_MUN)` |
| `distritos` | `idx_distritos_geom` | **R-tree espacial** | `geometry` |

---

## ETL: `build_db.py`

Script executado **uma única vez** para construir o banco a partir dos arquivos CSV e Shapefile.

### Execução

```bash
python scripts/build_db.py
```

Se o banco já existir, pergunta antes de sobrescrever.

### Passo a passo

**Passo 1 — Raw CSV (`csv_setores`)**

Lê todos os 13 arquivos CSV com `read_csv` do DuckDB. Modo `all_varchar=true` para evitar conflitos de schema entre UFs (ex: `CD_MICRO` é BIGINT em AL mas VARCHAR em RS).

`ST_Read('*.csv', delim=';', header=true, all_varchar=true, union_by_name=true)`

**Passo 2 — Raw SHP setores (`shp_setores`)**

Lê cada shapefile individualmente com `ST_Read` e faz UNION. A geometria é armazenada como tipo `GEOMETRY` nativo do DuckDB. Colunas `OGC_FID` (metadados do ST_Read) são descartadas.

**Passo 3 — Raw SHP distritos (`shp_distritos`)**

Mesmo processo do passo 2 para os shapefiles de distritos.

**Passo 4 — Tabela materializada `setores`**

```sql
CREATE TABLE setores AS
SELECT
    -- CSV: colunas únicas mantidas, sobrepostas renomeadas _csv
    -- SHP: colunas únicas mantidas, sobrepostas renomeadas _shp, geom → geometry
    -- Derivadas: dom_vagos, taxa_vacancia
    NULL::GEOMETRY AS geometry_simplificada
FROM csv_setores csv
INNER JOIN shp_setores shp
  ON REPLACE(csv.CD_SETOR, 'P', '') = shp.CD_SETOR
```

- `CD_SETOR` do CSV tem o sufixo 'P' removido antes do JOIN (`REPLACE`).
- ~26 mil setores (7.6%) não encontram correspondência e são excluídos.

**Passo 5 — Simplificação de geometria**

Para cada UF, aplica `ST_SimplifyPreserveTopology` com tolerância adaptativa:

| Setores na UF | Tolerância (graus) | Equivalente aproximado |
|---|---|---|
| < 500 | 0.00003 | ~3 m |
| < 2.000 | 0.00008 | ~9 m |
| < 8.000 | 0.0002 | ~22 m |
| ≥ 8.000 | 0.0005 | ~55 m |

A geometria original (`geometry`) é preservada. A simplificada (`geometry_simplificada`) é usada pelo dashboard (mapas e queries espaciais). Geometrias inválidas são removidas com `ST_MakeValid` antes da simplificação.

**Passo 6 — Tabela materializada `distritos`**

Agregação do CSV por `CD_DIST` (SUM das variáveis v0001-v0007) + JOIN com `shp_distritos`:

```sql
CREATE TABLE distritos AS
SELECT
    MAX(csv.CD_MUN) AS CD_MUN,        -- hierarquia (constante por distrito)
    SUM(TRY_CAST(csv.v0003 AS DOUBLE)) AS v0003,
    ANY_VALUE(dist.CD_REGIAO) AS CD_REGIAO_dist,  -- SHP (constante por distrito)
    ANY_VALUE(dist.geom) AS geometry,
    ...
FROM csv_setores csv
INNER JOIN shp_distritos dist
  ON REPLACE(csv.CD_DIST, 'P', '') = dist.CD_DIST
GROUP BY dist.CD_DIST
```

**Passo 7 — Índices**

Criação de índices B-tree para filtros por UF/município/setor/distrito e índices R-tree espaciais para queries de proximidade. Finaliza com `CHECKPOINT` para flush a disco.

### Tempo de execução

| Etapa | Tempo aproximado |
|---|---|
| CSV + SHP setores + SHP distritos | ~40s |
| JOIN setores | ~10s |
| Simplificação (13 UFs) | ~60s |
| AGG distritos + JOIN | ~5s |
| Índices | ~10s |
| **Total** | **~2 min** |

---

## Camada de acesso: `src/db.py`

Fornece funções com **as mesmas assinaturas** do código original para substituição transparente.

### Conexão

```python
_conn = duckdb.connect(DB_PATH, read_only=True)
_conn.load_extension("spatial")
```

- **Singleton** — uma única conexão reutilizada em todas as queries (thread-safe em modo read_only).
- **Warm-up** no import do módulo — a extensão spatial é carregada na inicialização, evitando delay de ~12s na primeira query do usuário.
- **Read-only** — seguro para deploy com múltiplos workers (gunicorn).

### Conversão WKB → GeoDataFrame

As geometrias são armazenadas como `GEOMETRY` nativo no DuckDB. Na query, são convertidas para WKB (Well-Known Binary) e reconstruídas com Shapely:

```python
df = conn.execute("SELECT ... ST_AsWKB(geometry_simplificada) AS geometry ...").fetchdf()
df["geometry"] = df["geometry"].apply(lambda w: wkb.loads(bytes(w)))
gdf = gpd.GeoDataFrame(df, geometry="geometry", crs="EPSG:4674")
```

### Renomeação de colunas

Colunas com sufixo `_csv` têm o sufixo removido automaticamente (`NM_MUN_csv` → `NM_MUN`), mantendo o CSV como fonte canônica para compatibilidade com o código existente do dashboard.

### API pública

| Função | Retorno | Descrição |
|---|---|---|
| `get_connection()` | `DuckDBPyConnection` | Conexão singleton (read_only) |
| `listar_ufs_disponiveis()` | `list[str]` | UFs com dados disponíveis |
| `listar_cidades(uf)` | `list[str]` | Cidades de uma UF |
| `carregar_base_cidade(uf, cidade)` | `GeoDataFrame` | Setores da cidade (geometria simplificada, colunas derivadas computadas) |
| `carregar_base_distritos(uf, cidade)` | `GeoDataFrame` | Distritos da cidade (pré-agregados) |

---

## Performance

Benchmarks medidos com São Paulo (maior carga: ~25k setores, ~100 distritos).

| Operação | Antes (CSV + SHP) | Depois (DuckDB) | Ganho |
|---|---|---|---|
| Import do módulo | ~1s | ~0.7s (warm-up incluso) | — |
| `listar_ufs_disponiveis()` | ~0.5s (glob + read_csv) | **0.01s** | **50x** |
| `listar_cidades('São Paulo')` | ~1s (read_csv + unique) | **0.01s** | **100x** |
| `carregar_base_cidade('SP', 'São Paulo')` | ~5s (read_csv + read_shp + merge + simplify) | **0.75s** | **7x** |
| `carregar_base_distritos('SP', 'São Paulo')` | ~2s (read_csv + agg + read_shp + merge + simplify) | **0.6s** | **3x** |

### Por que melhorou?

1. **Sem parse de Shapefile por request** — geometrias já estão em formato binário nativo do DuckDB.
2. **Geometria pré-simplificada** — a simplificação (etapa mais cara do pipeline original, ~60% do tempo) é feita uma única vez no ETL.
3. **Índices B-tree** — filtros `WHERE NM_UF = ? AND NM_MUN = ?` usam índice composto em vez de scan sequencial.
4. **Índice R-tree espacial** — queries de proximidade (`ST_DWithin`) usam busca indexada em vez de iteração O(n) sobre todos os polígonos.
5. **Columnar storage** — DuckDB lê apenas as colunas necessárias (columnar scan), não o registro inteiro.

---

## Como consultar o banco

### Python (via `src.db`)

```python
from src.db import get_connection, carregar_base_cidade

conn = get_connection()

# SQL direto
df = conn.execute("""
    SELECT "NM_MUN_csv", SUM(dom_vagos) AS total_vagos
    FROM setores
    WHERE "NM_UF_csv" = 'Rio de Janeiro'
    GROUP BY "NM_MUN_csv"
    ORDER BY total_vagos DESC
""").fetchdf()

# Query espacial — setores em raio de 500 m de um ponto
df = conn.execute("""
    SELECT "CD_SETOR", dom_vagos, taxa_vacancia
    FROM setores
    WHERE "NM_MUN_csv" = 'São Paulo'
      AND ST_DWithin(
          ST_Transform(geometry_simplificada, 'EPSG:3857', 'EPSG:4674'),
          ST_Transform(ST_Point(-46.6333, -23.5505), 'EPSG:3857', 'EPSG:4326'),
          500
      )
""").fetchdf()

# Acessar tabelas raw (dados integrais do IBGE)
conn.execute("SELECT * FROM csv_setores LIMIT 5").fetchdf()
conn.execute("SELECT * FROM shp_setores LIMIT 5").fetchdf()
conn.execute("SELECT * FROM shp_distritos LIMIT 5").fetchdf()

# Pelo dashboard (GeoDataFrame pronto)
gdf = carregar_base_cidade('São Paulo', 'São Paulo')
```

### DuckDB CLI

```bash
duckdb recursos/deficit_habitacional.duckdb
```

```sql
.tables
SELECT count(*) FROM setores;
SELECT "NM_UF_csv", count(*) FROM setores GROUP BY "NM_UF_csv" ORDER BY count(*) DESC;
```

### DBeaver / ferramentas SQL

1. Criar nova conexão → **DuckDB**
2. Path: selecionar `recursos/deficit_habitacional.duckdb`
3. Não requer host, porta, usuário ou senha

---

## Manutenção

### Adicionar uma nova UF

1. Baixe o CSV da UF em `recursos/setores_agregados/`
2. Baixe o shapefile de setores em `recursos/malhas_setores_censitarios/`
3. Baixe o shapefile de distritos em `recursos/malhas-distrito/`
4. Reconstrua o banco:

```bash
python scripts/build_db.py
```

O script detecta automaticamente os novos arquivos e os incorpora ao banco.

### Rebuild completo

```bash
rm recursos/deficit_habitacional.duckdb
python scripts/build_db.py
```

### Backup

O banco é um arquivo único autocontido. Para backup:

```bash
cp recursos/deficit_habitacional.duckdb recursos/deficit_habitacional.duckdb.bak
```

> **Importante:** Não versionar o `.duckdb` no Git (3 GB). Adicionar ao `.gitignore`.

### Atualização de dependências

```bash
pip install -r requirements.txt --upgrade
```

O DuckDB é backward-compatible — um banco criado com versão 1.2 funciona com versões posteriores.
