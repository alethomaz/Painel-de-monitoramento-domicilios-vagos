"""Camada de acesso ao DuckDB para o Painel de Déficit Habitacional.

Fornece funções com a mesma assinatura do código original para
substituição sem alterar a lógica do dashboard.
"""

from __future__ import annotations

from pathlib import Path

import duckdb
import geopandas as gpd
import pandas as pd
from shapely import wkb as _wkb

BASE_DIR = Path(__file__).resolve().parent.parent
RECURSOS_DIR = BASE_DIR / "recursos"
DB_PATH = RECURSOS_DIR / "deficit_habitacional.duckdb"

_conn: duckdb.DuckDBPyConnection | None = None


def _warm_up() -> None:
    """Pré-aquece a conexão e extensão spatial no import (evita delay na 1ª query)."""
    try:
        conn = get_connection()
        conn.execute("SELECT 1").fetchall()
    except Exception:
        pass


_warm_up()


def get_connection() -> duckdb.DuckDBPyConnection:
    global _conn
    if _conn is None:
        if not DB_PATH.exists():
            raise FileNotFoundError(
                f"Banco não encontrado: {DB_PATH}\n"
                "Execute primeiro: python scripts/build_db.py"
            )
        _conn = duckdb.connect(str(DB_PATH), read_only=True)
        _conn.install_extension("spatial")
        _conn.load_extension("spatial")
    return _conn


def _renomear_colunas(df: pd.DataFrame) -> pd.DataFrame:
    """Remove sufixo '_csv' das colunas sobrepostas (mantém CSV como canônico)."""
    df.columns = [c[:-4] if c.endswith("_csv") else c for c in df.columns]
    return df


def _to_gdf(df: pd.DataFrame) -> gpd.GeoDataFrame:
    if df.empty:
        return gpd.GeoDataFrame()
    df = _renomear_colunas(df)
    df["geometry"] = df["geometry"].apply(lambda w: _wkb.loads(bytes(w)))
    return gpd.GeoDataFrame(df, geometry="geometry", crs="EPSG:4674")


# ── API pública ────────────────────────────────────────────────────────────

def listar_ufs_disponiveis() -> list[str]:
    conn = get_connection()
    rows = conn.execute(
        'SELECT DISTINCT "NM_UF_csv" FROM setores ORDER BY "NM_UF_csv"'
    ).fetchall()
    return [r[0] for r in rows]


def listar_cidades(uf: str) -> list[str]:
    conn = get_connection()
    rows = conn.execute(
        'SELECT DISTINCT "NM_MUN_csv" FROM setores '
        'WHERE "NM_UF_csv" = ? ORDER BY "NM_MUN_csv"',
        [uf],
    ).fetchall()
    return [r[0] for r in rows]


def carregar_base_cidade(uf: str, cidade: str) -> gpd.GeoDataFrame:
    conn = get_connection()
    result = conn.execute(
        """
        SELECT * EXCLUDE (geometry, geometry_simplificada),
               ST_AsWKB(geometry_simplificada) AS geometry
        FROM setores
        WHERE "NM_UF_csv" = ? AND "NM_MUN_csv" = ?
          AND geometry_simplificada IS NOT NULL
        """,
        [uf, cidade],
    ).fetchdf()

    if result.empty:
        return gpd.GeoDataFrame()

    gdf = _to_gdf(result)

    gdf["v0003"] = pd.to_numeric(gdf["v0003"], errors="coerce")
    gdf["v0007"] = pd.to_numeric(gdf["v0007"], errors="coerce")
    gdf["casas_desocupadas"] = gdf["v0003"] - gdf["v0007"]
    gdf["v0006"] = (gdf["casas_desocupadas"] / gdf["v0003"] * 100).round(2)
    gdf = gdf.dropna(subset=["v0003", "casas_desocupadas", "v0006", "geometry"])

    return gdf


def carregar_base_distritos(uf: str, cidade: str) -> gpd.GeoDataFrame:
    conn = get_connection()
    result = conn.execute(
        """
        SELECT * EXCLUDE (geometry),
               ST_AsWKB(geometry) AS geometry
        FROM distritos
        WHERE "NM_UF" = ? AND "NM_MUN" = ?
          AND geometry IS NOT NULL
        """,
        [uf, cidade],
    ).fetchdf()

    if result.empty:
        return gpd.GeoDataFrame()

    return _to_gdf(result)
