from __future__ import annotations

import time
import unicodedata

import dash
import geopandas as gpd
import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import requests
from dash import Input, Output, State, callback, dcc, html, ALL
from shapely.geometry import Point

from src.db import (
    carregar_base_cidade,
    carregar_base_distritos,
    listar_ufs_disponiveis,
    listar_cidades,
)

_ultima_geocodificacao = 0.0


def _remover_acentos(texto: str) -> str:
    return (
        unicodedata.normalize("NFKD", texto)
        .encode("ASCII", "ignore")
        .decode("ASCII")
        .lower()
    )


_geojson_cache: dict[str, dict] = {}


def _geojson_mapa(gdf: gpd.GeoDataFrame, cache_key: str) -> dict:
    if cache_key in _geojson_cache:
        return _geojson_cache[cache_key]

    cols = ["CD_SETOR", "CD_DIST", "casas_desocupadas", "v0006", "geometry"]
    cols = [c for c in cols if c in gdf.columns]
    geojson = gdf[cols].__geo_interface__

    _geojson_cache[cache_key] = geojson
    if len(_geojson_cache) > 20:
        _geojson_cache.pop(next(iter(_geojson_cache)))
    return geojson


def coluna_distrito(df: pd.DataFrame) -> str | None:
    for col in ["NM_DIST_x", "NM_DIST", "NM_DIST_y"]:
        if col in df.columns:
            return col
    return None


def centro_mapa(gdf: gpd.GeoDataFrame) -> tuple[float, float]:
    if gdf.empty:
        return -27.59, -48.55
    crs_proj = gdf.estimate_utm_crs() or "EPSG:3857"
    centro = gdf.to_crs(crs_proj).geometry.union_all().centroid
    centro_wgs = gpd.GeoSeries([centro], crs=crs_proj).to_crs("EPSG:4326").iloc[0]
    return float(centro_wgs.y), float(centro_wgs.x)


def geocodificar(endereco: str) -> tuple[float, float, str] | None:
    global _ultima_geocodificacao
    agora = time.time()
    if agora - _ultima_geocodificacao < 1.1:
        time.sleep(1.1 - (agora - _ultima_geocodificacao))

    url = "https://nominatim.openstreetmap.org/search"
    params = {
        "q": endereco,
        "format": "json",
        "limit": 1,
        "countrycodes": "br",
        "accept-language": "pt-BR",
    }
    headers = {"User-Agent": "PainelDeficitHabitacional/1.0"}
    try:
        resp = requests.get(url, params=params, headers=headers, timeout=10)
        _ultima_geocodificacao = time.time()
        resp.raise_for_status()
        dados = resp.json()
        if dados:
            return float(dados[0]["lat"]), float(dados[0]["lon"]), dados[0]["display_name"]
    except Exception:
        _ultima_geocodificacao = time.time()
    return None


def sugerir_enderecos(texto: str, limite: int = 5) -> list[dict]:
    global _ultima_geocodificacao
    if len(texto.strip()) < 3:
        return []

    agora = time.time()
    if agora - _ultima_geocodificacao < 1.1:
        time.sleep(1.1 - (agora - _ultima_geocodificacao))

    url = "https://nominatim.openstreetmap.org/search"
    params = {
        "q": texto,
        "format": "json",
        "limit": limite,
        "countrycodes": "br",
        "accept-language": "pt-BR",
    }
    headers = {"User-Agent": "PainelDeficitHabitacional/1.0"}
    try:
        resp = requests.get(url, params=params, headers=headers, timeout=10)
        _ultima_geocodificacao = time.time()
        resp.raise_for_status()
        return [
            {"lat": float(d["lat"]), "lon": float(d["lon"]), "display": d["display_name"]}
            for d in resp.json()
        ]
    except Exception:
        _ultima_geocodificacao = time.time()
    return []


def figura_mapa(
    gdf: gpd.GeoDataFrame,
    cidade: str,
    setor_selecionado: str | None,
    cache_key: str,
) -> px.choropleth_map:
    lat, lon = centro_mapa(gdf)
    geojson = _geojson_mapa(gdf, cache_key)

    fig = px.choropleth_map(
        gdf,
        geojson=geojson,
        locations="CD_SETOR",
        featureidkey="properties.CD_SETOR",
        color="v0006",
        color_continuous_scale="YlOrRd",
        hover_data={"CD_SETOR": True, "casas_desocupadas": ":.0f", "v0006": ":.2f"},
        map_style="carto-positron",
        center={"lat": lat, "lon": lon},
        zoom=10.5,
        opacity=0.75,
        title=f"Mapa de Vacância por Setor — {cidade}",
    )

    if setor_selecionado:
        destaque = gdf[gdf["CD_SETOR"] == setor_selecionado]
        if not destaque.empty:
            fig.add_trace(
                px.choropleth_map(
                    destaque,
                    geojson=_geojson_mapa(destaque, cache_key + "_sel"),
                    locations="CD_SETOR",
                    featureidkey="properties.CD_SETOR",
                    color_discrete_sequence=["#2a9d8f"],
                    opacity=0.95,
                ).data[0]
            )

    fig.update_layout(
        margin=dict(l=0, r=0, t=45, b=0),
        coloraxis_colorbar=dict(title="Vacância %"),
        clickmode="event+select",
    )
    return fig


def figura_mapa_top10_setores(
    gdf: gpd.GeoDataFrame,
    cidade: str,
    cache_key: str,
) -> px.choropleth_map:
    if gdf.empty:
        return px.scatter(title="Sem dados disponíveis")

    top10 = gdf.nlargest(10, "casas_desocupadas").copy()
    top10["ordem"] = range(1, len(top10) + 1)
    lat, lon = centro_mapa(top10)
    geojson = _geojson_mapa(top10, cache_key)

    fig = px.choropleth_map(
        top10,
        geojson=geojson,
        locations="CD_SETOR",
        featureidkey="properties.CD_SETOR",
        color="casas_desocupadas",
        color_continuous_scale="Reds",
        hover_data={"CD_SETOR": True, "ordem": True, "casas_desocupadas": ":.0f", "v0006": ":.2f"},
        map_style="carto-positron",
        center={"lat": lat, "lon": lon},
        zoom=11,
        opacity=0.85,
        title=f"Top 10 Setores com Maior Vacância — {cidade}",
    )

    coords = []
    ordens = []
    for _, row in top10.iterrows():
        centroid = row.geometry.centroid
        coords.append((centroid.y, centroid.x))
        ordens.append(int(row["ordem"]))

    if coords:
        coords_y, coords_x = zip(*coords)
        fig.add_trace(
            dict(
                type="scattermap",
                lon=coords_x,
                lat=coords_y,
                mode="text+markers",
                text=ordens,
                textposition="middle center",
                textfont=dict(size=18, color="white", family="Arial Black"),
                marker=dict(size=30, color="rgba(0,0,0,0)", opacity=0),
                hoverinfo="skip",
                showlegend=False,
            )
        )

    fig.update_layout(
        margin=dict(l=0, r=0, t=45, b=0),
        coloraxis_colorbar=dict(title="Domicílios Vazios"),
        clickmode="event+select",
    )
    return fig


def figura_mapa_distrito(
    gdf: gpd.GeoDataFrame,
    cidade: str,
    cache_key: str,
) -> px.choropleth_map:
    if gdf.empty:
        return px.scatter(title="Sem dados disponíveis")

    lat, lon = centro_mapa(gdf)
    geojson = _geojson_mapa(gdf, cache_key)

    fig = px.choropleth_map(
        gdf,
        geojson=geojson,
        locations="CD_DIST",
        featureidkey="properties.CD_DIST",
        color="casas_desocupadas",
        color_continuous_scale="Reds",
        hover_data={
            "NM_DIST": True,
            "casas_desocupadas": ":.0f",
            "v0003": ":.0f",
            "v0006": ":.2f",
        },
        labels={
            "casas_desocupadas": "Domicílios vagos",
            "v0003": "Total de domicílios",
            "v0006": "Vacância (%)",
            "NM_DIST": "Distrito",
        },
        map_style="carto-positron",
        center={"lat": lat, "lon": lon},
        zoom=10.5,
        opacity=0.75,
        title=f"Domicílios Vagos por Distrito — {cidade}",
    )

    fig.update_layout(
        margin=dict(l=0, r=0, t=45, b=0),
        coloraxis_colorbar=dict(title="Domicílios Vazios"),
        clickmode="event+select",
    )
    return fig


def figura_histograma(df: pd.DataFrame, cidade: str):
    fig = px.histogram(
        df,
        x="v0006",
        nbins=25,
        title=f"Distribuição da Porcentagem de Vacância — {cidade}",
        labels={"v0006": "Vacância (%)", "count": "Setores"},
        color_discrete_sequence=["#e76f51"],
        opacity=0.85,
    )

    media = df["v0006"].mean()
    mediana = df["v0006"].median()
    moda_val = df["v0006"].mode()
    moda = moda_val[0] if len(moda_val) > 0 else mediana

    fig.add_vline(x=media, line_dash="dash", line_color="#dc2626",
                   annotation_text="Média", annotation_position="top")
    fig.add_vline(x=mediana, line_dash="dot", line_color="#10b981",
                   annotation_text="Mediana", annotation_position="top right")
    fig.add_vline(x=moda, line_dash="dashdot", line_color="#f59e0b",
                   annotation_text="Moda", annotation_position="top left")

    fig.update_layout(
        margin=dict(l=10, r=10, t=40, b=10),
        bargap=0.05,
        hovermode="x unified",
    )
    return fig


def figura_top_distritos(df: pd.DataFrame, col_dist: str | None):
    if col_dist is None:
        return px.bar(title="Distritos indisponíveis para a base atual")

    agg = (
        df.groupby(col_dist, dropna=False)
        .agg({"v0006": "mean", "casas_desocupadas": "sum"})
        .sort_values("v0006", ascending=False)
        .head(12)
        .reset_index()
    )
    agg[col_dist] = agg[col_dist].fillna("Não informado")

    fig = px.bar(
        agg.sort_values("v0006", ascending=True),
        x="v0006",
        y=col_dist,
        orientation="h",
        title="Top 12 Distritos — % Média de Vacância",
        labels={"v0006": "% Média", col_dist: "Distrito"},
        color="v0006",
        color_continuous_scale="Reds",
    )
    fig.update_layout(
        margin=dict(l=10, r=10, t=40, b=10),
        coloraxis_showscale=False,
        xaxis_range=[0, max(agg["v0006"]) * 1.1],
        showlegend=False,
    )
    return fig


def setores_no_raio(
    gdf: gpd.GeoDataFrame, lat: float, lon: float, raio_m: float
) -> gpd.GeoDataFrame:
    if gdf.empty or raio_m <= 0:
        return gdf.iloc[0:0].copy()

    base_wgs = gdf.to_crs("EPSG:4326") if gdf.crs else gdf.set_crs("EPSG:4326")
    crs_proj = base_wgs.estimate_utm_crs() or "EPSG:3857"

    gdf_proj = base_wgs.to_crs(crs_proj)
    ponto_wgs = gpd.GeoSeries([Point(lon, lat)], crs="EPSG:4326")
    ponto_proj = ponto_wgs.to_crs(crs_proj).iloc[0]
    buffer = ponto_proj.buffer(float(raio_m))

    setores = base_wgs.loc[gdf_proj.geometry.intersects(buffer)].copy()
    return setores


def ponto_por_setor(gdf: gpd.GeoDataFrame, cd_setor: str) -> tuple[float, float] | None:
    if gdf.empty or not cd_setor:
        return None

    alvo = gdf[gdf["CD_SETOR"].astype(str) == str(cd_setor)]
    if alvo.empty:
        return None

    geom = alvo.to_crs("EPSG:4326").geometry.iloc[0]
    centro = geom.centroid
    return float(centro.y), float(centro.x)


def adicionar_camada_raio(
    fig: go.Figure,
    lat: float,
    lon: float,
    raio_m: float,
    total_vagos: int = 0,
    qtd_setores: int = 0,
    taxa: float = 0.0,
):
    ponto = gpd.GeoSeries([Point(lon, lat)], crs="EPSG:4326")
    buffer_wgs = (
        ponto.to_crs("EPSG:3857").buffer(float(raio_m)).to_crs("EPSG:4326").iloc[0]
    )
    coords = list(buffer_wgs.exterior.coords)
    lons = [c[0] for c in coords]
    lats = [c[1] for c in coords]

    hover_text = (
        f"{total_vagos:,} domicílios vagos<br>"
        f"{qtd_setores:,} setores<br>"
        f"taxa de vacância: {taxa:.2f}%"
    )

    fig.add_trace(
        go.Scattermap(
            lon=lons,
            lat=lats,
            mode="lines",
            fill="toself",
            fillcolor="rgba(220, 38, 38, 0.15)",
            line={"color": "#dc2626", "width": 2},
            name="Raio de análise",
            hoverinfo="text",
            hovertext=hover_text,
            showlegend=False,
        )
    )
    fig.add_trace(
        go.Scattermap(
            lon=[lon],
            lat=[lat],
            mode="markers",
            marker={"size": 12, "color": "#b91c1c"},
            name="Ponto selecionado",
            hovertemplate="Ponto de referência<extra></extra>",
            showlegend=False,
        )
    )


# ---------------------------------------------------------------------------
# App
# ---------------------------------------------------------------------------
ufs = listar_ufs_disponiveis()
app = dash.Dash(__name__)
app.title = "Painel de Monitoramento do Déficit Habitacional"

ESTILO_CARTAO = {
    "background": "#ffffff",
    "borderRadius": "10px",
    "padding": "14px 18px",
    "boxShadow": "0 1px 4px rgba(0,0,0,0.08)",
    "textAlign": "center",
    "minWidth": "150px",
    "flex": "1",
}

ESTILO_TITULO_CARTAO = {
    "margin": "0 0 6px 0",
    "fontSize": "11px",
    "fontWeight": "600",
    "textTransform": "uppercase",
    "letterSpacing": "0.5px",
}

ESTILO_VALOR_CARTAO = {
    "margin": "0",
    "fontSize": "26px",
    "fontWeight": "700",
}

ESTILO_UNIDADE_CARTAO = {
    "margin": "2px 0 0 0",
    "fontSize": "11px",
}

ESTILO_SECTION_TITLE = {
    "fontSize": "12px",
    "fontWeight": "700",
    "textTransform": "uppercase",
    "letterSpacing": "0.5px",
    "color": "#b91c1c",
    "marginBottom": "6px",
    "marginTop": "14px",
}

ESTILO_SIDEBAR = {
    "width": "288px",
    "flexShrink": "0",
    "background": "#ffffff",
    "borderRadius": "12px",
    "padding": "16px",
    "boxShadow": "0 1px 6px rgba(0,0,0,0.06)",
    "display": "flex",
    "flexDirection": "column",
    "gap": "12px",
    "overflowY": "auto",
}

ESTILO_SEPARADOR = {
    "height": "1px",
    "background": "#e2e8f0",
    "margin": "4px 0",
}

ESTILO_BOTAO = {
    "background": "#dc2626",
    "color": "#ffffff",
    "border": "none",
    "borderRadius": "6px",
    "padding": "8px 14px",
    "fontSize": "13px",
    "fontWeight": "600",
    "cursor": "pointer",
    "width": "100%",
}


def kpi_card(titulo: str, valor: str, cor_valor: str, unidade: str = ""):
    return html.Div(
        style=ESTILO_CARTAO,
        children=[
            html.P(titulo, style={**ESTILO_TITULO_CARTAO, "color": "#64748b"}),
            html.H3(valor, style={**ESTILO_VALOR_CARTAO, "color": cor_valor}),
            html.P(unidade, style={**ESTILO_UNIDADE_CARTAO, "color": "#94a3b8"}),
        ],
    )


app.layout = html.Div(
    style={
        "fontFamily": "'Segoe UI', 'Inter', Arial, sans-serif",
        "background": "#fef2f2",
        "minHeight": "100vh",
        "padding": "16px",
        "boxSizing": "border-box",
    },
    children=[
        html.Div(
            style={
                "display": "flex",
                "justifyContent": "space-between",
                "alignItems": "center",
                "marginBottom": "16px",
            },
            children=[
                html.Div(
                    children=[
                        html.H1(
                            "Painel de Monitoramento do Déficit Habitacional",
                            style={
                                "margin": "0",
                                "color": "#7f1d1d",
                                "fontSize": "28px",
                                "fontWeight": "700",
                                "letterSpacing": "-0.3px",
                            },
                        ),
                        html.P(
                            "Domicílios vagos em setores censitários e distritos — Censo IBGE 2022",
                            style={
                                "margin": "2px 0 0 0",
                                "fontSize": "13px",
                                "color": "#9ca3af",
                                "fontWeight": "400",
                            },
                        ),
                    ],
                ),
                html.Div(
                    style={"display": "flex", "gap": "12px", "alignItems": "center"},
                    children=[
                        html.Img(
                            src=app.get_asset_url("logo/logo.png"),
                            style={"height": "52px", "opacity": "0.9"},
                        ),
                        html.Img(
                            src=app.get_asset_url("logo/logo2.png"),
                            style={"height": "52px", "opacity": "0.9"},
                        ),
                    ],
                ),
            ],
        ),
        html.Div(
            style={"display": "flex", "gap": "16px", "alignItems": "flex-start"},
            children=[
                # ── SIDEBAR ──────────────────────────────────────────
                html.Div(
                    style=ESTILO_SIDEBAR,
                    children=[
                        html.P("Filtros", style=ESTILO_SECTION_TITLE),
                        html.Label("UF", style={"fontSize": "12px", "fontWeight": "600", "color": "#334155"}),
                        dcc.Dropdown(
                            id="uf-dropdown",
                            options=[{"label": uf, "value": uf} for uf in ufs],
                            placeholder="Selecione a UF",
                            clearable=False,
                            style={"fontSize": "13px"},
                        ),
                        html.Label("Cidade", style={"fontSize": "12px", "fontWeight": "600", "color": "#334155"}),
                        dcc.Dropdown(
                            id="cidade-dropdown",
                            placeholder="Selecione a cidade",
                            clearable=False,
                            style={"fontSize": "13px"},
                        ),
                        dcc.Store(id="cidade-opcoes-store"),
                        html.Label("Distrito (opcional)", style={"fontSize": "12px", "fontWeight": "600", "color": "#334155"}),
                        dcc.Dropdown(
                            id="distrito-dropdown",
                            multi=True,
                            placeholder="Todos os distritos",
                            style={"fontSize": "13px"},
                        ),
                        html.Div(style=ESTILO_SEPARADOR),
                        html.P("Tipo de Mapa", style=ESTILO_SECTION_TITLE),
                        dcc.RadioItems(
                            id="mapa-tipo",
                            options=[
                                {"label": "Vacância por setor", "value": "setor"},
                                {"label": "Por distrito", "value": "distrito"},
                                {"label": "Top 10 setores", "value": "top10"},
                            ],
                            value="setor",
                            labelStyle={"display": "block", "marginBottom": "6px", "fontSize": "13px", "color": "#334155"},
                        ),
                        html.Div(style=ESTILO_SEPARADOR),
                        html.P("Análise por Raio", style=ESTILO_SECTION_TITLE),
                        html.Label("Buscar por endereço", style={"fontSize": "12px", "fontWeight": "600", "color": "#334155"}),
                        html.Div(
                            style={"position": "relative", "display": "flex", "flexDirection": "column", "gap": "4px"},
                            children=[
                                dcc.Input(
                                    id="endereco-input",
                                    type="text",
                                    placeholder="Ex: Av. Paulista, 1000, São Paulo",
                                    style={
                                        "width": "100%",
                                        "padding": "8px 10px",
                                        "fontSize": "12px",
                                        "border": "1px solid #cbd5e1",
                                        "borderRadius": "6px",
                                        "boxSizing": "border-box",
                                    },
                                ),
                                html.Div(
                                    id="endereco-sugestoes-container",
                                    style={"display": "none"},
                                ),
                                html.Button(
                                    "Buscar endereço",
                                    id="buscar-endereco-btn",
                                    n_clicks=0,
                                    style=ESTILO_BOTAO,
                                ),
                            ],
                        ),
                        html.Div(
                            id="endereco-status",
                            style={"fontSize": "11px", "color": "#64748b", "marginTop": "2px", "minHeight": "16px"},
                        ),
                        dcc.Store(id="sugestoes-store"),
                        html.Label(
                            "Raio de análise",
                            style={"fontSize": "12px", "fontWeight": "600", "color": "#334155", "marginTop": "6px"},
                        ),
                        dcc.Slider(
                            id="raio-slider",
                            min=100,
                            max=5000,
                            step=100,
                            value=1000,
                            tooltip={"always_visible": False, "placement": "bottom"},
                        ),
                        html.Div(
                            id="raio-valor",
                            style={"fontSize": "13px", "fontWeight": "600", "color": "#7f1d1d", "textAlign": "right"},
                        ),
                        html.Div(style=ESTILO_SEPARADOR),
                        html.Div(
                            id="kpi-raio-card",
                            style={
                                "background": "linear-gradient(135deg, #450a0a, #7f1d1d)",
                                "borderRadius": "10px",
                                "padding": "16px",
                                "color": "#ffffff",
                            },
                            children=[
                                html.Div(
                                    "Domicílios vagos no raio",
                                    style={
                                        "fontSize": "11px",
                                        "opacity": "0.8",
                                        "textTransform": "uppercase",
                                        "fontWeight": "600",
                                        "letterSpacing": "0.5px",
                                    },
                                ),
                                html.Div(
                                    "—",
                                    id="valor-vagos-raio",
                                    style={"fontSize": "40px", "fontWeight": "800", "lineHeight": "1.1", "marginTop": "4px"},
                                ),
                                html.Div(
                                    id="detalhe-raio",
                                    style={"fontSize": "12px", "opacity": "0.85", "marginTop": "4px"},
                                ),
                            ],
                        ),
                        html.P(
                            id="resumo-raio",
                            style={"fontSize": "12px", "color": "#475569", "marginTop": "6px", "lineHeight": "1.5"},
                        ),
                        dcc.Store(id="ponto-analise-store"),
                        dcc.Store(id="endereco-store"),
                    ],
                ),
                # ── CONTEÚDO PRINCIPAL ──────────────────────────────
                html.Div(
                    style={"flex": "1", "display": "flex", "flexDirection": "column", "gap": "12px", "minWidth": "0"},
                    children=[
                        html.Div(
                            id="kpi-cards",
                            style={
                                "display": "flex",
                                "flexWrap": "wrap",
                                "gap": "10px",
                            },
                        ),
                        html.Div(
                            style={"display": "flex", "gap": "12px", "flex": "1", "minHeight": "0"},
                            children=[
                                html.Div(
                                    style={"flex": "6", "minWidth": "0"},
                                    children=[
                                        dcc.Loading(
                                            id="loading-mapa",
                                            type="cube",
                                            color="#dc2626",
                                            fullscreen=True,
                                            children=dcc.Graph(
                                                id="mapa-setores",
                                                style={"height": "calc(100vh - 220px)"},
                                                responsive=True,
                                                config={"displayModeBar": True, "displaylogo": False},
                                            ),
                                        ),
                                    ],
                                ),
                                html.Div(
                                    style={
                                        "flex": "4",
                                        "minWidth": "0",
                                        "display": "flex",
                                        "flexDirection": "column",
                                        "gap": "10px",
                                    },
                                    children=[
                                        dcc.Loading(
                                            id="loading-hist",
                                            type="dot",
                                            color="#dc2626",
                                            children=dcc.Graph(
                                                id="grafico-hist",
                                                style={"flex": "1", "minHeight": "0"},
                                                responsive=True,
                                                config={"displayModeBar": False, "displaylogo": False},
                                            ),
                                        ),
                                        dcc.Loading(
                                            id="loading-dist",
                                            type="dot",
                                            color="#dc2626",
                                            children=dcc.Graph(
                                                id="grafico-distritos",
                                                style={"flex": "1", "minHeight": "0"},
                                                responsive=True,
                                                config={"displayModeBar": False, "displaylogo": False},
                                            ),
                                        ),
                                    ],
                                ),
                            ],
                        ),
                    ],
                ),
            ],
        ),
    ],
)


# ── Callbacks ──────────────────────────────────────────────────────────────


@callback(Output("raio-valor", "children"), Input("raio-slider", "value"))
def atualizar_label_raio(raio: float | None):
    valor = int(raio or 0)
    return f"Raio: {valor:,} m"


@callback(
    Output("endereco-sugestoes-container", "children"),
    Output("endereco-sugestoes-container", "style"),
    Output("sugestoes-store", "data"),
    Input("endereco-input", "value"),
    prevent_initial_call=True,
)
def autocompletar_endereco(texto: str | None):
    if not texto or len(texto.strip()) < 4:
        return [], {"display": "none"}, []

    sugestoes = sugerir_enderecos(texto.strip())
    if not sugestoes:
        return [], {"display": "none"}, []

    children = [
        html.Div(
            "Sugestões:",
            style={
                "fontSize": "10px",
                "fontWeight": "700",
                "textTransform": "uppercase",
                "letterSpacing": "0.5px",
                "color": "#b91c1c",
                "padding": "6px 10px 3px 10px",
                "borderBottom": "1px solid #fee2e2",
            },
        )
    ]
    for i, s in enumerate(sugestoes):
        children.append(
            html.Button(
                s["display"][:100],
                id={"type": "sugestao-btn", "index": i},
                n_clicks=0,
                style={
                    "width": "100%",
                    "textAlign": "left",
                    "padding": "7px 10px",
                    "fontSize": "11px",
                    "background": "#ffffff",
                    "border": "none",
                    "borderBottom": "1px solid #fee2e2",
                    "cursor": "pointer",
                    "color": "#1f2937",
                    "borderRadius": "0",
                    "fontFamily": "'Segoe UI', 'Inter', Arial, sans-serif",
                },
            )
        )

    container_style = {
        "fontSize": "12px",
        "border": "1px solid #fca5a5",
        "borderRadius": "6px",
        "background": "#ffffff",
        "overflow": "hidden",
        "maxHeight": "200px",
        "overflowY": "auto",
    }
    return children, container_style, sugestoes


@callback(
    Output("ponto-analise-store", "data", allow_duplicate=True),
    Output("endereco-status", "children", allow_duplicate=True),
    Output("endereco-sugestoes-container", "children", allow_duplicate=True),
    Output("endereco-sugestoes-container", "style", allow_duplicate=True),
    Input({"type": "sugestao-btn", "index": ALL}, "n_clicks"),
    State("sugestoes-store", "data"),
    prevent_initial_call=True,
)
def selecionar_sugestao(n_clicks_list: list[int] | None, sugestoes: list[dict] | None):
    triggered_id = dash.ctx.triggered_id
    if not triggered_id or not sugestoes or not n_clicks_list:
        return dash.no_update, dash.no_update, dash.no_update, dash.no_update

    total_clicks = sum(c or 0 for c in n_clicks_list)
    if total_clicks == 0:
        return dash.no_update, dash.no_update, dash.no_update, dash.no_update

    idx = triggered_id["index"]
    if idx is None or int(idx) >= len(sugestoes):
        return dash.no_update, dash.no_update, dash.no_update, dash.no_update

    s = sugestoes[int(idx)]
    ponto = {"lat": s["lat"], "lon": s["lon"], "fonte": "endereco"}
    status = f"Encontrado: {s['display'][:80]}..."
    return ponto, status, [], {"display": "none"}


@callback(
    Output("ponto-analise-store", "data", allow_duplicate=True),
    Output("endereco-status", "children", allow_duplicate=True),
    Output("endereco-store", "data", allow_duplicate=True),
    Output("endereco-sugestoes-container", "children", allow_duplicate=True),
    Output("endereco-sugestoes-container", "style", allow_duplicate=True),
    Input("buscar-endereco-btn", "n_clicks"),
    State("endereco-input", "value"),
    prevent_initial_call=True,
)
def buscar_endereco(n_clicks: int, endereco: str | None):
    if not endereco or not endereco.strip():
        return dash.no_update, "Digite um endereço para buscar.", dash.no_update, [], {"display": "none"}

    resultado = geocodificar(endereco.strip())
    if resultado is None:
        return dash.no_update, "Endereço não encontrado. Tente um formato mais específico.", dash.no_update, [], {"display": "none"}

    lat, lon, display = resultado
    ponto = {"lat": lat, "lon": lon, "fonte": "endereco"}
    status = f"Encontrado: {display[:80]}..."
    return ponto, status, {"endereco": endereco.strip(), "display": display}, [], {"display": "none"}


@callback(
    Output("ponto-analise-store", "data", allow_duplicate=True),
    Output("endereco-status", "children", allow_duplicate=True),
    Input("mapa-setores", "clickData"),
    State("uf-dropdown", "value"),
    State("cidade-dropdown", "value"),
    State("distrito-dropdown", "value"),
    State("ponto-analise-store", "data"),
    prevent_initial_call=True,
)
def atualizar_ponto_por_mapa(
    click_data: dict | None,
    uf: str | None,
    cidade: str | None,
    distritos: list[str] | None,
    ponto_atual: dict | None,
):
    if not click_data or not click_data.get("points"):
        return dash.no_update, dash.no_update

    p = click_data["points"][0]
    lat = p.get("lat")
    lon = p.get("lon")

    if lat is None or lon is None:
        local = p.get("location")
        if local and uf and cidade:
            base = carregar_base_cidade(uf, cidade)
            if not base.empty:
                col_dist = coluna_distrito(base)
                if distritos and col_dist is not None:
                    base = base[base[col_dist].astype(str).isin(distritos)]
                coord = ponto_por_setor(base, str(local))
                if coord:
                    lat, lon = coord

    if lat is None or lon is None:
        return dash.no_update, "Clique diretamente sobre um setor no mapa para selecionar o ponto."

    ponto = {"lat": float(lat), "lon": float(lon), "fonte": "mapa"}
    return ponto, f"Ponto selecionado no mapa: {float(lat):.5f}, {float(lon):.5f}"


@callback(
    Output("cidade-dropdown", "options"),
    Output("cidade-dropdown", "value"),
    Output("cidade-opcoes-store", "data"),
    Input("uf-dropdown", "value"),
)
def atualizar_cidades(uf: str | None):
    if not uf:
        return [], None, []
    cidades = listar_cidades(uf)
    if not cidades:
        return [], None, []
    options = [{"label": c, "value": c, "search": _remover_acentos(c)} for c in cidades]
    return options, cidades[0], options


@callback(
    Output("cidade-dropdown", "options", allow_duplicate=True),
    Input("cidade-dropdown", "search_value"),
    State("cidade-opcoes-store", "data"),
    prevent_initial_call=True,
)
def filtrar_cidades(busca: str | None, opcoes: list[dict] | None):
    if not opcoes:
        return []
    if not busca or len(busca.strip()) < 2:
        return [{"label": o["label"], "value": o["value"]} for o in opcoes]

    termo = _remover_acentos(busca.strip())
    return [
        {"label": o["label"], "value": o["value"]}
        for o in opcoes
        if termo in o["search"]
    ]


@callback(
    Output("distrito-dropdown", "options"),
    Output("distrito-dropdown", "value"),
    Input("uf-dropdown", "value"),
    Input("cidade-dropdown", "value"),
)
def atualizar_distritos(uf: str | None, cidade: str | None):
    if not uf or not cidade:
        return [], []

    base = carregar_base_cidade(uf, cidade)
    if base.empty:
        return [], []

    col_dist = coluna_distrito(base)
    if col_dist is None:
        return [], []

    distritos = sorted(base[col_dist].dropna().astype(str).unique().tolist())
    return [{"label": d, "value": d} for d in distritos], []


@callback(
    Output("mapa-setores", "figure"),
    Output("grafico-hist", "figure"),
    Output("grafico-distritos", "figure"),
    Output("kpi-cards", "children"),
    Output("valor-vagos-raio", "children"),
    Output("detalhe-raio", "children"),
    Output("resumo-raio", "children"),
    Input("uf-dropdown", "value"),
    Input("cidade-dropdown", "value"),
    Input("distrito-dropdown", "value"),
    Input("mapa-tipo", "value"),
    Input("raio-slider", "value"),
    Input("ponto-analise-store", "data"),
)
def atualizar_painel(
    uf: str | None,
    cidade: str | None,
    distritos: list[str] | None,
    tipo_mapa: str,
    raio_m: float | None,
    ponto_analise: dict | None,
):
    vazio = px.scatter(title="Carregando dados...")
    cards_vazias = [
        kpi_card("Total de Domicílios", "—", "#94a3b8", ""),
        kpi_card("Domicílios Vazios", "—", "#94a3b8", ""),
        kpi_card("Vacância Média", "—", "#94a3b8", "%"),
        kpi_card("Setores Visíveis", "—", "#94a3b8", ""),
    ]

    if not uf or not cidade:
        return vazio, vazio, vazio, cards_vazias, "—", "", "Selecione UF e cidade para iniciar a análise."

    base = carregar_base_cidade(uf, cidade)
    if base.empty:
        return vazio, vazio, vazio, cards_vazias, "—", "", "Sem dados para a seleção atual."

    col_dist = coluna_distrito(base)
    df = base.copy()
    if distritos and col_dist is not None:
        df = df[df[col_dist].astype(str).isin(distritos)]

    cache_key = f"{uf}_{cidade}_{'_'.join(sorted(distritos or []))}"

    # Mapa
    if tipo_mapa == "top10":
        mapa = figura_mapa_top10_setores(df, cidade, cache_key + "_top10")
    elif tipo_mapa == "distrito":
        mapa_df = carregar_base_distritos(uf, cidade)
        mapa = figura_mapa_distrito(mapa_df, cidade, cache_key + "_dist")
    else:
        df_mapa = df[df["v0006"] >= 10].copy()
        mapa = figura_mapa(df_mapa, cidade, None, cache_key + "_setor")

    # Análise por raio
    resumo_raio = "Busque um endereço ou clique no mapa para definir um ponto de referência."
    valor_vagos_raio = "—"
    detalhe_raio = ""
    if ponto_analise and ponto_analise.get("lat") is not None and ponto_analise.get("lon") is not None:
        lat = float(ponto_analise["lat"])
        lon = float(ponto_analise["lon"])
        raio_final = float(raio_m or 0)
        if raio_final > 0:
            setores_raio = setores_no_raio(df, lat, lon, raio_final)
            qtd_setores = int(len(setores_raio))
            total_vagos_raio = int(setores_raio["casas_desocupadas"].sum()) if not setores_raio.empty else 0
            total_dom_raio = int(setores_raio["v0003"].sum()) if not setores_raio.empty else 0
            taxa_raio = (total_vagos_raio / total_dom_raio * 100) if total_dom_raio else 0.0

            resumo_raio = (
                f"No raio de {int(raio_final):,} m: {qtd_setores:,} setores, "
                f"{total_vagos_raio:,} domicílios vagos e taxa de vacância de {taxa_raio:.2f}%."
            )
            valor_vagos_raio = f"{total_vagos_raio:,}"
            detalhe_raio = f"{qtd_setores:,} setores | taxa {taxa_raio:.2f}%"
            adicionar_camada_raio(mapa, lat, lon, raio_final, total_vagos_raio, qtd_setores, taxa_raio)

    # Gráficos complementares
    hist = figura_histograma(df, cidade)
    distr = figura_top_distritos(df, col_dist)

    # KPIs
    total_domicilios = int(df["v0003"].sum()) if not df.empty else 0
    total_vagos = int(df["casas_desocupadas"].sum()) if not df.empty else 0
    taxa = (total_vagos / total_domicilios * 100) if total_domicilios else 0

    kpis = [
        kpi_card("Total de Domicílios", f"{total_domicilios:,}", "#dc2626", "unidades"),
        kpi_card("Domicílios Vazios", f"{total_vagos:,}", "#dc2626", "unidades"),
        kpi_card("Vacância Média", f"{taxa:.1f}", "#f97316", "%"),
        kpi_card("Setores Visíveis", f"{len(df):,}", "#10b981", "setores"),
    ]

    return mapa, hist, distr, kpis, valor_vagos_raio, detalhe_raio, resumo_raio


if __name__ == "__main__":
    app.run(debug=True, host="127.0.0.1", port=8050)

server = app.server
