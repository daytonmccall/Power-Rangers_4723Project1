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

    geography = st.selectbox(
        "Geography",
        ["United States", "Selected state"],
        key="source_chart_geography",
    )

    view = "All years" if sidebar_year == "All" else "Selected year"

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
def show_generation_type_ranking(selected, names, year, monthly_sources):
    rows = monthly_sources.loc[
        (monthly_sources["state"] == selected)
        & (monthly_sources["year"] == year)
    ]

    if rows.empty:
        st.info("No source data for this state and year.")
        return

    values = rows.groupby("energy_source")["generation_mwh"].sum().sort_values()
    labels = [SOURCE_LABELS.get(source, source) for source in values.index]
    twh = values / 1_000_000

    fig = go.Figure(
        go.Bar(
            x=twh,
            y=labels,
            orientation="h",
            marker_color=[SOURCE_COLORS.get(s, "#666666") for s in values.index],
            text=[f"{value:,.2f}" for value in twh],
            textposition="auto",
            hovertemplate="%{y}<br>%{x:,.3f} TWh<extra></extra>",
        )
    )
    fig.update_layout(
        height=max(230, 25 * len(values) + 65),
        title=dict(text=f"{names[selected]} · {year}", font=dict(size=14)),
        margin=dict(l=5, r=10, t=30, b=5),
        xaxis_title="Generation (TWh)",
        yaxis=dict(automargin=True),
    )
    st.plotly_chart(fig, width="stretch", key="generation_type_ranking")


def show_generation_change(selected, names, year, monthly_sources, data):
    st.markdown("**Change in generation by source**")
    available_years = sorted(
        monthly_sources.loc[
            monthly_sources["state"] == selected, "year"
        ].dropna().astype(int).unique().tolist(),
        reverse=True,
    )

    if len(available_years) < 2:
        st.info("Two years of data are needed to compare generation.")
        return

    # Start with the sidebar year. When the sidebar shows All,
    # the dashboard passes its existing default year of 2026.
    sidebar_default = int(year)
    default_index = (
        available_years.index(sidebar_default)
        if sidebar_default in available_years
        else 0
    )

    year_col, baseline_col = st.columns(2)

    year = year_col.selectbox(
        "Generation year",
        available_years,
        index=default_index,
        key=f"change_year_{selected}_{sidebar_default}",
    )

    baseline_options = [value for value in available_years if value != year]
    baseline_default = next(
        (value for value in baseline_options if value < year),
        baseline_options[0],
    )

    baseline_year = baseline_col.selectbox(
        "Compare against",
        baseline_options,
        index=baseline_options.index(baseline_default),
        key=f"change_baseline_{selected}_{sidebar_default}_{year}",
    )
    # Use statewide total rows to identify months reported in both years.
    reported = data.loc[
        (data["state"] == selected)
        & (data["producer_type"] == "Total Electric Power Industry")
        & (data["energy_source"] == "Total")
        & data["generation_mwh"].notna()
        & data["year"].isin([year - 1, year]),
        ["year", "month"],
    ]
    current_months = set(reported.loc[reported["year"] == year, "month"])
    prior_months = set(reported.loc[reported["year"] == year - 1, "month"])
    months = sorted(current_months & prior_months)

    if not months:
        st.info(f"No matching reporting months for {year - 1} and {year}.")
        return

    rows = monthly_sources.loc[
        (monthly_sources["state"] == selected)
        & monthly_sources["year"].isin([year - 1, year])
        & monthly_sources["month"].isin(months)
    ]

    if rows.empty:
        st.info("No generation-source breakdown for this comparison.")
        return

    by_year = rows.pivot_table(
        index="energy_source",
        columns="year",
        values="generation_mwh",
        aggfunc="sum",
    ).reindex(columns=[year - 1, year])

    # Only compare sources with reported values in both periods.
    comparable = by_year.dropna()
    if comparable.empty:
        st.info("No sources have reported values in both periods.")
        return

    # Percentage change is meaningful when the baseline generation is positive.
    valid = comparable.loc[comparable[baseline_year] > 0]
    excluded = comparable.index[comparable[baseline_year] <= 0].tolist()

    if excluded:
        excluded_names = [SOURCE_LABELS.get(source, source) for source in excluded]
        st.caption(
            "Zero or negative baseline generation; percentage omitted for "
            + ", ".join(excluded_names)
            + "."
        )

    if valid.empty:
        st.info("No sources have a positive baseline for this comparison.")
        return

    change = (
        100 * (valid[year] - valid[baseline_year]) / valid[baseline_year]
    ).sort_values()
    labels = [SOURCE_LABELS.get(source, source) for source in change.index]
    
    fig = go.Figure(
        go.Bar(
            x=change,
            y=labels,
            orientation="h",
            marker_color=["#B35806" if value < 0 else "#2166AC" for value in change],
            text=[f"{value:+,.1f}%" for value in change],
            textposition="auto",
            hovertemplate="%{y}<br>Change: %{x:+,.1f}%<extra></extra>",
        )
    )
    fig.add_vline(x=0, line_width=1, line_color="#666666")
    fig.update_layout(
        height=max(230, 25 * len(change) + 55),
        margin=dict(l=5, r=10, t=5, b=5),
        xaxis_title=f"Change from {baseline_year} (%)",
        xaxis_ticksuffix="%",
    )
    st.plotly_chart(fig, width="stretch", key="generation_change")

    if len(comparable) < len(by_year):
        st.caption("Sources reported in only one period are excluded.")
@st.fragment
def show_dashboard(states, year, totals, monthly_sources, filtered_data, sidebar_year):
    states = states.sort_values("NAME")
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

        state_col, color_col = st.columns(2)

        selected = state_col.selectbox(
            "Select a state",
            codes,
            format_func=names.get,
            key="highlighted_state",
        )

        year_sources = monthly_sources.loc[monthly_sources["year"] == year]
        available_sources = sorted(year_sources["energy_source"].unique())

        color_by = color_col.selectbox(
            "Color map by",
            ["No ranking", "Total generation", *available_sources],
            format_func=lambda item: SOURCE_LABELS.get(item, item),
            key="map_color_by",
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
        if color_by != "No ranking":
            if color_by == "Total generation":
                map_ranks = ranks
                map_values = state_generation
            else:
                source_rows = year_sources.loc[
                    (year_sources["energy_source"] == color_by)
                    & year_sources["state"].isin(codes)
                    & (year_sources["state"] != "DC")
                ]
                map_values = source_rows.groupby("state")["generation_mwh"].sum()
                map_ranks = map_values.rank(ascending=False, method="min").astype(int)

            rank_hover = []
            for code in codes:
                if code in map_ranks.index:
                    rank_hover.append(
                        f"<b>{names[code]}</b><br>"
                        f"{color_by} · {year}<br>"
                        f"{map_values[code] / 1_000_000:,.2f} TWh<br>"
                        f"Rank: {map_ranks[code]} of {len(map_ranks)} reporting states"
                    )
                else:
                    rank_hover.append(f"<b>{names[code]}</b><br>No state rank")

            max_rank = max(2, len(map_ranks))
            fig.update_traces(
                z=[int(map_ranks[c]) if c in map_ranks.index else None for c in codes],
                zmin=1,
                zmax=max_rank,
                colorscale="Blues",
                reversescale=True,
                showscale=not map_ranks.empty,
                colorbar=dict(title=dict(text="Rank"), thickness=10, len=0.75),
                hovertext=rank_hover,
                marker_line_color=[
                    "#E66101" if c == selected else "#617184" for c in codes
                ],
                marker_line_width=[2.5 if c == selected else 0.4 for c in codes],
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
        rank_by = st.radio(
            "Rank by",
            ["States", "Generation type"],
            horizontal=True,
            key="bottom_left_rank_by",
        )

        if rank_by == "States":
            show_state_comparison(selected, names, year, totals, monthly_sources)
        else:
            st.markdown("**Generation sources ranked by output**")
            show_generation_type_ranking(selected, names, year, monthly_sources)

    with bottom_right.container(border=True):
        show_generation_change(selected, names, year, monthly_sources, data)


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
with st.container(border=True):
    st.markdown("**Filtered energy data**")
    st.dataframe(
        filtered_data,
        width="stretch",
        height=320,
        hide_index=True,
    )
