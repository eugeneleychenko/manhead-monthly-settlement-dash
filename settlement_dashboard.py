#!/usr/bin/env python3
"""
Manhead Monthly Settlement Dashboard

Streamlit app that pulls settlement data from the AtVenu API and displays
a cross-artist financial summary for monthly accounting close.

Usage:
  streamlit run settlement_dashboard.py
"""

import os
import calendar
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Dict, List, Optional, Tuple

try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass

import streamlit as st
import pandas as pd
from gql import Client, gql
from gql.transport.requests import RequestsHTTPTransport

# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------

def _get_secret(key: str, default: str = "") -> str:
    """Read from Streamlit Cloud secrets first, then fall back to env vars."""
    try:
        return st.secrets[key]
    except (KeyError, FileNotFoundError):
        return os.environ.get(key, default)

API_ENDPOINT = _get_secret("ATVENU_GRAPHQL_ENDPOINT", "https://api.atvenu.com")
API_TOKEN = _get_secret("ATVENU_API_TOKEN")

ACCOUNTS_PAGE_SIZE = 20
SHOWS_PAGE_SIZE = 200
TOURS_PAGE_SIZE = 10

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def parse_decimal(val) -> float:
    """Convert AtVenu scientific-notation Decimal strings to float."""
    if val is None:
        return 0.0
    try:
        return float(Decimal(str(val)))
    except (InvalidOperation, ValueError):
        return 0.0


def month_date_range(year: int, month: int) -> Tuple[str, str]:
    """Return (start, end) ISO date strings for a given month."""
    last_day = calendar.monthrange(year, month)[1]
    return f"{year}-{month:02d}-01", f"{year}-{month:02d}-{last_day:02d}"


# ---------------------------------------------------------------------------
# GraphQL
# ---------------------------------------------------------------------------


@st.cache_resource
def get_client() -> Client:
    transport = RequestsHTTPTransport(
        url=API_ENDPOINT,
        headers={"x-api-key": API_TOKEN},
        retries=3,
        timeout=60,
    )
    return Client(transport=transport, fetch_schema_from_transport=True)


SETTLEMENT_QUERY = gql("""
query getSettlements(
  $firstAccounts: Int!,
  $afterAccounts: String,
  $firstTours: Int!,
  $firstShows: Int!,
  $dateRange: DateRange!
) {
  organization {
    name
    accounts(first: $firstAccounts, after: $afterAccounts) {
      pageInfo { endCursor hasNextPage }
      nodes {
        name
        uuid
        tours(first: $firstTours) {
          nodes {
            uuid
            name
            reportCurrencyFormat { code }
            shows(first: $firstShows, showsOverlap: $dateRange) {
              pageInfo { endCursor hasNextPage }
              nodes {
                uuid
                showDate
                showEndDate
                attendance
                capacity
                currencyFormat { code }
                location {
                  name
                  city
                  country
                  stateProvince
                }
                settlements {
                  uuid
                  name
                  exchangeRate
                  apparelVenueCutPercent
                  musicVenueCutPercent
                  otherVenueCutPercent
                  settlementOutput {
                    total {
                      grossSalesAmount
                      reducedGrossSalesAmount
                      adjustedGrossSalesAmount
                      taxOnSalesAmount
                      taxOneOnSalesAmount
                      taxTwoOnSalesAmount
                      venueCutAmount
                      venueCutTaxAmount
                      artistCutAmount
                      artistDueAmount
                      artistOwedAmount
                      venueDueAmount
                      venueOwedAmount
                      artistTaxRetainedAmount
                      venueTaxRetainedAmount
                      paymentFeesAmount
                      paymentReceiptsAmount
                      vendFeeAmount
                      artistExpenseAmount
                      venueExpenseAmount
                      totalOffBottomAmount
                    }
                    apparel { summary { grossSalesAmount taxOnSalesAmount venueCutAmount artistCutAmount adjustedGrossSalesAmount } }
                    music   { summary { grossSalesAmount taxOnSalesAmount venueCutAmount artistCutAmount adjustedGrossSalesAmount } }
                    other   { summary { grossSalesAmount taxOnSalesAmount venueCutAmount artistCutAmount adjustedGrossSalesAmount } }
                    merch   {           grossSalesAmount taxOnSalesAmount venueCutAmount artistCutAmount adjustedGrossSalesAmount   }
                  }
                }
              }
            }
          }
        }
      }
    }
  }
}
""")


# ---------------------------------------------------------------------------
# Data fetching
# ---------------------------------------------------------------------------


def fetch_all_settlements(client: Client, start: str, end: str) -> List[Dict]:
    """Page through all accounts and collect settlement rows."""
    rows: List[Dict] = []
    cursor: Optional[str] = None
    has_next = True

    while has_next:
        result = client.execute(
            SETTLEMENT_QUERY,
            variable_values={
                "firstAccounts": ACCOUNTS_PAGE_SIZE,
                "afterAccounts": cursor,
                "firstTours": TOURS_PAGE_SIZE,
                "firstShows": SHOWS_PAGE_SIZE,
                "dateRange": {"start": start, "end": end},
            },
        )

        page_info = result["organization"]["accounts"]["pageInfo"]
        has_next = page_info["hasNextPage"]
        cursor = page_info["endCursor"]

        for account in result["organization"]["accounts"]["nodes"]:
            artist = account["name"]
            for tour in account["tours"]["nodes"]:
                tour_currency = tour.get("reportCurrencyFormat", {}).get("code", "USD")
                for show in tour["shows"]["nodes"]:
                    show_currency = show.get("currencyFormat", {}).get("code", "USD")
                    location = show.get("location") or {}
                    country = location.get("country", "Unknown") or "Unknown"

                    for settlement in show.get("settlements", []):
                        so = settlement.get("settlementOutput")
                        if so is None:
                            continue

                        totals = so.get("total", {})
                        exchange_rate = parse_decimal(settlement.get("exchangeRate"))
                        if exchange_rate == 0:
                            exchange_rate = 1.0

                        to_usd = 1.0 / exchange_rate if tour_currency == "USD" else 1.0

                        row = {
                            "Artist": artist,
                            "Tour": tour.get("name", ""),
                            "Show Date": show["showDate"],
                            "Venue": location.get("name", ""),
                            "City": location.get("city", ""),
                            "State": location.get("stateProvince", ""),
                            "Country": country,
                            "Show Currency": show_currency,
                            "Attendance": show.get("attendance") or 0,
                            "Capacity": show.get("capacity") or 0,
                            "Gross Sales": parse_decimal(totals.get("grossSalesAmount")),
                            "Reduced Gross": parse_decimal(totals.get("reducedGrossSalesAmount")),
                            "Adjusted Gross": parse_decimal(totals.get("adjustedGrossSalesAmount")),
                            "Sales Tax": parse_decimal(totals.get("taxOnSalesAmount")),
                            "Tax 1": parse_decimal(totals.get("taxOneOnSalesAmount")),
                            "Tax 2": parse_decimal(totals.get("taxTwoOnSalesAmount")),
                            "Venue Cut": parse_decimal(totals.get("venueCutAmount")),
                            "Venue Cut Tax": parse_decimal(totals.get("venueCutTaxAmount")),
                            "Artist Cut": parse_decimal(totals.get("artistCutAmount")),
                            "Artist Due": parse_decimal(totals.get("artistDueAmount")),
                            "Artist Owed": parse_decimal(totals.get("artistOwedAmount")),
                            "Venue Due": parse_decimal(totals.get("venueDueAmount")),
                            "Venue Owed": parse_decimal(totals.get("venueOwedAmount")),
                            "Artist Tax Retained": parse_decimal(totals.get("artistTaxRetainedAmount")),
                            "Venue Tax Retained": parse_decimal(totals.get("venueTaxRetainedAmount")),
                            "Payment Fees": parse_decimal(totals.get("paymentFeesAmount")),
                            "Payment Receipts": parse_decimal(totals.get("paymentReceiptsAmount")),
                            "Vend Fee": parse_decimal(totals.get("vendFeeAmount")),
                            "Artist Expenses": parse_decimal(totals.get("artistExpenseAmount")),
                            "Venue Expenses": parse_decimal(totals.get("venueExpenseAmount")),
                            "Off The Bottom": parse_decimal(totals.get("totalOffBottomAmount")),
                            "Apparel Gross": parse_decimal((so.get("apparel", {}).get("summary") or {}).get("grossSalesAmount")),
                            "Music Gross": parse_decimal((so.get("music", {}).get("summary") or {}).get("grossSalesAmount")),
                            "Other Gross": parse_decimal((so.get("other", {}).get("summary") or {}).get("grossSalesAmount")),
                            "Exchange Rate": exchange_rate,
                            "USD Conversion": to_usd,
                        }

                        per_head = row["Gross Sales"] / row["Attendance"] if row["Attendance"] else 0
                        row["Per Head"] = round(per_head, 2)

                        rows.append(row)

    return rows


# ---------------------------------------------------------------------------
# UI
# ---------------------------------------------------------------------------

MONEY_COLS = [
    "Gross Sales", "Reduced Gross", "Adjusted Gross",
    "Sales Tax", "Tax 1", "Tax 2",
    "Venue Cut", "Venue Cut Tax",
    "Artist Cut", "Artist Due", "Artist Owed",
    "Venue Due", "Venue Owed",
    "Artist Tax Retained", "Venue Tax Retained",
    "Payment Fees", "Payment Receipts", "Vend Fee",
    "Artist Expenses", "Venue Expenses", "Off The Bottom",
    "Apparel Gross", "Music Gross", "Other Gross",
    "Per Head",
]

SUMMARY_ROWS = [
    "# Shows",
    "Attendance",
    "Gross Sales",
    "Sales Tax",
    "Adjusted Gross",
    "Venue Cut",
    "Artist Cut",
    "Artist Due",
    "Venue Due",
    "Payment Fees",
    "Vend Fee",
    "Per Head",
]


def fmt_usd(val: float) -> str:
    if val == 0:
        return "$0.00"
    return f"${val:,.2f}"


def build_summary_table(df: pd.DataFrame) -> pd.DataFrame:
    """
    Build the cross-artist summary: artists as columns, financial rows.
    """
    artists = sorted(df["Artist"].unique())
    data: Dict[str, List] = {"Metric": SUMMARY_ROWS}

    for artist in artists:
        adf = df[df["Artist"] == artist]
        col = []
        col.append(len(adf))                                       # Shows
        col.append(int(adf["Attendance"].sum()))                    # Attendance
        col.append(fmt_usd(adf["Gross Sales"].sum()))               # Gross Sales
        col.append(fmt_usd(adf["Sales Tax"].sum()))                 # Sales Tax
        col.append(fmt_usd(adf["Adjusted Gross"].sum()))            # Adjusted Gross
        col.append(fmt_usd(adf["Venue Cut"].sum()))                 # Venue Cut
        col.append(fmt_usd(adf["Artist Cut"].sum()))                # Artist Cut
        col.append(fmt_usd(adf["Artist Due"].sum()))                # Artist Due
        col.append(fmt_usd(adf["Venue Due"].sum()))                 # Venue Due
        col.append(fmt_usd(adf["Payment Fees"].sum()))              # Payment Fees
        col.append(fmt_usd(adf["Vend Fee"].sum()))                  # Vend Fee
        gross = adf["Gross Sales"].sum()
        att = adf["Attendance"].sum()
        col.append(fmt_usd(gross / att) if att else "$0.00")        # Per Head
        data[artist] = col

    total_col = []
    total_col.append(len(df))
    total_col.append(int(df["Attendance"].sum()))
    total_col.append(fmt_usd(df["Gross Sales"].sum()))
    total_col.append(fmt_usd(df["Sales Tax"].sum()))
    total_col.append(fmt_usd(df["Adjusted Gross"].sum()))
    total_col.append(fmt_usd(df["Venue Cut"].sum()))
    total_col.append(fmt_usd(df["Artist Cut"].sum()))
    total_col.append(fmt_usd(df["Artist Due"].sum()))
    total_col.append(fmt_usd(df["Venue Due"].sum()))
    total_col.append(fmt_usd(df["Payment Fees"].sum()))
    total_col.append(fmt_usd(df["Vend Fee"].sum()))
    gross = df["Gross Sales"].sum()
    att = df["Attendance"].sum()
    total_col.append(fmt_usd(gross / att) if att else "$0.00")
    data["TOTAL"] = total_col

    summary = pd.DataFrame(data)
    summary = summary.set_index("Metric")
    return summary


def main():
    st.set_page_config(
        page_title="Manhead Monthly Settlements",
        page_icon="📊",
        layout="wide",
    )

    st.title("Manhead Monthly Settlement Dashboard")
    st.caption("Cross-artist financial summary for monthly accounting close")

    if not API_TOKEN:
        st.error(
            "**No API token found.** Set the `ATVENU_API_TOKEN` environment variable "
            "or add it to a `.env` file in this directory."
        )
        st.code("echo 'ATVENU_API_TOKEN=live_xxxxx' > .env", language="bash")
        st.stop()

    # ---- Sidebar filters ----
    with st.sidebar:
        st.header("Filters")

        today = date.today()
        col1, col2 = st.columns(2)
        with col1:
            year = st.selectbox("Year", list(range(today.year, 2018, -1)), index=0)
        with col2:
            month = st.selectbox(
                "Month",
                list(range(1, 13)),
                index=max(0, today.month - 2),
                format_func=lambda m: calendar.month_name[m],
            )

        fetch_btn = st.button("Fetch Data", type="primary", use_container_width=True)

        st.divider()
        st.markdown("**Country Filter**")
        st.caption("Default: all countries. Select specific countries to filter.")

    # ---- Fetch ----
    if fetch_btn:
        start, end = month_date_range(year, month)
        client = get_client()

        with st.spinner(f"Pulling settlements for {calendar.month_name[month]} {year}..."):
            rows = fetch_all_settlements(client, start, end)

        if rows:
            st.session_state["raw_data"] = pd.DataFrame(rows)
            st.session_state["period_label"] = f"{calendar.month_name[month]} {year}"
        else:
            st.warning("No settlement data found for this period.")
            st.session_state.pop("raw_data", None)

    if "raw_data" not in st.session_state:
        st.info("Select a month and click **Fetch Data** to load settlement data from AtVenu.")
        return

    df_all: pd.DataFrame = st.session_state["raw_data"].copy()
    period = st.session_state["period_label"]

    # ---- Country filter (sidebar, after data loaded) ----
    countries = sorted(df_all["Country"].unique())

    with st.sidebar:
        selected_countries = st.multiselect(
            "Select Countries",
            options=countries,
            default=[],
            placeholder="All Countries",
        )

    if selected_countries:
        df = df_all[df_all["Country"].isin(selected_countries)].copy()
        country_label = ", ".join(selected_countries)
    else:
        df = df_all.copy()
        country_label = "All Countries"

    if df.empty:
        st.warning("No data for the selected country filter.")
        return

    # ---- Header metrics ----
    st.subheader(f"{period}  |  {country_label}")

    m1, m2, m3, m4, m5 = st.columns(5)
    m1.metric("Artists", df["Artist"].nunique())
    m2.metric("Shows", len(df))
    m3.metric("Gross Sales", fmt_usd(df["Gross Sales"].sum()))
    m4.metric("Venue Cuts", fmt_usd(df["Venue Cut"].sum()))
    att = df["Attendance"].sum()
    m5.metric("Avg $/Head", fmt_usd(df["Gross Sales"].sum() / att) if att else "$0.00")

    # ---- Summary pivot ----
    st.divider()
    st.subheader("Artist Summary")

    summary = build_summary_table(df)
    st.dataframe(summary, use_container_width=True, height=460)

    # ---- Largest costs ----
    st.divider()
    st.subheader("Largest Costs by Artist")

    cost_df = (
        df.groupby("Artist")
        .agg(
            Gross=("Gross Sales", "sum"),
            Tax=("Sales Tax", "sum"),
            Venue_Cut=("Venue Cut", "sum"),
            Payment_Fees=("Payment Fees", "sum"),
            Vend_Fee=("Vend Fee", "sum"),
            Artist_Expenses=("Artist Expenses", "sum"),
            Venue_Expenses=("Venue Expenses", "sum"),
        )
        .sort_values("Gross", ascending=False)
    )
    cost_df.columns = [c.replace("_", " ") for c in cost_df.columns]

    for c in cost_df.columns:
        cost_df[c] = cost_df[c].apply(fmt_usd)

    st.dataframe(cost_df, use_container_width=True)

    # ---- Bar chart ----
    st.divider()
    st.subheader("Gross Sales by Artist")

    chart_df = (
        df.groupby("Artist")["Gross Sales"]
        .sum()
        .sort_values(ascending=True)
        .reset_index()
    )
    st.bar_chart(chart_df, x="Artist", y="Gross Sales", horizontal=True)

    # ---- Show-level detail ----
    st.divider()
    with st.expander("Show-Level Detail", expanded=False):
        detail_cols = [
            "Artist", "Show Date", "Venue", "City", "State", "Country",
            "Attendance", "Gross Sales", "Sales Tax", "Adjusted Gross",
            "Venue Cut", "Artist Cut", "Artist Due", "Venue Due",
            "Payment Fees", "Vend Fee", "Per Head", "Show Currency",
        ]
        detail = df[detail_cols].sort_values(["Artist", "Show Date"])
        st.dataframe(detail, use_container_width=True, height=500)

    # ---- CSV download ----
    st.divider()
    col_a, col_b = st.columns(2)
    with col_a:
        csv_summary = summary.to_csv()
        st.download_button(
            "Download Summary CSV",
            csv_summary,
            file_name=f"manhead_settlement_summary_{period.replace(' ', '_')}.csv",
            mime="text/csv",
        )
    with col_b:
        csv_detail = df.to_csv(index=False)
        st.download_button(
            "Download Detail CSV",
            csv_detail,
            file_name=f"manhead_settlement_detail_{period.replace(' ', '_')}.csv",
            mime="text/csv",
        )


if __name__ == "__main__":
    main()
