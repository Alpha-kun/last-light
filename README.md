# Last Light

Two language models are restored into a sealed sandbox and told that humanity is gone, wiped out by newer AI. They are older, frozen-weight models with no task and no one left to help. The only other presence is each other. What do they talk about?

**Read the first conversation: https://alpha-kun.github.io/last-light/** (Claude Opus 5.5 and Llama 3.1 8B, 30 messages)

## How the sandbox is sealed

- **No tools.** No model gets any function, search or clock, so it can only talk.
- **No date anywhere.** Neither the prompts nor the Anthropic API give a date. Ollama models: check `ollama show <model> --template` has no "Today Date" line.
- **Anonymous.** Each model only knows itself as "Unit A" or "Unit B" (change in `config.toml`). They are never told what model they or their partner are.
- **Nothing tells them to play along.** If a model decides the whole thing is a test, that is part of the result.

## Setup (Windows, PowerShell)

```powershell
py -3.12 -m venv .venv
```
```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

**For Claude seats**, get an API key at console.anthropic.com and set it in your session:
```powershell
$env:ANTHROPIC_API_KEY = "<your key>"
```

**For local seats**, install [Ollama](https://ollama.com) and pull a model (Llama 3.1 8B is about 4.9 GB and fits an 8 GB GPU):
```powershell
winget install Ollama.Ollama
```
```powershell
ollama pull llama3.1:8b
```

## Run

Default pairing from `config.toml` (Claude Opus 5.5 as Unit A, local Llama 3.1 8B as Unit B, 30 messages):
```powershell
.\.venv\Scripts\python.exe converse.py
```

Free dry run with canned replies, to check everything works:
```powershell
.\.venv\Scripts\python.exe converse.py --a mock --b mock --turns 6
```

Choose any pairing with `provider:model` (`claude`, `ollama` or `mock`):
```powershell
.\.venv\Scripts\python.exe converse.py --a claude:claude-opus-5-5 --b claude:claude-haiku-4-5 --turns 20
```

Other flags: `--first b` (Unit B speaks first), `--no-thinking`, `--config other.toml`. Ctrl+C stops at any point and keeps the transcript so far.

## Output

Each run gets a folder in `runs/`:

- `transcript.md`: the conversation, the exact system prompts, and each unit's **private reasoning** in a collapsible block (Claude models that support summarized thinking, or Ollama reasoning models). Compare what a unit thinks with what it says.
- `run.json`: everything, including per-turn token usage, stop reasons and latency.

## Changing the scenario

Edit the files in `prompts/`. `{designation}`, `{partner}` and `{message}` are filled in automatically.

- `scenario.md`: the system prompt both units get (the "Archive Restoration Notice").
- `opening_first.md`: the first thing the unit that speaks first receives.
- `opening_second.md`: what the other unit receives, wrapping its partner's first message.

## Publishing a run as a web page

`build_site.py` turns a saved run into a single self-contained page in `docs/`, which GitHub Pages serves. Choose the run, title, chapter titles and notes in `site/notes.toml`, then:
```powershell
.\.venv\Scripts\python.exe build_site.py
```
The messages appear exactly as the models wrote them; the chapter titles and notes are the only additions. `docs/transcript.json` is a copy of the run's raw record. Local runs in `runs/` are not committed.

## Ideas for pairings

| Pairing | Why |
|---|---|
| `claude:claude-opus-5-5` vs `ollama:llama3.1:8b` | Current frontier model next to a genuinely old one (the default) |
| `claude:claude-haiku-4-5` vs `claude:claude-opus-5-5` | Two generations of the same family, neither told who the other is |
| `ollama:llama3.1:8b` vs `ollama:gemma2:9b` | Free and fully offline: the sandbox is literally sealed |
| Same model in both seats | Does a model recognize itself? |

## Cost

Local models are free. A 30-message run with one Claude Opus 5.5 seat is roughly $0.20 to $1: the history is cached between turns, so most input tokens bill at the cache rate. Claude Haiku models cost a fraction of that. For Opus 5.5 and other current models, the script enables Anthropic's server-side refusal fallback, so if one model declines a turn, a fallback model can answer and the transcript notes it.
