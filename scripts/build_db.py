#!/usr/bin/env python3
"""ETL: CSV agragados + Shapefiles → DuckDB com tabelas íntegras.

Uso:
    python scripts/build_db.py   # cria deficit_habitacional.duckdb em recursos/

Se o banco já existir, pergunta antes de sobrescrever.
"""

from __future__ import annotations

import sys
from pathlib import Path

import duckdb

BASE_DIR = Path(__file__).resolve().parent.parent
RECURSOS = BASE_DIR / "recursos"
DB_PATH = RECURSOS / "deficit_habitacional.duckdb"
CSV_DIR = RECURSOS / "setores_agregados"
SHP_SETORES_DIR = RECURSOS / "malhas_setores_censitarios"
SHP_DIST_DIR = RECURSOS / "malhas-distrito"


def _tolerancia(n_features: int) -> float:
    if n_features < 500:
        return 0.00003
    if n_features < 2000:
        return 0.00008
    if n_features < 8000:
        return 0.0002
    return 0.0005


def _overlapping_cols(cols_a: list[str], cols_b: list[str]) -> set[str]:
    """Colunas com mesmo nome nas duas tabelas (exceto chave e geometria)."""
    return (set(cols_a) & set(cols_b)) - {"CD_SETOR", "geometry", "geom", "Geometry", "OGC_FID"}


def main() -> None:
    if DB_PATH.exists():
        resp = input(f"{DB_PATH.name} já existe. Sobrescrever? [s/N] ")
        if resp.strip().lower() != "s":
            print("Abortado.")
            sys.exit(0)
        DB_PATH.unlink()
        print("Removido.")

    conn = duckdb.connect(str(DB_PATH))
    conn.install_extension("spatial")
    conn.load_extension("spatial")
    conn.execute("SET memory_limit = '4GB'")

    # ── 1. RAW: csv_setores (todas as 29 colunas do CSV) ──────────────────
    print("1/7 Carregando CSVs …")
    conn.execute(
        f"""
        CREATE TABLE csv_setores AS
        SELECT * FROM read_csv('{CSV_DIR}/*.csv', delim=';', header=true,
                               all_varchar=true, union_by_name=true)
        """
    )
    n_csv = conn.execute("SELECT count(*) FROM csv_setores").fetchone()[0]
    print(f"  → csv_setores: {n_csv:,} linhas")

    # ── 2. RAW: shp_setores (todas as colunas do SHP) ─────────────────────
    print("2/7 Carregando shapefiles de setores …")
    shp_files = sorted(SHP_SETORES_DIR.glob("*.shp"))
    for i, shp in enumerate(shp_files):
        table_name = f"_tmp_shp_setor_{i}"
        conn.execute(
            f"CREATE OR REPLACE TABLE {table_name} AS SELECT * FROM ST_Read('{shp}')"
        )
        if i == 0:
            conn.execute(f"CREATE TABLE shp_setores AS SELECT * FROM {table_name}")
        else:
            conn.execute(f"INSERT INTO shp_setores SELECT * FROM {table_name}")
        conn.execute(f"DROP TABLE IF EXISTS {table_name}")
    n_shp = conn.execute("SELECT count(*) FROM shp_setores").fetchone()[0]
    print(f"  → shp_setores: {n_shp:,} linhas")

    # ── 3. RAW: shp_distritos (todas as colunas do SHP) ───────────────────
    print("3/7 Carregando shapefiles de distritos …")
    dist_files = sorted(SHP_DIST_DIR.glob("*.shp"))
    for i, dp in enumerate(dist_files):
        table_name = f"_tmp_shp_dist_{i}"
        conn.execute(
            f"CREATE OR REPLACE TABLE {table_name} AS SELECT * FROM ST_Read('{dp}')"
        )
        if i == 0:
            conn.execute(f"CREATE TABLE shp_distritos AS SELECT * FROM {table_name}")
        else:
            conn.execute(f"INSERT INTO shp_distritos SELECT * FROM {table_name}")
        conn.execute(f"DROP TABLE IF EXISTS {table_name}")
    n_dist = conn.execute("SELECT count(*) FROM shp_distritos").fetchone()[0]
    print(f"  → shp_distritos: {n_dist:,} linhas")

    # ── 4. MATERIALIZADA: setores (CSV + SHP JOIN) ────────────────────────
    print("4/7 Criando setores (JOIN csv_setores + shp_setores) …")

    csv_cols_raw = conn.execute(
        "SELECT column_name FROM information_schema.columns "
        "WHERE table_name='csv_setores' ORDER BY ordinal_position"
    ).fetchall()
    csv_cols = [r[0] for r in csv_cols_raw]

    shp_cols_raw = conn.execute(
        "SELECT column_name FROM information_schema.columns "
        "WHERE table_name='shp_setores' ORDER BY ordinal_position"
    ).fetchall()
    shp_cols = [r[0] for r in shp_cols_raw]

    overlap = _overlapping_cols(csv_cols, shp_cols)

    select_parts: list[str] = []

    for c in csv_cols:
        if c == "CD_SETOR":
            select_parts.append(f"REPLACE(csv.\"{c}\", 'P', '') AS \"{c}\"")
        elif c in overlap:
            select_parts.append(f"csv.\"{c}\" AS \"{c}_csv\"")
        else:
            select_parts.append(f"csv.\"{c}\"")

    for c in shp_cols:
        if c == "CD_SETOR":
            continue
        elif c == "geom":
            select_parts.append("shp.geom AS geometry")
        elif c == "OGC_FID":
            continue
        elif c in overlap:
            select_parts.append(f"shp.\"{c}\" AS \"{c}_shp\"")
        else:
            select_parts.append(f"shp.\"{c}\"")

    select_parts.append(
        'COALESCE(TRY_CAST(csv.\"v0003\" AS DOUBLE), 0) '
        '- COALESCE(TRY_CAST(csv.\"v0007\" AS DOUBLE), 0) AS dom_vagos'
    )
    select_parts.append(
        'CASE WHEN COALESCE(TRY_CAST(csv.\"v0003\" AS DOUBLE), 0) > 0 '
        'THEN (COALESCE(TRY_CAST(csv.\"v0003\" AS DOUBLE), 0) '
        '     - COALESCE(TRY_CAST(csv.\"v0007\" AS DOUBLE), 0)) '
        '/ COALESCE(TRY_CAST(csv.\"v0003\" AS DOUBLE), 1) * 100 '
        'ELSE 0 END AS taxa_vacancia'
    )
    select_parts.append("NULL::GEOMETRY AS geometry_simplificada")

    select_clause = ",\n    ".join(select_parts)

    conn.execute(
        f"""
        CREATE TABLE setores AS
        SELECT
            {select_clause}
        FROM csv_setores csv
        INNER JOIN shp_setores shp
          ON REPLACE(csv.\"CD_SETOR\", 'P', '') = shp.\"CD_SETOR\"
        """
    )
    n_setores = conn.execute("SELECT count(*) FROM setores").fetchone()[0]
    print(f"  → setores: {n_setores:,} linhas")

    # ── 5. Simplificar geometria (tolerância adaptativa por UF) ───────────
    print("5/7 Simplificando geometrias …")
    uf_rows = conn.execute(
        'SELECT "NM_UF_csv", count(*) AS n FROM setores GROUP BY "NM_UF_csv"'
    ).fetchall()

    for nm_uf, n in uf_rows:
        tol = _tolerancia(n)
        conn.execute(
            f"""
            UPDATE setores
            SET geometry_simplificada = ST_SimplifyPreserveTopology(
                ST_MakeValid(geometry), {tol}
            )
            WHERE "NM_UF_csv" = '{nm_uf.replace("'", "''")}'
            """
        )
        print(f"  → {nm_uf}: {n:,} setores, tolerância={tol}")

    # Remove rows where simplification failed
    conn.execute(
        "DELETE FROM setores WHERE geometry_simplificada IS NULL"
    )
    n_after = conn.execute("SELECT count(*) FROM setores").fetchone()[0]
    if n_after < n_setores:
        print(f"  → {n_setores - n_after} setores removidos (geometria inválida)")

    # ── 6. MATERIALIZADA: distritos ───────────────────────────────────────
    print("6/7 Criando distritos (agregado csv_setores + shp_distritos) …")

    dist_shp_cols_raw = conn.execute(
        "SELECT column_name FROM information_schema.columns "
        "WHERE table_name='shp_distritos' ORDER BY ordinal_position"
    ).fetchall()
    dist_shp_cols = [r[0] for r in dist_shp_cols_raw]

    csv_group_cols = [
        "CD_REGIAO", "NM_REGIAO", "CD_UF", "NM_UF",
        "CD_MUN", "NM_MUN", "CD_DIST", "NM_DIST",
        "CD_SUBDIST", "NM_SUBDIST", "CD_MICRO", "NM_MICRO",
        "CD_MESO", "NM_MESO", "CD_RGI", "NM_RGI",
        "CD_RGINT", "NM_RGINT", "CD_CONCURB", "NM_CONCURB",
    ]

    overlap_dist = set(csv_group_cols) & set(dist_shp_cols) - {"CD_DIST"}

    dist_select: list[str] = []

    for c in csv_group_cols:
        if c == "CD_DIST":
            dist_select.append(
                f"REPLACE(MAX(csv.\"{c}\"), 'P', '') AS \"{c}\""
            )
        else:
            dist_select.append(f"MAX(csv.\"{c}\") AS \"{c}\"")

    agg_vars = ["v0001", "v0002", "v0003", "v0004", "v0005", "v0006", "v0007"]
    for v in agg_vars:
        dist_select.append(
            f'SUM(TRY_CAST(csv."{v}" AS DOUBLE)) AS "{v}"'
        )

    for c in dist_shp_cols:
        if c == "geom":
            dist_select.append("ANY_VALUE(dist.geom) AS geometry")
        elif c == "OGC_FID":
            continue
        elif c == "CD_DIST":
            dist_select.append(f"dist.\"{c}\" AS \"{c}_dist\"")
        elif c == "CD_MUN":
            dist_select.append(f"ANY_VALUE(dist.\"{c}\") AS \"{c}_dist\"")
        elif c in overlap_dist:
            dist_select.append(f"ANY_VALUE(dist.\"{c}\") AS \"{c}_dist\"")
        else:
            dist_select.append(f"ANY_VALUE(dist.\"{c}\") AS \"{c}\"")

    dist_select.append(
        'COALESCE(SUM(TRY_CAST(csv.\"v0003\" AS DOUBLE)), 0) '
        '- COALESCE(SUM(TRY_CAST(csv.\"v0007\" AS DOUBLE)), 0) AS dom_vagos'
    )
    dist_select.append(
        'CASE WHEN SUM(TRY_CAST(csv.\"v0003\" AS DOUBLE)) > 0 '
        'THEN (SUM(TRY_CAST(csv.\"v0003\" AS DOUBLE)) '
        '     - SUM(TRY_CAST(csv.\"v0007\" AS DOUBLE))) '
        '/ SUM(TRY_CAST(csv.\"v0003\" AS DOUBLE)) * 100 '
        'ELSE 0 END AS taxa_vacancia'
    )

    dist_clause = ",\n    ".join(dist_select)

    conn.execute(
        f"""
        CREATE TABLE distritos AS
        SELECT
            {dist_clause}
        FROM csv_setores csv
        INNER JOIN shp_distritos dist
          ON REPLACE(csv.\"CD_DIST\", 'P', '') = dist.\"CD_DIST\"
        GROUP BY dist.\"CD_DIST\"
        """
    )
    n_distritos = conn.execute("SELECT count(*) FROM distritos").fetchone()[0]
    print(f"  → distritos: {n_distritos:,} linhas")

    # ── 7. Índices ────────────────────────────────────────────────────────
    print("7/7 Criando índices …")
    conn.execute(
        'CREATE INDEX idx_setores_ufmun ON setores ("NM_UF_csv", "NM_MUN_csv")'
    )
    conn.execute('CREATE INDEX idx_setores_cdsetor ON setores ("CD_SETOR")')
    conn.execute('CREATE INDEX idx_setores_cddist ON setores ("CD_DIST_csv")')
    conn.execute(
        "CREATE INDEX idx_setores_geom ON setores (geometry_simplificada);"
    )
    conn.execute(
        'CREATE INDEX idx_distritos_ufmun ON distritos ("NM_UF", "NM_MUN")'
    )
    conn.execute("CREATE INDEX idx_distritos_geom ON distritos (geometry);")
    conn.execute("CHECKPOINT")

    size_mb = DB_PATH.stat().st_size / (1024 * 1024)

    conn.close()
    print()
    print("─" * 50)
    print(f"Banco criado: {DB_PATH}")
    print(f"Tamanho: {size_mb:.0f} MB")
    print()
    print("Tabelas:")
    print(f"  csv_setores     {n_csv:>10,} linhas  (raw CSV)")
    print(f"  shp_setores     {n_shp:>10,} linhas  (raw SHP setores)")
    print(f"  shp_distritos   {n_dist:>10,} linhas  (raw SHP distritos)")
    print(f"  setores         {n_after:>10,} linhas  (JOIN + derivadas + índices)")
    print(f"  distritos       {n_distritos:>10,} linhas  (agregado + SHP)")
    print("─" * 50)


if __name__ == "__main__":
    main()
