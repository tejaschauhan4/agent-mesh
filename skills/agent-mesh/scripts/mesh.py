#!/usr/bin/env python3
"""
agent-mesh CLI — Zero-dependency multi-agent context engine & collaboration bus.
Uses only Python 3.8+ standard library. Works on Windows, macOS, and Linux.
"""

import argparse
import datetime
import hashlib
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

STALE_MINUTES = 30
DEFAULT_LOCK_TTL = 30

CHANNEL_PRESETS: Dict[str, List[str]] = {
    "pair": ["id", "ts", "from", "to", "topic", "proposal", "decision_needed", "files", "body"],
    "review": ["id", "ts", "from", "to", "task", "verdict", "files", "line_refs", "blocking_issues", "body"],
    "debug": ["id", "ts", "from", "to", "symptom", "repro_cmd", "hypothesis", "ruled_out", "evidence", "body"],
    "custom": ["id", "ts", "from", "to", "body"],
}

# ---------------------------------------------------------------------------
# Time, paths, git, and atomic I/O helpers
# ---------------------------------------------------------------------------

def utc_now() -> datetime.datetime:
    return datetime.datetime.now(datetime.timezone.utc)

def iso_now() -> str:
    return utc_now().strftime("%Y-%m-%dT%H:%M:%SZ")

def parse_iso(ts: str) -> Optional[datetime.datetime]:
    if not ts:
        return None
    try:
        return datetime.datetime.strptime(ts, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=datetime.timezone.utc)
    except ValueError:
        try:
            return datetime.datetime.fromisoformat(ts.replace("Z", "+00:00"))
        except ValueError:
            return None

def find_repo_root(override: Optional[str] = None) -> Path:
    if override:
        return Path(override).resolve()
    cur = Path.cwd().resolve()
    for p in [cur] + list(cur.parents):
        if (p / ".agent-mesh").is_dir() or (p / ".git").exists():
            return p
    return cur

def mesh_dir(root: Path) -> Path:
    return root / ".agent-mesh"

def atomic_write(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.{secrets.token_hex(4)}.tmp")
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        f.write(content)
    os.replace(tmp, path)

def append_jsonl(path: Path, obj: Dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    line = (json.dumps(obj, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")
    fd = os.open(str(path), os.O_APPEND | os.O_CREAT | os.O_WRONLY, 0o644)
    try:
        os.write(fd, line)
    finally:
        os.close(fd)

def read_jsonl(path: Path) -> List[Dict[str, Any]]:
    if not path.exists():
        return []
    out: List[Dict[str, Any]] = []
    with open(path, "r", encoding="utf-8", errors="replace") as f:
        for raw in f:
            s = raw.strip()
            if not s:
                continue
            try:
                out.append(json.loads(s))
            except json.JSONDecodeError:
                out.append({"_corrupt": True, "_raw": s})
    return out

def count_lines(path: Path) -> int:
    if not path.exists():
        return 0
    with open(path, "r", encoding="utf-8", errors="replace") as f:
        return sum(1 for _ in f)

def read_lines_from(path: Path, start_line_0based: int) -> Tuple[List[Dict[str, Any]], int]:
    if not path.exists():
        return [], 0
    items: List[Dict[str, Any]] = []
    total = 0
    with open(path, "r", encoding="utf-8", errors="replace") as f:
        for idx, raw in enumerate(f):
            total = idx + 1
            if idx < start_line_0based:
                continue
            s = raw.strip()
            if not s:
                continue
            try:
                items.append(json.loads(s))
            except json.JSONDecodeError:
                items.append({"_corrupt": True, "_raw": s})
    return items, total

def slugify(text: str, max_len: int = 32) -> str:
    s = re.sub(r"[^a-zA-Z0-9]+", "-", text.lower()).strip("-")
    return (s[:max_len].strip("-")) or "item"

def norm_rel_path(root: Path, p: str) -> str:
    raw = p.replace("\\", "/").strip()
    if os.path.isabs(p):
        try:
            raw = str(Path(p).resolve().relative_to(root)).replace("\\", "/")
        except ValueError:
            pass
    return raw.lstrip("./")

def lock_filename(rel_path: str) -> str:
    return rel_path.replace("/", "__").replace("\\", "__") + ".lock"

def run_git(root: Path, args: List[str]) -> Tuple[int, str]:
    try:
        proc = subprocess.run(
            ["git"] + args,
            cwd=str(root),
            capture_output=True,
            text=True,
            timeout=10,
        )
        return proc.returncode, proc.stdout.rstrip("\r\n")
    except Exception:
        return 1, ""

def git_info(root: Path) -> Dict[str, Any]:
    rc, head = run_git(root, ["rev-parse", "--short", "HEAD"])
    _, branch = run_git(root, ["rev-parse", "--abbrev-ref", "HEAD"])
    rc_st, status = run_git(root, ["status", "--porcelain"])
    dirty: List[str] = []
    if rc_st == 0 and status:
        for line in status.splitlines():
            if len(line) >= 4:
                fpath = line[3:].strip()
                if " -> " in fpath:
                    fpath = fpath.split(" -> ", 1)[1].strip()
                dirty.append(fpath.replace("\\", "/").strip('"'))
    _, diff_out = run_git(root, ["diff", "HEAD"])
    fp_hash = hashlib.sha256(
        f"{head}\n{status}\n{diff_out}".encode("utf-8", errors="ignore")
    ).hexdigest()[:16]
    return {
        "is_git": rc == 0 or (root / ".git").exists(),
        "head": head or "no-commit",
        "branch": branch or "detached",
        "dirty_files": dirty,
        "tree_fingerprint": fp_hash,
    }

def latest_roster(mdir: Path) -> Dict[str, Dict[str, Any]]:
    entries = read_jsonl(mdir / "ROSTER.jsonl")
    latest: Dict[str, Dict[str, Any]] = {}
    for e in entries:
        ag = e.get("agent")
        if ag:
            latest[ag] = e
    return latest

def is_agent_stale(entry: Optional[Dict[str, Any]], now: Optional[datetime.datetime] = None) -> bool:
    if not entry:
        return True
    if entry.get("status") == "offline":
        return True
    ts = parse_iso(entry.get("ts", ""))
    if not ts:
        return True
    now = now or utc_now()
    return (now - ts).total_seconds() > STALE_MINUTES * 60

# ---------------------------------------------------------------------------
# Frontmatter helpers (minimal YAML subset — zero external deps)
# ---------------------------------------------------------------------------

def parse_frontmatter(text: str) -> Tuple[Dict[str, Any], str]:
    if not text.startswith("---\n") and not text.startswith("---\r\n"):
        return {}, text
    lines = text.splitlines()
    end_idx = None
    for i in range(1, len(lines)):
        if lines[i].strip() == "---":
            end_idx = i
            break
    if end_idx is None:
        return {}, text
    meta: Dict[str, Any] = {}
    cur_list_key: Optional[str] = None
    for raw in lines[1:end_idx]:
        if not raw.strip() or raw.strip().startswith("#"):
            continue
        if re.match(r"^\s*-\s+", raw) and cur_list_key:
            val = re.sub(r"^\s*-\s+", "", raw).strip().strip('"').strip("'")
            meta[cur_list_key].append(val)
            continue
        cur_list_key = None
        if ":" in raw:
            k, v = raw.split(":", 1)
            k = k.strip()
            v = v.strip()
            # strip inline comments unless quoted
            if "#" in v and not (v.startswith('"') or v.startswith("'")):
                v = v.split("#", 1)[0].strip()
            if v == "":
                meta[k] = []
                cur_list_key = k
            elif v == "[]":
                meta[k] = []
            elif v.startswith("[") and v.endswith("]"):
                inner = v[1:-1].strip()
                meta[k] = [x.strip().strip('"').strip("'") for x in inner.split(",") if x.strip()]
            elif v.lower() == "null":
                meta[k] = None
            elif v.lower() == "true":
                meta[k] = True
            elif v.lower() == "false":
                meta[k] = False
            else:
                meta[k] = v.strip('"').strip("'")
    body = "\n".join(lines[end_idx + 1 :]).lstrip("\n")
    return meta, body

def dump_frontmatter(meta: Dict[str, Any], body: str) -> str:
    out = ["---"]
    for k, v in meta.items():
        if isinstance(v, list):
            if not v:
                out.append(f"{k}: []")
            else:
                out.append(f"{k}:")
                for item in v:
                    s = str(item)
                    if s.startswith("@") or ":" in s:
                        s = f'"{s}"'
                    out.append(f"  - {s}")
        elif v is None:
            out.append(f"{k}: null")
        elif isinstance(v, bool):
            out.append(f"{k}: {'true' if v else 'false'}")
        else:
            s = str(v)
            if s.startswith("@") or (":" in s and not re.match(r"^\d{4}-\d{2}-\d{2}T", s)):
                s = f'"{s}"'
            out.append(f"{k}: {s}")
    out.append("---")
    out.append("")
    out.append(body.rstrip() + "\n")
    return "\n".join(out)

# ---------------------------------------------------------------------------
# Compiled views: CONTEXT.md & STATE.md
# ---------------------------------------------------------------------------

def compile_context_md(mdir: Path) -> None:
    facts = [f for f in read_jsonl(mdir / "KNOWLEDGE.jsonl") if not f.get("_corrupt")]
    superseded = {f.get("supersedes") for f in facts if f.get("supersedes")}
    active = [f for f in facts if f.get("id") not in superseded]

    buckets: Dict[str, List[Dict[str, Any]]] = {
        "command": [],
        "file_map": [],
        "adr": [],
        "api_contract": [],
        "invariant": [],
        "gotcha": [],
    }
    for f in active:
        k = f.get("kind", "gotcha")
        buckets.setdefault(k, []).append(f)

    def fmt_items(items: List[Dict[str, Any]], empty_msg: str) -> List[str]:
        if not items:
            return [f"- {empty_msg}"]
        lines = []
        for it in items[-40:]:
            files = f" `{', '.join(it['files'])}`" if it.get("files") else ""
            tags = f" ({', '.join('#'+t for t in it['tags'])})" if it.get("tags") else ""
            date = (it.get("ts") or "")[:10]
            lines.append(f"- **{it.get('id')}**: {it.get('summary')}{files}{tags} `[by {it.get('from')}, {date}]`")
        return lines

    lines = [
        "# Shared Project Context (Auto-Compiled from KNOWLEDGE.jsonl)",
        "",
        "> Query targeted facts with `mesh.py context --file <path>` or add with `mesh.py know add`.",
        "",
        "## Commands (Verified)",
        *fmt_items(buckets["command"], "(none recorded yet)"),
        "",
        "## Architecture & Key Files",
        *fmt_items(buckets["file_map"], "(none recorded yet)"),
        "",
        "## Decisions (ADRs)",
        *fmt_items(buckets["adr"], "(none recorded yet)"),
        "",
        "## API Contracts & Invariants",
        *fmt_items(buckets["api_contract"] + buckets["invariant"], "(none recorded yet)"),
        "",
        "## Gotchas & Environment Quirks",
        *fmt_items(buckets["gotcha"], "(none recorded yet)"),
        "",
    ]
    atomic_write(mdir / "CONTEXT.md", "\n".join(lines))

def load_all_tasks(mdir: Path) -> List[Tuple[Path, Dict[str, Any], str]]:
    tdir = mdir / "tasks"
    if not tdir.exists():
        return []
    out = []
    for p in sorted(tdir.glob("T-*.md")):
        meta, body = parse_frontmatter(p.read_text(encoding="utf-8", errors="replace"))
        out.append((p, meta, body))
    return out

def refresh_state_md(mdir: Path, agent: str = "mesh", objective: Optional[str] = None, phase: Optional[str] = None) -> None:
    state_path = mdir / "STATE.md"
    cur_obj = objective or "Shared multi-agent workspace"
    cur_phase = phase or "active"
    if state_path.exists() and (objective is None or phase is None):
        txt = state_path.read_text(encoding="utf-8", errors="replace")
        m_obj = re.search(r"^- \*\*Objective\*\*:\s*(.+)$", txt, re.M)
        m_ph = re.search(r"^- \*\*Phase\*\*:\s*(.+)$", txt, re.M)
        if objective is None and m_obj:
            cur_obj = m_obj.group(1).strip()
        if phase is None and m_ph:
            cur_phase = m_ph.group(1).strip()

    tasks = load_all_tasks(mdir)
    active_rows = []
    done_count = 0
    for _, meta, _ in tasks:
        st = str(meta.get("status", "open"))
        if st == "done":
            done_count += 1
            continue
        scope = ", ".join(meta.get("files") or []) or "—"
        if len(scope) > 42:
            scope = scope[:39] + "..."
        active_rows.append(f"| {meta.get('id')} | {meta.get('owner') or '—'} | {st} | {scope} |")
    if not active_rows:
        active_rows.append(f"| (none active — {done_count} done) | — | — | — |")

    # Channels
    ch_rows = ["| `MESSAGES.jsonl` | general | `@all` | Broadcasts, decisions, blockers, handoffs |"]
    cdir = mdir / "channels"
    if cdir.exists():
        for mp in sorted(cdir.glob("*.meta.md")):
            cm, cbody = parse_frontmatter(mp.read_text(encoding="utf-8", errors="replace"))
            purp = ""
            m_p = re.search(r"## Purpose\s*\n+(.+)", cbody)
            if m_p:
                purp = m_p.group(1).strip()[:48]
            members = ", ".join(cm.get("members") or ["@all"])
            ch_rows.append(f"| `{cm.get('channel', mp.stem)}` | {cm.get('preset', 'custom')} | {members} | {purp} |")

    # Recent blockers from MESSAGES.jsonl
    msgs = [m for m in read_jsonl(mdir / "MESSAGES.jsonl") if not m.get("_corrupt")]
    blockers = [m for m in msgs[-40:] if m.get("type") == "blocker"][-5:]
    blocker_lines = [f"- `{b.get('id')}` ({b.get('from')} -> {b.get('to')}): {b.get('body')}" for b in blockers] or ["- (none)"]

    # Latest handoffs
    hdir = mdir / "handoffs"
    handoffs = sorted(hdir.glob("H-*.md"))[-3:] if hdir.exists() else []
    h_lines = [f"- `.agent-mesh/handoffs/{h.name}`" for h in reversed(handoffs)]

    # Active locks count
    ldir = mdir / "locks"
    lock_count = len(list(ldir.glob("*.lock"))) if ldir.exists() else 0

    lines = [
        "# Agent Mesh — Live State",
        "",
        f"- **Objective**: {cur_obj}",
        f"- **Phase**: {cur_phase}",
        f"- **Updated**: {iso_now()} by `{agent}`",
        f"- **Summary**: {len(tasks) - done_count} active tasks ({done_count} done) | {lock_count} active locks",
        "",
        "## Active Work",
        "| Task | Owner | Status | Scope |",
        "| :--- | :--- | :--- | :--- |",
        *active_rows[:12],
        "",
        "## Active Channels",
        "| Channel | Preset | Members | Purpose |",
        "| :--- | :--- | :--- | :--- |",
        *ch_rows[:8],
        "",
        "## Open Blockers / Needs Attention",
        *blocker_lines,
        "",
        "## Latest Handoffs & Pointers",
        *h_lines,
        "- Shared knowledge: `.agent-mesh/CONTEXT.md` (query via `mesh.py context`)",
        "- Global bus: `.agent-mesh/MESSAGES.jsonl`",
        "",
    ]
    atomic_write(state_path, "\n".join(lines))

# ---------------------------------------------------------------------------
# Locking engine (OS-level atomic O_CREAT|O_EXCL + Git dirty-file shield)
# ---------------------------------------------------------------------------

def acquire_single_lock(
    root: Path,
    mdir: Path,
    rel_path: str,
    agent: str,
    task: Optional[str],
    ttl_minutes: int,
    force_dirty: bool,
) -> Tuple[bool, str]:
    ldir = mdir / "locks"
    ldir.mkdir(parents=True, exist_ok=True)
    lfile = ldir / lock_filename(rel_path)

    # Git dirty-file shield: protect uncommitted human/external edits
    if not force_dirty:
        gi = git_info(root)
        if rel_path in gi["dirty_files"]:
            # Allow if already locked by THIS agent
            already_mine = False
            if lfile.exists():
                try:
                    existing = json.loads(lfile.read_text(encoding="utf-8"))
                    already_mine = existing.get("owner") == agent
                except Exception:
                    pass
            if not already_mine:
                return (
                    False,
                    f"DIRTY_FILE_SHIELD: '{rel_path}' has uncommitted git edits and no lock owned by '{agent}'. "
                    f"Do not clobber human/external work (or re-run with --force-dirty after confirming).",
                )

    now = utc_now()
    expires = (now + datetime.timedelta(minutes=ttl_minutes)).strftime("%Y-%m-%dT%H:%M:%SZ")
    payload = json.dumps(
        {
            "path": rel_path,
            "owner": agent,
            "task": task,
            "acquired_at": iso_now(),
            "expires_at": expires,
        },
        separators=(",", ":"),
    )

    for attempt in range(2):
        try:
            fd = os.open(str(lfile), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644)
            try:
                os.write(fd, (payload + "\n").encode("utf-8"))
            finally:
                os.close(fd)
            return True, f"LOCKED {rel_path} (until {expires})"
        except FileExistsError:
            try:
                existing = json.loads(lfile.read_text(encoding="utf-8"))
            except Exception:
                existing = {}
            owner = existing.get("owner")
            if owner == agent:
                # Renew own lock
                atomic_write(lfile, payload + "\n")
                return True, f"RENEWED {rel_path} (until {expires})"

            exp_dt = parse_iso(existing.get("expires_at", ""))
            roster = latest_roster(mdir)
            expired = (exp_dt is not None and exp_dt < now) or is_agent_stale(roster.get(owner), now)
            if expired and attempt == 0:
                try:
                    lfile.unlink()
                    append_jsonl(
                        mdir / "MESSAGES.jsonl",
                        {
                            "id": f"M-{secrets.token_hex(3)}",
                            "ts": iso_now(),
                            "from": agent,
                            "to": owner or "@all",
                            "type": "reclaim",
                            "task": task,
                            "reply_to": None,
                            "needs_reply": False,
                            "files": [rel_path],
                            "body": f"Reclaimed expired/stale lock on {rel_path} previously held by {owner}.",
                        },
                    )
                    continue
                except FileNotFoundError:
                    continue
            return (
                False,
                f"LOCK_CONFLICT: '{rel_path}' is actively locked by '{owner}' (task={existing.get('task')}, expires={existing.get('expires_at')}).",
            )
    return False, f"LOCK_CONFLICT: Could not acquire lock on '{rel_path}'."

# ---------------------------------------------------------------------------
# Subcommand implementations
# ---------------------------------------------------------------------------

def cmd_init(args: argparse.Namespace, root: Path, quiet: bool = False) -> int:
    mdir = mesh_dir(root)
    for sub in ["channels", "cursors", "tasks", "locks", "handoffs", "archive"]:
        (mdir / sub).mkdir(parents=True, exist_ok=True)
    for fn in ["ROSTER.jsonl", "MESSAGES.jsonl", "KNOWLEDGE.jsonl", "VERIFICATIONS.jsonl"]:
        p = mdir / fn
        if not p.exists():
            p.write_text("", encoding="utf-8")

    # Add .agent-mesh/ to .git/info/exclude cleanly
    exclude = root / ".git" / "info" / "exclude"
    if exclude.parent.is_dir():
        existing = exclude.read_text(encoding="utf-8", errors="replace") if exclude.exists() else ""
        if ".agent-mesh/" not in existing:
            with open(exclude, "a", encoding="utf-8", newline="\n") as f:
                if existing and not existing.endswith("\n"):
                    f.write("\n")
                f.write(".agent-mesh/\n")

    if not (mdir / "CONTEXT.md").exists():
        compile_context_md(mdir)
    refresh_state_md(mdir, agent="init", objective=args.objective, phase="planning")
    if not quiet:
        print(f"INITIALIZED {mdir}")
    return 0

def cmd_checkin(args: argparse.Namespace, root: Path) -> int:
    mdir = mesh_dir(root)
    if not (mdir / "STATE.md").exists():
        cmd_init(argparse.Namespace(objective=None), root, quiet=True)
    agent = args.agent or f"{args.tool}-{args.role}-{secrets.token_hex(2)}"
    gi = git_info(root)
    channels = [c.strip() for c in (args.channels or "").split(",") if c.strip()]
    entry = {
        "ts": iso_now(),
        "agent": agent,
        "tool": args.tool,
        "role": args.role,
        "branch": gi["branch"],
        "worktree": str(root),
        "status": "active",
        "task": args.task,
        "channels": channels,
        "note": args.note or "checked in",
    }
    append_jsonl(mdir / "ROSTER.jsonl", entry)

    # Summarize peers & open tasks
    roster = latest_roster(mdir)
    now = utc_now()
    active_peers = [k for k, v in roster.items() if k != agent and not is_agent_stale(v, now)]
    open_tasks = [m.get("id") for _, m, _ in load_all_tasks(mdir) if m.get("status") == "open"]
    print(json.dumps({
        "agent_id": agent,
        "branch": gi["branch"],
        "head": gi["head"],
        "active_peers": active_peers,
        "open_tasks": open_tasks,
        "messages_total": count_lines(mdir / "MESSAGES.jsonl"),
    }, indent=2))
    return 0

def cmd_heartbeat(args: argparse.Namespace, root: Path) -> int:
    mdir = mesh_dir(root)
    roster = latest_roster(mdir)
    prev = roster.get(args.agent, {})
    gi = git_info(root)
    entry = {
        "ts": iso_now(),
        "agent": args.agent,
        "tool": prev.get("tool", args.agent.split("-")[0]),
        "role": prev.get("role", "worker"),
        "branch": gi["branch"],
        "worktree": str(root),
        "status": args.status,
        "task": args.task if args.task is not None else prev.get("task"),
        "channels": prev.get("channels", []),
        "note": args.note or prev.get("note", ""),
    }
    append_jsonl(mdir / "ROSTER.jsonl", entry)
    print(f"HEARTBEAT {args.agent} status={args.status}")
    return 0

def cmd_channel(args: argparse.Namespace, root: Path) -> int:
    mdir = mesh_dir(root)
    cdir = mdir / "channels"
    cdir.mkdir(parents=True, exist_ok=True)
    if args.ch_action == "list":
        metas = sorted(cdir.glob("*.meta.md"))
        if not metas:
            print("(no dedicated channels; only global MESSAGES.jsonl)")
            return 0
        for mp in metas:
            cm, _ = parse_frontmatter(mp.read_text(encoding="utf-8", errors="replace"))
            name = cm.get("channel", mp.stem)
            cnt = count_lines(cdir / f"{name}.jsonl")
            print(f"{name:20s} preset={cm.get('preset','custom'):8s} msgs={cnt:<4d} members={','.join(cm.get('members') or [])}")
        return 0

    name = slugify(args.name, 40)
    meta_path = cdir / f"{name}.meta.md"
    stream_path = cdir / f"{name}.jsonl"
    members = [m.strip() for m in args.members.split(",") if m.strip()]
    req_fields = CHANNEL_PRESETS.get(args.preset, CHANNEL_PRESETS["custom"])[:]
    if args.required_fields:
        for rf in [x.strip() for x in args.required_fields.split(",") if x.strip()]:
            if rf not in req_fields:
                req_fields.append(rf)
    meta = {
        "channel": name,
        "preset": args.preset,
        "members": members,
        "required_fields": req_fields,
        "created_by": args.sender,
        "created_at": iso_now(),
    }
    body = (
        f"## Purpose\n{args.purpose}\n\n"
        f"## Instructions\n"
        f"- Keep messages under 5 sentences and cite `file:line`.\n"
        f"- Write durable decisions back to `KNOWLEDGE.jsonl` via `mesh.py know add`.\n\n"
        f"## Required Message Format (JSONL)\n"
        f"Every line in `{name}.jsonl` MUST include: `{', '.join(req_fields)}`.\n"
    )
    atomic_write(meta_path, dump_frontmatter(meta, body))
    if not stream_path.exists():
        stream_path.write_text("", encoding="utf-8")
    append_jsonl(
        mdir / "MESSAGES.jsonl",
        {
            "id": f"M-{count_lines(mdir / 'MESSAGES.jsonl') + 1:03d}-{secrets.token_hex(2)}",
            "ts": iso_now(),
            "from": args.sender,
            "to": "@all",
            "type": "status",
            "task": None,
            "reply_to": None,
            "needs_reply": False,
            "files": [f".agent-mesh/channels/{name}.meta.md"],
            "body": f"Opened channel #{name} (preset={args.preset}, members={','.join(members)}): {args.purpose}",
        },
    )
    refresh_state_md(mdir, agent=args.sender)
    print(f"CREATED channel #{name} ({meta_path})")
    return 0

def cmd_send(args: argparse.Namespace, root: Path) -> int:
    mdir = mesh_dir(root)
    files = [f.strip() for f in (args.files or "").split(",") if f.strip()]
    if args.channel:
        stream = mdir / "channels" / f"{args.channel}.jsonl"
        meta_path = mdir / "channels" / f"{args.channel}.meta.md"
        prefix = args.channel[0].upper()
        msg_id = f"{prefix}-{count_lines(stream) + 1:03d}-{secrets.token_hex(2)}"
        payload: Dict[str, Any] = {
            "id": msg_id,
            "ts": iso_now(),
            "from": args.sender,
            "to": args.to,
            "files": files,
            "body": args.body,
        }
        if args.task:
            payload["task"] = args.task
        if args.extra:
            payload.update(json.loads(args.extra))
        # Validate against channel charter required_fields if present
        if meta_path.exists():
            cm, _ = parse_frontmatter(meta_path.read_text(encoding="utf-8", errors="replace"))
            missing = [f for f in (cm.get("required_fields") or []) if f not in payload]
            if missing:
                print(f"ERROR: Channel #{args.channel} requires fields: {missing} (pass via --extra '{{...}}')", file=sys.stderr)
                return 2
    else:
        stream = mdir / "MESSAGES.jsonl"
        msg_id = f"M-{count_lines(stream) + 1:03d}-{secrets.token_hex(2)}"
        payload = {
            "id": msg_id,
            "ts": iso_now(),
            "from": args.sender,
            "to": args.to,
            "type": args.type,
            "task": args.task,
            "reply_to": args.reply_to,
            "needs_reply": bool(args.needs_reply),
            "files": files,
            "body": args.body,
        }
        if args.extra:
            payload.update(json.loads(args.extra))

    append_jsonl(stream, payload)
    if not args.channel and args.type == "blocker":
        refresh_state_md(mdir, agent=args.sender)
    print(f"SENT {msg_id} -> {stream.name}")
    return 0

def cmd_sync(args: argparse.Namespace, root: Path) -> int:
    mdir = mesh_dir(root)
    if not (mdir / "STATE.md").exists():
        if not args.quiet:
            print("NO_MESH")
        return 0
    cpath = mdir / "cursors" / f"{args.agent}.json"
    cursor = {"agent": args.agent, "streams": {}, "state_mtime": 0.0, "context_mtime": 0.0}
    if cpath.exists():
        try:
            cursor = json.loads(cpath.read_text(encoding="utf-8"))
        except Exception:
            pass

    # Determine streams: MESSAGES.jsonl + subscribed channels (from args or roster)
    channels = [c.strip() for c in (args.channels or "").split(",") if c.strip()]
    if not channels:
        roster = latest_roster(mdir)
        channels = roster.get(args.agent, {}).get("channels", [])
    streams = ["MESSAGES.jsonl"] + [f"channels/{c}.jsonl" for c in channels]

    unread: Dict[str, List[Dict[str, Any]]] = {}
    new_counts = dict(cursor.get("streams", {}))
    total_unread = 0
    for rel in streams:
        p = mdir / rel
        last = int(new_counts.get(rel, 0))
        items, total = read_lines_from(p, last)
        if items:
            unread[rel] = items
            total_unread += len(items)
        new_counts[rel] = total

    state_m = (mdir / "STATE.md").stat().st_mtime if (mdir / "STATE.md").exists() else 0.0
    ctx_m = (mdir / "CONTEXT.md").stat().st_mtime if (mdir / "CONTEXT.md").exists() else 0.0
    state_changed = state_m > float(cursor.get("state_mtime", 0.0))
    ctx_changed = ctx_m > float(cursor.get("context_mtime", 0.0))

    if not args.peek:
        atomic_write(
            cpath,
            json.dumps(
                {
                    "agent": args.agent,
                    "updated_at": iso_now(),
                    "streams": new_counts,
                    "state_mtime": state_m,
                    "context_mtime": ctx_m,
                },
                indent=2,
            )
            + "\n",
        )

    result = {
        "agent": args.agent,
        "unread_count": total_unread,
        "state_changed": state_changed,
        "context_changed": ctx_changed,
        "unread": unread,
    }
    if args.json:
        print(json.dumps(result, indent=2))
    else:
        if total_unread == 0 and not state_changed and not ctx_changed:
            if not args.quiet:
                print("NO_UNREAD")
            return 0
        print(f"SYNC {args.agent}: {total_unread} unread | state_changed={state_changed} | context_changed={ctx_changed}")
        for rel, items in unread.items():
            print(f"--- {rel} (+{len(items)}) ---")
            for it in items:
                print(f"  [{it.get('id','?')}] {it.get('from','?')} -> {it.get('to','?')} ({it.get('type') or it.get('verdict') or it.get('topic') or 'msg'}): {it.get('body','')}")
    return 0

def cmd_know(args: argparse.Namespace, root: Path) -> int:
    mdir = mesh_dir(root)
    kpath = mdir / "KNOWLEDGE.jsonl"
    kid = f"K-{count_lines(kpath) + 1:03d}-{secrets.token_hex(2)}"
    entry = {
        "id": kid,
        "ts": iso_now(),
        "from": args.sender,
        "kind": args.kind,
        "summary": args.summary,
        "files": [norm_rel_path(root, f) for f in (args.files or "").split(",") if f.strip()],
        "tags": [t.strip().lower() for t in (args.tags or "").split(",") if t.strip()],
        "confidence": args.confidence,
        "supersedes": args.supersedes,
    }
    append_jsonl(kpath, entry)
    compile_context_md(mdir)
    print(f"RECORDED {kid} ({args.kind}) & refreshed CONTEXT.md")
    return 0

def cmd_context(args: argparse.Namespace, root: Path) -> int:
    mdir = mesh_dir(root)
    facts = [f for f in read_jsonl(mdir / "KNOWLEDGE.jsonl") if not f.get("_corrupt")]
    superseded = {f.get("supersedes") for f in facts if f.get("supersedes")}
    active = [f for f in facts if f.get("id") not in superseded]

    target_file = norm_rel_path(root, args.file) if args.file else None
    target_tag = args.tag.lower() if args.tag else None

    matched = []
    for f in active:
        if args.kind and f.get("kind") != args.kind:
            continue
        if target_tag and target_tag not in (f.get("tags") or []):
            continue
        if target_file:
            ffiles = f.get("files") or []
            # Always include verified commands + file/prefix matches
            if f.get("kind") == "command":
                matched.append(f)
            elif any(target_file == ff or target_file.startswith(ff.rstrip("/") + "/") or ff.startswith(target_file.rstrip("/") + "/") for ff in ffiles):
                matched.append(f)
        else:
            matched.append(f)

    # Also include latest verification receipts for current git tree
    gi = git_info(root)
    vers = [v for v in read_jsonl(mdir / "VERIFICATIONS.jsonl") if not v.get("_corrupt")]
    same_tree = [v for v in vers if v.get("tree_fingerprint") == gi["tree_fingerprint"]]

    if args.json:
        print(json.dumps({"facts": matched, "verifications_on_current_tree": same_tree[-5:]}, indent=2))
        return 0

    print(f"CONTEXT QUERY (file={target_file or '*'}, tag={target_tag or '*'}, kind={args.kind or '*'}) -> {len(matched)} facts")
    for f in matched:
        fl = f" [{', '.join(f['files'])}]" if f.get("files") else ""
        print(f"  [{f.get('id')}] ({f.get('kind')}) {f.get('summary')}{fl}  -- {f.get('from')}")
    if same_tree:
        print("VERIFIED ON CURRENT TREE:")
        for v in same_tree[-5:]:
            st = "PASS" if v.get("exit_code") == 0 else f"FAIL({v.get('exit_code')})"
            print(f"  [{st}] `{v.get('cmd')}` by {v.get('agent')} @ {v.get('ts')}: {v.get('summary','')}")
    return 0

def cmd_task(args: argparse.Namespace, root: Path) -> int:
    mdir = mesh_dir(root)
    tdir = mdir / "tasks"
    tdir.mkdir(parents=True, exist_ok=True)

    if args.t_action == "list":
        tasks = load_all_tasks(mdir)
        for _, m, _ in tasks:
            if args.status and m.get("status") != args.status:
                continue
            print(f"{str(m.get('id')):6s} [{str(m.get('status')):11s}] {str(m.get('priority','P1')):3s} owner={str(m.get('owner') or '—'):20s} {m.get('title','')}")
        return 0

    if args.t_action == "create":
        existing_nums = []
        for p in tdir.glob("T-*.md"):
            m = re.match(r"T-(\d+)", p.name)
            if m:
                existing_nums.append(int(m.group(1)))
        # Also check archive/
        for p in (mdir / "archive").glob("**/T-*.md"):
            m = re.match(r"T-(\d+)", p.name)
            if m:
                existing_nums.append(int(m.group(1)))
        tid = f"T-{(max(existing_nums) + 1) if existing_nums else 1:03d}"
        fname = f"{tid}-{slugify(args.title)}.md"
        files = [norm_rel_path(root, f) for f in (args.files or "").split(",") if f.strip()]
        deps = [d.strip() for d in (args.depends or "").split(",") if d.strip()]
        crits = [c.strip() for c in (args.criteria or "Verification passes").split(";") if c.strip()]
        meta = {
            "id": tid,
            "title": args.title,
            "status": "open",
            "priority": args.priority,
            "owner": None,
            "reviewer": None,
            "channel": args.channel,
            "depends_on": deps,
            "files": files,
            "created_by": args.sender,
            "updated_at": iso_now(),
        }
        body = (
            f"## Goal\n{args.goal or args.title}\n\n"
            f"## Acceptance Criteria\n"
            + "\n".join(f"- [ ] {c}" for c in crits)
            + f"\n\n## Work Log\n- `{iso_now()}` (`{args.sender}`): Created task.\n"
        )
        atomic_write(tdir / fname, dump_frontmatter(meta, body))
        refresh_state_md(mdir, agent=args.sender)
        print(f"CREATED {tid} -> {tdir / fname}")
        return 0

    # Locate task file for claim / update
    matches = list(tdir.glob(f"{args.task_id}-*.md")) + list(tdir.glob(f"{args.task_id}.md"))
    if not matches:
        print(f"ERROR: Task {args.task_id} not found.", file=sys.stderr)
        return 1
    tpath = matches[0]
    meta, body = parse_frontmatter(tpath.read_text(encoding="utf-8", errors="replace"))

    if args.t_action == "claim":
        if meta.get("status") != "open":
            print(f"ERROR: Task {args.task_id} is '{meta.get('status')}' (owner={meta.get('owner')}), not open.", file=sys.stderr)
            return 2
        # Check dependencies
        all_t = {m.get("id"): m.get("status") for _, m, _ in load_all_tasks(mdir)}
        unmet = [d for d in (meta.get("depends_on") or []) if all_t.get(d) != "done"]
        if unmet:
            print(f"ERROR: Task {args.task_id} blocked by unfinished dependencies: {unmet}", file=sys.stderr)
            return 2
        # Acquire locks on all scoped files atomically (rollback on any failure)
        acquired: List[str] = []
        for f in (meta.get("files") or []):
            ok, msg = acquire_single_lock(root, mdir, f, args.agent, args.task_id, DEFAULT_LOCK_TTL, args.force_dirty)
            if not ok:
                for af in acquired:
                    (mdir / "locks" / lock_filename(af)).unlink(missing_ok=True)
                print(f"ERROR: {msg}", file=sys.stderr)
                return 2
            acquired.append(f)

        meta["status"] = "claimed"
        meta["owner"] = args.agent
        meta["updated_at"] = iso_now()
        body = body.rstrip() + f"\n- `{iso_now()}` (`{args.agent}`): Claimed task & locked {len(acquired)} file(s).\n"
        atomic_write(tpath, dump_frontmatter(meta, body))
        append_jsonl(
            mdir / "MESSAGES.jsonl",
            {
                "id": f"M-{count_lines(mdir / 'MESSAGES.jsonl') + 1:03d}-{secrets.token_hex(2)}",
                "ts": iso_now(),
                "from": args.agent,
                "to": "@all",
                "type": "status",
                "task": args.task_id,
                "reply_to": None,
                "needs_reply": False,
                "files": acquired,
                "body": f"Claimed {args.task_id} ({meta.get('title')}).",
            },
        )
        refresh_state_md(mdir, agent=args.agent)
        print(f"CLAIMED {args.task_id} by {args.agent} (locked: {acquired})")
        return 0

    if args.t_action == "update":
        meta["status"] = args.status
        meta["updated_at"] = iso_now()
        note = args.note or f"Set status to {args.status}"
        body = body.rstrip() + f"\n- `{iso_now()}` (`{args.agent}`): {note}\n"
        atomic_write(tpath, dump_frontmatter(meta, body))
        if args.release_locks or args.status in ("review", "done"):
            for f in (meta.get("files") or []):
                lf = mdir / "locks" / lock_filename(f)
                if lf.exists():
                    try:
                        if json.loads(lf.read_text(encoding="utf-8")).get("owner") == args.agent:
                            lf.unlink()
                    except Exception:
                        pass
        refresh_state_md(mdir, agent=args.agent)
        print(f"UPDATED {args.task_id} -> {args.status}")
        return 0
    return 1

def cmd_lock(args: argparse.Namespace, root: Path) -> int:
    mdir = mesh_dir(root)
    rc = 0
    for p in args.paths:
        rel = norm_rel_path(root, p)
        ok, msg = acquire_single_lock(root, mdir, rel, args.agent, args.task, args.ttl, args.force_dirty)
        print(msg, file=sys.stdout if ok else sys.stderr)
        if not ok:
            rc = 2
    refresh_state_md(mdir, agent=args.agent)
    return rc

def cmd_unlock(args: argparse.Namespace, root: Path) -> int:
    mdir = mesh_dir(root)
    ldir = mdir / "locks"
    released = []
    if args.all:
        for lf in ldir.glob("*.lock"):
            try:
                data = json.loads(lf.read_text(encoding="utf-8"))
                if data.get("owner") == args.agent:
                    lf.unlink()
                    released.append(data.get("path", lf.name))
            except Exception:
                pass
    else:
        for p in args.paths:
            rel = norm_rel_path(root, p)
            lf = ldir / lock_filename(rel)
            if lf.exists():
                data = json.loads(lf.read_text(encoding="utf-8"))
                if data.get("owner") == args.agent or args.force:
                    lf.unlink()
                    released.append(rel)
                else:
                    print(f"SKIP {rel}: owned by {data.get('owner')}", file=sys.stderr)
    refresh_state_md(mdir, agent=args.agent)
    print(f"UNLOCKED ({len(released)}): {', '.join(released) or 'none'}")
    return 0

def cmd_verify(args: argparse.Namespace, root: Path) -> int:
    mdir = mesh_dir(root)
    gi = git_info(root)
    vpath = mdir / "VERIFICATIONS.jsonl"
    if args.v_action == "record":
        entry = {
            "id": f"V-{count_lines(vpath) + 1:03d}-{secrets.token_hex(2)}",
            "ts": iso_now(),
            "agent": args.agent,
            "git_head": gi["head"],
            "tree_fingerprint": gi["tree_fingerprint"],
            "cmd": args.verify_cmd,
            "exit_code": int(args.exit_code),
            "files": [norm_rel_path(root, f) for f in (args.files or "").split(",") if f.strip()],
            "summary": args.summary or ("PASS" if int(args.exit_code) == 0 else "FAIL"),
        }
        append_jsonl(vpath, entry)
        print(f"RECORDED {entry['id']} tree={gi['tree_fingerprint']} exit={entry['exit_code']}")
        return 0

    # check
    vers = [v for v in read_jsonl(vpath) if not v.get("_corrupt") and v.get("tree_fingerprint") == gi["tree_fingerprint"]]
    if args.verify_cmd:
        vers = [v for v in vers if v.get("cmd") == args.verify_cmd]
    if not vers:
        print(f"CACHE_MISS tree={gi['tree_fingerprint']} (no verification recorded on current git state)")
        return 1
    latest = vers[-1]
    st = "PASS" if latest.get("exit_code") == 0 else f"FAIL({latest.get('exit_code')})"
    print(f"CACHE_HIT [{st}] `{latest.get('cmd')}` by {latest.get('agent')} @ {latest.get('ts')} (tree={gi['tree_fingerprint']}): {latest.get('summary')}")
    return 0 if latest.get("exit_code") == 0 else 2

def cmd_handoff(args: argparse.Namespace, root: Path) -> int:
    mdir = mesh_dir(root)
    hdir = mdir / "handoffs"
    hdir.mkdir(parents=True, exist_ok=True)
    gi = git_info(root)
    existing = [int(m.group(1)) for p in hdir.glob("H-*.md") if (m := re.match(r"H-(\d+)", p.name))]
    hid = f"H-{(max(existing) + 1) if existing else 1:03d}"
    fname = f"{hid}-{slugify(args.task or args.summary)}.md"
    comp = [x.strip() for x in (args.completed or "").split(";") if x.strip()]
    nxt = [x.strip() for x in (args.next_steps or "").split(";") if x.strip()]
    meta = {
        "id": hid,
        "from": args.sender,
        "to": args.to,
        "task": args.task,
        "branch": gi["branch"],
        "commit": gi["head"],
        "created_at": iso_now(),
    }
    body = (
        f"## Summary\n{args.summary}\n\n"
        f"## Completed\n" + ("\n".join(f"- {c}" for c in comp) or "- (see git diff)") + "\n\n"
        f"## Next Steps\n" + ("\n".join(f"{i+1}. {n}" for i, n in enumerate(nxt)) or "1. Continue task.") + "\n"
    )
    if args.gotchas:
        body += f"\n## Decisions & Gotchas\n- {args.gotchas}\n"
    atomic_write(hdir / fname, dump_frontmatter(meta, body))

    # Release sender's locks for this task
    for lf in (mdir / "locks").glob("*.lock"):
        try:
            d = json.loads(lf.read_text(encoding="utf-8"))
            if d.get("owner") == args.sender and (not args.task or d.get("task") == args.task):
                lf.unlink()
        except Exception:
            pass

    append_jsonl(
        mdir / "MESSAGES.jsonl",
        {
            "id": f"M-{count_lines(mdir / 'MESSAGES.jsonl') + 1:03d}-{secrets.token_hex(2)}",
            "ts": iso_now(),
            "from": args.sender,
            "to": args.to,
            "type": "handoff",
            "task": args.task,
            "reply_to": None,
            "needs_reply": False,
            "files": [f".agent-mesh/handoffs/{fname}"],
            "body": f"{args.summary} — See handoffs/{fname}",
        },
    )
    refresh_state_md(mdir, agent=args.sender)
    print(f"HANDOFF {hid} -> {hdir / fname}")
    return 0

def cmd_doctor(args: argparse.Namespace, root: Path) -> int:
    mdir = mesh_dir(root)
    if not (mdir / "STATE.md").exists():
        print("NO_MESH (run 'mesh.py init' first)")
        return 0
    now = utc_now()
    roster = latest_roster(mdir)
    issues = []

    # 1. Stale agents
    stale_agents = [ag for ag, e in roster.items() if is_agent_stale(e, now) and e.get("status") != "offline"]
    if stale_agents:
        issues.append(f"Stale agents (> {STALE_MINUTES}m without heartbeat): {stale_agents}")

    # 2. Expired or stale-owner locks
    bad_locks = []
    for lf in (mdir / "locks").glob("*.lock"):
        try:
            d = json.loads(lf.read_text(encoding="utf-8"))
            exp = parse_iso(d.get("expires_at", ""))
            if (exp and exp < now) or is_agent_stale(roster.get(d.get("owner")), now):
                bad_locks.append((lf, d))
        except Exception:
            bad_locks.append((lf, {"path": lf.name, "owner": "corrupt"}))
    if bad_locks:
        issues.append(f"Expired/stale locks: {[d.get('path') for _, d in bad_locks]}")
        if args.fix:
            for lf, _ in bad_locks:
                lf.unlink(missing_ok=True)

    # 3. Orphaned claimed tasks
    orphans = []
    for p, m, _ in load_all_tasks(mdir):
        if m.get("status") in ("claimed", "in_progress") and is_agent_stale(roster.get(m.get("owner")), now):
            orphans.append((p, m))
    if orphans:
        issues.append(f"Tasks owned by stale agents: {[m.get('id') for _, m in orphans]}")

    # 4. Context bloat check
    slines = count_lines(mdir / "STATE.md")
    clines = count_lines(mdir / "CONTEXT.md")
    if slines > 80:
        issues.append(f"STATE.md is {slines} lines (>80 budget)")
    if clines > 250:
        issues.append(f"CONTEXT.md is {clines} lines (>250 budget — run `mesh.py compact`)")

    if args.fix:
        compile_context_md(mdir)
        refresh_state_md(mdir, agent="doctor")

    if not issues:
        print("DOCTOR OK: no stale locks, no orphaned tasks, context within budget.")
        return 0
    print("DOCTOR FINDINGS:")
    for i in issues:
        print(f"  - {i}")
    if args.fix:
        print("APPLIED --fix (removed expired locks & refreshed STATE.md / CONTEXT.md).")
    return 0

def cmd_compact(args: argparse.Namespace, root: Path) -> int:
    mdir = mesh_dir(root)
    stamp = utc_now().strftime("%Y-%m-%d")
    adir = mdir / "archive" / stamp
    adir.mkdir(parents=True, exist_ok=True)

    moved_tasks = 0
    for p, m, _ in load_all_tasks(mdir):
        if m.get("status") == "done":
            shutil.move(str(p), str(adir / p.name))
            moved_tasks += 1

    # Archive older MESSAGES.jsonl lines while keeping tail
    mpath = mdir / "MESSAGES.jsonl"
    msgs = read_jsonl(mpath)
    archived_msgs = 0
    if len(msgs) > args.keep_messages:
        older = msgs[:-args.keep_messages]
        kept = msgs[-args.keep_messages:]
        for o in older:
            append_jsonl(adir / "MESSAGES.archive.jsonl", o)
        atomic_write(mpath, "".join(json.dumps(k, ensure_ascii=False, separators=(",", ":")) + "\n" for k in kept))
        archived_msgs = len(older)
        # Rebase cursors for MESSAGES.jsonl
        for cp in (mdir / "cursors").glob("*.json"):
            try:
                cd = json.loads(cp.read_text(encoding="utf-8"))
                cur_val = int(cd.get("streams", {}).get("MESSAGES.jsonl", 0))
                cd.setdefault("streams", {})["MESSAGES.jsonl"] = max(0, cur_val - archived_msgs)
                atomic_write(cp, json.dumps(cd, indent=2) + "\n")
            except Exception:
                pass

    compile_context_md(mdir)
    refresh_state_md(mdir, agent=args.agent)
    print(f"COMPACTED: archived {moved_tasks} done task(s), {archived_msgs} old message(s) -> {adir}")
    return 0

# ---------------------------------------------------------------------------
# Argument parser
# ---------------------------------------------------------------------------

def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="mesh.py", description="Zero-dependency agent-mesh CLI")
    p.add_argument("--root", help="Repository root override")
    sub = p.add_subparsers(dest="cmd", required=True)

    sp = sub.add_parser("init", help="Bootstrap .agent-mesh/")
    sp.add_argument("--objective", help="Initial project objective")

    sp = sub.add_parser("checkin", help="Register agent & get cold-start summary")
    sp.add_argument("--tool", required=True)
    sp.add_argument("--role", default="worker")
    sp.add_argument("--agent", help="Reuse explicit agent_id")
    sp.add_argument("--channels", help="Comma-separated channel subscriptions")
    sp.add_argument("--task", help="Current task ID")
    sp.add_argument("--note", help="Status note")

    sp = sub.add_parser("heartbeat", help="Update agent presence")
    sp.add_argument("--agent", required=True)
    sp.add_argument("--status", default="active", choices=["active", "idle", "blocked", "offline"])
    sp.add_argument("--task")
    sp.add_argument("--note")

    sp = sub.add_parser("channel", help="Create or list dedicated channels")
    csub = sp.add_subparsers(dest="ch_action", required=True)
    csub.add_parser("list")
    cc = csub.add_parser("create")
    cc.add_argument("name")
    cc.add_argument("--preset", default="pair", choices=["pair", "review", "debug", "custom"])
    cc.add_argument("--members", required=True, help="Comma-separated members e.g. @claude,@codex")
    cc.add_argument("--purpose", required=True)
    cc.add_argument("--from", dest="sender", required=True)
    cc.add_argument("--required-fields", help="Extra required JSONL keys (comma-separated)")

    sp = sub.add_parser("send", help="Append message to global bus or channel")
    sp.add_argument("--from", dest="sender", required=True)
    sp.add_argument("--to", required=True)
    sp.add_argument("--type", default="status", choices=["status","question","answer","decision","handoff","review-request","review-feedback","blocker","reclaim"])
    sp.add_argument("--channel", help="Target dedicated channel name")
    sp.add_argument("--task")
    sp.add_argument("--reply-to")
    sp.add_argument("--files", help="Comma-separated repo-relative files")
    sp.add_argument("--needs-reply", action="store_true")
    sp.add_argument("--extra", help="JSON object of extra channel/preset fields")
    sp.add_argument("--body", required=True)

    sp = sub.add_parser("sync", help="Read unread delta messages & advance cursor")
    sp.add_argument("--agent", required=True)
    sp.add_argument("--channels", help="Override subscribed channels (comma-separated)")
    sp.add_argument("--peek", action="store_true", help="Do not advance cursor")
    sp.add_argument("--quiet", action="store_true", help="Print nothing when NO_MESH or NO_UNREAD (ideal for hooks)")
    sp.add_argument("--json", action="store_true")

    sp = sub.add_parser("know", help="Add typed knowledge fact to KNOWLEDGE.jsonl")
    ksub = sp.add_subparsers(dest="k_action", required=True)
    ka = ksub.add_parser("add")
    ka.add_argument("--from", dest="sender", required=True)
    ka.add_argument("--kind", required=True, choices=["command", "adr", "gotcha", "file_map", "invariant", "api_contract"])
    ka.add_argument("--summary", required=True)
    ka.add_argument("--files", help="Comma-separated repo-relative files")
    ka.add_argument("--tags", help="Comma-separated tags")
    ka.add_argument("--confidence", default="high", choices=["high", "med"])
    ka.add_argument("--supersedes", help="Previous K-NNN ID this fact replaces")

    sp = sub.add_parser("context", help="Query targeted context facts & verifications")
    sp.add_argument("--file", help="Filter by file/directory path")
    sp.add_argument("--tag", help="Filter by tag")
    sp.add_argument("--kind", choices=["command", "adr", "gotcha", "file_map", "invariant", "api_contract"])
    sp.add_argument("--json", action="store_true")

    sp = sub.add_parser("task", help="Manage shared tasks")
    tsub = sp.add_subparsers(dest="t_action", required=True)
    tl = tsub.add_parser("list")
    tl.add_argument("--status")
    tc = tsub.add_parser("create")
    tc.add_argument("--title", required=True)
    tc.add_argument("--from", dest="sender", required=True)
    tc.add_argument("--priority", default="P1", choices=["P0", "P1", "P2"])
    tc.add_argument("--files", help="Comma-separated expected files")
    tc.add_argument("--depends", help="Comma-separated task IDs")
    tc.add_argument("--channel")
    tc.add_argument("--goal")
    tc.add_argument("--criteria", help="Semicolon-separated acceptance criteria")
    tcl = tsub.add_parser("claim")
    tcl.add_argument("task_id")
    tcl.add_argument("--agent", required=True)
    tcl.add_argument("--force-dirty", action="store_true")
    tu = tsub.add_parser("update")
    tu.add_argument("task_id")
    tu.add_argument("--agent", required=True)
    tu.add_argument("--status", required=True, choices=["open", "claimed", "in_progress", "review", "blocked", "done"])
    tu.add_argument("--note")
    tu.add_argument("--release-locks", action="store_true")

    sp = sub.add_parser("lock", help="Atomically lock files with git dirty-file shield")
    sp.add_argument("paths", nargs="+")
    sp.add_argument("--agent", required=True)
    sp.add_argument("--task")
    sp.add_argument("--ttl", type=int, default=DEFAULT_LOCK_TTL)
    sp.add_argument("--force-dirty", action="store_true")

    sp = sub.add_parser("unlock", help="Release locks")
    sp.add_argument("paths", nargs="*")
    sp.add_argument("--agent", required=True)
    sp.add_argument("--all", action="store_true")
    sp.add_argument("--force", action="store_true")

    sp = sub.add_parser("verify", help="Shared test/build verification cache")
    vsub = sp.add_subparsers(dest="v_action", required=True)
    vr = vsub.add_parser("record")
    vr.add_argument("--agent", required=True)
    vr.add_argument("--cmd", dest="verify_cmd", required=True)
    vr.add_argument("--exit", dest="exit_code", required=True, type=int)
    vr.add_argument("--summary")
    vr.add_argument("--files")
    vc = vsub.add_parser("check")
    vc.add_argument("--cmd", dest="verify_cmd")

    sp = sub.add_parser("handoff", help="Create structured handoff packet & release locks")
    sp.add_argument("--from", dest="sender", required=True)
    sp.add_argument("--to", required=True)
    sp.add_argument("--task")
    sp.add_argument("--summary", required=True)
    sp.add_argument("--completed", help="Semicolon-separated completed items")
    sp.add_argument("--next", dest="next_steps", help="Semicolon-separated next steps")
    sp.add_argument("--gotchas")

    sp = sub.add_parser("state", help="Refresh STATE.md")
    sp.add_argument("--agent", default="mesh")
    sp.add_argument("--objective")
    sp.add_argument("--phase")

    sp = sub.add_parser("doctor", help="Audit stale agents, locks, orphans, bloat")
    sp.add_argument("--fix", action="store_true")

    sp = sub.add_parser("compact", help="Archive done tasks & old messages")
    sp.add_argument("--agent", default="compact")
    sp.add_argument("--keep-messages", type=int, default=50)

    return p

def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    root = find_repo_root(args.root)
    dispatch = {
        "init": cmd_init,
        "checkin": cmd_checkin,
        "heartbeat": cmd_heartbeat,
        "channel": cmd_channel,
        "send": cmd_send,
        "sync": cmd_sync,
        "know": cmd_know,
        "context": cmd_context,
        "task": cmd_task,
        "lock": cmd_lock,
        "unlock": cmd_unlock,
        "verify": cmd_verify,
        "handoff": cmd_handoff,
        "state": lambda a, r: (refresh_state_md(mesh_dir(r), a.agent, a.objective, a.phase) or 0),
        "doctor": cmd_doctor,
        "compact": cmd_compact,
    }
    return dispatch[args.cmd](args, root)

if __name__ == "__main__":
    sys.exit(main())
