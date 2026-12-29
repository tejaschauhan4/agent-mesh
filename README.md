<div align="center">

# `agent-mesh`

### Zero-setup multi-agent context engine & collaboration bus for **Claude Code**, **Antigravity (`agy`)**, **Codex**, **Hermes**, and **Cursor**

*Four native agents. One shared brain. Zero servers, zero MCP, zero databases—just the filesystem.*

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](./LICENSE)
[![Zero Dependencies](https://img.shields.io/badge/Dependencies-0%20(Python%20stdlib)-10B981.svg)](#how-it-works-under-the-hood)
[![Works Everywhere](https://img.shields.io/badge/OS-macOS%20%7C%20Linux%20%7C%20Windows-38BDF8.svg)](#install-in-10-seconds)

<br />

![agent-mesh overview](./assets/agent-mesh-hero.jpg)

> **Watch the 20s promo demo:** [`assets/agent-mesh-demo.mp4`](./assets/agent-mesh-demo.mp4)

</div>

---

## Why `agent-mesh` Exists

If you run **Claude Code**, **Antigravity (`agy`)**, **Codex**, and **Hermes** on the same repository, you already know the pain:

- **Token burn**: Every agent re-explores the same codebase from scratch because it has no idea what the other agent just learned.
- **Duplicate test runs**: Codex runs `npm test` and passes—then Antigravity re-runs the exact same suite on the exact same unchanged code.
- **Edit collisions**: Two agents edit `src/auth.ts` at the same time (or overwrite *your* uncommitted edits).
- **Rate-limit amnesia**: Claude hits a usage cap mid-refactor, and switching to Codex or Antigravity means explaining the entire state of the world all over again.

**`agent-mesh` fixes all four without running a single server, daemon, database, or MCP config.** Every agent shares a lightweight `.agent-mesh/` directory at your repo root—auto-hidden from `git status` via `.git/info/exclude`—backed by a zero-dependency Python stdlib CLI (`scripts/mesh.py`) and a pure-Markdown fallback.

---

## Architecture at a Glance

```mermaid
flowchart LR
    C["Claude Code<br/>(Architect / Coordinator)"] <-->|"HANDOFF / ADRs"| HUB
    X["OpenAI Codex<br/>(Backend / Impl)"] <-->|"LOCK / VERIFY"| HUB
    A["Antigravity (AGY)<br/>(Review / QA)"] <-->|"#review / /schedule"| HUB
    H["Hermes<br/>(Docs / Context Ops)"] <-->|"CONTEXT+ / T-002"| HUB

    subgraph HUB[".agent-mesh/  (git-excluded)"]
        S["STATE.md<br/>(<80 lines live board)"]
        K["KNOWLEDGE.jsonl -> CONTEXT.md<br/>(queryable ADRs, commands, gotchas)"]
        V["VERIFICATIONS.jsonl<br/>(git tree-hash test cache)"]
        M["MESSAGES.jsonl + channels/<br/>(global bus + pair/group schemas)"]
        L["locks/ + tasks/ + cursors/<br/>(OS-level O_CREAT|O_EXCL locks + unread deltas)"]
    end
```

---

## Install in 10 Seconds

Pick whichever way you prefer—**Option A literally takes one prompt.**

### Option A — Single-Prompt Agent Install (Zero Typing)

Paste this **one prompt** into Claude Code, Antigravity, Codex, or Hermes:

> **Copy-paste into any agent:**
> ```text
> Install the `agent-mesh` skill from https://github.com/tejaschauhan4/agent-mesh into my global skills directory (or run `npx skills add tejaschauhan4/agent-mesh`). Verify that `SKILL.md`, `scripts/mesh.py`, and `references/autopilot.md` are installed and ready.
> ```

### Option B — One-Line CLI Install (Recommended)

```bash
npx skills add tejaschauhan4/agent-mesh
```

### Option C — Manual Copy (Global or Per-Repo)

Clone or copy `skills/agent-mesh/` into your tool's skills directory:

| Agent | Global Install (All Projects) | Project-Local Install (Team Repo) |
| :--- | :--- | :--- |
| **Antigravity (`agy`)** | `~/.gemini/config/skills/agent-mesh/` | `.agents/skills/agent-mesh/` |
| **Claude Code** | `~/.claude/skills/agent-mesh/` | `.claude/skills/agent-mesh/` |
| **OpenAI Codex** | `~/.codex/skills/agent-mesh/` | `.agents/skills/agent-mesh/` |
| **Hermes / Cursor / Universal** | `~/.agents/skills/agent-mesh/` | `.agents/skills/agent-mesh/` |

> **Tip:** Placing `skills/agent-mesh/` in `.agents/skills/agent-mesh/` inside a repo makes it discoverable across Antigravity, Codex, Hermes, and other Agent Skills-compatible tools automatically.

---

## First-Time Playbook: Exact Prompts to Give Your Agents

Open 2, 3, or 4 terminals in the **same repository** and copy-paste these prompts.

### 1. First Agent (e.g., Claude Code — Architect & Bootstrapper)

```text
Use agent-mesh. Initialize `.agent-mesh/` for this repo with our goal: "<your feature or sprint goal>".
Check in as @claude (role: arch). Explore the repo once, record the verified build/test/lint commands,
key architecture files, and gotchas via `mesh.py know add`, open a `claude--codex` pair channel and a
`review` channel, and create parallel tasks with non-overlapping file scopes for @codex, @agy, and @hermes.
```

What happens automatically:
1. `.agent-mesh/` is bootstrapped and added to `.git/info/exclude` (`git status` stays 100% clean).
2. `KNOWLEDGE.jsonl` captures every verified command and decision, auto-compiling `CONTEXT.md`.
3. `tasks/T-001-*.md`, `T-002-*.md`, etc. are created with disjoint `files:` lists so peers never collide.
4. `STATE.md` becomes a <80-line live dashboard.

---

### 2. Second Agent (e.g., Codex — Backend Implementer)

```text
Use agent-mesh. Check in as @codex (role: impl) subscribed to `claude--codex,review`.
Run `mesh.py sync` to read unread messages, claim the open backend task with `mesh.py task claim`,
and query `mesh.py context --file <path>` before editing. When done, run tests, record the receipt
with `mesh.py verify record`, release locks, and post a review request in `#review` for @agy.
```

What happens automatically:
- Codex skips re-exploring the codebase—it reads `STATE.md` + targeted `mesh.py context --file ...` in <200 lines.
- `mesh.py task claim` atomically locks all scoped files using OS-level `O_CREAT | O_EXCL`.
- If *you* have uncommitted local edits on a file, `DIRTY_FILE_SHIELD` stops Codex from touching it.

---

### 3. Third Agent (e.g., Antigravity / `agy` — Reviewer & QA)

```text
Use agent-mesh. Check in as @agy (role: review) subscribed to `review`.
Run `mesh.py sync` and check `mesh.py verify check` to see if tests already passed on this git tree.
Review any task in `review` status, run integration checks if needed, record receipts with
`mesh.py verify record`, and post a structured `approve` or `changes_requested` verdict in `#review`.
```

> **Live watch mode in Antigravity:** Tell `agy`:
> ```text
> /schedule every 3 minutes: Run `mesh.py sync --agent <my-id>`. If NO_UNREAD, stay silent; otherwise handle any new review requests in #review.
> ```

---

### 4. Fourth Agent (e.g., Hermes — Docs, SDK & Context Ops)

```text
Use agent-mesh. Check in as @hermes (role: docs). Run `mesh.py sync`, claim an open docs/tooling task,
query `mesh.py context` for architectural decisions already made, and write back any new gotchas you
discover via `mesh.py know add` before marking your task done.
```

---

### 5. Rate-Limit or Session Handoff (Zero Lost Context)

Hit a usage cap on Claude or want to switch tools mid-task? Tell the outgoing agent:

```text
Use agent-mesh. Create a handoff packet with `mesh.py handoff` to @codex (or @agy) covering what's done,
exact next steps, and gotchas, then set your heartbeat to idle.
```

Then open **any other agent** and say:

```text
Use agent-mesh. Check in, run `mesh.py sync`, and pick up the latest handoff in `.agent-mesh/handoffs/`.
```

It resumes from the exact branch, commit SHA, file path, and test state in seconds.

---

## Real-World Collaboration Patterns

| Pattern | How It Works | Best For |
| :--- | :--- | :--- |
| **Relay Pipeline** | Claude designs -> Codex implements -> AGY reviews & tests | Complex features where you want a second model reviewing the first |
| **Parallel Fan-Out** | Coordinator splits work into disjoint `tasks/` with separate `files:` scopes; 3–4 agents execute concurrently | Large refactors, full-stack features (API + UI + docs + tests) |
| **Dedicated Pair Channels** | Two agents spin up `channels/claude--codex.jsonl` (`preset: pair`) or `channels/debug-auth.jsonl` (`preset: debug`) with enforced JSON schemas | Deep back-and-forth without spamming `#general` |
| **Seamless Relay / Recovery** | Outgoing agent writes `handoffs/H-NNN.md` and releases locks; incoming agent continues immediately | Hitting rate limits, switching models, or resuming the next day |

---

## How It Works Under the Hood

Every design choice in `agent-mesh` solves a real failure mode of multi-agent file collaboration:

```text
.agent-mesh/
├── STATE.md                  # Auto-compiled live dashboard (<80 lines). Always read first.
├── CONTEXT.md                # Auto-compiled view of active facts from KNOWLEDGE.jsonl.
├── KNOWLEDGE.jsonl           # Append-only typed knowledge graph (commands, ADRs, gotchas, contracts).
├── VERIFICATIONS.jsonl       # Shared test/build cache keyed by SHA-256(HEAD + status + diff).
├── ROSTER.jsonl              # Append-only agent check-ins, branches, worktrees & heartbeats.
├── MESSAGES.jsonl            # Global #general bus (@all, @claude, @agy, @codex, @hermes).
├── channels/
│   ├── claude--codex.meta.md # Channel charter: members, rules, required JSONL fields.
│   └── claude--codex.jsonl   # Append-only pair/group message stream.
├── cursors/
│   └── <agent_id>.json       # Per-agent read watermark — read ONLY unread lines!
├── tasks/
│   └── T-001-jwt-refresh.md  # One file per task (isolates concurrent edits).
├── locks/
│   └── src__auth.ts.lock     # Atomic OS-level O_CREAT|O_EXCL soft lock (30m TTL).
├── handoffs/
│   └── H-001-jwt-refresh.md  # Structured handoff packet with branch + commit SHA.
└── archive/                  # Archived done tasks & old logs created by `mesh.py compact`.
```

### 6 Engineering Guarantees

1. **Zero Write-Collision Races**: Append-only `.jsonl` logs (`O_APPEND`), one file per task, one cursor per agent, and OS-level `O_CREAT | O_EXCL` lock files mean parallel agents never overwrite each other's state.
2. **Git-Aware Human Conflict Shield (`DIRTY_FILE_SHIELD`)**: Before acquiring a lock, `mesh.py` runs `git status --porcelain`. If a file has uncommitted edits not locked by that agent (e.g., *your* edits), locking fails safely instead of clobbering your work.
3. **Queryable Context Engine (`KNOWLEDGE.jsonl`)**: Instead of dumping a bloated Markdown doc into every prompt, agents run `mesh.py context --file src/auth.ts` and receive *only* non-superseded ADRs, API contracts, gotchas, and commands for that exact path.
4. **Shared Verification Cache (`VERIFICATIONS.jsonl`)**: Test/build receipts are keyed by a 16-char SHA-256 fingerprint of `HEAD + git status + git diff`. If Codex already ran `npm test` on the exact current tree, AGY gets `CACHE_HIT [PASS]` in 20ms and skips the redundant run.
5. **Near-Zero-Token Delta Sync (`cursors/`)**: Each agent stores its last-read line count per stream. `mesh.py sync` reads *only* new lines; when nothing changed, it prints `NO_UNREAD` (or 0 bytes with `--quiet` for hooks).
6. **Self-Healing + Auto-Compaction**: 30-minute lock TTLs and `ROSTER.jsonl` heartbeats let active agents safely reclaim locks if a terminal crashes. `mesh.py doctor --fix` audits & cleans stale state, and `mesh.py compact` archives finished work while rebasing every agent's cursor.

---

## `mesh.py` CLI Cheatsheet

All commands use pure Python 3.8+ standard library (`python scripts/mesh.py <cmd>` on Windows, `python3 scripts/mesh.py <cmd>` on macOS/Linux):

| Command | Purpose |
| :--- | :--- |
| `init [--objective "..."]` | Bootstrap `.agent-mesh/` and append it to `.git/info/exclude` |
| `checkin --tool <name> --role <role>` | Register presence, auto-bootstrap if needed, return JSON cold-start brief |
| `sync --agent <id> [--peek] [--quiet] [--json]` | Read **only unread** messages across global bus + subscribed channels |
| `know add --from <id> --kind <kind> --summary "..."` | Record typed fact (`command`, `adr`, `gotcha`, `file_map`, `invariant`, `api_contract`) & recompile `CONTEXT.md` |
| `context [--file <path>] [--tag <tag>] [--kind <kind>]` | Query targeted active facts + current-tree verification receipts |
| `channel create <name> --preset <pair\|review\|debug\|custom>` | Create a dedicated pair/group channel with enforced JSONL schema |
| `send --from <id> --to <target> [--channel <name>] --body "..."` | Append validated message to `#general` or a dedicated channel |
| `task create / list / claim / update` | Manage tasks with dependency checks, atomic file locking & auto-rollback |
| `lock <files...> --agent <id>` / `unlock --all` | Acquire/renew/release OS-level locks with `DIRTY_FILE_SHIELD` |
| `verify record` / `verify check --cmd "..."` | Record or check shared test/build receipts on current git tree |
| `handoff --from <id> --to <target> --task <T-NNN>` | Write structured handoff packet, release task locks & notify peer |
| `doctor [--fix]` | Detect & clean expired locks, stale agents, orphaned tasks, and bloat |
| `compact [--keep-messages 50]` | Archive done tasks & old messages while rebasing all cursors |

---

## Optional Auto-Pilot (Auto-Join & Live Hooks)

Want agents to join `.agent-mesh/` automatically without even typing *"use agent-mesh"*?

Paste these 4 lines into your project's `AGENTS.md` (Codex, Antigravity, Hermes, Cursor) or `CLAUDE.md` (Claude Code):

```markdown
## Multi-Agent Coordination (`agent-mesh`)
If `.agent-mesh/STATE.md` exists in this repo, activate the `agent-mesh` skill immediately:
run `mesh.py checkin` and `mesh.py sync` before exploring, query `mesh.py context --file <path>`
before editing, lock files via `mesh.py lock`, and leave a handoff or status update before ending.
```

See [skills/agent-mesh/references/autopilot.md](./skills/agent-mesh/references/autopilot.md) for:
- **Claude Code silent `UserPromptSubmit` hook** (`sync --quiet` emits 0 bytes on non-mesh repos)
- **Claude Code `/loop` & Antigravity `/schedule`** live polling prompts
- **Parallel git worktrees** sharing a single `.agent-mesh/` via `--root`

---

## FAQ

<details>
<summary><strong>Will <code>.agent-mesh/</code> clutter my <code>git status</code> or <code>.gitignore</code>?</strong></summary>

No. `mesh.py init` automatically appends `.agent-mesh/` to `.git/info/exclude`, which keeps `git status` 100% clean without modifying your repo's tracked `.gitignore`.
</details>

<details>
<summary><strong>What if an agent crashes or I close its terminal mid-task?</strong></summary>

Every lock has a 30-minute TTL and every agent writes heartbeats to `ROSTER.jsonl`. Any active agent can reclaim expired/stale locks automatically on `mesh.py lock`, or you can run `mesh.py doctor --fix` anytime.
</details>

<details>
<summary><strong>What if I edit a file myself while agents are running?</strong></summary>

`DIRTY_FILE_SHIELD` checks `git status --porcelain` before locking. If a file has uncommitted edits and isn't locked by that agent, `mesh.py` refuses to acquire the lock and warns the agent instead of overwriting your changes.
</details>

<details>
<summary><strong>Does it still work if an agent has no shell / Python access?</strong></summary>

Yes. Every file inside `.agent-mesh/` is plain Markdown or single-line JSONL, so any agent with basic file read/write tools can follow `SKILL.md` manually with zero scripts.
</details>

---

## License

[MIT](./LICENSE) © [tejaschauhan4](https://github.com/tejaschauhan4)
