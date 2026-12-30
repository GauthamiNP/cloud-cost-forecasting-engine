import streamlit as st

import ui

store, data_id = ui.dataset()
st.title("Ways to cut the bill")
ideas = ui.savings(store, data_id)
if ideas.empty:
    st.info("No savings ideas for this data. The rules need usage types and, for some ideas, "
            "pricing terms and environment tags.")
    st.stop()

last = store.date_range()[1]
monthly = store.daily().tail(30).sum()
total = ideas["monthly_saving"].sum()
a, b = st.columns(2)
a.metric("Possible saving per month", ui.metric_money(total), border=True)
b.metric("Share of the last 30 days", f"{total / monthly:.0%}" if monthly > 0 else "n/a",
         border=True)
st.caption(f"Estimates from the 30 days to {last:%d %B %Y}. Each idea states what it assumes, "
           "so check those numbers against your own usage first.")

for r in ideas.itertuples():
    with st.container(border=True):
        text, value = st.columns([4, 1])
        text.markdown(f"**{r.title}**  \n{r.service} · {r.effort} effort")
        text.caption(r.why.replace("$", "\\$"))
        value.metric("Per month", ui.metric_money(r.monthly_saving))
