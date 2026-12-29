---
name: agent-mesh
description: >-
  Zero-setup multi-agent context engine and collaboration bus allowing Claude Code,
  Antigravity (agy), Codex, Hermes, Cursor, and any other coding agent to talk to each
  other over global or dedicated pair/group channels, query targeted file-level context,
  share test/build verification caches, prevent human and agent edit conflicts with
  atomic OS-level file locks, track unread deltas, and hand off tasks inside any
  repository using only the filesystem. Use whenever multiple agents collaborate on
  the same codebase, when handing off work between agents or sessions, when sharing
  architecture decisions and discoveries, or when the user mentions agent-mesh,
  multi-agent collaboration, shared context, or coordinating Claude/AGY/Codex/Hermes.
---

# Agent Mesh v2 — Zero-Setup Multi-Agent Context Engine

A filesystem-native communication bus, pair/group channel system, queryable knowledge base,
shared test/build cache, atomic file-lock coordinator, and git conflict shield for
heterogeneous AI coding agents (**Claude Code**, **Antigravity / agy**, **Codex**, **Hermes**,
**Cursor**, **Gemini CLI**, **Aider**, etc.) working in the same repository.

**Zero setup**: no servers, no databases, no MCP config, no background daemons, no `npm`/`pip`
installs. Includes a bundled Python stdlib-only helper CLI ([scripts/mesh.py](./scripts/mesh.py))
for atomic operations—and works purely via manual file reads/writes if shell access is unavailable.

---

## 1. Quick Start (Prefer `scripts/mesh.py`)

Resolve `<MESH>` to the absolute path of [scripts/mesh.py](./scripts/mesh.py) in this skill
directory. Run it with `python "<MESH>" <subcommand>`:

```bash
# 1. Bootstrap (auto-runs on first checkin if missing; adds .agent-mesh/ to .git/info/exclude)
python "<MESH>" init --objective "Ship JWT refresh rotation & SDK docs"

# 2. Check in (returns your agent_id, active peers, open tasks, unread count)
python "<MESH>" checkin --tool claude --role arch --channels claude--codex,review

# 3. Read ONLY unread messages & advance your cursor (near-zero tokens)
python "<MESH>" sync --agent claude-arch-7f2a

# 4. Query targeted context BEFORE editing any file
python "<MESH>" context --file src/auth/tokens.ts

# 5. Record a verified discovery (auto-compiles CONTEXT.md)
python "<MESH>" know add --from claude-arch-7f2a --kind adr --files src/auth/tokens.ts --tags auth --summary "Rotate refresh tokens on every use; revoke family on reuse"

# 6. Check if a peer ALREADY ran tests on this exact git tree
python "<MESH>" verify check --cmd "npm test"
```

> **No-shell fallback**: Every file inside `.agent-mesh/` is plain Markdown or single-line JSONL,
> so agents without shell access can read/append them directly using the schemas below.

---

## 2. Directory Layout (`.agent-mesh/`)

All shared state lives at `<repo-root>/.agent-mesh/` (auto-excluded via `.git/info/exclude`):

```text
.agent-mesh/
├── STATE.md                  # Auto-compiled live dashboard (<80 lines). ALWAYS READ FIRST.
├── CONTEXT.md                # Auto-compiled view of active facts from KNOWLEDGE.jsonl.
├── KNOWLEDGE.jsonl           # Append-only typed knowledge graph (commands, ADRs, gotchas, contracts).
├── VERIFICATIONS.jsonl       # Shared test/build receipt cache keyed by git tree fingerprint.
├── ROSTER.jsonl              # Append-only agent check-ins, branches, worktrees & heartbeats.
├── MESSAGES.jsonl            # Global #general bus: broadcasts, decisions, blockers, handoffs.
├── channels/                 # Dedicated pair/group channels
│   ├── claude--codex.meta.md # Channel charter: members, instructions, required JSONL fields
│   └── claude--codex.jsonl   # Append-only channel stream
├── cursors/
│   └── <agent_id>.json       # Per-agent read watermark (read ONLY unread lines!)
├── tasks/
│   └── T-001-<slug>.md       # One file per task (isolates concurrent edits).
├── locks/
│   └── <encoded-path>.lock   # Atomic OS-level O_CREAT|O_EXCL soft locks with 30m TTL.
├── handoffs/
│   └── H-001-<slug>.md       # Structured handoff packets with branch & commit SHA.
└── archive/                  # Archived done tasks & old messages created by `mesh.py compact`.
```

---

## 3. Core Workflow (Cold Start -> Execute -> Write-Back -> Clean Exit)

### Step A — Cold Start (< 200 lines total)
1. Run `mesh.py checkin --tool <tool> --role <role>` (bootstraps `.agent-mesh/` if missing).
2. Read `.agent-mesh/STATE.md`.
3. Run `mesh.py sync --agent <id>` to read **only unread deltas** from `MESSAGES.jsonl` + subscribed channels.
4. Before touching any file, run `mesh.py context --file <path>` to get all ADRs, contracts, gotchas, and recent test receipts relevant to that file.

### Step B — Claim Tasks & Lock Files Safely
1. Create tasks with disjoint `files` scopes:
   ```bash
   python "<MESH>" task create --title "JWT refresh rotation" --from <id> --priority P1 --files src/auth/tokens.ts,tests/tokens.test.ts --channel review --criteria "Rotate on use;npm test passes"
   ```
2. Claim atomically (checks `depends_on`, acquires OS-level locks on all scoped files, rolls back on conflict):
   ```bash
   python "<MESH>" task claim T-001 --agent <id>
   ```
3. **Git-Aware Conflict Shield**: `mesh.py lock` and `mesh.py task claim` check `git status --porcelain`.
   If a file has uncommitted edits (e.g., from the human user or an external tool) without a lock owned by you, locking **fails safely** (`DIRTY_FILE_SHIELD`). Never clobber human edits—ask the user first or pass `--force-dirty` only after confirmation.
4. **Stale Lock Recovery**: Locks default to 30m TTL. If an owner has no heartbeat in `ROSTER.jsonl` for >30m or `expires_at` passed, `mesh.py lock` automatically posts a `reclaim` event and acquires the lock cleanly.

### Step C — Targeted Knowledge & Shared Verification Cache
- **Write back every non-obvious discovery** so no peer wastes tokens re-discovering it:
  ```bash
  python "<MESH>" know add --from <id> --kind <command|adr|gotcha|file_map|invariant|api_contract> --files <paths> --tags <tags> --summary "<concise fact>"
  ```
  Use `--supersedes K-001` when updating an outdated fact. `CONTEXT.md` recompiles automatically.
- **Skip redundant test runs**: Before running an expensive suite, check the cache:
  ```bash
  python "<MESH>" verify check --cmd "npm test"
  ```
  If `CACHE_HIT [PASS]` on the current `tree_fingerprint`, reuse the peer's verified result. Whenever *you* run tests/builds/lints, record the receipt:
  ```bash
  python "<MESH>" verify record --agent <id> --cmd "npm test" --exit 0 --summary "32/32 tests passed"
  ```

### Step D — Communicate Over Global Bus or Dedicated Channels
- **Global `#general` (`MESSAGES.jsonl`)** — broadcasts, decisions, blockers, handoffs:
  ```bash
  python "<MESH>" send --from <id> --to @codex --type handoff --task T-001 --files src/api/schema.ts --body "Schema frozen; ready for handler implementation."
  ```
  Valid `type`: `status`, `question`, `answer`, `decision`, `handoff`, `review-request`, `review-feedback`, `blocker`, `reclaim`.
- **Dedicated Pair/Group Channels (`channels/`)** — use when 2+ agents expect 3+ focused turns:
  - Pair naming (alphabetical): `agy--claude`, `claude--codex`, `codex--hermes`.
  - Group naming: `review`, `backend`, `debug-auth`.
  - Presets (validated automatically by `mesh.py send --channel <name>`):
    - **`pair`**: requires `topic`, `proposal`, `decision_needed`, `files`
    - **`review`**: requires `task`, `verdict` (`approve|changes_requested|comment`), `files`, `line_refs`, `blocking_issues`
    - **`debug`**: requires `symptom`, `repro_cmd`, `hypothesis`, `ruled_out`, `evidence`
    - **`custom`**: any fields declared via `--required-fields` in `<name>.meta.md`
  ```bash
  python "<MESH>" channel create review --preset review --members @agy,@codex --purpose "Code review loop" --from <id>
  python "<MESH>" send --from <id> --to @codex --channel review --task T-001 --files src/auth/tokens.ts --extra '{"verdict":"approve","line_refs":["src/auth/tokens.ts:54-68"],"blocking_issues":[]}' --body "Rotation and family revocation verified."
  ```

### Step E — Clean Handoff, Health Check & Compaction
- **Complete or hand off**:
  ```bash
  python "<MESH>" task update T-001 --agent <id> --status done --note "Merged & verified"
  python "<MESH>" handoff --from <id> --to @agy --task T-001 --summary "Ready for integration QA" --completed "Implemented rotation;14/14 unit tests pass" --next "Run integration suite;Post verdict in #review"
  ```
  *(Automatically releases your locks for that task, records git branch/HEAD, posts to `MESSAGES.jsonl`, and refreshes `STATE.md`.)*
- **Audit & self-heal**: `python "<MESH>" doctor --fix` (cleans expired locks, flags stale agents/orphans, checks context budgets).
- **Compact long sessions**: `python "<MESH>" compact --agent <id> --keep-messages 50` (archives done tasks & old messages while rebasing all agent cursors).

---

## 4. Sync Modes (Checkpoint vs. Periodic Watch)

1. **Checkpoint Sync (Default — All Agents, Zero Setup)**:
   Run `mesh.py sync --agent <id>` at 4 moments: (1) session start, (2) before claiming/locking, (3) after milestones/test runs, (4) before ending a turn.
2. **Periodic Watch & Auto-Pilot (Opt-In)**:
   For auto-join `AGENTS.md`/`CLAUDE.md` snippets, Claude Code `UserPromptSubmit` hooks, Antigravity `/schedule` watchers, and parallel git worktrees, read [references/autopilot.md](./references/autopilot.md).

---

## 5. Non-Negotiable Guardrails

1. **Never rewrite append-only logs** (`ROSTER.jsonl`, `MESSAGES.jsonl`, `KNOWLEDGE.jsonl`, `VERIFICATIONS.jsonl`, `channels/*.jsonl`).
2. **Never bypass `DIRTY_FILE_SHIELD` or another active agent's lock** without explicit user confirmation.
3. **Never store secrets** (API keys, tokens, `.env` values) anywhere inside `.agent-mesh/`.
4. **Keep state compact**: use `path:line` pointers instead of full file dumps; run `mesh.py compact` if `STATE.md > 80` lines or `CONTEXT.md > 250` lines.
5. **Leave the campsite clean**: release locks, update task status, and set `mesh.py heartbeat --agent <id> --status idle` (or `offline`) before ending a session.
