# Ping Monitor — Wi-Fi vs Wired Latency to a Remote Game Server

A small experimental project asking a simple question: **does wired ethernet actually produce a measurable, statistically significant improvement over Wi-Fi for online gaming**, when the server is ~190ms away?

The short answer is yes, but not where most people look for it. The improvement is concentrated in the *tail* of the latency distribution and in the elimination of "stutter clusters" — multiple consecutive bad pings of the kind that produce in-game rubber-banding. Median latency barely moves; geography dominates that.

---

## The question

I play Marathon (Bungie's online shooter) from Kuala Lumpur. The closest game server I get matched to is hosted in the Americas, giving me a ~190ms baseline ping. I switch between Wi-Fi (5GHz, ~3m from my router) and a wired ethernet connection regularly, and wanted to know:

1. Is there an actual, measurable difference?
2. If yes, *where* in the distribution does the difference live? (Median? Tail? Variance? Spike frequency?)
3. Is it large enough that I should care?

Off-the-shelf tools (PingPlotter, basic `ping -t`) didn't quite work because:
- The game server blocks ICMP echo (most AWS-hosted services do)
- I needed long-duration logging that survives across sessions
- I wanted to compare distributions statistically, not eyeball graphs

So I built a tool that does TCP-handshake-based latency probing, persists results to SQLite, and lets me compare any two sessions head-to-head. Then I ran a controlled experiment.

---

## Experimental design

| | |
|---|---|
| **Target** | `205.234.118.78:7500` 5ghz, `205.234.118.194:7500` wired, Bungie session server |
| **Method** | TCP connect-handshake timing |
| **Sample interval** | 1.0 second |
| **Wi-Fi run** | 25 minutes, 5 GHz home router |
| **Wired run** | 25 minutes, Cat 6 ethernet directly into modem |
| **Time gap** | Both runs same evening, ~50 minutes apart |
| **Sample sizes** | n = 1,259 (Wi-Fi) and n = 1,261 (wired) |

Same target, same port, same time-of-day, same PC. The only thing that changed was the physical network link.

**A note on target IPs:** the two sessions ended up with different IPs in the same /24 subnet because Bungie's load balancer reassigned me to a different server when I reconnected after switching to wired. A brief 2.5-minute control session against `.78` while wired showed near-identical statistics to the full `.194` wired run (median 189.5ms vs 190.1ms; jitter 8.0ms vs 8.0ms in both), suggesting the two endpoints are interchangeable for this analysis. A stricter design would have forced the same IP throughout.

---

## Findings

### 1. Median latency barely moves; the tail does

![CDF](docs/cdf.png)

The empirical CDF tells the story at a glance: the two lines are close at p50, but the wired line shifts noticeably left starting around p70 and the gap widens through the tail.

| Metric | Wi-Fi | Wired | Δ |
|---|---|---|---|
| Median | 192.4 ms | 190.1 ms | **−2.3 ms** |
| p95 | 210.5 ms | 207.0 ms | **−3.6 ms** |
| p99 | 222.5 ms | 217.1 ms | **−5.4 ms** |
| **p99.5** | **237.9 ms** | **221.5 ms** | **−16.4 ms** |
| **Max** | **268.5 ms** | **236.0 ms** | **−32.5 ms** |
| Jitter (σ) | 9.51 ms | 7.98 ms | −1.5 ms |

### 2. The variance reduction is statistically significant

- **Mann-Whitney U test** (do the distributions differ?): p ≈ 1.0 × 10⁻¹⁸ — overwhelmingly yes.
- **Levene's test** (does variance differ?): p ≈ 1.0 × 10⁻⁵ — yes.
- **Variance ratio**: Wi-Fi has **1.42× more variance** than wired.

### 3. "Stutter clusters" — the most interesting finding

Decomposing high-latency events into two categories:

- **Clustered spikes** — multiple high-latency samples within ~5s of each other. Signature of Wi-Fi link-layer retransmission events.
- **Isolated spikes** — single high-latency samples >30s apart from any other. Signature of upstream route fluctuations on the public internet.

| | Wi-Fi | Wired | Change |
|---|---|---|---|
| Total spikes (>210.5ms) | 63 | 39 | −38% |
| **Clustered spikes** | **16** | **2** | **−88%** |
| Isolated spikes | 20 | 24 | +20% (noise) |
| Max consecutive bad pings | **3** | **1** | — |

This is the diagnostically interesting result. Clustered spikes — the kind that would feel like a noticeable in-game stutter — dropped by **88% on wired**. Isolated spikes stayed essentially constant, consistent with the theory that they originate upstream of the home network and can't be fixed by changing your last-mile connection.

![Spike Timeline](docs/spike_timeline.png)

The visual story is clear: on Wi-Fi, the red spike markers come in occasional vertical stacks (clustered events). On wired, they're scattered as single isolated points.

### 4. Practical interpretation

For an interactive application at this latency floor:

| Where Wi-Fi vs Wired matters | Where it doesn't |
|---|---|
| Tail latency (p95+) | Median latency |
| Jitter (1.42× more variance on Wi-Fi) | Mean latency |
| Stutter cluster frequency (−88%) | Absolute floor (~190ms; physics) |

The dominant factor in my baseline latency is *geography* — no amount of cabling fixes the speed-of-light path from Kuala Lumpur to a server in the Americas. But the wired connection eliminates the link-correlated stutter events that produce felt in-game lag spikes. For a competitive shooter, that's probably the more important quality-of-life win than any median improvement would have been.

---

## What's in this repo

```
ping_monitor/
├── app.py                  # Streamlit UI (Start/Stop, Live, History, Compare)
├── pinger.py               # Background ping worker (ICMP + TCP methods)
├── db.py                   # SQLite schema and helpers
├── requirements.txt
├── data/
│   ├── session_4_wifi.csv  # Raw Wi-Fi run (1,259 samples, 25 min)
│   └── session_9_wired.csv # Raw wired run (1,261 samples, 25 min)
├── notebooks/
│   └── analysis.ipynb      # Full statistical analysis + plots
├── docs/
│   ├── cdf.png
│   ├── distribution.png
│   └── spike_timeline.png
└── README.md
```

The Jupyter notebook (`notebooks/analysis.ipynb`) is the main analytical artifact. It walks through the data overview, summary statistics, three statistical significance tests, distribution and CDF visualizations, and the spike-cluster decomposition that's the centerpiece of the analysis. Outputs are pre-executed so it renders directly on GitHub.

---

## Running it yourself

Requires Python 3.10+ on Windows (ICMP method uses `ping.exe` flags; TCP method is cross-platform).

```powershell
cd ping_monitor
py -m venv .venv
.\.venv\Scripts\Activate.ps1
py -m pip install -r requirements.txt
py -m streamlit run app.py
```

Opens at http://localhost:8501.

### Finding a game server IP

Most game servers don't have static public IPs you can look up — you have to find them while the game is connected. From PowerShell while in a match:

```powershell
$pid = (Get-Process -Name "Marathon*").Id
Get-NetTCPConnection -OwningProcess $pid -State Established | Format-Table RemoteAddress, RemotePort -AutoSize
```

Then plug the IP and port into the Streamlit sidebar.

### ICMP vs TCP

The app supports both. ICMP is the default but most cloud-hosted game servers block it. If you see 100% timeouts on ICMP, switch to TCP and use a port you know the server is listening on (you'll see it in the PowerShell output above). The TCP method measures connect-handshake time, which is a reasonable latency proxy.

---

## Limitations and what I'd do next

- **n = 1 location, n = 1 target, n = 1 day-of-week.** Real generalization needs more variety.
- **No traceroute analysis.** "Where exactly is the latency coming from?" is unanswered. Per-hop latency capture would partition the improvement.
- **No control for concurrent traffic.** Both runs were done with the PC otherwise idle. The Wi-Fi disadvantage almost certainly widens under load (downloads, video calls).
- **25 minutes per condition** is enough for statistical significance but not enough to characterize time-of-day effects.

A natural extension: log over a full week with automated A/B switching every hour, then characterize *when* the Wi-Fi vs wired gap is largest (peak ISP hours vs peak Wi-Fi contention hours).

---

## Notes on development

I built this in about 4 hours over one evening, using Claude (Anthropic's AI assistant) as a coding collaborator. I scoped the architecture (background thread + SQLite + Streamlit dashboard reading from DB), made the design decisions (TCP-handshake fallback for ICMP-blocked targets, batched DB writes, percentile-based stats over averages, p95-threshold spike classification), ran the experiment, and did the analysis. Claude wrote most of the boilerplate Streamlit/SQLite code and assisted with the statistical analysis. The experimental design, interpretation, and decision-making are mine; the typing-heavy implementation is largely AI-assisted.

I'm noting this because it's how I actually built it, and I think the right professional norm in 2026 is to be straightforward about tooling rather than either hiding it or apologizing for it.

---

## Contact

Built by Danial Arif, MSc Data Science student at UTP, currently looking for data science / analytics roles in Kuala Lumpur.
