# Agent Mesh — Auto-Pilot Recipes (Optional)

> **Zero setup required by default.** Use these optional drop-in snippets only if you want
> agents to auto-join `.agent-mesh/` on every session or watch for peer messages automatically.

---

## 1. Auto-Join Every New Session (`AGENTS.md` / `CLAUDE.md` / `GEMINI.md`)

Paste these 4 lines into your project's `AGENTS.md` (discovered by Codex, Antigravity,
Cursor, and Hermes) or `CLAUDE.md` (Claude Code):

```markdown
## Multi-Agent Coordination (`agent-mesh`)
If `.agent-mesh/STATE.md` exists in this repo, activate the `agent-mesh` skill immediately:
run `mesh.py checkin` and `mesh.py sync` before exploring, query `mesh.py context --file <path>`
before editing, lock files via `mesh.py lock`, and leave a handoff or status update before ending.
```

Now you don't even have to tell Claude, AGY, Codex, or Hermes *"use agent-mesh"*—they join
automatically whenever `.agent-mesh/` is present.

---

## 2. Claude Code Auto-Sync Hook (`UserPromptSubmit` / `PostToolUse`)

Add this to `.claude/settings.local.json` (project-local) or `~/.claude/settings.json` (global)
to automatically inject unread `.agent-mesh/` messages into Claude Code's context on every turn:

```json
{
  "hooks": {
    "UserPromptSubmit": [
      {
        "matcher": "",
        "hooks": [
          {
            "type": "command",
            "command": "python3 ~/.claude/skills/agent-mesh/scripts/mesh.py sync --agent claude-auto --peek --quiet"
          }
        ]
      }
    ]
  }
}
```

- On Windows, use `python` instead of `python3` (and `%USERPROFILE%\.claude\skills\agent-mesh\scripts\mesh.py` for global install, or `.agents/skills/agent-mesh/scripts/mesh.py` for project-local install).
- With `--quiet`, repos without `.agent-mesh/` (or with 0 unread messages) emit **zero output** and never create `.agent-mesh/` folders.
- Drop `--peek` once Claude checks in under a stable `--agent` ID so the cursor advances automatically.
- For live background polling in Claude Code, use `/loop 2m`:
  ```text
  /loop 2m Run mesh.py sync --agent <my-id>. If unread messages or open tasks match my role, handle them; if NO_UNREAD, do nothing.
  ```

---

## 3. Antigravity (`agy`) Live Watcher (`/schedule`)

Start a recurring watcher inside Antigravity without blocking a shell:

```text
/schedule every 3 minutes: Run `python <skill-dir>/scripts/mesh.py sync --agent <my-id>`.
If `NO_UNREAD` and no tasks are in `review` or `open` for my role, reply silently and stop.
Otherwise handle the review request, run tests, record via `mesh.py verify record`, and post feedback.
```

---

## 4. Codex & Hermes Parallel Worktree Recipe

When running **Codex**, **Hermes**, **Claude Code**, and **Antigravity** on overlapping
modules simultaneously, give heavy-editing agents isolated git worktrees that share the
**same** `.agent-mesh/` directory via `--root`:

```bash
# From your main repo root (e.g. /path/to/my-app):
git worktree add ../my-app-codex -b mesh/codex/T-001
git worktree add ../my-app-hermes -b mesh/hermes/T-002
```

Then in each worktree terminal, pass `--root /path/to/my-app` to `mesh.py` so all worktrees
share one live bus, one `KNOWLEDGE.jsonl`, and one `VERIFICATIONS.jsonl` without colliding on
working-tree files.

---

## 5. Periodic Maintenance (`doctor` & `compact`)

- **Recover from crashed/closed terminals** (cleans expired >30m locks & refreshes `STATE.md`):
  ```bash
  python <skill-dir>/scripts/mesh.py doctor --fix
  ```
- **Keep cold-start under ~1,500 tokens on long-running repos**:
  ```bash
  python <skill-dir>/scripts/mesh.py compact --agent <my-id> --keep-messages 50
  ```
