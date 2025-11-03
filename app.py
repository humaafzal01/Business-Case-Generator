import os, yaml, io
import streamlit as st
from dotenv import load_dotenv
from src.llm import chat
from src.financials import compute_set
from src.rag import PolicyIndex
from src.prompts import assemble_prompt
from src.pdf_export import export_pdf

load_dotenv()

st.set_page_config(page_title="LLM Business Case (MVP)", layout="wide")
st.title("📄 LLM-Powered Business Case Generator — MVP (Streamlit)")

# --- Sidebar: templates & policies ---
@st.cache_resource
def load_templates():
    tdir = "templates"
    out = {}
    for f in os.listdir(tdir):
        if f.endswith(".yaml"):
            with open(os.path.join(tdir,f),"r",encoding="utf-8") as fh:
                y = yaml.safe_load(fh)
                out[y["id"]] = y
    return out

@st.cache_resource
def load_policies():
    return PolicyIndex("policies")

templates = load_templates()
policy_index = load_policies()

template_id = st.sidebar.selectbox("Template", options=list(templates.keys()), format_func=lambda k: templates[k]["name"])
st.sidebar.info("Put .txt policy files into ./policies to include them in RAG.")

# --- Intake form ---
with st.form("intake"):
    st.subheader("Intake")
    title = st.text_input("Case Title", value="AI-Assisted Invoice Automation")
    problem = st.text_area("Problem Statement", height=120, value="Manual invoice processing leads to long cycle times, higher errors, and delayed payments.")
    objectives_text = st.text_area("Objectives (one per line)", height=100, value="Reduce cycle time by 40%\nCut processing cost per invoice by 30%\nImprove on-time payment rate to 95%")
    assumptions = {}
    colA, colB, colC = st.columns(3)
    with colA:
        capex = st.number_input("CapEx (USD)", min_value=0.0, value=300000.0, step=10000.0)
        opex = st.number_input("Opex / year (USD)", min_value=0.0, value=120000.0, step=5000.0)
    with colB:
        benefits = st.number_input("Benefits / year (USD)", min_value=0.0, value=400000.0, step=10000.0)
        years = st.number_input("Horizon (years)", min_value=1, max_value=10, value=5)
    with colC:
        dr = st.number_input("Discount rate (%)", min_value=0.0, max_value=50.0, value=10.0)
        query = st.text_input("Policy search query", value="data retention payment vendor risk")

    # scenario sliders (simple multipliers)
    st.markdown("### Scenario Multipliers")
    c1, c2, c3 = st.columns(3)
    with c1:
        cons_b_mult = st.slider("Conservative benefits ×", 0.2, 1.0, 0.7)
        cons_o_mult = st.slider("Conservative opex ×", 1.0, 2.0, 1.2)
    with c2:
        base_b_mult = st.slider("Base benefits ×", 0.5, 1.5, 1.0)
        base_o_mult = st.slider("Base opex ×", 0.8, 1.5, 1.0)
    with c3:
        aggr_b_mult = st.slider("Aggressive benefits ×", 1.0, 2.0, 1.3)
        aggr_o_mult = st.slider("Aggressive opex ×", 0.6, 1.2, 0.9)

    submitted = st.form_submit_button("Generate Draft")

if submitted:
    # Prepare scenarios
    scenarios = {
        "base": {
            "capex_usd": capex,
            "opex_annual_usd": opex*base_o_mult,
            "benefits_annual_usd": benefits*base_b_mult,
            "discount_rate_pct": dr,
            "horizon_years": years
        },
        "conservative": {
            "capex_usd": capex,
            "opex_annual_usd": opex*cons_o_mult,
            "benefits_annual_usd": benefits*cons_b_mult,
            "discount_rate_pct": dr,
            "horizon_years": years
        },
        "aggressive": {
            "capex_usd": capex,
            "opex_annual_usd": opex*aggr_o_mult,
            "benefits_annual_usd": benefits*aggr_b_mult,
            "discount_rate_pct": dr,
            "horizon_years": years
        }
    }
    fin = compute_set(scenarios)

    # Policy search
    hits = policy_index.search(query, k=3)

    # Objectives list
    objectives = [x.strip() for x in objectives_text.split("\n") if x.strip()]

    # LLM
    messages = assemble_prompt(
        template_name=templates[template_id]["name"],
        title=title,
        problem=problem,
        objectives=objectives,
        assumptions={"note": "Default assumptions for MVP"},
        fin=fin,
        policy_snips=hits
    )
    draft_md = chat(messages)

    # Split into section blocks (simple heuristic)
    sections = {}
    current = "Executive Summary"
    sections[current] = ""
    for line in draft_md.splitlines():
        if line.strip().startswith("#"):
            # ignore markdown headers; continue
            continue
        if line.strip().lower().startswith(("executive summary", "objectives", "options considered", "financial narrative", "risks & mitigations", "recommendation", "recommendation & next steps")):
            current = line.split(":")[0].strip().replace("*","")
            sections[current] = ""
        else:
            sections[current] = sections.get(current, "") + line + "\n"

    st.session_state["sections"] = sections
    st.session_state["financials"] = fin
    st.session_state["policy_hits"] = hits
    st.session_state["title"] = title

# --- Output / Edit ---
if "sections" in st.session_state:
    st.success("Draft generated. You can edit sections below before exporting.")
    cols = st.columns(2)
    left = ["Executive Summary","Objectives","Options Considered"]
    right = ["Financial Narrative","Risks & Mitigations","Recommendation & Next Steps"]
    edited = {}

    with cols[0]:
        for k in left:
            edited[k] = st.text_area(k, value=st.session_state["sections"].get(k,""), height=220)
    with cols[1]:
        for k in right:
            edited[k] = st.text_area(k, value=st.session_state["sections"].get(k,""), height=220)

    if st.button("Save Edits"):
        st.session_state["sections"] = edited
        st.toast("Sections updated.", icon="✅")

    # Financial summary preview
    st.markdown("### Financial Summary")
    fs = st.session_state["financials"]
    st.write({
        "Base": fs["base"],
        "Conservative": fs["conservative"],
        "Aggressive": fs["aggressive"]
    })

    # Policy hits
    with st.expander("Policy references (top matches)"):
        for i, p in enumerate(st.session_state["policy_hits"], 1):
            st.markdown(f"**{i}. {p['path']}** — score: {p['score']:.3f}")
            st.code(p["text"][:800]+"...")

    # Export PDF
    if st.button("Export PDF"):
        path = f"{st.session_state['title'].replace(' ','_')}.pdf"
        export_pdf(
            path=path,
            title=st.session_state["title"],
            sections=st.session_state["sections"],
            financials=st.session_state["financials"],
            policy_hits=st.session_state["policy_hits"]
        )
        with open(path, "rb") as f:
            st.download_button("Download PDF", data=f.read(), file_name=path, mime="application/pdf")
