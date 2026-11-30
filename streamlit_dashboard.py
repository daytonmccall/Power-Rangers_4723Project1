import calendar
import sqlite3
from contextlib import closing
from pathlib import Path

import geopandas as gpd
import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from filters import apply_filters


st.set_page_config(page_title="US Electricity Generation", layout="wide")

# Find the project data with either the root or app/ entrypoint.
ROOT = Path(__file__).resolve().parent
if not (ROOT / "Dataset and Project Descr").is_dir():
    ROOT = ROOT.parent

DATABASE = ROOT / "my_database.db"
STATE_FILE = ROOT / "Dataset and Project Descr" / "cb_2025_us_state_500k (1).zip"


# Including the file modification time refreshes the cache when data changes.
@st.cache_data
def load_tables(database, modified):
    with closing(sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)) as conn:
        query = "SELECT name FROM sqlite_master WHERE type = 'table' ORDER BY name"
        return pd.read_sql_query(query, conn)["name"].tolist()


@st.cache_data
def load_energy(database, modified, table):
    identifier = '"' + table.replace('"', '""') + '"'
    with closing(sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)) as conn:
        return pd.read_sql_query(f"SELECT * FROM {identifier}", conn)


@st.cache_data
def load_states(path, modified):
    # Plotly draws the boundaries. We only need the state codes and names.
    states = gpd.read_file(path, ignore_geometry=True)
    territories = ["PR", "GU", "VI", "AS", "MP"]
    return states.loc[
        ~states["STUSPS"].isin(territories), ["STUSPS", "NAME"]
    ]


def month_coverage(months):
    if len(months) == 1:
        return calendar.month_abbr[months[0]]

    if months[-1] - months[0] + 1 == len(months):
        return f"{calendar.month_abbr[months[0]]}–{calendar.month_abbr[months[-1]]}"

    return ", ".join(calendar.month_abbr[month] for month in months)


def get_state_totals(data, year):
    # The database contains totals alongside individual producers and fuels.
    # Using the total row for each month avoids counting generation twice.
    rows = data.loc[
        (data["year"] == year)
        & (data["producer_type"] == "Total Electric Power Industry")
        & (data["energy_source"] == "Total"),
        ["state", "month", "generation_mwh"],
    ].dropna(subset=["generation_mwh"])

    totals = {}
    for code, group in rows.groupby("state"):
        months = sorted(group["month"].unique())
        total_mwh = group["generation_mwh"].sum()

        totals[code] = {
            "mwh": total_mwh,
            "generation": f"{total_mwh:,.0f} MWh",
            "generation_twh": f"{total_mwh / 1_000_000:,.2f}",
            "months": month_coverage(months),
        }

    return totals


# A map click or state-dropdown change reruns just this section.
SOURCE_COLORS = {
    "Coal": "#666666",
    "Natural Gas": "#D95F02",
    "Petroleum": "#A6761D",
    "Other Gases": "#E7298A",
    "Nuclear": "#7570B3",
    "Hydroelectric Conventional": "#1B9E77",
    "Pumped Storage": "#1B9E77",
    "Wind": "#66A61E",
    "Solar Thermal and Photovoltaic": "#E6AB02",
    "Geothermal": "#D95F02",
    "Wood and Wood Derived Fuels": "#66A61E",
    "Other Biomass": "#A6761D",
    "Other": "#666666",
}

SOURCE_PATTERNS = {
    "Pumped Storage": "/",
    "Geothermal": "/",
    "Wood and Wood Derived Fuels": "/",
    "Other Biomass": ".",
    "Other": "x",
}

SOURCE_LABELS = {
    "Hydroelectric Conventional": "Hydropower",
    "Solar Thermal and Photovoltaic": "Solar",
    "Wood and Wood Derived Fuels": "Wood",
}


def show_source_chart(monthly_data, state_code, state_name, sidebar_year):
    st.markdown("**Electricity generation by source**")

    geo_col, time_col = st.columns(2)

    geography = geo_col.selectbox(
        "Geography",
        ["United States", "Selected state"],
        key="source_chart_geography",
    )

    view = time_col.selectbox(
        "Time range",
        ["All years", "Selected year"],
        key="source_chart_range",
    )

    # The database already has national rows for each energy source.
    chart_code = "US-Total" if geography == "United States" else state_code
    chart_name = "United States" if geography == "United States" else state_name
    rows = monthly_data.loc[monthly_data["state"] == chart_code]

    selected_year = None if sidebar_year == "All" else int(sidebar_year)

    if selected_year != 2026:
        rows = rows.loc[rows["year"] != 2026]

    if rows.empty:
        st.info(f"No generation data available for {chart_name}.")
        return

    if view == "Selected year":
        # With the sidebar on "All", use the latest available year before 2026.
        display_year = selected_year if selected_year is not None else int(rows["year"].max())
        rows = rows.loc[rows["year"] == display_year]
        period = "month"
        x_title = f"Month ({display_year})"
    else:
        period = "year"
        x_title = "Year"

    if rows.empty:
        st.info(f"No generation data available for {chart_name} in {display_year}.")
        return

    generation = rows.pivot(
        index=period,
        columns="energy_source",
        values="generation_mwh",
    ) if period == "month" else rows.pivot_table(
        index="year",
        columns="energy_source",
        values="generation_mwh",
        aggfunc="sum",
    )

    generation = generation.sort_index().fillna(0)
    sources = [name for name in SOURCE_COLORS if name in generation.columns]
    sources += [name for name in generation.columns if name not in sources]

    fig = go.Figure()
    for source in sources:
        color = SOURCE_COLORS.get(source, "#666666")

        fig.add_trace(
            go.Scatter(
                x=generation.index.tolist(),
                y=generation[source].tolist(),
                name=SOURCE_LABELS.get(source, source),
                mode="lines",
                stackgroup="generation",
                line=dict(width=0.7, color=color),
                fillcolor=color,
                opacity=1,
                fillpattern=dict(
                    shape=SOURCE_PATTERNS.get(source, ""),
                    fillmode="overlay",
                    bgcolor=color,
                    fgcolor="#FFFFFF",
                    solidity=0.15,
                ),
                hovertemplate="%{y:,.0f} MWh<extra></extra>",
            )
        )

    fig.update_layout(
        title=dict(text=chart_name, font=dict(size=16)),
        height=285,
        margin=dict(l=5, r=5, t=30, b=5),
        xaxis_title=x_title,
        yaxis_title="Electricity generation (MWh)",
        yaxis_tickformat="~s",
        hovermode="x unified",
        legend=dict(orientation="h", y=-0.3, font=dict(size=10)),
    )

    if view == "Selected year":
        months = generation.index.tolist()
        fig.update_xaxes(
            tickmode="array",
            tickvals=months,
            ticktext=[calendar.month_abbr[month] for month in months],
        )
    else:
        fig.update_xaxes(tickformat="d")

    st.plotly_chart(fig, width="stretch", key="source_generation_chart")

    if selected_year == 2026:
        months_2026 = sorted(rows.loc[rows["year"] == 2026, "month"].unique())
        if months_2026:
            st.caption(f"2026 includes {month_coverage(months_2026)} only.")
    else:
        st.caption("2026 is excluded because full-year data are unavailable. Select 2026 in the Year filter to include it.")
def show_state_comparison(selected, names, year, totals, monthly_sources):
    st.markdown("**Compare state generation**")

    # Preserve peer choices when the user changes the map state.
    peers = st.multiselect(
        "Comparison states",
        options=sorted(names, key=names.get),
        format_func=names.get,
        max_selections=4,
        key="comparison_peers",
    )
    comparison_codes = list(dict.fromkeys([selected, *peers]))

    year_rows = monthly_sources.loc[monthly_sources["year"] == year]
    sources = sorted(year_rows["energy_source"].dropna().unique())

    # Each option stores the source and whether to compare shares.
    measures = [(None, False)]
    for source in sources:
        measures.extend([(source, False), (source, True)])

    def measure_label(option):
        source, use_share = option
        if source is None:
            return "Total generation (TWh)"
        label = SOURCE_LABELS.get(source, source)
        if use_share:
            return f"{label} · share of state generation (%)"
        return f"{label} · generation (TWh)"

    source, use_share = st.selectbox(
        "Compare by",
        measures,
        format_func=measure_label,
        key="comparison_measure",
    )

    source_values = {}
    if source is not None:
        source_values = (
            year_rows.loc[year_rows["energy_source"] == source]
            .groupby("state")["generation_mwh"]
            .sum()
            .to_dict()
        )

    records = []
    missing_states = []
    for code in comparison_codes:
        total = totals.get(code)
        if total is None:
            missing_states.append(names[code])
            continue

        total_mwh = total["mwh"]
        source_mwh = total_mwh if source is None else source_values.get(code)

        if source_mwh is None or (use_share and total_mwh == 0):
            missing_states.append(names[code])
            continue

        value = (
            100 * source_mwh / total_mwh
            if use_share
            else source_mwh / 1_000_000
        )
        records.append(
            {
                "state": names[code],
                "value": value,
                "months": total["months"],
                "color": "#146B80" if code == selected else "#7895A5",
            }
        )

    if records:
        chart_data = pd.DataFrame(records).sort_values("value")
        unit = "%" if use_share else " TWh"

        fig = go.Figure(
            go.Bar(
                x=chart_data["value"],
                y=chart_data["state"],
                orientation="h",
                marker_color=chart_data["color"],
                text=[f"{value:,.2f}{unit}" for value in chart_data["value"]],
                textposition="auto",
                customdata=chart_data["months"],
                hovertemplate=(
                    "<b>%{y}</b><br>%{text}<br>"
                    "Months reported: %{customdata}<extra></extra>"
                ),
            )
        )

        fig.update_layout(
            height=max(150, 42 * len(records) + 65),
            margin=dict(l=5, r=12, t=5, b=5),
            xaxis_title=f"Share of generation (%) · {year}"
            if use_share else f"Generation (TWh) · {year}",
            yaxis_title=None,
            showlegend=False,
        )
        fig.update_xaxes(rangemode="tozero")
        st.plotly_chart(fig, width="stretch", key="state_comparison_chart")

    if missing_states:
        st.caption("No reported value for " + ", ".join(missing_states) + ".")
@st.fragment
def show_dashboard(states, year, totals, monthly_sources, filtered_data, sidebar_year):
    codes = states["STUSPS"].tolist()
    names = dict(zip(codes, states["NAME"]))
# Rank the 50 states with reported data. DC can still appear on the map.
    state_generation = pd.Series(
        {
            code: totals[code]["mwh"]
            for code in codes
            if code != "DC" and code in totals
        },
        dtype=float,
    )
    ranks = state_generation.rank(ascending=False, method="min").astype(int)
    missing = {
        "generation": "No data",
        "generation_twh": "No data",
        "months": "No data",
    }

    def select_state_from_map():
        points = st.session_state["energy_map"]["selection"]["points"]
        if not points:
            return

        point = points[-1]
        code = point.get("location") or point.get("customdata")

        if code not in codes:
            index = point.get("point_index", point.get("point_number"))
            if not isinstance(index, int) or not 0 <= index < len(codes):
                return
            code = codes[index]

        st.session_state["highlighted_state"] = code

    # Reserve the first row so the summary appears above all four quadrants.
    summary_bar = st.container(border=True)
    top_left, top_right = st.columns(2)

    with top_left.container(height=440, border=True):
        st.markdown("**State generation**")

        selected = st.selectbox(
            "Select a state",
            codes,
            key="highlighted_state",
        )
        show_rank_map = st.toggle(
            "Color states by generation rank",
            value=False,
            key="show_rank_map",
        )
        popup_text = []
        for code in codes:
            values = totals.get(code, missing)
            popup_text.append(
                f"<b>{names[code]}</b><br>"
                f"{year} total generation: {values['generation']}<br>"
                f"Months reported: {values['months']}"
            )

        fig = go.Figure(
            go.Choropleth(
                locations=codes,
                locationmode="USA-states",
                customdata=codes,
                z=[int(code == selected) for code in codes],
                zmin=0,
                zmax=1,
                colorscale=[[0, "lightblue"], [1, "orange"]],
                showscale=False,
                hovertext=popup_text,
                hovertemplate="%{hovertext}<extra></extra>",
                marker_line_color="black",
                marker_line_width=0.5,
            )
        )
        if show_rank_map and not ranks.empty:
            rank_hover = []
            for code, original_text in zip(codes, popup_text):
                if code in ranks.index:
                    rank_hover.append(
                        f"{original_text}<br>U.S. rank: {ranks[code]} of {len(ranks)}"
                    )
                else:
                    rank_hover.append(f"{original_text}<br>Outside state ranking")

            fig.update_traces(
                z=[int(ranks[code]) if code in ranks.index else None for code in codes],
                zmin=1,
                zmax=max(2, len(ranks)),
                colorscale="Blues",
                reversescale=True,
                showscale=True,
                colorbar=dict(
                    title=dict(text="Rank"),
                    thickness=10,
                    len=0.75,
                    tickvals=sorted(
                        {1, len(ranks), *range(10, len(ranks), 10)}
                    ),
                ),
                hovertext=rank_hover,
                marker_line_color=[
                    "#E66101" if code == selected else "#617184"
                    for code in codes
                ],
                marker_line_width=[
                    2.5 if code == selected else 0.4
                    for code in codes
                ],
            )
        fig.update_geos(scope="usa", projection_type="albers usa")
        fig.update_layout(
            height=290,
            clickmode="event+select",
            margin=dict(l=0, r=0, t=0, b=0),
        )

        st.plotly_chart(
            fig,
            key="energy_map",
            width="stretch",
            selection_mode="points",
            on_select=select_state_from_map,
        )

    selected_values = totals.get(selected, missing)
    with summary_bar:
        state_col, year_col, generation_col, rank_col, months_col = st.columns(
            [1.5, 0.8, 1.4, 1, 1.2]
        )

        state_col.metric("Selected state", names[selected])
        year_col.metric("Year", str(year))
        generation_col.metric("Total generation (TWh)", selected_values["generation_twh"])

        rank_label = (
            f"{ranks[selected]} of {len(ranks)}"
            if selected in ranks.index
            else "—"
        )
        rank_col.metric("U.S. generation rank", rank_label)
        months_col.metric("Months reported", selected_values["months"])

    # Reserved for the team's future charts and summary tables.
    with top_right.container(height=440, border=True):
        show_source_chart(monthly_sources, selected, names[selected], sidebar_year)
    bottom_left, bottom_right = st.columns(2)
    with bottom_left.container(border=True):
        show_state_comparison(selected, names, year, totals, monthly_sources)
    with bottom_right.container(height=440, border=True):
        st.markdown("**Filtered energy data**")
        st.dataframe(
            filtered_data,
            width="stretch",
            height=200,
            hide_index=True,
        )


database_modified = DATABASE.stat().st_mtime_ns
tables = load_tables(DATABASE, database_modified)
table = st.sidebar.selectbox("Select Database Table", tables)

data = load_energy(DATABASE, database_modified, table)
filtered_data, selected_year = apply_filters(data)

# "All" keeps all years in the detail table and defaults the map to 2026.
map_year = 2026 if selected_year == "All" else int(selected_year)

states = load_states(STATE_FILE, STATE_FILE.stat().st_mtime_ns)
totals = get_state_totals(data, map_year)
# This producer category already includes every producer in each state.
# Individual fuel rows give the breakdown without double-counting "Total".
source_rows = data.loc[
    (data["producer_type"] == "Total Electric Power Industry")
    & (data["energy_source"] != "Total")
    & data["generation_mwh"].notna(),
    ["state", "year", "month", "energy_source", "generation_mwh"],
]

monthly_sources = (
    source_rows.groupby(
        ["state", "year", "month", "energy_source"],
        as_index=False,
    )["generation_mwh"]
    .sum()
)

show_dashboard(states, map_year, totals, monthly_sources, filtered_data, selected_year)
