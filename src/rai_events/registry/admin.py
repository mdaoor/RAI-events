"""HTML for the registry admin page: plain server-rendered pages, one small script for live checks. No CDN, no build."""
from __future__ import annotations

import difflib
import json
from html import escape
from typing import Any, Iterable
from urllib.parse import quote

from ..envelope import EVIDENCE_CLASSES, STAGES
from .compat import MODES

CSS = """
body{font:15px/1.45 system-ui,-apple-system,Segoe UI,sans-serif;margin:0;color:#1d2330;background:#f6f7f9}
header{background:#1d2330;color:#fff;padding:.7rem 1.2rem;display:flex;gap:1.2rem;align-items:center}
header a{color:#fff;text-decoration:none}header .me{margin-left:auto;font-size:.9em;opacity:.85}
main{max-width:1180px;margin:1.2rem auto;padding:0 1rem}h1{font-size:1.4rem}h2{font-size:1.1rem;margin-top:1.6rem}
table{border-collapse:collapse;width:100%;background:#fff}th,td{border-bottom:1px solid #e3e6ea;padding:.4rem .55rem;
text-align:left;vertical-align:top}th{font-size:.85em;color:#555}code,.mono,textarea{font-family:ui-monospace,Menlo,monospace}
.pill{display:inline-block;padding:0 .45rem;border-radius:9px;font-size:.8em;background:#e6e8ec}
.ok{background:#d9f2e3}.warn{background:#fdf0cf}.bad{background:#fbdcdc}.card{background:#fff;border:1px solid #e3e6ea;
border-radius:8px;padding:.8rem 1rem;margin:.8rem 0}textarea{width:100%;min-height:22rem;font-size:13px}
input,select{font:inherit;padding:.25rem .4rem}button{font:inherit;padding:.35rem .8rem;border-radius:6px;
border:1px solid #1d2330;background:#1d2330;color:#fff;cursor:pointer}button.light{background:#fff;color:#1d2330}
.flash{padding:.6rem .9rem;border-radius:6px;margin:.8rem 0}.muted{color:#667}.small{font-size:.85em}
.grid{display:grid;grid-template-columns:1fr 1fr;gap:1rem}pre.diff{background:#fff;border:1px solid #e3e6ea;padding:.6rem;
overflow:auto;font-size:12.5px}.add{color:#11602f}.del{color:#9b1c1c}label{display:block;margin:.35rem 0}
"""

TONE = {"active": "ok", "draft": "warn", "deprecated": "warn", "retired": "bad", "superseded": "", "rejected": "bad"}


def pill(text: Any, tone: str = "") -> str:
    return f'<span class="pill {tone}">{escape(str(text))}</span>'


def page(title: str, body: str, *, person: Any = None, msg: str = "", bad: bool = False) -> str:
    me = (f'<span class="me">{escape(person.name)} · {escape(", ".join(sorted(person.roles)) or "no roles")} · '
          f'<form method="post" action="/admin/logout" style="display:inline"><button class="light">Sign out</button>'
          f'</form></span>') if person else ""
    nav = ('<a href="/admin">Event types</a><a href="/admin/new">Add a type</a><a href="/admin/producers">Producers</a>'
           '<a href="/admin/import">Import and export</a><a href="/admin/history">History</a>') if person else ""
    flash = f'<div class="flash {"bad" if bad else "ok"}">{escape(msg)}</div>' if msg else ""
    return (f'<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" '
            f'content="width=device-width,initial-scale=1"><title>{escape(title)} · RAI event registry</title>'
            f'<style>{CSS}</style></head><body><header><b>RAI event registry</b>{nav}{me}</header>'
            f'<main>{flash}{body}</main></body></html>')


def _csrf(csrf: str) -> str:
    return f'<input type="hidden" name="csrf" value="{escape(csrf)}">'


def login() -> str:
    return page("Sign in", '<h1>Sign in</h1><div class="card"><form method="post" action="/admin/login">'
                '<label>Your registry token <input type="password" name="token" size="50" autocomplete="off" required>'
                '</label><button>Sign in</button></form><p class="small muted">The token is checked against its '
                'SHA-256 in the registry\'s people file. The page keeps a signed cookie for eight hours.</p></div>')


def catalog(types: list[dict], stage: str | None, person: Any, msg: str = "", bad: bool = False) -> str:
    opts = "".join(f'<option {"selected" if s == stage else ""}>{s}</option>' for s in STAGES)
    rows: dict[str, list[str]] = {}
    for t in types:
        drafts = f' {pill(str(len(t["drafts"])) + " draft", "warn")}' if t["drafts"] else ""
        rows.setdefault(t["stage"], []).append(
            f'<tr><td><a class="mono" href="/admin/types/{quote(t["type"])}">{escape(t["type"])}</a>'
            f'{" " + pill("protected") if t["protected"] else ""}</td><td>{pill(t["status"], TONE.get(t["status"], ""))}'
            f'{drafts}</td><td class="mono">{escape(t["version"] or "none")}</td><td>{escape(t["owner"])}</td>'
            f'<td>{t["last_7_days"]["accepted"]}</td><td>{t["last_7_days"]["rejected"] or ""}</td></tr>')
    body = [f'<h1>Event types</h1><form class="row"><label>Stage <select name="stage" onchange="this.form.submit()">'
            f'<option value="">all</option>{opts}</select></label></form>',
            f'<p class="small muted">{len(types)} types. "Rejected" counts events the gateway refused in the last '
            f'7 days (schema problems or a token without the grant).</p>']
    for st in [s for s in STAGES if s in rows]:
        body.append(f'<h2>{escape(st)}</h2><table><thead><tr><th>Type</th><th>Status</th><th>Active version</th>'
                    f'<th>Owner</th><th>Accepted (7 days)</th><th>Rejected</th></tr></thead><tbody>'
                    + "".join(rows[st]) + "</tbody></table>")
    return page("Event types", "".join(body), person=person, msg=msg, bad=bad)


def new_type(person: Any, csrf: str, msg: str = "", values: dict | None = None) -> str:
    v = values or {}
    st = "".join(f'<option {"selected" if s == v.get("stage") else ""}>{s}</option>' for s in STAGES)
    ev = "".join(f'<option {"selected" if s == v.get("evidenceclass") else ""}>{s}</option>' for s in EVIDENCE_CLASSES)
    body = (f'<h1>Add an event type</h1><div class="card"><form method="post" action="/admin/new">{_csrf(csrf)}'
            f'<label>Type <input name="type" class="mono" size="40" placeholder="acme.loan.decided" '
            f'value="{escape(v.get("type", ""))}" required></label>'
            f'<label>Stage <select name="stage">{st}</select></label>'
            f'<label>Evidence class <select name="evidenceclass">{ev}</select></label>'
            f'<label>Owner <input name="owner" value="{escape(v.get("owner", person.name))}"></label>'
            f'<label>Description <input name="description" size="60" value="{escape(v.get("description", ""))}"></label>'
            f'<p class="small muted">The type starts as a draft built from the template for its stage. Edit the schema '
            f'on its page, then activate it.</p><button>Add the type</button></form></div>')
    return page("Add a type", body, person=person, msg=msg, bad=bool(msg))


def _diff(a: Any, b: Any, la: str, lb: str) -> str:
    left = json.dumps(a, indent=2, sort_keys=True).splitlines()
    right = json.dumps(b, indent=2, sort_keys=True).splitlines()
    out = []
    for line in difflib.unified_diff(left, right, la, lb, lineterm="", n=2):
        cls = "add" if line.startswith("+") and not line.startswith("+++") else (
            "del" if line.startswith("-") and not line.startswith("---") else "")
        out.append(f'<span class="{cls}">{escape(line)}</span>')
    return '<pre class="diff">' + ("\n".join(out) or "No difference.") + "</pre>"


def type_page(t: dict, person: Any, csrf: str, *, draft_text: str | None = None, diff: tuple | None = None,
              test: dict | None = None, msg: str = "", bad: bool = False) -> str:
    name = t["type"]
    q = quote(name)
    head = (f'<h1 class="mono">{escape(name)}</h1><p>{pill(t["status"], TONE.get(t["status"], ""))} '
            f'{pill("protected") if t["protected"] else ""} stage <b>{escape(t["stage"])}</b> · evidence '
            f'<b>{escape(t["evidenceclass"])}</b> · active <b class="mono">{escape(t["version"] or "none")}</b> · '
            f'compatibility <b>{escape(t["compat"])}</b> · owner {escape(t["owner"])}</p>'
            f'<p class="muted">{escape(t["description"])}</p>')
    vrows = []
    for v in t["versions"]:
        acts = ""
        if v["status"] == "draft":
            acts = (f'<form method="post" action="/admin/types/{q}/versions/{v["version"]}/decide" style="display:inline">'
                    f'{_csrf(csrf)}<button name="decision" value="activate">Activate</button> '
                    f'<button class="light" name="decision" value="reject">Reject</button></form>')
        vrows.append(f'<tr><td class="mono"><a href="/admin/types/{q}?diff={v["version"]}">{v["version"]}</a></td>'
                     f'<td>{pill(v["status"], TONE.get(v["status"], ""))}{" " + pill("breaking", "bad") if v["breaking"] else ""}'
                     f'</td><td class="small">{escape(v["created_by"])}<br>{escape(v["created_at"])}</td>'
                     f'<td class="small">{escape(v["decided_by"] or "")}</td><td class="small">{escape(v["comment"])}'
                     f'{"<br>" + "<br>".join(escape(c) for c in v["changes"]) if v["changes"] else ""}</td><td>{acts}</td></tr>')
    second = ("Activating a draft of this type needs a second person with schema_approver." if t["protected"] else
              "A new major version needs a second person with schema_approver to activate.")
    versions = (f'<h2>Versions</h2><p class="small muted">{second} Click a version to compare it with the active one.'
                f'</p><table><thead><tr><th>Version</th><th>Status</th><th>Written by</th><th>Decided by</th>'
                f'<th>Comment and changes</th><th></th></tr></thead><tbody>{"".join(vrows)}</tbody></table>')
    diff_html = f'<h2>Compare</h2>{_diff(diff[0], diff[1], diff[2], diff[3])}' if diff else ""
    text = draft_text if draft_text is not None else json.dumps(t["schema"] or {}, indent=2)
    editor = (f'<h2>Edit</h2><div class="card"><form method="post" action="/admin/types/{q}/draft">{_csrf(csrf)}'
              f'<textarea name="schema" id="schema" spellcheck="false">{escape(text)}</textarea>'
              f'<div id="live" class="small muted">Checked as you type.</div>'
              f'<label>Comment <input name="comment" size="70"></label>'
              f'<label><input type="checkbox" name="major" value="1" id="major"> Save as a new major version '
              f'(allowed to break consumers; needs a second person)</label><button>Save as a draft</button></form>'
              f'</div>{_live_script(q, csrf)}')
    sample = json.dumps(test["data"], indent=2) if test else "{}"
    tested = ""
    if test is not None:
        tested = (pill("valid", "ok") if not test["problems"] else
                  "<ul>" + "".join(f"<li>{escape(p)}</li>" for p in test["problems"]) + "</ul>")
    tester = (f'<h2>Try a sample</h2><div class="card"><form method="post" action="/admin/types/{q}/test">{_csrf(csrf)}'
              f'<textarea name="data" style="min-height:8rem">{escape(sample)}</textarea><button>Check the sample'
              f'</button></form>{tested}</div>')
    r = t["routing"] or {}
    cm = "".join(f'<option {"selected" if m == t["compat"] else ""}>{m}</option>' for m in MODES)
    settings = (f'<h2>Routing and settings</h2><div class="card"><form method="post" action="/admin/types/{q}/settings">'
                f'{_csrf(csrf)}<div class="grid"><label>Topic <input name="topic" value="{escape(str(r.get("topic", "")))}" '
                f'placeholder="default: rai.events.{escape(t["stage"])}"></label><label>Evidence class override '
                f'<input name="evidenceclass" value="{escape(str(r.get("evidenceclass", "")))}"></label><label>Sampling '
                f'(inference samples only) <input name="sampling" value="{escape(str(r.get("sampling", "")))}"></label>'
                f'<label>Compatibility <select name="compat">{cm}</select></label><label>Owner <input name="owner" '
                f'value="{escape(t["owner"])}"></label><label>Description <input name="description" size="40" '
                f'value="{escape(t["description"])}"></label></div><button>Save settings</button></form>'
                f'<p class="small muted">Changing the compatibility mode needs schema_approver.</p>'
                f'<form method="post" action="/admin/types/{q}/status" style="display:inline">{_csrf(csrf)}'
                + (f'<button class="light" name="status" value="deprecated">Deprecate</button>' if t["status"] == "active" else "")
                + (f'<button class="light" name="status" value="retired">Retire</button> '
                   f'<button class="light" name="status" value="active">Bring back</button>' if t["status"] == "deprecated" else "")
                + '</form></div>')
    mrows = "".join(f'<tr><td class="mono">{escape(m["field"])}</td><td class="mono">{escape(m["handover"])}</td>'
                    f'<td class="mono">{escape(m["control"])}</td><td>{escape(m["note"])}</td><td><form method="post" '
                    f'action="/admin/types/{q}/mappings/{m["id"]}/delete">{_csrf(csrf)}<button class="light">Remove'
                    f'</button></form></td></tr>' for m in t["mappings"])
    mappings = (f'<h2>Mappings</h2><p class="small muted">Which handover input or control an event field gives '
                f'evidence for.</p><table><thead><tr><th>Event field</th><th>Handover input</th><th>Control</th>'
                f'<th>Note</th><th></th></tr></thead><tbody>{mrows}</tbody></table><div class="card"><form method="post" '
                f'action="/admin/types/{q}/mappings">{_csrf(csrf)}<div class="grid"><label>Event field <input name="field" '
                f'placeholder="/fairness/*/value"></label><label>Handover input <input name="handover" '
                f'placeholder="evaluation.fairness"></label><label>Control <input name="control" placeholder="CTRL-FAIR-001">'
                f'</label><label>Note <input name="note"></label></div><button>Add the mapping</button></form></div>')
    hist = "".join(f'<tr><td class="small">{escape(h["at"])}</td><td>{escape(h["actor"])}</td><td>{escape(h["action"])}'
                   f'</td><td class="small mono">{escape(json.dumps(h["detail"]))}</td></tr>' for h in t["history"])
    history = (f'<h2>History</h2><table><thead><tr><th>When</th><th>Who</th><th>What</th><th>Detail</th></tr></thead>'
               f'<tbody>{hist}</tbody></table>')
    return page(name, head + versions + diff_html + editor + tester + settings + mappings + history, person=person,
                msg=msg, bad=bad)


def _live_script(q: str, csrf: str) -> str:
    return ("<script>(function(){const ta=document.getElementById('schema'),out=document.getElementById('live'),"
            "mj=document.getElementById('major');let t;function run(){let s;try{s=JSON.parse(ta.value)}catch(e){"
            "out.textContent='Not JSON yet: '+e.message;out.className='small bad';return}"
            f"fetch('/api/v1/event-schemas/{q}/check',{{method:'POST',credentials:'same-origin',headers:{{"
            f"'Content-Type':'application/json','X-CSRF-Token':'{escape(csrf)}'}},body:JSON.stringify({{schema:s,"
            "major:mj.checked}})}).then(r=>r.json()).then(r=>{if(r.problems&&r.problems.length){out.textContent="
            "'Problems: '+r.problems.join('; ');out.className='small bad'}else if(r.unchanged){out.textContent="
            "'Same as the active version.';out.className='small muted'}else if(r.breaking&&!mj.checked){out.textContent="
            "'Breaks '+r.compat+' compatibility, so it can only be saved as a new major version: '+r.changes.join('; ');"
            "out.className='small bad'}else{out.textContent='Saves as version '+r.version+(r.needs_second_person?"
            "', which a second person activates':'')+'.';out.className='small ok'}}).catch(e=>{out.textContent="
            "'Check failed: '+e})}ta.addEventListener('input',()=>{clearTimeout(t);t=setTimeout(run,400)});"
            "mj.addEventListener('change',run)})();</script>")


def producers(items: list[dict], person: Any, csrf: str, *, new_token: tuple[str, str] | None = None, msg: str = "",
              bad: bool = False) -> str:
    shown = ""
    if new_token:
        shown = (f'<div class="card warn"><b>Token for {escape(new_token[0])}</b>, shown once. Store it in the '
                 f'producer\'s secret store now:<pre class="mono">{escape(new_token[1])}</pre></div>')
    rows = "".join(
        f'<tr><td class="mono">{escape(p["id"])}</td><td>{escape(p["name"])}</td><td class="mono small">'
        f'{escape(", ".join(p["sources"]))}</td><td class="mono small">{escape(", ".join(p["types"]))}</td>'
        f'<td class="mono small">{escape(", ".join(p["systems"]))}</td><td>{pill("active", "ok") if p["active"] else pill("revoked", "bad")}'
        f'</td><td class="mono small">{escape(p["token_hint"])}</td><td>'
        + (f'<form method="post" action="/admin/producers/{quote(p["id"])}/revoke">{_csrf(csrf)}<button class="light">'
           f'Revoke</button></form>' if p["active"] else "") + "</td></tr>" for p in items)
    body = (f'<h1>Producers</h1>{shown}<p class="small muted">A producer token may only emit events whose source, type '
            f'and system match its patterns (* matches anything). The gateway sets authid from the token, whatever '
            f'the event says.</p><table><thead><tr><th>Id</th><th>Name</th><th>Sources</th><th>Types</th><th>Systems'
            f'</th><th>Status</th><th>Token</th><th></th></tr></thead><tbody>{rows}</tbody></table>'
            f'<h2>Add a producer</h2><div class="card"><form method="post" action="/admin/producers">{_csrf(csrf)}'
            f'<div class="grid"><label>Id <input name="id" class="mono" placeholder="credit-scoring-api" required></label>'
            f'<label>Name <input name="name"></label><label>Sources (comma separated) <input name="sources" '
            f'placeholder="/apps/credit-scoring/*"></label><label>Types <input name="types" placeholder="rai.inference.*">'
            f'</label><label>Systems (ids) <input name="systems" size="40"></label></div><button>Add and show the token'
            f'</button></form></div>')
    return page("Producers", body, person=person, msg=msg, bad=bad)


def import_page(person: Any, csrf: str, report: dict | None = None, msg: str = "", bad: bool = False) -> str:
    rep = ""
    if report is not None:
        rep = f'<div class="card"><pre class="mono small">{escape(json.dumps(report, indent=2))}</pre></div>'
    body = (f'<h1>Import and export</h1><div class="card"><p>Export: <a href="/api/v1/event-schemas/export?format=xregistry">'
            f'xRegistry JSON</a> (CloudEvents schema and message registry) or <a href="/api/v1/event-schemas/bundle">'
            f'the bundle</a> the gateway and SDKs read.</p></div><h2>Import xRegistry JSON</h2>{rep}<div class="card">'
            f'<form method="post" action="/admin/import">{_csrf(csrf)}<textarea name="doc" style="min-height:12rem" '
            f'placeholder=\'{{"schemagroups": {{...}}}}\'></textarea><p class="small muted">Nothing is activated: each new or '
            f'changed schema becomes a draft, checked like an edit here.</p><button>Import as drafts</button></form></div>')
    return page("Import and export", body, person=person, msg=msg, bad=bad)


def history_page(items: Iterable[dict], person: Any) -> str:
    rows = "".join(f'<tr><td class="small">{escape(h["at"])}</td><td>{escape(h["actor"])}</td><td>{escape(h["action"])}'
                   f'</td><td class="mono">{escape(h["object"])}</td><td class="small mono">{escape(json.dumps(h["detail"]))}'
                   f'</td></tr>' for h in items)
    return page("History", f'<h1>History</h1><table><thead><tr><th>When</th><th>Who</th><th>What</th><th>Object</th>'
                f'<th>Detail</th></tr></thead><tbody>{rows}</tbody></table>', person=person)
