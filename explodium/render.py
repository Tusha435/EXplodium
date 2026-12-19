"""Draw the session state as one SVG mind map. Pure Python, no dependencies.

Layout:
    header      — phase, current thought, step counter
    mind map    — the prompt in the centre; on the left how Claude understood
                  it and which tools it will use; on the right the plan and
                  what you will likely want next
    timeline    — every tool call so far, in plain English
    legend      — status colours and what Claude Code's terminal symbols mean
"""
from __future__ import annotations

import html
import textwrap
import time

from .explain import GLOSSARY, tool_kind

FONT = "Inter, 'Segoe UI', Roboto, system-ui, sans-serif"
MONO = "'JetBrains Mono', 'Cascadia Code', Consolas, monospace"

BG = "#0d1017"
PANEL = "#161a24"
PANEL_2 = "#1c2130"
LINE = "#2a3144"
TEXT = "#e7e9ef"
MUTED = "#8a91a3"

STATUS = {
    "pending": "#5b6276",
    "active": "#f0b45a",
    "done": "#8fd16a",
    "failed": "#f7768e",
    "skipped": "#5b6276",
    "running": "#f0b45a",
    "ok": "#8fd16a",
}
KIND = {"look": "#7aa2f7", "change": "#8fd16a", "run": "#f0b45a", "delegate": "#bb9af7", "other": "#8a91a3"}

# key: (title, accent, side)
BRANCHES = [
    ("intent", "How Claude read your prompt", "#7aa2f7", "left"),
    ("tools", "Tools it will reach for", "#bb9af7", "left"),
    ("plan", "The plan, step by step", "#8fd16a", "right"),
    ("next", "What you'll likely want next", "#f0b45a", "right"),
]

W = 1480
CX = W // 2
CENTER_W = 330
BW = 172          # branch node width
B_OFF = 196       # centre -> branch inner edge
C_OFF = 418       # centre -> child inner edge
CW = 300          # child node width
TOP = 118


def esc(s) -> str:
    return html.escape(str(s if s is not None else ""), quote=True)


def wrap(s, n, max_lines=3):
    lines = textwrap.wrap(" ".join(str(s or "").split()), n) or []
    if max_lines and len(lines) > max_lines:
        lines = lines[:max_lines]
        lines[-1] = lines[-1][: n - 1].rstrip() + "…"
    return lines


def text_block(x, y, lines, size, color, weight=400, lh=None, anchor="start", family=FONT, style=""):
    lh = lh or size * 1.35
    out = []
    for i, ln in enumerate(lines):
        out.append(
            f'<text x="{x:.1f}" y="{y + i * lh:.1f}" font-family="{family}" font-size="{size}" '
            f'font-weight="{weight}" fill="{color}" text-anchor="{anchor}" {style}>{esc(ln)}</text>'
        )
    return "\n".join(out)


def curve(x1, y1, x2, y2, color, width=2, opacity=0.55, dashed=False):
    mx = (x1 + x2) / 2
    dash = ' stroke-dasharray="5 5"' if dashed else ""
    return (
        f'<path d="M{x1:.1f},{y1:.1f} C{mx:.1f},{y1:.1f} {mx:.1f},{y2:.1f} {x2:.1f},{y2:.1f}" '
        f'fill="none" stroke="{color}" stroke-width="{width}" stroke-opacity="{opacity}"{dash}/>'
    )


# ---------- child nodes ----------

def _child_lines(item, kind):
    inset = 34 if kind == "plan" else 0
    title_chars = int((CW - 28 - inset) / 7.3)
    detail_chars = int((CW - 28 - inset) / 6.2)
    title = wrap(item.get("label", ""), title_chars, 3)
    detail = wrap(item.get("detail", ""), detail_chars, 3)
    return title, detail, inset


def child_height(item, kind):
    title, detail, _ = _child_lines(item, kind)
    h = 22 + 17 * len(title)
    if detail:
        h += 4 + 15 * len(detail)
    return max(h, 44 if kind == "plan" else 40)


def draw_child(x, y, item, kind, accent):
    h = child_height(item, kind)
    title, detail, inset = _child_lines(item, kind)
    status = item.get("status", "pending")
    out = []
    if item.get("shimmer"):
        out.append(
            f'<rect x="{x}" y="{y}" width="{CW}" height="{h}" rx="10" fill="url(#shimmer)" stroke="{LINE}"/>'
        )
        out.append(text_block(x + 14, y + 25, ["thinking…"], 13, MUTED, style='font-style="italic"'))
        return "\n".join(out), h

    stroke = accent if kind != "plan" else STATUS.get(status, LINE)
    fill = PANEL_2 if status == "active" else PANEL
    sw = 2 if status == "active" else 1
    out.append(
        f'<rect x="{x}" y="{y}" width="{CW}" height="{h}" rx="10" fill="{fill}" '
        f'stroke="{stroke}" stroke-opacity="{1 if kind == "plan" else 0.45}" stroke-width="{sw}"/>'
    )
    if status == "active":
        out.append(
            f'<rect x="{x - 3}" y="{y - 3}" width="{CW + 6}" height="{h + 6}" rx="13" fill="none" '
            f'stroke="{STATUS["active"]}" stroke-width="2">'
            f'<animate attributeName="stroke-opacity" values="0.9;0.15;0.9" dur="1.6s" repeatCount="indefinite"/></rect>'
        )
    if kind == "plan":
        c = STATUS.get(status, LINE)
        cy = y + 22
        num = item.get("num", "")
        if status == "done":
            out.append(f'<circle cx="{x + 22}" cy="{cy}" r="11" fill="{c}"/>')
            out.append(f'<path d="M{x + 16.5},{cy} l4,4 l7,-8" fill="none" stroke="{BG}" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"/>')
        elif status == "failed":
            out.append(f'<circle cx="{x + 22}" cy="{cy}" r="11" fill="{c}"/>')
            out.append(text_block(x + 22, cy + 4.5, ["!"], 13, BG, 800, anchor="middle"))
        else:
            fillc = c if status == "active" else "none"
            txt = BG if status == "active" else MUTED
            out.append(f'<circle cx="{x + 22}" cy="{cy}" r="11" fill="{fillc}" stroke="{c}" stroke-width="1.5"/>')
            out.append(text_block(x + 22, cy + 4.5, [str(num)], 12, txt, 700, anchor="middle"))
    tx = x + 14 + inset
    title_color = MUTED if status in ("skipped",) else TEXT
    out.append(text_block(tx, y + 26, title, 13, title_color, 600, lh=17))
    if detail:
        out.append(text_block(tx, y + 26 + 17 * len(title) + 2, detail, 11.5, MUTED, lh=15))
    return "\n".join(out), h


# ---------- main ----------

def _items(state, key):
    items = list(state.get(key) or [])
    if key == "plan":
        for i, it in enumerate(items, 1):
            it.setdefault("num", i)
    if not items and state.get("phase") == "thinking":
        items = [{"shimmer": True}]
    if not items:
        items = [{"label": "—", "detail": "nothing here for this prompt"}]
    return items


def _phase_label(state):
    phase = state.get("phase", "thinking")
    plan = state.get("plan") or []
    active = next((i for i, s in enumerate(plan, 1) if s.get("status") == "active"), None)
    done = sum(1 for s in plan if s.get("status") == "done")
    if phase == "thinking":
        return "THINKING", STATUS["active"], "Reading your prompt"
    if phase == "done":
        return "FINISHED", STATUS["done"], f"{done} of {len(plan)} steps done" if plan else "Done"
    if active:
        return "WORKING", STATUS["active"], f"Step {active} of {len(plan)}"
    return "PLAN READY", "#7aa2f7", f"{len(plan)} steps planned"


def render_svg(state: dict) -> str:
    gap = 10
    block_gap = 30

    # measure each side
    sides = {"left": [], "right": []}
    for key, title, accent, side in BRANCHES:
        items = _items(state, key)
        heights = [child_height(it, key) for it in items]
        children_h = sum(heights) + gap * (len(heights) - 1)
        block_h = max(54, children_h)
        sides[side].append((key, title, accent, items, heights, children_h, block_h))
    side_h = {s: sum(b[6] for b in blocks) + block_gap * (len(blocks) - 1) for s, blocks in sides.items()}

    # centre node size
    title_lines = wrap(state.get("title") or "New prompt", 26, 2)
    prompt_lines = wrap(f"“{state.get('prompt') or '…'}”", 44, 6)
    center_h = 34 + 25 * len(title_lines) + 10 + 17 * len(prompt_lines) + 22
    map_h = max(side_h["left"], side_h["right"], center_h) + 20
    cy = TOP + map_h / 2

    body = []
    # connectors + nodes
    for side, blocks in sides.items():
        sign = 1 if side == "right" else -1
        y = TOP + (map_h - side_h[side]) / 2
        for key, title, accent, items, heights, children_h, block_h in blocks:
            by = y + block_h / 2
            # branch node
            bx = CX + B_OFF if sign > 0 else CX - B_OFF - BW
            b_lines = wrap(title, 22, 2)
            bh = 20 + 16 * len(b_lines)
            body.append(curve(CX + sign * CENTER_W / 2, cy, CX + sign * B_OFF, by, accent, 2.5, 0.7))
            body.append(
                f'<rect x="{bx}" y="{by - bh / 2:.1f}" width="{BW}" height="{bh}" rx="{bh / 2:.1f}" '
                f'fill="{accent}" fill-opacity="0.14" stroke="{accent}" stroke-width="1.5"/>'
            )
            body.append(text_block(bx + BW / 2, by - bh / 2 + 24, b_lines, 13, accent, 700, lh=16, anchor="middle"))
            # children
            cyy = y + (block_h - children_h) / 2
            for it, h in zip(items, heights):
                child_x = CX + C_OFF if sign > 0 else CX - C_OFF - CW
                start_x = CX + sign * (B_OFF + BW)
                end_x = child_x if sign > 0 else child_x + CW
                line_c = STATUS.get(it.get("status"), accent) if key == "plan" else accent
                body.append(curve(start_x, by, end_x, cyy + h / 2, line_c, 1.6, 0.5, dashed=bool(it.get("shimmer"))))
                svg, _ = draw_child(child_x, cyy, it, key, accent)
                body.append(svg)
                cyy += h + gap
            y += block_h + block_gap

    # centre node
    cx0 = CX - CENTER_W / 2
    cy0 = cy - center_h / 2
    body.append(
        f'<rect x="{cx0}" y="{cy0:.1f}" width="{CENTER_W}" height="{center_h:.1f}" rx="18" '
        f'fill="url(#centerGrad)" stroke="#7aa2f7" stroke-opacity="0.6" stroke-width="1.5" filter="url(#glow)"/>'
    )
    body.append(text_block(CX, cy0 + 22, ["YOUR PROMPT"], 10.5, "#7aa2f7", 700, anchor="middle", style='letter-spacing="1.6"'))
    body.append(text_block(CX, cy0 + 48, title_lines, 19, TEXT, 700, lh=25, anchor="middle"))
    py = cy0 + 48 + 25 * len(title_lines) + 4
    body.append(text_block(CX, py, prompt_lines, 12.5, MUTED, lh=17, anchor="middle", style='font-style="italic"'))

    map_bottom = TOP + map_h

    # ---------- timeline ----------
    events = (state.get("events") or [])[-9:]
    row_h = 28
    tl_y = map_bottom + 26
    tl_h = 56 + max(1, len(events)) * row_h + 8
    tl = [
        f'<rect x="30" y="{tl_y}" width="{W - 60}" height="{tl_h}" rx="14" fill="{PANEL}" stroke="{LINE}"/>',
        text_block(52, tl_y + 30, ["Right now — every tool call, in plain English"], 14, TEXT, 700),
        text_block(W - 52, tl_y + 30, [f"{len(state.get('events') or [])} tool calls this prompt"], 12, MUTED, anchor="end"),
    ]
    if not events:
        tl.append(text_block(52, tl_y + 66, ["No tools used yet — Claude is still thinking before it acts."], 12.5, MUTED, style='font-style="italic"'))
    for i, ev in enumerate(events):
        ry = tl_y + 50 + i * row_h
        st = ev.get("status", "ok")
        c = STATUS.get(st, MUTED)
        kc = KIND.get(tool_kind(ev.get("tool", "")), MUTED)
        t = time.strftime("%H:%M:%S", time.localtime(ev.get("t", time.time())))
        tl.append(text_block(52, ry + 18, [t], 11.5, MUTED, family=MONO))
        if st == "running":
            tl.append(
                f'<circle cx="132" cy="{ry + 14}" r="5" fill="{c}">'
                f'<animate attributeName="opacity" values="1;0.25;1" dur="1s" repeatCount="indefinite"/></circle>'
            )
        else:
            tl.append(f'<circle cx="132" cy="{ry + 14}" r="5" fill="{c}"/>')
        name = ev.get("tool", "")
        short = name.split("__")[-1] if name.startswith("mcp__") else name
        pill_w = max(56, 8 * len(short) + 18)
        tl.append(f'<rect x="148" y="{ry + 3}" width="{pill_w}" height="22" rx="6" fill="{kc}" fill-opacity="0.16" stroke="{kc}" stroke-opacity="0.5"/>')
        tl.append(text_block(148 + pill_w / 2, ry + 18.5, [short], 11.5, kc, 600, anchor="middle", family=MONO))
        text = ev.get("text", "")
        suffix = {"running": "  · in progress", "failed": "  · failed"}.get(st, "")
        line = wrap(text + suffix, 150, 1)
        tl.append(text_block(148 + pill_w + 14, ry + 18.5, line, 12.5, TEXT if st != "failed" else STATUS["failed"]))
    body.extend(tl)

    # ---------- legend ----------
    lg_y = tl_y + tl_h + 22
    leg = []
    x = 52
    for label, key in [("not started", "pending"), ("working on it", "active"), ("done", "done"), ("failed", "failed")]:
        leg.append(f'<circle cx="{x}" cy="{lg_y + 10}" r="6" fill="{STATUS[key]}"/>')
        leg.append(text_block(x + 12, lg_y + 14.5, [label], 12, MUTED))
        x += 32 + len(label) * 7.5
    x += 20
    for label, key in [("looking", "look"), ("changing", "change"), ("running", "run"), ("delegating", "delegate")]:
        leg.append(f'<rect x="{x - 6}" y="{lg_y + 4}" width="12" height="12" rx="3" fill="{KIND[key]}" fill-opacity="0.6"/>')
        leg.append(text_block(x + 12, lg_y + 14.5, [label], 12, MUTED))
        x += 32 + len(label) * 7.5
    gy = lg_y + 40
    leg.append(text_block(52, gy, ["Decoding Claude Code's terminal"], 12.5, TEXT, 700))
    col_w = (W - 104) / 2
    for i, (sym, meaning) in enumerate(GLOSSARY):
        gx = 52 + (i % 2) * col_w
        gyy = gy + 24 + (i // 2) * 22
        leg.append(text_block(gx, gyy, [sym], 12, "#7aa2f7", 600, family=MONO))
        leg.append(text_block(gx + 170, gyy, [meaning], 12, MUTED))
    H = int(gy + 24 + ((len(GLOSSARY) + 1) // 2) * 22 + 20)
    body.extend(leg)

    # ---------- header ----------
    badge, badge_c, sub = _phase_label(state)
    thinking = wrap(state.get("thinking") or "", 120, 1)
    updated = time.strftime("%H:%M:%S", time.localtime(state.get("updated", time.time())))
    head = [
        f'<circle cx="48" cy="44" r="9" fill="none" stroke="#7aa2f7" stroke-width="2"/>',
        f'<circle cx="48" cy="44" r="3.5" fill="#f0b45a"/>',
        text_block(66, 50, ["EXplodium"], 20, TEXT, 800),
        text_block(190, 50, ["see what Claude is thinking, doing, and doing next"], 13, MUTED),
        f'<rect x="{W - 300}" y="28" width="{len(badge) * 10 + 42}" height="28" rx="14" fill="{badge_c}" fill-opacity="0.16" stroke="{badge_c}"/>',
    ]
    if badge in ("THINKING", "WORKING"):
        head.append(
            f'<circle cx="{W - 286}" cy="42" r="4" fill="{badge_c}">'
            f'<animate attributeName="opacity" values="1;0.2;1" dur="1.2s" repeatCount="indefinite"/></circle>'
        )
    head.append(text_block(W - 276, 46.5, [badge], 12, badge_c, 800, style='letter-spacing="1.2"'))
    head.append(text_block(W - 40, 46.5, [sub], 13, TEXT, 600, anchor="end"))
    head.append(text_block(W - 40, 70, [f"updated {updated}"], 11, MUTED, anchor="end"))
    if thinking:
        head.append(text_block(48, 86, ["Now: " + thinking[0]], 13, "#c8cbd6", style='font-style="italic"'))
    head.append(f'<line x1="30" y1="{TOP - 14}" x2="{W - 30}" y2="{TOP - 14}" stroke="{LINE}"/>')

    defs = f"""<defs>
  <linearGradient id="centerGrad" x1="0" y1="0" x2="1" y2="1">
    <stop offset="0" stop-color="#1f2a44"/><stop offset="1" stop-color="#171b28"/>
  </linearGradient>
  <linearGradient id="shimmer" x1="0" y1="0" x2="1" y2="0">
    <stop offset="0" stop-color="{PANEL}"/><stop offset="0.5" stop-color="#262d40"/><stop offset="1" stop-color="{PANEL}"/>
    <animateTransform attributeName="gradientTransform" type="translate" from="-1 0" to="1 0" dur="1.6s" repeatCount="indefinite"/>
  </linearGradient>
  <filter id="glow" x="-30%" y="-30%" width="160%" height="160%">
    <feGaussianBlur stdDeviation="10" result="b"/>
    <feColorMatrix in="b" type="matrix" values="0 0 0 0 0.25  0 0 0 0 0.4  0 0 0 0 0.85  0 0 0 0.45 0"/>
    <feMerge><feMergeNode/><feMergeNode in="SourceGraphic"/></feMerge>
  </filter>
</defs>"""

    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}" width="{W}" height="{H}" role="img" '
        f'aria-label="EXplodium mind map: {esc(state.get("title") or "prompt")}">\n{defs}\n'
        f'<rect width="{W}" height="{H}" fill="{BG}"/>\n'
        + "\n".join(head)
        + "\n"
        + "\n".join(body)
        + "\n</svg>\n"
    )
