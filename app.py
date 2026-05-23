"""
Streamlit dashboard for the ping monitor.

Run with:
    streamlit run app.py

Layout:
- Sidebar: session controls (start/stop, target, label, method, interval)
- Tab 1 (Live):    live chart + stats for the running session
- Tab 2 (History): list of past sessions, per-session detail + CSV export
- Tab 3 (Compare): pick any two sessions and compare them head-to-head
"""
from __future__ import annotations

import time
from datetime import datetime, timedelta

import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st

import db
from pinger import PingWorker

# ---------- Page setup ----------
st.set_page_config(
    page_title="Ping Monitor",
    page_icon="📡",
    layout="wide",
)

db.init_db()

# ---------- Session state ----------
# Streamlit reruns this entire script on every interaction, so anything that
# needs to persist (like the worker thread) must live in st.session_state.
if "worker" not in st.session_state:
    st.session_state.worker = None
if "current_session_id" not in st.session_state:
    st.session_state.current_session_id = None

# Detect orphaned sessions left active from a previous app run (e.g. you killed
# the streamlit process without stopping the session).
_orphan = db.get_active_session()
if _orphan and st.session_state.worker is None:
    st.session_state.orphan_session_id = _orphan["id"]
else:
    st.session_state.orphan_session_id = None


# ---------- Helpers ----------
def compute_stats(df: pd.DataFrame) -> dict:
    """Return dict of summary stats. Empty dict if no data."""
    if len(df) == 0:
        return {}
    s = df["latency_ms"].dropna()
    total = len(df)
    return {
        "samples": total,
        "loss_rate": (df["status"] != "Success").sum() / total,
        "mean":   s.mean()           if len(s) else None,
        "median": s.median()         if len(s) else None,
        "p95":    s.quantile(0.95)   if len(s) else None,
        "p99":    s.quantile(0.99)   if len(s) else None,
        "jitter": s.std()            if len(s) else None,
        "min":    s.min()            if len(s) else None,
        "max":    s.max()            if len(s) else None,
    }


def render_stats_row(stats: dict) -> None:
    if not stats:
        st.info("No data yet")
        return
    cols = st.columns(6)
    cols[0].metric("Samples", stats["samples"])
    cols[1].metric("Loss", f"{stats['loss_rate']*100:.1f}%")
    cols[2].metric("Mean",   f"{stats['mean']:.1f} ms"   if stats["mean"]   is not None else "—")
    cols[3].metric("Median", f"{stats['median']:.1f} ms" if stats["median"] is not None else "—")
    cols[4].metric("p95",    f"{stats['p95']:.1f} ms"    if stats["p95"]    is not None else "—")
    cols[5].metric("Jitter (σ)", f"{stats['jitter']:.1f} ms" if stats["jitter"] is not None else "—")


def session_label(sessions_df: pd.DataFrame, sid: int) -> str:
    row = sessions_df[sessions_df["id"] == sid].iloc[0]
    return f"#{sid} — {row['label']} ({row['target']})"


# ---------- Header ----------
st.title("📡 Network Ping Monitor")
st.caption("Continuous ping logger for comparing Wi-Fi vs wired connections.")


# ---------- Sidebar: Controls ----------
with st.sidebar:
    st.header("Session controls")

    worker = st.session_state.worker
    is_running = worker is not None and worker.is_alive()

    if not is_running:
        # Show config inputs
        target = st.text_input(
            "Target (IP or hostname)",
            value="8.8.8.8",
            help="Use 8.8.8.8 for a baseline test. For game servers, find the "
                 "IP via Resource Monitor or Wireshark while the game is running.",
        )
        col_label, col_method = st.columns([2, 1])
        with col_label:
            label = st.text_input("Label", value="wireless-5ghz")
        with col_method:
            method = st.selectbox("Method", ["icmp", "tcp"])

        port = None
        if method == "tcp":
            port = st.number_input("TCP port", min_value=1, max_value=65535, value=443)

        interval = st.slider("Interval (seconds)", 0.5, 5.0, 1.0, 0.5)

        if st.button("▶ Start session", type="primary", use_container_width=True):
            if not target.strip() or not label.strip():
                st.error("Target and label are required.")
            else:
                sid = db.create_session(label.strip(), target.strip(), method, port)
                w = PingWorker(sid, target.strip(), method, port, interval)
                w.start()
                st.session_state.worker = w
                st.session_state.current_session_id = sid
                st.rerun()

        # Orphan cleanup
        if st.session_state.orphan_session_id is not None:
            st.warning(
                f"Orphaned active session #{st.session_state.orphan_session_id} "
                "from a previous app run."
            )
            if st.button("Mark orphan as ended", use_container_width=True):
                db.end_all_active_sessions()
                st.rerun()

    else:
        st.success(f"🟢 Running — session #{st.session_state.current_session_id}")
        st.write(f"**Target:** `{worker.target}`")
        method_str = worker.method.upper()
        if worker.port:
            method_str += f":{worker.port}"
        st.write(f"**Method:** {method_str}")
        st.write(f"**Interval:** {worker.interval_s}s")

        if worker.last_latency is not None:
            st.metric("Last latency", f"{worker.last_latency:.1f} ms")
        else:
            st.metric("Last result", worker.last_status or "—")

        loss = (
            (worker.total_count - worker.success_count) / worker.total_count * 100
            if worker.total_count else 0
        )
        st.metric("Session loss", f"{loss:.1f}%", help=f"{worker.total_count} samples")

        if st.button("⏹ Stop session", type="primary", use_container_width=True):
            worker.stop()
            worker.join(timeout=3)
            st.session_state.worker = None
            st.session_state.current_session_id = None
            st.rerun()

    st.divider()
    auto_refresh = st.checkbox("Auto-refresh", value=True)
    refresh_sec = st.slider("Refresh interval (sec)", 1, 30, 3)


# ---------- Tabs ----------
tab_live, tab_history, tab_compare = st.tabs(["📊 Live", "📁 History", "⚖️ Compare"])


# ===== Live tab =====
with tab_live:
    sid = st.session_state.current_session_id
    if sid is None:
        st.info("👈 Start a session from the sidebar to see live data.")
    else:
        df = db.get_pings(sid)

        if len(df) == 0:
            st.info("Waiting for first ping…")
        else:
            window_min = st.select_slider(
                "Time window (minutes)",
                options=[1, 5, 15, 30, 60, 120, 360],
                value=15,
            )
            cutoff = datetime.now() - timedelta(minutes=window_min)
            df_window = df[df["timestamp"] >= cutoff]

            render_stats_row(compute_stats(df_window))

            # Latency over time
            success = df_window[df_window["status"] == "Success"]
            timeouts = df_window[df_window["status"] != "Success"]

            fig = go.Figure()
            fig.add_trace(go.Scatter(
                x=success["timestamp"],
                y=success["latency_ms"],
                mode="lines+markers",
                name="Latency",
                line=dict(width=1),
                marker=dict(size=3),
            ))
            if len(timeouts) > 0:
                fig.add_trace(go.Scatter(
                    x=timeouts["timestamp"],
                    y=[0] * len(timeouts),
                    mode="markers",
                    name="Timeouts",
                    marker=dict(color="red", size=8, symbol="x"),
                ))
            fig.update_layout(
                xaxis_title="Time",
                yaxis_title="Latency (ms)",
                hovermode="x unified",
                height=400,
                margin=dict(l=0, r=0, t=20, b=0),
            )
            st.plotly_chart(fig, use_container_width=True)

            # Distribution
            if len(success) > 0:
                fig2 = px.histogram(
                    success, x="latency_ms", nbins=50,
                    title="Latency distribution",
                )
                fig2.update_layout(height=280, margin=dict(l=0, r=0, t=40, b=0))
                st.plotly_chart(fig2, use_container_width=True)

        # Trigger auto-refresh while running
        if auto_refresh and st.session_state.worker and st.session_state.worker.is_alive():
            time.sleep(refresh_sec)
            st.rerun()


# ===== History tab =====
with tab_history:
    sessions = db.get_sessions()
    if len(sessions) == 0:
        st.info("No sessions yet.")
    else:
        display = sessions.copy()
        display["status"] = display["ended_at"].apply(
            lambda x: "🟢 Active" if pd.isna(x) else "Ended"
        )
        st.dataframe(
            display[["id", "label", "target", "method", "port",
                     "started_at", "ended_at", "status"]],
            use_container_width=True,
            hide_index=True,
        )

        st.subheader("Session detail")
        sid_pick = st.selectbox(
            "Select session",
            sessions["id"].tolist(),
            format_func=lambda x: session_label(sessions, x),
            key="hist_pick",
        )

        if sid_pick:
            df = db.get_pings(sid_pick)
            render_stats_row(compute_stats(df))

            if len(df) > 0:
                df_success = df[df["status"] == "Success"]
                fig = px.line(
                    df_success, x="timestamp", y="latency_ms",
                    title=f"Session #{sid_pick} — latency over time",
                )
                fig.update_layout(height=350, margin=dict(l=0, r=0, t=40, b=0))
                st.plotly_chart(fig, use_container_width=True)

                csv = df.to_csv(index=False).encode("utf-8")
                col_dl, col_del = st.columns([1, 1])
                with col_dl:
                    st.download_button(
                        "📥 Download CSV",
                        data=csv,
                        file_name=f"session_{sid_pick}.csv",
                        mime="text/csv",
                        use_container_width=True,
                    )
                with col_del:
                    if st.button("🗑 Delete session", use_container_width=True):
                        db.delete_session(sid_pick)
                        st.rerun()


# ===== Compare tab =====
with tab_compare:
    sessions = db.get_sessions()
    ended = sessions[sessions["ended_at"].notna()]

    if len(ended) < 2:
        st.info("Need at least 2 completed sessions to compare.")
    else:
        col_a, col_b = st.columns(2)
        with col_a:
            sid_a = st.selectbox(
                "Session A",
                ended["id"].tolist(),
                format_func=lambda x: session_label(ended, x),
                key="cmp_a",
            )
        with col_b:
            default_b_idx = 1 if len(ended) > 1 else 0
            sid_b = st.selectbox(
                "Session B",
                ended["id"].tolist(),
                index=default_b_idx,
                format_func=lambda x: session_label(ended, x),
                key="cmp_b",
            )

        if sid_a != sid_b:
            df_a = db.get_pings(sid_a)
            df_b = db.get_pings(sid_b)
            stats_a = compute_stats(df_a)
            stats_b = compute_stats(df_b)

            label_a = ended[ended["id"] == sid_a]["label"].iloc[0]
            label_b = ended[ended["id"] == sid_b]["label"].iloc[0]

            # Side-by-side metrics table
            def fmt(v, suffix=" ms"):
                if v is None or pd.isna(v):
                    return "—"
                if isinstance(v, float):
                    return f"{v:.2f}{suffix}"
                return str(v)

            metric_order = ["samples", "loss_rate", "mean", "median",
                            "p95", "p99", "jitter", "min", "max"]
            rows = []
            for m in metric_order:
                va, vb = stats_a.get(m), stats_b.get(m)
                if m == "samples":
                    rows.append({"Metric": "Samples", label_a: va, label_b: vb})
                elif m == "loss_rate":
                    rows.append({
                        "Metric": "Loss %",
                        label_a: f"{va*100:.2f}%" if va is not None else "—",
                        label_b: f"{vb*100:.2f}%" if vb is not None else "—",
                    })
                else:
                    rows.append({
                        "Metric": m.title(),
                        label_a: fmt(va),
                        label_b: fmt(vb),
                    })
            st.dataframe(pd.DataFrame(rows), use_container_width=True, hide_index=True)

            # Overlaid histogram
            df_a_s = df_a[df_a["status"] == "Success"].assign(session=label_a)
            df_b_s = df_b[df_b["status"] == "Success"].assign(session=label_b)
            combined = pd.concat([df_a_s, df_b_s], ignore_index=True)

            if len(combined) > 0:
                fig = px.histogram(
                    combined, x="latency_ms", color="session",
                    nbins=60, opacity=0.6, barmode="overlay",
                    title="Latency distribution",
                )
                fig.update_layout(height=380, margin=dict(l=0, r=0, t=40, b=0))
                st.plotly_chart(fig, use_container_width=True)

                fig2 = px.box(
                    combined, x="session", y="latency_ms",
                    points="outliers",
                    title="Latency by session",
                )
                fig2.update_layout(height=350, margin=dict(l=0, r=0, t=40, b=0))
                st.plotly_chart(fig2, use_container_width=True)
        else:
            st.warning("Pick two different sessions.")
