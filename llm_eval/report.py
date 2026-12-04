"""Render a run as JSON, Markdown (for CI logs / PR comments) or a self-contained HTML page."""
from __future__ import annotations

import json
from html import escape


from .runner import RunResult


def to_json(run: RunResult, diff: dict[str, list[str]] | None = None) -> str:
    data = run.to_dict()
    if diff is not None:
        data["baseline_diff"] = diff
    return json.dumps(data, ensure_ascii=False, indent=2)


def _rate(p: int, t: int) -> str:
    return f"{p}/{t} ({p / t:.0%})" if t else "0/0"


def to_markdown(run: RunResult, diff: dict[str, list[str]] | None = None) -> str:
    s = run.summary()
    lines = [
        f"# Eval report: {run.suite}",
        "",
        f"Model `{run.model}` · judge `{run.judge}` · {run.started_at}",
        "",
        f"**{_rate(s['passed'], s['cases'])} cases passed** · mean score {s['mean_score']:.2f} · "
        f"latency p50 {s['latency_ms_p50']:.0f} ms / p95 {s['latency_ms_p95']:.0f} ms · "
        f"tokens {s['input_tokens']} in / {s['output_tokens']} out",
        "",
    ]
    for w in run.warnings:
        lines += [f"> ⚠️ {w}", ""]
    if diff:
        lines += ["## Compared with baseline", "",
                  f"- Regressions: {', '.join(diff['regressions']) or 'none'}",
                  f"- Fixed: {', '.join(diff['fixed']) or 'none'}",
                  f"- New cases: {', '.join(diff['new']) or 'none'}", ""]
    lines += ["## By tag", "", "| Tag | Passed |", "|---|---|"]
    lines += [f"| {t} | {_rate(v['passed'], v['total'])} |" for t, v in s["by_tag"].items()]
    lines += ["", "## By grader", "", "| Grader | Passed |", "|---|---|"]
    lines += [f"| {g} | {_rate(v['passed'], v['total'])} |" for g, v in s["by_grader"].items()]
    lines += ["", "## Cases", "", "| | Case | Score | Failed checks |", "|---|---|---|---|"]
    for r in run.results:
        failed = "; ".join(f"`{g.label}` → {g.reason}" for g in r.grades if not g.passed)
        if r.error:
            failed = f"error: {r.error}" + (f"; {failed}" if failed else "")
        lines.append(f"| {'✅' if r.passed else '❌'} | {r.id} | {r.score:.2f} | {failed.replace('|', '/') or '—'} |")
    return "\n".join(lines) + "\n"


_CSS = """
:root{--bg:#f7f8fa;--card:#fff;--ink:#1b1f24;--mut:#5b6470;--line:#e3e6ea;--ok:#1a7f4b;--okb:#e6f4ec;--bad:#b42318;--badb:#fdecea;--acc:#2f5bd3}
@media (prefers-color-scheme:dark){:root{--bg:#0f1216;--card:#171b21;--ink:#e7eaee;--mut:#9aa3ad;--line:#2a3038;--ok:#4ade80;--okb:#12301f;--bad:#f87171;--badb:#3a1515;--acc:#7aa2ff}}
*{box-sizing:border-box}body{margin:0;font:14px/1.5 system-ui,-apple-system,Segoe UI,Roboto,sans-serif;background:var(--bg);color:var(--ink)}
main{max-width:1100px;margin:0 auto;padding:32px 20px}h1{margin:0 0 4px;font-size:24px}h2{font-size:16px;margin:28px 0 10px}
.meta{color:var(--mut)}.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:12px;margin-top:20px}
.stat{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:14px}.stat b{display:block;font-size:22px;font-variant-numeric:tabular-nums}.stat span{color:var(--mut);font-size:12px}
.warn{background:var(--badb);color:var(--bad);border-radius:8px;padding:8px 12px;margin-top:12px}
.bars{display:grid;grid-template-columns:160px 1fr 70px;gap:6px 12px;align-items:center}.bar{height:10px;background:var(--line);border-radius:5px;overflow:hidden}.bar i{display:block;height:100%;background:var(--acc)}
.num{text-align:right;font-variant-numeric:tabular-nums;color:var(--mut)}
.filters button{border:1px solid var(--line);background:var(--card);color:var(--ink);border-radius:999px;padding:4px 12px;margin-right:6px;cursor:pointer}.filters button.on{border-color:var(--acc);color:var(--acc)}
details{background:var(--card);border:1px solid var(--line);border-radius:10px;margin:8px 0}summary{cursor:pointer;padding:10px 14px;display:flex;gap:12px;align-items:center}
.pill{font-size:12px;font-weight:600;border-radius:999px;padding:1px 9px}.pass .pill{background:var(--okb);color:var(--ok)}.fail .pill{background:var(--badb);color:var(--bad)}
.tag{font-size:11px;color:var(--mut);border:1px solid var(--line);border-radius:4px;padding:0 5px}.score{margin-left:auto;color:var(--mut);font-variant-numeric:tabular-nums}
.body{padding:0 14px 14px}pre{white-space:pre-wrap;word-break:break-word;background:var(--bg);border:1px solid var(--line);border-radius:8px;padding:10px;margin:6px 0 12px;font:12.5px/1.45 ui-monospace,SFMono-Regular,Menlo,monospace}
table{width:100%;border-collapse:collapse}td{border-top:1px solid var(--line);padding:6px 4px;vertical-align:top}td.ok{color:var(--ok)}td.no{color:var(--bad)}
"""

_JS = """
document.querySelectorAll('.filters button').forEach(b=>b.onclick=()=>{
 document.querySelectorAll('.filters button').forEach(x=>x.classList.toggle('on',x===b));
 const f=b.dataset.f;document.querySelectorAll('details.case').forEach(d=>{d.style.display=(f==='all'||d.classList.contains(f))?'':'none'})});
"""


def _bars(rows: dict[str, dict[str, int]]) -> str:
    out = []
    for name, v in rows.items():
        pct = v["passed"] / v["total"] * 100 if v["total"] else 0
        out.append(f'<div>{escape(name)}</div><div class="bar"><i style="width:{pct:.0f}%"></i></div>'
                   f'<div class="num">{v["passed"]}/{v["total"]}</div>')
    return '<div class="bars">' + "".join(out) + "</div>"


def to_html(run: RunResult, diff: dict[str, list[str]] | None = None) -> str:
    s = run.summary()
    stats = [
        (f"{s['pass_rate']:.0%}", f"pass rate ({s['passed']}/{s['cases']})"),
        (f"{s['mean_score']:.2f}", "mean weighted score"),
        (f"{s['latency_ms_p50']:.0f} ms", "latency p50"),
        (f"{s['latency_ms_p95']:.0f} ms", "latency p95"),
        (f"{s['input_tokens'] + s['output_tokens']:,}", "tokens (in + out)"),
    ]
    if diff is not None:
        stats.append((str(len(diff["regressions"])), "regressions vs baseline"))
    parts = [
        "<!doctype html><html lang='en'><head><meta charset='utf-8'>",
        "<meta name='viewport' content='width=device-width,initial-scale=1'>",
        f"<title>Eval report · {escape(run.suite)}</title><style>{_CSS}</style></head><body><main>",
        f"<h1>Eval report · {escape(run.suite)}</h1>",
        f"<div class='meta'>model <code>{escape(run.model)}</code> · judge <code>{escape(run.judge)}</code> · {escape(run.started_at)}</div>",
        *[f"<div class='warn'>{escape(w)}</div>" for w in run.warnings],
        "<div class='grid'>" + "".join(f"<div class='stat'><b>{escape(v)}</b><span>{escape(k)}</span></div>" for v, k in stats) + "</div>",
    ]
    if diff and diff["regressions"]:
        parts.append("<div class='warn'>Regressed since baseline: " + escape(", ".join(diff["regressions"])) + "</div>")
    parts += ["<h2>Pass rate by tag</h2>", _bars(s["by_tag"]), "<h2>Pass rate by grader</h2>", _bars(s["by_grader"]),
              "<h2>Cases</h2><div class='filters'><button class='on' data-f='all'>All</button>"
              "<button data-f='fail'>Failed</button><button data-f='pass'>Passed</button></div>"]
    for r in run.results:
        status = "pass" if r.passed else "fail"
        tags = "".join(f"<span class='tag'>{escape(t)}</span>" for t in r.tags)
        rows = "".join(
            f"<tr><td class='{'ok' if g.passed else 'no'}'>{'✓' if g.passed else '✗'}</td>"
            f"<td><code>{escape(g.label)}</code></td><td>{escape(g.reason)}</td><td class='num'>{g.score:.2f}</td></tr>"
            for g in r.grades)
        err = f"<div class='warn'>error: {escape(r.error)}</div>" if r.error else ""
        parts.append(
            f"<details class='case {status}'{' open' if not r.passed else ''}><summary><span class='pill'>{status.upper()}</span>"
            f"<b>{escape(r.id)}</b>{tags}<span class='score'>{r.score:.2f} · {r.latency_ms:.0f} ms</span></summary>"
            f"<div class='body'>{err}<div class='meta'>Prompt</div><pre dir='auto'>{escape(r.prompt)}</pre>"
            f"<div class='meta'>Output</div><pre dir='auto'>{escape(r.output) or '(empty)'}</pre>"
            f"<table>{rows}</table></div></details>")
    parts.append(f"</main><script>{_JS}</script></body></html>")
    return "\n".join(parts)


def summary_line(run: RunResult) -> str:
    s = run.summary()
    return (f"{run.suite}: {s['passed']}/{s['cases']} passed ({s['pass_rate']:.0%}), "
            f"mean score {s['mean_score']:.2f}, model={run.model}, judge={run.judge}")
