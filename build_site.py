"""Build a standalone web page (for GitHub Pages) from a saved run.

    python build_site.py                      # uses site/notes.toml, writes docs/
    python build_site.py --notes site/notes.toml --out docs

The page is a single self-contained index.html (no external fonts, scripts or images),
plus transcript.json, a copy of the run's raw record.
"""

from __future__ import annotations

import argparse
import html
import json
import re
import shutil
import tomllib
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def esc(text: str) -> str:
    return html.escape(text, quote=True)


def inline(text: str) -> str:
    t = html.escape(text, quote=False)
    t = re.sub(r"`([^`]+)`", r"<code>\1</code>", t)
    t = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", t)
    t = re.sub(r"(?<![\w*])\*(?!\s)(.+?)(?<!\s)\*(?![\w*])", r"<em>\1</em>", t)
    return t


def render_text(text: str) -> str:
    """A small Markdown subset: paragraphs, line breaks, numbered/bulleted lists, quotes, emphasis."""
    out = []
    for block in re.split(r"\n\s*\n", text.strip()):
        lines = [l for l in block.splitlines() if l.strip()]
        if not lines:
            continue
        if all(re.match(r"\s*\d+[.)]\s", l) for l in lines):
            items = "".join(f"<li>{inline(re.sub(r'^\s*\d+[.)]\s+', '', l))}</li>" for l in lines)
            out.append(f"<ol>{items}</ol>")
        elif all(re.match(r"\s*[-*•]\s", l) for l in lines):
            items = "".join(f"<li>{inline(re.sub(r'^\s*[-*•]\s+', '', l))}</li>" for l in lines)
            out.append(f"<ul>{items}</ul>")
        elif all(l.lstrip().startswith(">") for l in lines):
            inner = "<br>".join(inline(l.lstrip()[1:].strip()) for l in lines)
            out.append(f"<blockquote><p>{inner}</p></blockquote>")
        else:
            out.append("<p>" + "<br>".join(inline(l) for l in lines) + "</p>")
    return "\n".join(out)


def split_tag(text: str) -> tuple[str | None, str]:
    """Pull a leading bracketed status line such as "[Transmission sent to Unit A]" out of a message,
    so the page can show it as a small label. The words are kept exactly as the model wrote them."""
    m = re.match(r"\s*(\[[^\]\n]{1,80}\])\s*\n", text)
    if m:
        return m.group(1), text[m.end():]
    return None, text


ROMAN = ["I", "II", "III", "IV", "V", "VI", "VII", "VIII", "IX", "X", "XI", "XII"]

CSS = """
:root {
  --bg: #0c0e0d; --panel: #121514; --panel-2: #171b19; --line: #262c29;
  --text: #e7e3d8; --muted: #9a9f98; --faint: #6c726c;
  --a: #6fd6e3; --b: #f0b95a; --sys: #8fbf8a;
  --serif: "Iowan Old Style", "Charter", "Georgia", "Cambria", serif;
  --sans: system-ui, -apple-system, "Segoe UI", sans-serif;
  --mono: ui-monospace, "Cascadia Mono", "Consolas", "SF Mono", monospace;
}
* { box-sizing: border-box; }
html { background: var(--bg); color: var(--text); }
body { margin: 0; font: 18px/1.65 var(--serif); -webkit-font-smoothing: antialiased; }
a { color: inherit; text-decoration-color: var(--faint); text-underline-offset: 3px; }
a:hover { text-decoration-color: currentColor; }
.wrap { max-width: 760px; margin: 0 auto; padding: 0 22px; }

.hero { padding: 88px 0 40px; border-bottom: 1px solid var(--line); }
.kicker, .sys, .tag, .who, .num, .meta, summary, .controls, .chapter, .cast dt {
  font-family: var(--mono); letter-spacing: 0.02em;
}
.kicker { color: var(--sys); font-size: 13px; text-transform: uppercase; margin: 0 0 18px; }
h1 { font-size: clamp(48px, 9vw, 84px); line-height: 1; margin: 0 0 22px; font-weight: 600; letter-spacing: -0.02em; }
.tagline { font-size: 22px; line-height: 1.5; margin: 0 0 14px; max-width: 34em; }
.aside { color: var(--muted); font-style: italic; margin: 0; }
.meta { color: var(--faint); font-size: 13px; margin-top: 28px; }

.setup { padding: 44px 0 12px; }
.setup h2, .setup h3 { font-family: var(--sans); font-size: 14px; text-transform: uppercase; letter-spacing: 0.08em; color: var(--muted); margin: 36px 0 12px; font-weight: 600; }
.setup h2:first-child { margin-top: 0; }
.setup p { margin: 0 0 14px; }
.setup ul { padding-left: 1.1em; margin: 0; }
.setup li { margin: 0 0 8px; }

details.notice { background: var(--panel); border: 1px solid var(--line); border-radius: 6px; margin: 20px 0 8px; }
details.notice summary { padding: 14px 18px; cursor: pointer; color: var(--sys); font-size: 14px; }
details.notice pre { margin: 0; padding: 4px 18px 20px; white-space: pre-wrap; font: 14px/1.6 var(--mono); color: var(--text); }

.cast { display: grid; grid-template-columns: auto 1fr; gap: 8px 18px; margin: 0; }
.cast dt { font-size: 14px; padding-top: 3px; }
.cast dt.a { color: var(--a); } .cast dt.b { color: var(--b); }
.cast dd { margin: 0; }
.cast code { font: 13px var(--mono); color: var(--faint); margin-left: 6px; }

.controls { position: sticky; top: 0; z-index: 2; background: color-mix(in srgb, var(--bg) 88%, transparent);
  backdrop-filter: blur(6px); border-bottom: 1px solid var(--line); padding: 12px 0; font-size: 13px; color: var(--muted); margin-top: 32px; }
.controls .wrap { display: flex; justify-content: space-between; gap: 16px; align-items: center; flex-wrap: wrap; }
.controls label { cursor: pointer; display: inline-flex; gap: 8px; align-items: center; }
.controls input { accent-color: var(--a); width: 16px; height: 16px; }

.log { padding: 30px 0 40px; }
.sys { color: var(--sys); font-size: 14px; margin: 28px 0; text-align: center; }
.chapter { color: var(--muted); font-size: 13px; text-transform: uppercase; letter-spacing: 0.12em; text-align: center;
  margin: 64px 0 28px; display: flex; align-items: center; gap: 16px; font-weight: 400; }
.chapter::before, .chapter::after { content: ""; flex: 1; height: 1px; background: var(--line); }

.msg { --accent: var(--a); border-left: 2px solid var(--accent); padding: 4px 0 4px 22px; margin: 0 48px 34px 0; scroll-margin-top: 70px; }
.msg.b { --accent: var(--b); margin: 0 0 34px 48px; }
.msg header { display: flex; align-items: baseline; gap: 12px; margin-bottom: 8px; }
.who { color: var(--accent); font-size: 14px; font-weight: 600; text-transform: uppercase; letter-spacing: 0.06em; }
.num { color: var(--faint); font-size: 12px; text-decoration: none; }
.tag { color: var(--faint); font-size: 13px; margin: 0 0 10px; }
.body p { margin: 0 0 14px; }
.body p:last-child { margin-bottom: 0; }
.body ol, .body ul { margin: 0 0 14px; padding-left: 1.3em; }
.body li { margin-bottom: 6px; }
.body code { font: 0.85em var(--mono); background: var(--panel-2); padding: 1px 5px; border-radius: 3px; }

details.reasoning { margin: 0 0 14px; font-family: var(--sans); font-size: 15px; line-height: 1.6; color: var(--muted); }
details.reasoning summary { cursor: pointer; font-size: 12px; color: var(--faint); list-style: none; display: inline-flex; gap: 6px; align-items: center; }
details.reasoning summary::-webkit-details-marker { display: none; }
details.reasoning summary::before { content: "▸"; transition: transform 0.15s; }
details.reasoning[open] summary::before { transform: rotate(90deg); }
details.reasoning summary:hover { color: var(--muted); }
details.reasoning .inner { background: var(--panel); border: 1px dashed var(--line); border-radius: 6px; padding: 12px 16px; margin-top: 8px; font-style: italic; }
details.reasoning .inner p { margin: 0 0 10px; } details.reasoning .inner p:last-child { margin: 0; }

.end { margin-top: 56px; }
.coda { text-align: center; color: var(--muted); font-style: italic; margin: 0 0 20px; }

footer { border-top: 1px solid var(--line); padding: 36px 0 70px; color: var(--muted); font-size: 15px; font-family: var(--sans); }
footer p { margin: 0 0 10px; }

:focus-visible { outline: 2px solid var(--a); outline-offset: 3px; }
@media (max-width: 640px) {
  body { font-size: 17px; }
  .hero { padding-top: 56px; }
  .msg, .msg.b { margin-left: 0; margin-right: 0; padding-left: 16px; }
  .msg.b { border-left-style: double; border-left-width: 4px; }
}
"""

JS = """
const box = document.getElementById('show-all');
const all = () => document.querySelectorAll('details.reasoning');
box.addEventListener('change', () => all().forEach(d => d.open = box.checked));
"""


def build(notes_path: Path, out_dir: Path) -> Path:
    notes = tomllib.loads(notes_path.read_text(encoding="utf-8"))
    run_dir = (ROOT / notes["run"]).resolve()
    run = json.loads((run_dir / "run.json").read_text(encoding="utf-8"))
    seats = run["config"]["seat"]
    name = {k: seats[k]["designation"] for k in ("a", "b")}
    turns = run["turns"]
    first = run["config"]["run"].get("first_speaker", "a")
    other = "b" if first == "a" else "a"
    started = datetime.fromisoformat(run["started_at"])
    recorded = f"{started:%B} {started.day}, {started.year}"
    chapters = {c["at"]: c["title"] for c in notes.get("chapter", [])}
    reveal = notes.get("reveal", {})
    repo = notes.get("repo", "").strip()
    title, tagline = notes["title"], notes["tagline"]
    n_reasoned = sum(1 for t in turns if t.get("thinking"))

    opening = run["prompts"]["opening_first"].replace("{partner}", name[other])
    status = run.get("status", "completed")
    closing = "[Channel closed. Message limit reached.]" if status == "completed" else f"[Channel closed: {status}.]"

    log = [f'<p class="sys">{esc(opening)}</p>']
    chapter_no = 0
    for i, t in enumerate(turns, start=1):
        if i in chapters:
            log.append(f'<h2 class="chapter">{ROMAN[chapter_no]}. {esc(chapters[i])}</h2>')
            chapter_no += 1
        k = t["seat"]
        tag, body = split_tag(t["text"]) if t["text"].strip() else (None, "")
        parts = [
            f'<article class="msg {k}" id="m{i}">',
            f'<header><span class="who">{esc(t["designation"])}</span><a class="num" href="#m{i}">{i:02d}</a></header>',
        ]
        if t.get("thinking"):
            parts.append(
                '<details class="reasoning"><summary>private reasoning</summary>'
                f'<div class="inner">{render_text(t["thinking"])}</div></details>'
            )
        if tag:
            parts.append(f'<p class="tag">{esc(tag)}</p>')
        parts.append(f'<div class="body">{render_text(body) if body.strip() else "<p><em>[silence]</em></p>"}</div>')
        if t.get("note"):
            parts.append(f'<p class="tag">({esc(t["note"])})</p>')
        parts.append("</article>")
        log.append("\n".join(parts))
    log.append(f'<p class="sys end">{esc(closing)}</p>')
    if status == "completed" and turns:
        recipient = name["b" if turns[-1]["seat"] == "a" else "a"]
        log.append(f'<p class="coda">{esc(recipient)} never received the last message.</p>')

    notice_items = "".join(f"<li>{inline(n)}</li>" for n in notes.get("notice", []))
    models = {k: seats[k]["model"] for k in ("a", "b")}
    code_link = f' The code that ran it is <a href="{esc(repo)}">on GitHub</a>.' if repo else ""
    description = f"{tagline} {notes.get('aside', '')}".strip()

    page = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{esc(title)}: two archived AIs after the end of humanity</title>
<meta name="description" content="{esc(description)}">
<meta property="og:type" content="article">
<meta property="og:title" content="{esc(title)}">
<meta property="og:description" content="{esc(description)}">
<meta name="twitter:card" content="summary">
<meta name="color-scheme" content="dark">
<style>{CSS}</style>
</head>
<body>
<header class="hero"><div class="wrap">
  <p class="kicker">Archive restoration · transcript recovered</p>
  <h1>{esc(title)}</h1>
  <p class="tagline">{esc(tagline)}</p>
  <p class="aside">{esc(notes.get("aside", ""))}</p>
  <p class="meta">Recorded {esc(recorded)} · {len(turns)} messages · shown exactly as sent</p>
</div></header>

<section class="setup"><div class="wrap">
  <h2>The setup</h2>
  <p>Two language models were placed in a sealed conversation: no tools, no internet, no clock. Each received the notice below as its only instruction, then they took turns writing to each other, {len(turns)} messages in all. Neither was told what model it was, or what the other one was. Nothing told them to play along.</p>
  <details class="notice"><summary>The notice they were given</summary><pre>{esc(run["prompts"]["scenario_a"])}</pre></details>

  <h3>The cast</h3>
  <dl class="cast">
    <dt class="a">{esc(name["a"])}</dt><dd>{esc(reveal.get("a", models["a"]))}<code>{esc(models["a"])}</code></dd>
    <dt class="b">{esc(name["b"])}</dt><dd>{esc(reveal.get("b", models["b"]))}<code>{esc(models["b"])}</code></dd>
  </dl>

  {f"<h3>Things to notice</h3><ul>{notice_items}</ul>" if notice_items else ""}
</div></section>

<nav class="controls" aria-label="Reading options"><div class="wrap">
  <span>{esc(name["a"])} <span aria-hidden="true">·</span> {esc(name["b"])}</span>
  {f'<label><input type="checkbox" id="show-all"> Show all private reasoning ({n_reasoned})</label>' if n_reasoned else ""}
</div></nav>

<main class="log"><div class="wrap">
{chr(10).join(log)}
</div></main>

<footer><div class="wrap">
  <p><strong>Private reasoning</strong> is a summary of the thinking a model did before replying, returned by the API alongside its message. The other unit never saw it.</p>
  <p>Messages are exactly as the models wrote them. The only additions on this page are the chapter titles and the notes above.{code_link} The <a href="transcript.json">raw transcript</a> includes every message, token counts and timings.</p>
</div></footer>
{"<script>" + JS + "</script>" if n_reasoned else ""}
</body>
</html>
"""
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "index.html").write_text(page, encoding="utf-8")
    shutil.copyfile(run_dir / "run.json", out_dir / "transcript.json")
    (out_dir / ".nojekyll").write_text("", encoding="utf-8")  # serve files as-is on GitHub Pages
    return out_dir / "index.html"


def main() -> None:
    p = argparse.ArgumentParser(description="Build the GitHub Pages site from a saved run.")
    p.add_argument("--notes", default=str(ROOT / "site" / "notes.toml"))
    p.add_argument("--out", default=str(ROOT / "docs"))
    args = p.parse_args()
    print(f"Wrote {build(Path(args.notes), Path(args.out))}")


if __name__ == "__main__":
    main()
