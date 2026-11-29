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
        totals[code] = {
            "generation": f"{group['generation_mwh'].sum():,.0f} MWh",
            "months": month_coverage(months),
        }

    return totals


# A map click or state-dropdown change reruns just this section.
@st.fragment
def show_dashboard(states, year, totals):
    codes = states["STUSPS"].tolist()
    names = dict(zip(codes, states["NAME"]))
    missing = {"generation": "No data", "months": "No data"}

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
        st.subheader("State generation")

        selected = st.selectbox(
            "Select a state",
            codes,
            key="highlighted_state",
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
        state_col, year_col, generation_col, months_col = st.columns([2, 1, 2, 1])
        state_col.metric("Selected state", names[selected])
        year_col.metric("Year", str(year))
        generation_col.metric("Total generation", selected_values["generation"])
        months_col.metric("Months reported", selected_values["months"])

    # Reserved for the team's future charts and summary tables.
    top_right.container(height=440, border=True)
    bottom_left, bottom_right = st.columns(2)
    bottom_left.container(height=260, border=True)
    bottom_right.container(height=260, border=True)


database_modified = DATABASE.stat().st_mtime_ns
tables = load_tables(DATABASE, database_modified)
table = st.sidebar.selectbox("Select Database Table", tables)

data = load_energy(DATABASE, database_modified, table)
filtered_data, selected_year = apply_filters(data)

# "All" keeps all years in the detail table and defaults the map to 2026.
map_year = 2026 if selected_year == "All" else int(selected_year)

states = load_states(STATE_FILE, STATE_FILE.stat().st_mtime_ns)
totals = get_state_totals(data, map_year)
show_dashboard(states, map_year, totals)

if st.checkbox("Show filtered energy data"):
    st.dataframe(filtered_data, width="stretch")
