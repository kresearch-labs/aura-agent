<div align="center">

<img src="assets/aura-logo.png" alt="Aura" width="140">

# Aura

## The AI agent that shows its receipts.

**Every action through one audited gate. Every edit verified on disk. Every claim checked before you see it.<br>Any model, on your own machine — and it remembers what it learns.**

[![License](https://img.shields.io/badge/license-Apache%202.0-2a6f97?style=for-the-badge)](LICENSE)
[![Python](https://img.shields.io/badge/python-3.11%2B-2a6f97?style=for-the-badge)](pyproject.toml)
[![Platforms](https://img.shields.io/badge/Windows%20·%20macOS%20·%20Linux%20·%20Docker-2a6f97?style=for-the-badge)](#-quick-start)
[![SWE-bench Verified](https://img.shields.io/badge/SWE--bench%20Verified-89.0%25-3fb950?style=for-the-badge)](#-proof-not-promises)
[![Persona paper DOI](https://zenodo.org/badge/DOI/10.5281/zenodo.24145734.svg)](https://doi.org/10.5281/zenodo.24145734)
[![Logbook paper DOI](https://zenodo.org/badge/DOI/10.5281/zenodo.25215222.svg)](https://doi.org/10.5281/zenodo.25215222)

[**Quick start**](#-quick-start) · [**Why Aura**](#-why-aura) · [**What it can do**](#-what-it-can-do) · [**Teams**](#-aura-teams) · [**Guide**](docs/simple/GUIDE.md) · [**Persona**](https://github.com/kresearch-labs/Persona) · [**Persona paper**](https://doi.org/10.5281/zenodo.24145734) · [**Logbook paper**](https://doi.org/10.5281/zenodo.25215222)

<br>

<img src="assets/demo.svg" alt="Aura fixes a failing test: edits are verified on disk, tests run, the answer's claims are re-checked, git push waits for your approval, and the run ends in a hash-chained receipt" width="840">

<sub>Illustrative session.</sub>

</div>

<br>

AI agents are powerful and hard to trust. They say "done" when nothing changed, run commands you never saw, wander outside the folder you gave them, and forget yesterday's correction by tomorrow.

**Aura is built so you don't have to take its word for anything.** Safety lives in code, not in the prompt: a mediator outside the model checks every tool call against your scope and rules. Every file write is re-read from disk. Before Aura answers, it re-runs the checks its answer rests on. Every run ends in a tamper-evident receipt. And it runs on the model you choose — a cloud API, or fully local on your own hardware.

## ⚡ Quick start

**macOS · Linux · WSL**

```bash
curl -fsSL https://github.com/kresearch-labs/aura-agent/releases/latest/download/install.sh | sh
```

**Windows (PowerShell)**

```powershell
irm https://github.com/kresearch-labs/aura-agent/releases/latest/download/install.ps1 | iex
```

Want new things first? The [beta path](docs/GUIDE.md) has its own command, and `aura update --beta` or `--stable` switches at any time.

**Then open Aura** — the desktop app, or the terminal. Both are the same Aura, with the same chats.

```bash
aura app     # the desktop app
aura chat    # in the terminal
```

One command, every platform. The installer brings its own Python, refuses any package that doesn't match the release's checksums, and changes nothing outside `~/.aura` except the `aura` command in `~/.local/bin` (and, if that folder isn't on PATH yet, adds it: your user PATH on Windows, your shell's start-up file elsewhere). It ends in `aura setup` — point Aura at Ollama, vLLM, LM Studio, llama.cpp or any OpenAI-compatible API and you're working. From a clone, Docker, `pip`, updates and uninstall: [Guide → Install](docs/simple/GUIDE.md#-install-in-detail).

## 🖥️ Desktop app

<img src="assets/desktop.png" alt="Aura's desktop app: chats and projects on the left, the conversation in the middle, the work panel on the right" width="840">

It comes with the install: there is nothing more to download. Type `aura app`, and it opens in your browser. It runs on your computer, and everything you do in it is there in the terminal too: chats, projects, settings and profiles.

To start in one project, open it from that folder: `cd my-project && aura app`. More: [the desktop app](docs/DESKTOP.md).

## 🏆 Why Aura

| | A typical AI agent | **Aura** |
|---|---|---|
| Says "done" | You hope it's true | Every write re-read from disk; tests and the answer's own reads re-run before it replies |
| Where safety lives | In the prompt, where the model can talk its way past it | In code: one mediator gates every tool call, property-tested |
| What it ran | Scroll back and guess | A hash-chained receipt for every run; `aura receipts-verify` finds any edited or missing link |
| Risky actions | Runs them, or asks about everything | Asks only for what can't be undone or leaves your machine — and runs exactly what you approved |
| Your folder | Its playground | Its boundary: files, commands and network reach are limited to what you allow |
| Its claims | Unchecked | Each claim graded supported / unverified / contradicted; results need proof to enter a report |
| Secrets | Pasted into context | OS keychain or AES-256 vault; tool output scrubbed before the model sees it; receipts keep names, never values |
| Your model | Theirs | Yours — any OpenAI-compatible endpoint, swap any day |
| Yesterday's lesson | Gone | Kept — Persona remembers what you confirm |
| A long chat | Summarised away; old facts creep back | Kept word for word — Logbook links each change to what it changes, so the answer uses the newest fact |

## 🧰 What it can do

<table>
<tr>
<td width="50%" valign="top">

### 🛠️ Real work in your project
Reads, edits, refactors and tests code in the folder you start it in. A diff for every edit, `/undo` for every write, `/rewind` to take the chat back to an earlier point (`/rewind files` for the files), checkpoints you can resume exactly as they were.

</td>
<td width="50%" valign="top">

### 🔍 Research that checks itself
Searches the web, papers, code and Q&A sites with no setup, or with your own search keys. Before it answers, every link it cites is checked as really opened and every quote as really on the page.

</td>
</tr>
<tr>
<td valign="top">

### ✋ You decide how much it may do
Three autonomy levels, from "ask before every write" to "never ask". Approvals appear as cards with the real change previewed. Irreversible actions can never be pre-approved.

</td>
<td valign="top">

### 🧠 Remembers what it learns
With [Persona](https://github.com/kresearch-labs/Persona) inside, Aura briefs each task with what worked and what failed before, cites the cases, and learns from outcomes you confirm — kept as plain data you can read and correct, even when you switch models. Its memory of your chats is Logbook: every exchange kept word for word, each change linked to what it changes, and what is true now worked out before it answers.

</td>
</tr>
<tr>
<td valign="top">

### ⚙️ Works while you're away
Parallel helpers with `aura fleet`, scheduled jobs with `aura cron`, background servers and watchers it starts, waits for, and always cleans up — even after a crash.

</td>
<td valign="top">

### 🔌 Extends safely
MCP servers, your own slash commands and skills, and signed skill packs that load only after you trust them — and stay inside the limits their manifest declares.

</td>
</tr>
<tr>
<td valign="top">

### 🗂️ Separate desks for separate work
Profiles keep their own models, keys, settings and projects apart. Every chat remembers its model, budget, mode and switches, and comes back exactly as it was.

</td>
<td valign="top">

### 📏 Measures itself
`aura eval` runs a built-in suite of 20 small real-world tasks on your model; `aura eval compare` shows what a change fixed or broke.

</td>
</tr>
<tr>
<td valign="top">

### 📄 Everyday work, not only code
Makes Word, Excel and PowerPoint files itself, with nothing to install, and spreadsheet totals are live formulas. For a letter, a budget, a CV, slides, a trip, meeting notes, comparing offers or tidying files it uses its own short skill and says so (`/skills everyday off` stops that).

</td>
<td valign="top">

### 🧭 Finds a way
When a program or a part is missing, Aura looks for a way to get it and asks you first, instead of stopping at "I can't". `/findaway off` switches it off.

</td>
</tr>
</table>

## 👥 Aura Teams

**Work with other people on one project — each person with their own Aura.**

<img src="assets/teams-board.png" alt="The Aura Teams board: tasks in columns, each card showing who has it and what their Aura is doing now" width="840">

One computer on your network hosts the team's hub; everyone opens it in a browser. No cloud account, no outside server.

- **Name a task, Aura does the rest.** Say *"#3 fix the login"* — Aura works on its own branch, tells the hub which files it touched and whether the tests passed, and marks the task done when it's finished.
- **Everyone's work, live.** The board shows what each person's Aura is doing right now; Flow puts everyone's work on one timeline; when two Auras touch the same file, both see it before it becomes a conflict.
- **Chat built in.** Rooms per project and direct messages, with pictures and files.
- **You decide who sees what.** Roles per project, and switches per person — turn off Chat or Tree for one person in one project only.
- **Only work facts are shared.** File names, test results and finished tasks reach the hub. Your chat with Aura, your code and your secrets stay on your computer.

**Start it:** tell Aura *"set up Teams"*. Details in the [Guide](docs/simple/GUIDE.md#-aura-teams).

## 📊 Proof, not promises

Measured on one consumer PC with a low-cost flash model (GLM-5.3 Flash), with everything released:

- **SWE-bench Verified: 89.0%** (445/500) — Aura, a general-purpose agent used unchanged, with Persona inside; 88.0% without it. With Persona it took 7.8% fewer steps and used 11.5% fewer tokens (424 paired tasks); the accuracy difference is not significant.
- **1,000 paired runs**, 24 official grade reports, every receipt and session tape: [persona-evidence](https://github.com/kresearch-labs/persona-evidence). `python recompute_swe_totals.py` reproduces the headline. The paper: [https://doi.org/10.5281/zenodo.24145734](https://doi.org/10.5281/zenodo.24145734).
- **Long-term memory (Logbook):** STALE **70.75%** (1,200 questions), MEME **78.85%** (100 episodes), LongMemEval-S **90.40%** (500 questions) — one configuration, graded by Kimi-K3 (not the graders the benchmark papers used). Every answer, every step of every question and scripts that recompute every number: [aura-memory-evidence](https://github.com/kresearch-labs/aura-memory-evidence). The paper: [https://doi.org/10.5281/zenodo.25215222](https://doi.org/10.5281/zenodo.25215222).

## ⌨️ Daily commands

| Command | What it does |
|---|---|
| `/help` | every command, grouped, with usage |
| `/model` | hot-swap the model (live picker from your endpoint) |
| `/status` | mode, model, context, spend |
| `/receipt` · `/audit` | what this run did, and the full action chain |
| `/undo` · `/rewind` | take back an edit, or take the chat back to an earlier point (`/rewind files`: the files) |
| `/findings` | recorded results and their proof status |
| `/sandbox` | the command box: on/off, auto-allow — what it may reach |
| `/storage` | what Aura's own files take up; opt-in sweep, preview first |
| `/memory` | how Aura remembers this chat; `/memory forget <words>` to forget something |
| `/persona` | the pblocks helping in this chat |
| `/exit` | save a checkpoint and leave |

Type `/` for the menu; TAB completes. Something failed? `aura doctor`.

## ❓ FAQ

**Does my code leave my machine?** Only what goes to the model server you chose. With a local model, the only traffic is web research — search words to open sources like DuckDuckGo and Wikipedia — and `/web open off` stops that too.

**Which models work?** Any OpenAI-compatible endpoint: Ollama, vLLM, LM Studio, llama.cpp, or a cloud API. Switch mid-chat with `/model`.

**Can it break things?** Every write is snapshotted for `/undo`, its file tools can't reach outside your project, and anything irreversible waits for your yes. Shell commands run in a sandbox: on macOS and Linux they can write only to your project and temp folders, with the network off unless you allow it (on Linux this uses bubblewrap or the kernel's Landlock, whichever the system has); on Windows the boundary is weaker unless you add Microsoft's process container or Docker. `aura doctor` says what you have.

**Where are the details?** In the [Guide](docs/simple/GUIDE.md) (or [the full text](docs/GUIDE.md)): profiles, keys, network scope, research sources, the trust architecture, scheduling, skills and measuring.

## 💬 Ideas and feedback

Aura gets better from what people tell it. Every idea is read.

- **An idea, a wish, something that felt wrong?** Share it in [Discussions → Ideas](https://github.com/kresearch-labs/aura-agent/discussions/categories/ideas).
- **A question?** Ask in [Discussions → Q&A](https://github.com/kresearch-labs/aura-agent/discussions/categories/q-a).
- **Inside Aura:** type `/feedback <what you'd change>` — it opens a GitHub page with your words filled in; paths and secrets are removed first, and nothing is posted until you press Create.
- **A bug?** [Open an issue](https://github.com/kresearch-labs/aura-agent/issues/new/choose).

## 🤝 Contributing

Bug reports, fixes and ideas are welcome — see [CONTRIBUTING.md](CONTRIBUTING.md). Found a security problem? Please report it privately: [SECURITY.md](SECURITY.md).

## 📝 Cite

The papers: *Persona: A Growable Personality Layer That Turns Any Agent Into a Companion That Learns You* — [https://doi.org/10.5281/zenodo.24145734](https://doi.org/10.5281/zenodo.24145734) · *Logbook: Long-Term Agent Memory Built on the Conversation Itself* — [https://doi.org/10.5281/zenodo.25215222](https://doi.org/10.5281/zenodo.25215222)

```bibtex
@misc{king2026persona,
  title     = {Persona: A Growable Personality Layer That Turns Any Agent Into a Companion That Learns You},
  author    = {King},
  year      = {2026},
  publisher = {Zenodo},
  doi       = {10.5281/zenodo.24145734},
  url       = {https://doi.org/10.5281/zenodo.24145734}
}

@misc{king2026logbook,
  title     = {Logbook: Long-Term Agent Memory Built on the Conversation Itself},
  author    = {King},
  year      = {2026},
  publisher = {Zenodo},
  doi       = {10.5281/zenodo.25215222},
  url       = {https://doi.org/10.5281/zenodo.25215222}
}
```

## 📄 License

Apache 2.0 — see [LICENSE](LICENSE).

---

<div align="center"><sub>Built by <b>King</b></sub></div>
