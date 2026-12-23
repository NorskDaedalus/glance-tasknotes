"""Turn the selected rows into HTML that sits naturally inside a Glance widget."""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, tzinfo
from html import escape
from typing import Callable, Dict, List, Optional, Sequence
from urllib.parse import quote

from .dates import format_clock
from .query import OVERDUE, UNDATED, Query, Row
from .recurrence import date_part
from .settings import Settings
from .tasks import tag_matches

_MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
_DAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
_COLOR = re.compile(r"^(#[0-9a-fA-F]{3,8}|[a-zA-Z]{3,20})$")
_REPEAT_ICON = '<span class="tn-repeat" role="img" aria-label="Repeats" title="Repeats"></span>'
_ICON = (
    'url("data:image/svg+xml,%3Csvg xmlns=\'http://www.w3.org/2000/svg\' viewBox=\'0 0 20 20\' fill=\'none\' '
    "stroke=\'black\' stroke-width=\'1.8\' stroke-linecap=\'round\' stroke-linejoin=\'round\'%3E%3Cpath "
    "d=\'M16 7.5A6.5 6.5 0 0 0 4.7 5.3L3 7M3 3v4h4M4 12.5a6.5 6.5 0 0 0 11.3 2.2L17 13M17 17v-4h-4\'/%3E%3C/svg%3E\")"
)

CSS = """
.tn { --tn-repeat-icon: __ICON__; }
.tn-group + .tn-group { margin-top: 2.2rem; }
.tn-head { display: flex; align-items: baseline; gap: .9rem; margin-bottom: .8rem; }
.tn-head-title { font-size: var(--font-size-h4); color: var(--color-text-highlight); }
.tn-head-title.is-late { color: var(--color-negative); }
.tn-head-sub, .tn-count { font-size: var(--font-size-h6); color: var(--color-text-subdue); }
.tn-count { margin-left: auto; font-variant-numeric: tabular-nums; white-space: nowrap; }
.tn-list { list-style: none; margin: 0; padding: 0; }
.tn-row { display: flex; align-items: flex-start; gap: 1.1rem; padding: .5rem 0; transition: opacity .2s; }
.tn-row.is-busy { opacity: .55; }
.tn-box { -webkit-appearance: none; appearance: none; flex: none; position: relative; cursor: pointer;
  width: 1.4rem; height: 1.4rem; margin: .12rem 0 0; border-radius: .3rem; background: none;
  border: 2px solid var(--tn-prio, var(--color-text-subdue)); transition: border-color .2s; }
.tn-box::before { content: ""; position: absolute; inset: -.8rem; }
.tn-box::after { content: ""; position: absolute; inset: .3rem; border-radius: .1rem; opacity: 0;
  background: var(--color-primary); transition: opacity .2s; }
.tn-box:checked::after { opacity: 1; }
.tn-box:focus-visible { outline: 2px solid var(--color-primary); outline-offset: 2px; }
.tn-box:disabled { cursor: default; }
.tn-row.is-locked .tn-box { opacity: .45; cursor: not-allowed; }
.tn-body { flex: 1; min-width: 0; }
.tn-title { color: var(--color-text-highlight); overflow-wrap: anywhere; }
.tn-title:hover { color: var(--color-primary); }
.tn-row.is-done .tn-title { text-decoration: line-through; color: var(--color-text-subdue); }
.tn-meta { display: flex; flex-wrap: wrap; gap: .1rem 1rem; margin-top: .15rem;
  font-size: var(--font-size-h6); color: var(--color-text-subdue); }
.tn-meta > span { display: inline-flex; align-items: center; gap: .35rem; }
.tn-repeat { width: .95rem; height: .95rem; background: currentColor;
  -webkit-mask: var(--tn-repeat-icon) center / contain no-repeat; mask: var(--tn-repeat-icon) center / contain no-repeat; }
.tn-meta .is-late { color: var(--color-negative); }
.tn-row.is-done .tn-meta { opacity: .65; }
.tn-time { flex: none; margin-top: .1rem; font-size: var(--font-size-h6); color: var(--color-text-subdue);
  font-variant-numeric: tabular-nums; white-space: nowrap; }
.tn-empty, .tn-more, .tn-status, .tn-warn { font-size: var(--font-size-h6); color: var(--color-text-subdue); }
.tn-more { margin-top: .9rem; }
.tn-status { margin-top: 1.1rem; }
.tn-status.is-error, .tn-warn, .tn-error-title { color: var(--color-negative); }
.tn-warn { margin-bottom: 1rem; }
.tn-error p { margin-top: .5rem; color: var(--color-text-subdue); }
:root[data-tn-script] .tn-warn { display: none; }
:root:not([data-tn-script]) .tn-box { pointer-events: none; opacity: .4; }
"""

CSS = CSS.replace("__ICON__", _ICON)


@dataclass
class Context:
    settings: Settings
    vault_name: str
    today: date
    tz: tzinfo
    sign: Callable[[str, str], str]
    hour_cycle: str = "24h"
    meta: Sequence[str] = ("tags", "projects")
    headings: bool = True


def _day_name(day: date) -> str:
    return _DAYS[day.weekday()]


def short_date(day: date) -> str:
    return f"{_MONTHS[day.month - 1]} {day.day}"


def long_date(day: date) -> str:
    return f"{_day_name(day)[:3]}, {short_date(day)}"


def heading(group: str, today: date):
    """(title, subtitle) for a group of rows."""
    if group == OVERDUE:
        return "Overdue", ""
    if group == UNDATED:
        return "No date", ""
    day = date.fromisoformat(group)
    delta = (day - today).days
    if delta == 0:
        return "Today", long_date(day)
    if delta == 1:
        return "Tomorrow", long_date(day)
    if delta == -1:
        return "Yesterday", long_date(day)
    if 1 < delta < 7:
        return _day_name(day), short_date(day)
    return long_date(day), ""


_MD_SUFFIX = re.compile(r"\.md$", re.IGNORECASE)


def obsidian_link(vault: str, path: Optional[str] = None) -> str:
    link = "obsidian://open?vault=" + quote(vault, safe="")
    if path:
        link += "&file=" + quote(_MD_SUFFIX.sub("", path), safe="")
    return link


def _wiki(text: str) -> str:
    """[[Folder/Note|Alias]] -> Alias (or Note)."""
    match = re.fullmatch(r"\[\[([^\]|]+)(?:\|([^\]]+))?\]\]", text.strip())
    if not match:
        return text
    return (match.group(2) or match.group(1).rsplit("/", 1)[-1]).strip()


def _color(value: str) -> Optional[str]:
    return value if _COLOR.match(value or "") else None


def _row(row: Row, ctx: Context) -> str:
    t, cfg = row.task, ctx.settings
    priority = cfg.priority_for(t.priority)
    notable = priority is not None and priority.value != cfg.default_priority and priority.weight > 0
    classes = ["tn-row"]
    if row.done:
        classes.append("is-done")
    if t.locked:
        classes.append("is-locked")

    style = ""
    if notable and priority and _color(priority.color):
        style = f' style="--tn-prio:{_color(priority.color)}"'
    verb = "not done" if row.done else "done"
    label = escape(f"Mark “{t.title}” as {verb}", quote=True)
    attrs = f'aria-label="{label}"{style}'
    if row.done:
        attrs += " checked"
    if t.locked:
        attrs += f' disabled title="{escape(t.locked, quote=True)}"'
    box = f'<input type="checkbox" class="tn-box" {attrs}>'

    facts: List[str] = []
    if row.group == OVERDUE and row.date:
        facts.append(f'<span class="is-late">{escape(row.source or "due")} {escape(short_date(row.date))}</span>')
    elif row.source == "due" and row.group != UNDATED:
        facts.append("<span>due</span>")
    elif row.source == "scheduled" and t.due and row.group not in (OVERDUE, UNDATED):
        other = date_part(t.due)
        if other and other != row.group:
            try:
                facts.append(f"<span>due {escape(short_date(date.fromisoformat(other)))}</span>")
            except ValueError:
                pass
    if t.recurrence:
        facts.append(f"<span>{_REPEAT_ICON}</span>")
    if notable and priority:
        facts.append(f"<span>{escape(priority.label)}</span>")
    if "projects" in ctx.meta:
        facts += [f"<span>{escape(_wiki(p))}</span>" for p in t.projects[:2]]
    if "contexts" in ctx.meta:
        facts += [f"<span>{escape(c)}</span>" for c in t.contexts[:3]]
    if "tags" in ctx.meta:
        shown = [x for x in t.tags if not (cfg.identification == "tag" and tag_matches(x, cfg.task_tag) and x.lower() == cfg.task_tag.lower())]
        facts += [f"<span>#{escape(x)}</span>" for x in shown[:3]]
        if len(shown) > 3:
            facts.append(f"<span>+{len(shown) - 3}</span>")
    meta = f'<div class="tn-meta">{"".join(facts)}</div>' if facts else ""

    when = f'<span class="tn-time">{escape(format_clock(row.time, ctx.hour_cycle))}</span>' if row.time else ""
    href = escape(obsidian_link(ctx.vault_name, t.path), quote=True)
    return (
        f'<li class="{" ".join(classes)}" data-id="{escape(t.path, quote=True)}" '
        f'data-instance="{escape(row.instance, quote=True)}" data-token="{ctx.sign(t.path, row.instance)}">'
        f'{box}<div class="tn-body"><a class="tn-title" href="{href}" draggable="false">{escape(t.title)}</a>{meta}</div>{when}</li>'
    )


def _empty(q: Query, today: date) -> str:
    what = "tasks" if not q.tags else (" and " if q.tags_all else " or ").join(f"#{t}" for t in q.tags) + " tasks"
    if not q.days and q.overdue and not q.undated:
        return f"No overdue {what}."
    if q.days == [today] and not q.undated:
        return f"No {what} for today."
    return f"No {what} for these days."


def widget(rows: Sequence[Row], hidden: int, q: Query, ctx: Context) -> str:
    out = [f"<style>{CSS}</style>", '<div class="tn">']
    out.append(
        '<p class="tn-warn">Checkboxes are switched off: the Glance page isn’t loading this service’s script. '
        "Add the script tag from the setup guide to Glance’s <code>document.head</code>.</p>"
    )
    if not rows:
        out.append(f'<p class="tn-empty">{escape(_empty(q, ctx.today))}</p>')
    else:
        groups: Dict[str, List[Row]] = {}
        for row in rows:
            groups.setdefault(row.group, []).append(row)
        for group, members in groups.items():
            out.append(f'<section class="tn-group" data-group="{escape(group)}">')
            if ctx.headings:
                title, sub = heading(group, ctx.today)
                late = group == OVERDUE
                count = str(len(members)) if late else f"{sum(1 for r in members if r.done)} of {len(members)}"
                subtitle = f'<span class="tn-head-sub">{escape(sub)}</span>' if sub else ""
                out.append(
                    '<div class="tn-head">'
                    f'<h3 class="tn-head-title{" is-late" if late else ""}">{escape(title)}</h3>{subtitle}'
                    f'<span class="tn-count" data-kind="{"total" if late else "progress"}">{count}</span></div>'
                )
            out.append('<ul class="tn-list">' + "".join(_row(r, ctx) for r in members) + "</ul></section>")
        if hidden:
            out.append(f'<p class="tn-more">+{hidden} more</p>')
    out.append('<p class="tn-status" role="status" aria-live="polite" hidden></p></div>')
    return "".join(out)


def message(title: str, detail: str) -> str:
    return (
        f"<style>{CSS}</style>"
        f'<div class="tn tn-error"><p class="tn-error-title" style="margin:0">{escape(title)}</p>'
        f"<p>{escape(detail)}</p></div>"
    )
