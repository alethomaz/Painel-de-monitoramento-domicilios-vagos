# Painel de Monitoramento do Déficit Habitacional

[![Python](https://img.shields.io/badge/python-3.10+-blue.svg)](https://python.org)
[![Dash](https://img.shields.io/badge/dash-4.2+-red.svg)](https://dash.plotly.com/)
[![DuckDB](https://img.shields.io/badge/duckdb-1.2+-yellow.svg)](https://duckdb.org/)
[![License](https://img.shields.io/badge/dados-IBGE%20uso%20público-green.svg)](#licença)

Dashboard interativo que mapeia **domicílios vagos** por setor censitário e distrito em 13 estados brasileiros, com base nos microdados do **Censo Demográfico 2022 — IBGE**.

---

## O que é?

Ferramenta de análise territorial da vacância habitacional no Brasil. A partir dos agregados preliminares do IBGE (total de domicílios × domicílios ocupados por setor censitário), o painel calcula o **déficit por domicílios vagos** e permite:

- Navegar em mapa interativo com taxa de vacância por setor (escala YlOrRd)
- Buscar por endereço e traçar raio de análise (quantos domicílios vagos existem ao redor de um ponto?)
- Identificar os setores e distritos mais críticos de cada cidade
- Explorar a distribuição estatística com histograma (média, mediana, moda)

---

## Funcionalidades

| | Funcionalidade | Descrição |
|---|---|---|
| 🗺️ | Mapa de vacância por setor | Setores coloridos por % de domicílios vagos, com zoom e clique |
| 🏛️ | Mapa por distrito | Agregado com total de domicílios vagos por distrito |
| 🔝 | Top 10 setores | Ranking numerado no mapa dos setores com maior número absoluto de vagos |
| 🔍 | Busca por endereço | Autocomplete via Nominatim (OpenStreetMap) — digite e selecione |
| 🎯 | Análise por raio | Domicílios vagos ao redor de um ponto (endereço ou clique no mapa), raio ajustável de 100 m a 5 km |
| 📊 | Histograma | Distribuição da taxa de vacância com linhas de referência (média, mediana, moda) |
| 🏅 | Ranking de distritos | Top 12 distritos por % média de vacância (gráfico de barras) |
| 📈 | KPIs | Cards com total de domicílios, vagos, taxa média e setores visíveis |

---

## Dados

**Fonte:** Censo Demográfico 2022 — IBGE (dados públicos de uso livre).

| Informação | Detalhe |
|---|---|
| UFs disponíveis | AL, AP, BA, CE, GO, MG, PR, RJ, RN, RS, SC, SE, SP |
| Setores censitários | ~340 mil |
| Distritos | ~8 mil |
| Variáveis principais | `v0003` (total de domicílios particulares permanentes), `v0007` (domicílios ocupados) |
| Métrica derivada | **Domicílios vagos** = `v0003 - v0007` · **Taxa de vacância** = vagos / total × 100 |

Para detalhes completos do modelo de dados, ETL e índices, veja **[docs/arquitetura_dados.md](docs/arquitetura_dados.md)**.

---

## Quick Start

### Pré-requisitos

- Python 3.10+
- ~5 GB livres em disco (dados brutos + banco DuckDB)

### 1. Clone e ambiente

```bash
git clone https://github.com/seu-usuario/deficit-habitacional.git
cd deficit-habitacional/analises_casas_desocupadas_setor_censitario

python3 -m venv .venv
source .venv/bin/activate      # Linux/Mac
# .venv\Scripts\activate       # Windows

pip install -r requirements.txt
```

### 2. Obtenha os dados do IBGE

Coloque os arquivos nos diretórios abaixo (os dados **não** são versionados — baixe diretamente do IBGE):

```
recursos/
├── setores_agregados/          # CSVs: Agregados_preliminares_por_setores_censitarios_<UF>.csv
├── malhas_setores_censitarios/ # Shapefiles: <UF>_setores_CD2022.{shp,shx,dbf,prj,cpg}
└── malhas-distrito/            # Shapefiles: <UF>_distritos_CD2022.{shp,shx,dbf,prj,cpg}
```

### 3. Construa o banco DuckDB (executar apenas uma vez)

```bash
python scripts/build_db.py
```

Gera `recursos/deficit_habitacional.duckdb` (~3 GB) com 5 tabelas, geometrias pré-simplificadas e índices espaciais. Tempo estimado: ~2 minutos.

### 4. Execute o dashboard

```bash
python dashboard_vacancia_dash.py
```

Acesse **http://127.0.0.1:8050**

---

## Arquitetura (resumo)

```
CSVs IBGE (106 MB) ──────────┐
Shapefiles setores (1.9 GB) ─┤──► build_db.py ──► DuckDB (3 GB) ◄── dashboard
Shapefiles distritos (370 MB)─┘       │
                                       ├── csv_setores     (raw: dump integral do CSV)
                                       ├── shp_setores     (raw: dump integral do SHP setores)
                                       ├── shp_distritos   (raw: dump integral do SHP distritos)
                                       ├── setores         (JOIN + derivadas + geom simplificada + índices)
                                       └── distritos       (agregado por distrito + geom + índices)
```

- **DuckDB embedded** — sem servidor, sem porta, sem configuração. Um único arquivo `.duckdb`.
- **Geometria simplificada** durante o ETL (tolerância adaptativa por UF), com índice espacial R-tree.
- **Camada `src/db.py`** — mesma API do código original, troca transparente. Warm-up no import (conexão pronta antes da primeira query).

Leia o documento completo: **[docs/arquitetura_dados.md](docs/arquitetura_dados.md)**

---

## Como consultar o banco

```python
from src.db import get_connection

conn = get_connection()

# Top 10 cidades do RJ com mais domicílios vagos
conn.execute("""
    SELECT "NM_MUN_csv", SUM(dom_vagos) AS total_vagos
    FROM setores
    WHERE "NM_UF_csv" = 'Rio de Janeiro'
    GROUP BY "NM_MUN_csv"
    ORDER BY total_vagos DESC
    LIMIT 10
""").fetchdf()

# Setores em raio de 500 m de um ponto (query espacial)
conn.execute("""
    SELECT "CD_SETOR", dom_vagos, taxa_vacancia
    FROM setores
    WHERE "NM_MUN_csv" = 'São Paulo'
      AND ST_DWithin(
          ST_Transform(geometry_simplificada, 'EPSG:3857', 'EPSG:4674'),
          ST_Transform(ST_Point(-46.6333, -23.5505), 'EPSG:3857', 'EPSG:4326'),
          500
      )
""").fetchdf()

# Dados integrais do IBGE (tabelas raw)
conn.execute("SELECT * FROM csv_setores LIMIT 5").fetchdf()      # 29 colunas do CSV
conn.execute("SELECT * FROM shp_setores LIMIT 5").fetchdf()       # 30 colunas do SHP
```

Também é possível acessar via [DuckDB CLI](https://duckdb.org/docs/stable/clients/cli/overview), [DBeaver](https://dbeaver.io/) ou qualquer ferramenta compatível com DuckDB.

---

## Deploy em produção

```bash
gunicorn -w 2 -b 0.0.0.0:8050 dashboard_vacancia_dash:server
```

Recomenda-se **nginx** como proxy reverso e **systemd** (ou supervisor) para manter o processo ativo. O banco DuckDB é acessado em modo `read_only` — seguro para múltiplos workers.

---

## Estrutura do projeto

```
analises_casas_desocupadas_setor_censitario/
├── dashboard_vacancia_dash.py          # Aplicação Dash + Plotly
├── analise_domicilios_desocupados.ipynb # Notebook de análise exploratória
├── requirements.txt
├── README.md
├── .gitignore
├── scripts/
│   └── build_db.py                     # ETL: CSV + Shapefiles → DuckDB
├── src/
│   ├── __init__.py
│   └── db.py                           # Camada de acesso ao DuckDB
├── docs/
│   └── arquitetura_dados.md            # Documentação técnica detalhada
├── assets/
│   ├── logo/                           # logo.png, logo2.png
│   └── right_click_select.js           # Suporte a clique direito no mapa
├── recursos/                           # ⚠️ Dados NÃO versionados
│   ├── setores_agregados/              # CSVs do IBGE (13 arquivos)
│   ├── malhas_setores_censitarios/     # Shapefiles de setores (13 UFs)
│   ├── malhas-distrito/                # Shapefiles de distritos (13 UFs)
│   └── deficit_habitacional.duckdb     # Banco DuckDB (gerado, ~3 GB)
├── mapas/                              # Mapas HTML exportados
└── relatorio_vacancia.html             # Relatório estático
```

---

## Tecnologias

| Biblioteca | Versão | Uso |
|---|---|---|
| **Dash** + **Plotly** | ≥ 4.2 / ≥ 6.8 | Interface web interativa e gráficos |
| **DuckDB** + Spatial | ≥ 1.2 | Banco analítico embedded com índices espaciais |
| **GeoPandas** + **Shapely** | ≥ 1.1 / ≥ 2.1 | Manipulação de geometrias |
| **Requests** | ≥ 2.32 | Geocodificação via Nominatim (OpenStreetMap) |
| **Gunicorn** | ≥ 23.0 | Servidor WSGI para produção |

---

## Licença

- **Dados:** IBGE — Censo Demográfico 2022 (uso público, licença aberta).
- **Código:** livre utilização.
