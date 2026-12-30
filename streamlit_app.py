"""Cloud Cost Forecasting Engine: dashboard entry point."""

import streamlit as st

import ui

st.set_page_config(page_title="Cloud Cost Forecasting Engine", page_icon="📈", layout="wide")

page = st.navigation(
    [
        st.Page("views/overview.py", title="Overview", icon=":material/dashboard:", default=True),
        st.Page("views/forecast.py", title="Forecast", icon=":material/trending_up:"),
        st.Page("views/anomalies.py", title="Anomalies", icon=":material/warning:"),
        st.Page("views/budgets.py", title="Budgets", icon=":material/account_balance_wallet:"),
        st.Page("views/savings.py", title="Savings", icon=":material/savings:"),
        st.Page("views/what_if.py", title="What-if", icon=":material/tune:"),
        st.Page("views/data.py", title="Data", icon=":material/database:"),
    ]
)

store, _ = ui.dataset()
first, last = store.date_range()
with st.sidebar:
    if ui.is_demo():
        st.caption("**Synthetic demo data.** The company and its bills are made up. "
                   "Load your own export on the Data page.")
    else:
        st.caption(f"Your file: **{st.session_state.upload['name']}**")
    st.caption(f"Billed {first:%d %b %Y} to {last:%d %b %Y}")

page.run()
