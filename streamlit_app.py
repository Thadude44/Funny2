
import streamlit as st
import requests, json
from datetime import datetime

st.set_page_config(page_title="ULTRA-SAFE GPT-GATED Scanner", layout="wide")

# ------------ helpers (no pandas) ------------
def td_fetch(symbol, interval, outputsize, api_key, timeout=10):
    try:
        url = "https://api.twelvedata.com/time_series"
        params = {"symbol": symbol, "interval": interval, "outputsize": outputsize, "apikey": api_key}
        r = requests.get(url, params=params, timeout=timeout)
        r.raise_for_status()
        data = r.json()
        if "values" not in data:
            return None, f"No 'values' in response: {data}"
        # normalize numeric fields to float
        out = []
        for d in data["values"]:
            try:
                out.append({
                    "datetime": d.get("datetime"),
                    "open": float(d.get("open", 0)),
                    "high": float(d.get("high", 0)),
                    "low": float(d.get("low", 0)),
                    "close": float(d.get("close", 0)),
                })
            except Exception:
                continue
        out = list(reversed(out))  # ensure old->new
        return out, None
    except Exception as e:
        return None, str(e)

def gpt_call(payload, api_key, timeout=20, model="gpt-4o-mini"):
    try:
        headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}
        system = ("You are an intraday FX setup auditor. "
                  "You receive compact OHLC arrays (old→new) for M15 and H1 plus a direction hint. "
                  "Return ONLY JSON: {\"approved\":bool,\"p_rr1\":float,\"p_rr2\":float,"
                  "\"direction\":\"LONG|SHORT\",\"entry\":float,\"sl\":float,\"tp1\":float,\"reason\":string}.")
        resp = requests.post("https://api.openai.com/v1/chat/completions",
                             headers=headers,
                             json={"model": model,
                                   "temperature": 0.0,
                                   "response_format":{"type":"json_object"},
                                   "messages":[
                                       {"role":"system","content":system},
                                       {"role":"user","content": json.dumps(payload, separators=(',',':'))}
                                   ]},
                             timeout=timeout)
        resp.raise_for_status()
        content = resp.json()["choices"][0]["message"]["content"]
        return json.loads(content), None
    except Exception as e:
        return None, str(e)

def telegram_send(token, chat_id, text):
    if not (token and chat_id): return None
    try:
        r = requests.post(f"https://api.telegram.org/bot{token}/sendMessage",
                          json={"chat_id": chat_id, "text": text}, timeout=10)
        return r.status_code
    except Exception:
        return None

def tail(lst, n): return lst[-n:] if len(lst) > n else lst

# ------------ sidebar ------------
st.sidebar.header("🔧 Keys & Settings")
TD_KEY   = st.sidebar.text_input("Twelve Data API Key", value=st.secrets.get("TWELVEDATA_API_KEY",""), type="password")
OA_KEY   = st.sidebar.text_input("OpenAI API Key (optional)", value=st.secrets.get("OPENAI_API_KEY",""), type="password")
TG_TOKEN = st.sidebar.text_input("Telegram Bot Token (optional)", value=st.secrets.get("TELEGRAM_BOT_TOKEN",""), type="password")
TG_CHAT  = st.sidebar.text_input("Telegram Chat ID (optional)", value=st.secrets.get("TELEGRAM_CHAT_ID",""))

symbols_default = "EUR/USD, GBP/USD"
symbols_text = st.sidebar.text_area("Symbols (start with 1–2)", value=symbols_default, height=60)
bars = st.sidebar.slider("Bars per TF to send GPT", 20, 40, 20, step=10)
thr_rr1 = st.sidebar.slider("Threshold P(win) 1:1", 0.50, 0.95, 0.80, step=0.01)
thr_rr2 = st.sidebar.slider("Threshold P(win) 1:2", 0.50, 0.95, 0.65, step=0.01)

st.sidebar.caption("Ultra-safe build: no auto-run, no pandas/numpy.")

# ------------ page ------------
st.title("🧱 ULTRA-SAFE GPT-GATED Scanner")

col1, col2, col3 = st.columns(3)

with col1:
    if st.button("1) Test Twelve Data"):
        if not TD_KEY:
            st.error("Enter Twelve Data key in the sidebar.")
        else:
            sym = symbols_text.split(",")[0].strip()
            with st.spinner(f"Testing Twelve Data for {sym} (M15, 30 bars)…"):
                data, err = td_fetch(sym, "15min", 30, TD_KEY, timeout=10)
                if err:
                    st.error(f"Twelve Data failed: {err}")
                else:
                    st.success(f"Received {len(data)} bars for {sym}.")
                    st.json(tail(data, 3))

with col2:
    if st.button("2) Test OpenAI"):
        if not OA_KEY:
            st.warning("No OpenAI key provided — skipped.")
        else:
            with st.spinner("Pinging OpenAI…"):
                payload = {"ping":"hello","ts":str(datetime.utcnow())}
                res, err = gpt_call(payload, OA_KEY, timeout=12)
                if err:
                    st.error(f"OpenAI failed: {err}")
                else:
                    st.success("OpenAI reachable."); st.json(res)

with col3:
    if st.button("3) Run GPT-Gated Scan (tiny)"):
        if not TD_KEY:
            st.error("Enter Twelve Data key first.")
        elif not OA_KEY:
            st.error("Enter OpenAI key to use GPT gate.")
        else:
            symbols = [s.strip() for s in symbols_text.split(",") if s.strip()][:2]
            results = []
            with st.spinner(f"Scanning {', '.join(symbols)} (M15 + H1)…"):
                for sym in symbols:
                    m15, e1 = td_fetch(sym, "15min", 60, TD_KEY, timeout=10)
                    h1,  e2 = td_fetch(sym, "1h",    60, TD_KEY, timeout=10)
                    if e1 or e2 or not m15 or not h1:
                        results.append({"symbol": sym, "status": f"TD error: {e1 or e2}"}); continue
                    hint = "LONG" if m15[-1]["close"] >= m15[-1]["open"] else "SHORT"
                    payload = {
                        "symbol": sym,
                        "direction_hint": hint,
                        "thresholds": {"rr1": float(thr_rr1), "rr2": float(thr_rr2)},
                        "m15": tail(m15, bars),
                        "h1":  tail(h1,  bars),
                    }
                    verdict, gerr = gpt_call(payload, OA_KEY, timeout=16)
                    if gerr:
                        results.append({"symbol": sym, "status": f"GPT error: {gerr}"}); continue
                    approved = verdict.get("approved", False)
                    p1 = verdict.get("p_rr1", 0.0); p2 = verdict.get("p_rr2", 0.0)
                    reason = verdict.get("reason", "n/a")
                    results.append({"symbol": sym, "approved": approved, "p1": p1, "p2": p2, "reason": reason})
                    if approved and ((p1 and p1>=thr_rr1) or (p2 and p2>=thr_rr2)):
                        msg = f"✅ {sym} {verdict.get('direction','?')} | P1:1={p1:.2% if p1 else 0:.2%} | P1:2={p2:.2% if p2 else 0:.2%}\nReason: {reason}"
                        telegram_send(st.secrets.get("TELEGRAM_BOT_TOKEN",""), st.secrets.get("TELEGRAM_CHAT_ID",""), msg)
            st.write("Results:"); st.json(results)

st.markdown("---")
st.caption("If this runs, platform is fine. Scale symbols/bars gradually, then upgrade to full M5/M15/H1/H4.")
