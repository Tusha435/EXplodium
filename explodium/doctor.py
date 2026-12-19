"""Prompt doctor: why a prompt stalled, and a leaner prompt built from facts.

Everything here comes from the record, not from guessing:
  - where the time went (slow turns, slow tools, permission waits, failures)
  - which sentences of the prompt those stalls trace back to (shared words
    between the sentence and the steps it caused)
  - what Claude had to discover that the prompt could have told it
    (file locations, the command that actually works, missing packages)
  - what earlier sessions in the same project already learned
Then it assembles a shorter prompt that states those facts instead of
leaving Claude to rediscover them.
"""
from __future__ import annotations

import json
import re
import statistics
from collections import Counter

HEDGES = [
    "maybe", "perhaps", "might", "possibly", "probably", "i think", "i guess", "i believe", "kind of", "sort of",
    "something like", "or something", "if possible", "if you can", "try to", "hopefully",
    "somehow", "whatever", "imagine", "hypothetically", "let's say", "assume", "in theory", "ideally",
    "not sure", "not 100% sure", "would be nice",
]
HYPOTHETICAL = ["imagine", "hypothetically", "let's say", "in theory", "suppose", "what if", "later", "someday", "one day"]
FILLER = ["hey", "so,", "etc", "and so on", "please", "just", "basically", "really", "actually", "very", "simply", "i want you to", "i would like you to",
          "can you", "could you", "i need you to", "make sure that you", "make sure you", "go ahead and", "feel free to", "you know"]
ACTION = re.compile(r"\b(must|should|need|ensure|make sure|don't|do not|never|always|only|add|fix|create|build|implement|"
                    r"write|run|use|remove|delete|update|change|refactor|test|deploy|return|handle|support|rename|move|find|check|"
                    r"investigate|explain|tell|show|debug|search|look|verify|document|install|migrate)\b", re.I)
STOP = set("""the a an and or but if then than that this these those with from into onto for to of in on at by as is are was were be
been being it its it's you your we our they their them he she his her i me my not no yes can could would should will shall
may might must do does did done have has had what when where which who whom why how all any each every some such more most
other also just very really only same so too out up down over under again further once here there about above below between
make sure want need like get got use using used please something thing things stuff know think sure""".split())

SEARCH_TOOLS = {"Grep", "Glob", "LS"}
CHANGE_TOOLS = {"Edit", "Write", "MultiEdit", "NotebookEdit"}


def sentences(text: str):
    parts = re.split(r"(?<=[.!?])\s+|\n+", text or "")
    out, pos = [], 0
    for p in parts:
        s = p.strip(" -*•\t")
        if not s:
            continue
        start = (text or "").find(p.strip(), pos)
        pos = max(pos, start + len(p))
        out.append(s)
    return out


def _norm(s):
    return re.sub(r"[^a-z0-9 ]", "", s.lower()).strip()


def _words(s):
    return {w for w in re.findall(r"[a-zA-Z][a-zA-Z0-9_-]{3,}", s.lower()) if w not in STOP}


def _hits(s, vocab):
    low = " " + s.lower() + " "
    return [h for h in vocab if re.search(r"(?<![a-z])" + re.escape(h) + r"(?![a-z])", low)]


def _step_words(t):
    inp = t.get("input") or {}
    text = " ".join(str(v) for v in inp.values() if isinstance(v, (str, int))) + " " + (t.get("explain") or "")
    return _words(text) - {"running", "command", "reading", "changing", "part", "file", "files", "understand", "searching", "code"}


def _dur(t):
    return t.get("exec_ms") if t.get("exec_ms") is not None else t.get("span_ms") or 0


def diagnose(snap: dict, prompt_idx: int, history: list[dict] | None = None) -> dict:
    prompts = snap.get("prompts") or []
    if prompt_idx is None or prompt_idx >= len(prompts) or prompt_idx < 0:
        return {"error": "no such prompt"}
    p = prompts[prompt_idx]
    text = p.get("text") or ""
    tools = [t for t in snap["tools"] if t["prompt"] == prompt_idx and not t.get("agent_id")]
    api = [a for a in snap["api"] if a["prompt"] == prompt_idx and not a.get("sidechain")]
    ok_api = [a for a in api if not a.get("failed")]
    timing = snap["timing"][prompt_idx] if prompt_idx < len(snap["timing"]) else {}
    notes = [n for n in snap["notes"] if p["t_start"] - 0.5 <= n["t"] <= (p.get("t_end") or 9e18) + 0.5]

    sents = sentences(text)
    stalls = []

    # 1. orientation: steps spent finding things before the first change
    first_change = next((i for i, t in enumerate(tools) if t["name"] in CHANGE_TOOLS), None)
    orient = [t for t in (tools[:first_change] if first_change is not None else tools)
              if t["name"] in SEARCH_TOOLS or t["name"] == "Read"]
    searched = [t for t in orient if t["name"] in SEARCH_TOOLS]
    if searched:
        found = sorted({f["path"] for t in orient for f in (t.get("files") or [])})
        stalls.append({
            "kind": "orientation", "steps": [t["seq"] for t in orient],
            "ms": sum(_dur(t) for t in orient) + _turn_ms(orient, api),
            "title": f"Claude spent {len(orient)} steps finding its way around before changing anything",
            "detail": ("It searched for " + ", ".join(f"“{(t.get('input') or {}).get('pattern', '')}”" for t in searched[:3])
                       + (f" and ended up in {', '.join(found[:4])}." if found else ".")),
            "fix": f"Name the file{'s' if len(found) > 1 else ''} in the prompt: {', '.join(found[:4])}." if found else
                   "Name the file or function to start from.",
        })

    # 2. failures and what fixed them
    for i, t in enumerate(tools):
        if t["status"] != "failed":
            continue
        later = [u for u in tools[i + 1:] if u["name"] == t["name"] and u["status"] == "ok"]
        fixed = later[0] if later else None
        between = [u for u in tools[i + 1:(tools.index(fixed) + 1) if fixed else len(tools)]]
        cmd = (t.get("input") or {}).get("command")
        fix_cmd = (fixed.get("input") or {}).get("command") if fixed else None
        stalls.append({
            "kind": "failure", "steps": [t["seq"]] + [u["seq"] for u in between],
            "ms": _dur(t) + sum(_dur(u) for u in between) + _turn_ms([t] + between, api),
            "title": f"Step {t['seq']} failed{' and took ' + str(len(between)) + ' more steps to recover' if between else ''}",
            "detail": (t.get("error") or "").strip().splitlines()[0][:220] if t.get("error") else "No error text was recorded.",
            "fix": (f"If the command that works is `{fix_cmd}`, put it in the prompt (or in CLAUDE.md) so Claude starts with it."
                    if fix_cmd and fix_cmd != cmd else
                    "State the expected behaviour precisely (e.g. exact status codes, exact output), so Claude gets it right the first time."),
        })

    # 3. permission waits
    waits = [t for t in tools if t.get("wait_ms")]
    if waits:
        names = Counter(t["name"] for t in waits)
        allow = ", ".join(f'"{n}"' for n in names)
        stalls.append({
            "kind": "permission", "steps": [t["seq"] for t in waits], "ms": sum(t["wait_ms"] for t in waits),
            "title": f"The loop sat frozen {len(waits)}× waiting for your permission",
            "detail": "Nothing happens while Claude Code waits for you to answer: " + ", ".join(f"{n} ×{c}" for n, c in names.items()) + ".",
            "fix": f"If you trust these in this project, add them to permissions.allow in .claude/settings.json: [{allow}].",
        })

    # 4. slow model turns
    durs = [a.get("duration_ms") for a in ok_api if a.get("duration_ms")]
    if len(durs) >= 3:
        med = statistics.median(durs)
        for a in ok_api:
            if a.get("duration_ms") and a["duration_ms"] > max(2.2 * med, 6000):
                caused = [t for t in tools if (t.get("request") or {}).get("request_id") == a["request_id"]]
                stalls.append({
                    "kind": "slow_turn", "steps": [t["seq"] for t in caused], "ms": a["duration_ms"] - med,
                    "title": f"Loop turn {a.get('turn')} took {a['duration_ms'] / 1000:.1f}s, over twice the usual {med / 1000:.1f}s",
                    "detail": f"It wrote {a.get('output_tokens') or 0} tokens over a {(a.get('context') or 0) / 1000:.1f}k-token context. Long turns usually mean Claude is weighing an ambiguous instruction or writing a lot.",
                    "fix": "Make the decision for it: say which option you want instead of describing several.",
                })

    # 5. slow tools
    for t in tools:
        if _dur(t) > 8000 and t["status"] == "ok":
            stalls.append({
                "kind": "slow_tool", "steps": [t["seq"]], "ms": _dur(t),
                "title": f"Step {t['seq']} ran for {_dur(t) / 1000:.1f}s", "detail": t.get("explain") or "",
                "fix": "If this is your test suite or a build, point Claude at the narrowest command that proves the change.",
            })

    # 6. API retries
    retries = [a for a in api if a.get("failed")]
    if retries:
        stalls.append({
            "kind": "api", "steps": [], "ms": sum(a.get("duration_ms") or 0 for a in retries),
            "title": f"{len(retries)} API request{'s' if len(retries) > 1 else ''} failed and {'were' if len(retries) > 1 else 'was'} retried",
            "detail": ", ".join(f"{a.get('status_code') or ''} {a.get('error') or ''}".strip() for a in retries)[:200],
            "fix": "Not caused by your prompt. Anthropic's side was busy; Claude Code retried on its own.",
        })
    stalls.sort(key=lambda s: -s["ms"])

    # --- map stalls back to the sentences that caused them
    step_by_seq = {t["seq"]: t for t in tools}
    sent_info = []
    seen = set()
    for s in sents:
        key = _norm(s)
        dup = key in seen and len(key) > 12
        seen.add(key)
        sw = _words(s)
        linked, cost = [], 0.0
        for st in stalls:
            for seq in st["steps"]:
                t = step_by_seq.get(seq)
                if t and sw & _step_words(t):
                    linked.append(seq)
                    cost += _dur(t) + (t.get("wait_ms") or 0)
        sent_info.append({
            "text": s, "duplicate": dup, "hedges": _hits(s, HEDGES), "filler": _hits(s, FILLER),
            "action": bool(ACTION.search(s)), "steps": sorted(set(linked)), "cost_ms": cost,
        })

    # --- facts the session established
    facts = _facts(tools)
    if history:
        facts["history"] = history

    lean = _lean_prompt(text, sent_info, facts)
    chars = len(text)
    first_ctx = ok_api[0]["context"] if ok_api else None
    return {
        "prompt": prompt_idx, "chars": chars, "tokens_est": round(chars / 4),
        "first_context": first_ctx,
        "sentences": sent_info, "stalls": stalls, "facts": facts,
        "lean": lean, "lean_chars": len(lean),
        "summary": {
            "turns": len(ok_api), "steps": len(tools), "total_ms": timing.get("total_ms"),
            "stall_ms": sum(s["ms"] for s in stalls if s["kind"] != "api"),
            "hedges": sum(len(s["hedges"]) for s in sent_info), "duplicates": sum(1 for s in sent_info if s["duplicate"]),
        },
        "finished": p.get("t_end") is not None,
    }


def _turn_ms(steps, api):
    rids = {(t.get("request") or {}).get("request_id") for t in steps}
    return sum(a.get("duration_ms") or 0 for a in api if a["request_id"] in rids)


def _facts(tools):
    edited, read, commands, installs, refs, failed_cmds = [], [], [], [], [], []
    for t in tools:
        inp = t.get("input") or {}
        for f in t.get("files") or []:
            (edited if f["action"] in ("edited", "created") else read).append(f["path"])
        if t["name"] == "Bash":
            c = inp.get("command", "")
            if t["status"] == "ok":
                commands.append(c)
                for m in re.finditer(r"\b(?:pip3?|uv pip|npm|pnpm|yarn) (?:install|add|i)\s+((?:-\S+\s+)*)([^&|;]+)", c):
                    installs.append(m.group(2).strip())
            else:
                failed_cmds.append(c)
        if t["name"] == "WebFetch" and inp.get("url"):
            refs.append(inp["url"])
    dedupe = lambda xs: list(dict.fromkeys(xs))
    return {"edited": dedupe(edited), "read": [r for r in dedupe(read) if r not in edited], "commands": dedupe(commands),
            "installs": dedupe(installs), "references": dedupe(refs), "failed_commands": dedupe(failed_cmds)}


def _clean(s):
    out = s
    for f in sorted(FILLER, key=len, reverse=True):
        out = re.sub(r"(?i)(?<![a-z])" + re.escape(f) + r"(?![a-z])\s*", "", out)
    out = re.sub(r"(?i)^(and|also|so|then|ok|okay)\b[,\s]*", "", out.strip())
    out = re.sub(r"\s+([,.])", r"\1", re.sub(r"\s{2,}", " ", out)).strip(" ,")
    out = re.sub(r",\s*\.$", ".", out)
    return out[:1].upper() + out[1:] if out else out


CONSTRAINT = re.compile(r"\b(don't|do not|never|only|without|avoid|must not|shouldn't)\b", re.I)
CONCRETE = re.compile(r"(/\w|\.\w{2,4}\b|\d|`|\w+_\w+|\w+\(\))")


def _lean_prompt(text, sent_info, facts):
    keep = [s for s in sent_info if not s["duplicate"]]
    hist = facts.get("history") or {}
    known_cmds = facts["commands"] or hist.get("commands") or []
    known_files = facts["edited"] + facts["read"] or hist.get("files") or []
    known_words = _words(" ".join(known_cmds + facts["installs"] + [re.sub(r"[/._]", " ", f) for f in known_files]))
    hypothetical = lambda s: bool(_hits(s["text"], HYPOTHETICAL)) and not s["action"]

    problem = next((s for s in keep[:4] if CONCRETE.search(s["text"]) and not s["hedges"]), keep[0] if keep else None)
    do, dont, open_q = [], [], []
    for s in keep:
        if s is problem or hypothetical(s) or _hits(s["text"], ["imagine", "hypothetically"]):
            continue
        if s["hedges"]:
            if s["action"] and _words(s["text"]) & known_words:
                continue  # the record already answers it: see "Run"
            if s["action"]:
                open_q.append(_clean(s["text"]))
            continue
        if CONSTRAINT.search(s["text"]):
            dont.append(_clean(s["text"]))
        elif s["action"]:
            do.append(_clean(s["text"]))

    lines = []
    if problem:
        lines.append("Problem: " + re.split(r",\s*which\b", _clean(problem["text"]))[0].rstrip(".") + ".")
    files = facts["edited"] + facts["read"] or hist.get("files") or []
    if files:
        lines.append("Code: " + ", ".join(files[:6]) + ".")
    if known_cmds:
        lines.append("Run: `" + known_cmds[-1] + "`" + ("" if facts["commands"] else " (worked in an earlier session)") + ".")
    if do:
        lines += ["", "Do:"] + ["- " + x for x in do[:10]]
    if dont:
        lines += ["", "Don't:"] + ["- " + x for x in dont[:8]]
    if open_q:
        lines += ["", "Decide before sending (these were hedged, so Claude has to guess):"] + ["- " + x for x in open_q[:5]]
    return "\n".join(lines).strip()


def history(con, session_id) -> dict:
    """What earlier sessions in this same project learned."""
    rows = con.execute("SELECT name, input, files, status FROM tools WHERE session_id != ? ORDER BY t_start DESC LIMIT 2000",
                       (session_id,)).fetchall()
    files, commands, fails = Counter(), Counter(), Counter()
    sessions = con.execute("SELECT COUNT(*) FROM sessions WHERE id != ?", (session_id,)).fetchone()[0]
    for r in rows:
        for f in json.loads(r["files"] or "[]"):
            files[f["path"]] += 1
        if r["name"] == "Bash":
            try:
                c = json.loads(r["input"] or "{}").get("command", "")
            except json.JSONDecodeError:
                continue
            (commands if r["status"] == "ok" else fails)[c] += 1
    return {"sessions": sessions, "files": [f for f, _ in files.most_common(6)],
            "commands": [c for c, _ in commands.most_common(3)], "failing": [c for c, _ in fails.most_common(3)]}
