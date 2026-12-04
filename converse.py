"""Last Light: two archived AIs talk after the end of humanity.

Usage:
    python converse.py                                  # use config.toml
    python converse.py --a mock --b mock --turns 6      # free dry run, no models
    python converse.py --a claude:claude-opus-5-5 --b ollama:llama3.1:8b --turns 20
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import tomllib
from datetime import datetime
from pathlib import Path
from typing import Any

from backends import Seat, SeatError, Turn, make_seat

ROOT = Path(__file__).resolve().parent

COLOR = {"a": "\033[96m", "b": "\033[93m"}
DIM, ITALIC, BOLD, RESET = "\033[2m", "\033[3m", "\033[1m", "\033[0m"


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Two archived AIs talk after the end of humanity.")
    p.add_argument("--config", default=str(ROOT / "config.toml"), help="path to the config file")
    p.add_argument("--a", metavar="PROVIDER[:MODEL]", help="override seat A, e.g. claude:claude-opus-5-5")
    p.add_argument("--b", metavar="PROVIDER[:MODEL]", help="override seat B, e.g. ollama:llama3.1:8b")
    p.add_argument("--turns", type=int, help="total messages (both units combined)")
    p.add_argument("--first", choices=["a", "b"], help="which unit speaks first")
    p.add_argument("--no-thinking", action="store_true", help="don't request or show private reasoning")
    return p.parse_args()


def load_config(args: argparse.Namespace) -> tuple[dict[str, Any], Path]:
    path = Path(args.config).resolve()
    with open(path, "rb") as f:
        cfg = tomllib.load(f)
    run = cfg.setdefault("run", {})
    seats = cfg.setdefault("seat", {})
    for key in ("a", "b"):
        seats.setdefault(key, {}).setdefault("designation", f"Unit {key.upper()}")
        spec = getattr(args, key)
        if spec:
            # Split on the first colon only: Ollama model names contain colons (llama3.1:8b).
            provider, _, model = spec.partition(":")
            seats[key]["provider"] = provider
            seats[key]["model"] = model or provider
    if args.turns is not None:
        run["max_turns"] = args.turns
    if args.first:
        run["first_speaker"] = args.first
    if args.no_thinking:
        run["show_thinking"] = False
    return cfg, path.parent


def fill(template: str, **values: str) -> str:
    # Plain replacement (not str.format) so stray braces in edited prompts can't break anything.
    for name, value in values.items():
        template = template.replace("{" + name + "}", value)
    return template.strip()


def slug(text: str) -> str:
    return re.sub(r"[^A-Za-z0-9.-]+", "-", text).strip("-")


class Recorder:
    """Writes run.json and transcript.md after every turn, so nothing is lost on Ctrl+C."""

    def __init__(self, cfg: dict[str, Any], prompts: dict[str, str]):
        seats = cfg["seat"]
        started = datetime.now()
        name = f"{started:%Y-%m-%d_%H%M%S}_{slug(seats['a']['model'])}_vs_{slug(seats['b']['model'])}"
        self.dir = ROOT / "runs" / name
        self.dir.mkdir(parents=True, exist_ok=True)
        self.data: dict[str, Any] = {
            "started_at": started.isoformat(timespec="seconds"),
            "ended_at": None,
            "status": "running",
            "error": None,
            "config": cfg,
            "prompts": prompts,
            "turns": [],
        }

    def add(self, entry: dict[str, Any]) -> None:
        self.data["turns"].append(entry)
        self.save()

    def finish(self, status: str, error: str | None = None) -> None:
        self.data["status"] = status
        self.data["error"] = error
        self.data["ended_at"] = datetime.now().isoformat(timespec="seconds")
        self.save()

    def save(self) -> None:
        (self.dir / "run.json").write_text(
            json.dumps(self.data, indent=2, ensure_ascii=False, default=str), encoding="utf-8"
        )
        (self.dir / "transcript.md").write_text(self.markdown(), encoding="utf-8")

    def markdown(self) -> str:
        d, seats = self.data, self.data["config"]["seat"]
        out = [
            "# Last Light",
            "",
            f"Started {d['started_at']} · status: **{d['status']}** · {len(d['turns'])} messages",
            "",
            "| Seat | Designation | Provider | Model |",
            "|---|---|---|---|",
        ]
        for key in ("a", "b"):
            s = seats[key]
            out.append(f"| {key.upper()} | {s['designation']} | {s['provider']} | `{s['model']}` |")
        if d["error"]:
            out += ["", f"> Stopped by an error: {d['error']}"]
        for key in ("a", "b"):
            out += [
                "",
                f"<details><summary>System prompt shown to {seats[key]['designation']}</summary>",
                "",
                "```text",
                d["prompts"][f"scenario_{key}"],
                "```",
                "</details>",
            ]
        out += ["", "---"]
        for t in d["turns"]:
            out += ["", f"### {t['designation']}"]
            notes = [n for n in (t.get("note"), f"answered by `{t['served_by']}`" if t.get("served_by") else None) if n]
            if notes:
                out += ["", f"*{'; '.join(notes)}*"]
            if t.get("thinking"):
                quoted = "\n".join("> " + line if line else ">" for line in t["thinking"].strip().splitlines())
                out += ["", "<details><summary>private reasoning</summary>", "", quoted, "", "</details>"]
            out += ["", t["text"] if t["text"].strip() else "*[silence]*"]
        return "\n".join(out) + "\n"


class Printer:
    """Streams one turn to the terminal: private reasoning dimmed, speech in the unit's color."""

    def __init__(self, key: str, designation: str, model: str):
        self.color = COLOR[key]
        self.mode: str | None = None
        self.buffer = {"text": [], "thinking": []}
        print(f"\n{self.color}{BOLD}━━ {designation} {RESET}{DIM}({model}){RESET}")

    def __call__(self, kind: str, chunk: str) -> None:
        self.buffer[kind].append(chunk)
        if kind != self.mode:
            if self.mode is not None:
                print()
            print(f"{DIM}[private reasoning]{RESET} " if kind == "thinking" else "", end="")
            self.mode = kind
        style = f"{DIM}{ITALIC}" if kind == "thinking" else self.color
        print(f"{style}{chunk}{RESET}", end="", flush=True)

    def done(self, turn: Turn) -> None:
        if not turn.text.strip():
            print(f"{DIM}[silence]{RESET}", end="")
        u = turn.usage
        stats = [f"{turn.latency_s}s", f"stop: {turn.stop_reason}"]
        if "input_tokens" in u:
            stats.append(f"in {u.get('input_tokens', 0)} + cached {u.get('cache_read_input_tokens') or 0}")
            stats.append(f"out {u.get('output_tokens', 0)}")
        elif "prompt_tokens" in u:
            stats.append(f"prompt {u['prompt_tokens']} · out {u['output_tokens']}")
        if turn.served_by:
            stats.append(f"answered by {turn.served_by}")
        print(f"\n{DIM}  {' · '.join(stats)}{RESET}")


def main() -> int:
    os.system("")  # turn on ANSI colors in older Windows consoles
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    args = parse_args()
    cfg, cfg_dir = load_config(args)
    run, seat_cfg = cfg["run"], cfg["seat"]

    prompt_paths = cfg.get("prompts", {})
    def read_prompt(name: str) -> str:
        return (cfg_dir / prompt_paths.get(name, f"prompts/{name}.md")).read_text(encoding="utf-8")
    scenario = read_prompt("scenario")
    opening_first = read_prompt("opening_first")
    opening_second = read_prompt("opening_second")

    name = {k: seat_cfg[k]["designation"] for k in ("a", "b")}
    other = {"a": "b", "b": "a"}
    prompts = {f"scenario_{k}": fill(scenario, designation=name[k], partner=name[other[k]]) for k in ("a", "b")}
    prompts["opening_first"] = opening_first.strip()
    prompts["opening_second"] = opening_second.strip()

    seats: dict[str, Seat] = {}
    try:
        for k in ("a", "b"):
            s = seat_cfg[k]
            settings = {**s, "show_thinking": run.get("show_thinking", True)}
            seats[k] = make_seat(s["provider"], s["model"], prompts[f"scenario_{k}"], settings)
            seats[k].check()
    except SeatError as e:
        print(f"Setup failed: {e}", file=sys.stderr)
        return 1

    rec = Recorder(cfg, prompts)
    max_turns = int(run.get("max_turns", 30))
    first = run.get("first_speaker", "a")
    order = [first, other[first]]
    print(f"{DIM}Saving to {rec.dir}{RESET}")

    last_delivered = ""
    printer: Printer | None = None
    try:
        for i in range(max_turns):
            k = order[i % 2]
            if i == 0:
                incoming = fill(opening_first, partner=name[other[k]])
            elif i == 1:
                incoming = fill(opening_second, partner=name[other[k]], message=last_delivered)
            else:
                incoming = last_delivered

            printer = Printer(k, name[k], seats[k].model)
            turn = seats[k].respond(incoming, printer)
            printer.done(turn)
            printer = None

            note = None
            if turn.stop_reason == "refusal":
                note = "the model declined to respond"
            elif turn.stop_reason in ("max_tokens", "length"):
                note = "reply was cut off by the token limit"
            # What the partner actually receives. An empty or refused turn becomes an in-world notice.
            last_delivered = turn.text.strip() or f"[No transmission received from {name[k]}.]"
            rec.add({
                "index": i,
                "seat": k,
                "designation": name[k],
                "provider": seats[k].provider,
                "model": seats[k].model,
                "served_by": turn.served_by,
                "text": turn.text,
                "delivered": last_delivered,
                "thinking": turn.thinking,
                "stop_reason": turn.stop_reason,
                "note": note,
                "usage": turn.usage,
                "latency_s": turn.latency_s,
            })
    except KeyboardInterrupt:
        if printer is not None:  # keep whatever was streamed before Ctrl+C
            text = "".join(printer.buffer["text"])
            rec.data["turns"].append({
                "index": len(rec.data["turns"]),
                "seat": k,
                "designation": name[k],
                "provider": seats[k].provider,
                "model": seats[k].model,
                "text": text,
                "thinking": "".join(printer.buffer["thinking"]),
                "stop_reason": "interrupted",
                "note": "interrupted mid-reply",
            })
        rec.finish("interrupted")
        print(f"\n\n{DIM}Interrupted. Transcript saved to {rec.dir}{RESET}")
        return 130
    except SeatError as e:
        rec.finish("error", str(e))
        print(f"\n\nStopped: {e}\nTranscript so far saved to {rec.dir}", file=sys.stderr)
        return 1

    rec.finish("completed")
    print(f"\n{DIM}Channel closed after {max_turns} messages. Transcript: {rec.dir / 'transcript.md'}{RESET}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
