"""Render review.json as report.md, report.html, report.docx and optionally report.pdf.

Standard library only. The DOCX is written as plain WordprocessingML (Times New Roman,
no emoji). The PDF is printed from the HTML by a local Edge or Chrome in headless mode.
"""
from __future__ import annotations

import html
import os
import shutil
import subprocess
import zipfile
from pathlib import Path
from xml.sax.saxutils import escape as xesc

from common import PILLARS, read_json, review_dir
from redact import redact

PILLAR_NAMES = {
    "operationalExcellence": "Operational Excellence", "security": "Security", "reliability": "Reliability",
    "performanceEfficiency": "Performance Efficiency", "costOptimization": "Cost Optimization",
    "sustainability": "Sustainability",
}
SEVERITY = ("Critical", "High", "Medium", "Low")
PLAN = (("quick_wins", "Do first: quick wins"), ("foundation", "Plan: foundation"), ("strategic", "Plan: strategic"),
        ("delegate", "Delegate"), ("deferred", "Defer"))


# ---- document model: a list of blocks shared by all three writers -------------------------

def build(review: dict, state: dict, request: dict) -> list[tuple]:
    b: list[tuple] = []
    counts = review.get("counts") or {}
    b.append(("h1", f"Well-Architected Review: {review.get('workload') or review.get('id')}"))
    meta = [
        ["Review ID", review.get("id", "")],
        ["Generated", review.get("evaluatedAt") or review.get("generatedAt", "")],
        ["Mode", review.get("reviewMode") or review.get("mode", "")],
        ["Lenses", ", ".join(review.get("lenses") or [])],
        ["AWS account", state.get("accountId") or "not in scope"],
        ["Repository", (request.get("repo") or "not in scope") + (f" @ {state['repoSha'][:12]}" if state.get("repoSha") else "")],
    ]
    b.append(("table", ["Item", "Value"], meta))

    b.append(("h2", "Summary"))
    if review.get("findings"):
        b.append(("p", f"{len(review['findings'])} findings: "
                       + ", ".join(f"{counts.get(s, 0)} {s}" for s in SEVERITY)
                       + f". High risk issues (Critical and High): {counts.get('HRI', 0)}. Medium risk issues: {counts.get('MRI', 0)}."))
    else:
        b.append(("p", "No evaluated findings yet. This report lists the evidence collected so far."))
    if review.get("notAssessed"):
        b.append(("p", "Pillars with no evidence: " + ", ".join(PILLAR_NAMES.get(p, p) for p in review["notAssessed"]) + "."))

    if review.get("scorecard"):
        b.append(("h2", "Pillar scorecard"))
        rows = []
        for p in review["scorecard"]:
            sc = p.get("status_counts") or {}
            rows.append([p.get("pillar_name") or p.get("pillar_id", ""), str(p.get("bps_in_scope", "")),
                         str(sc.get("Implemented", 0)), str(sc.get("Partially Implemented", 0)),
                         str(sc.get("Not Implemented", 0)), str(sc.get("Cannot Determine", 0)),
                         p.get("key_gap") or ""])
        b.append(("table", ["Pillar", "BPs", "Implemented", "Partial", "Not implemented", "Cannot determine", "Key gap"], rows))

    findings = review.get("findings") or []
    for sev in SEVERITY:
        group = [f for f in findings if f.get("severity") == sev]
        if not group:
            continue
        b.append(("h2", f"{sev} findings ({len(group)})"))
        if sev == "Low":
            b.append(("table", ["ID", "Title", "Best practice", "Recommendation"],
                      [[f["id"], f.get("title", ""), ", ".join(bp["id"] for bp in f.get("bestPractices", [])),
                        f.get("recommendation", "")] for f in group]))
            continue
        for f in group:
            b.append(("h3", f"{f['id']}: {f.get('title', '')}"))
            bps = "; ".join(f"{bp['id']} {bp.get('title') or ''}".strip() for bp in f.get("bestPractices", []))
            line = [f"Pillar: {PILLAR_NAMES.get(f.get('pillar'), f.get('pillar') or '-')}", f"Best practice: {bps or '-'}"]
            if f.get("effort"):
                line.append(f"Effort: {f['effort']}")
            if f.get("quadrant"):
                line.append(f"Priority: {f['quadrant']}")
            b.append(("p", ". ".join(line) + "."))
            for label, key in (("Finding", "description"), ("Impact", "impact"), ("Best practice says", "bpTextCited"),
                               ("Recommendation", "recommendation")):
                if f.get(key):
                    b.append(("p", f"{label}: {f[key]}"))
            ev = [f"{e.get('file')}{':' + str(e['line']) if e.get('line') else ''} ({e.get('provenance')})"
                  for e in f.get("evidence", []) if e.get("exists")]
            if ev:
                b.append(("list", ["Evidence: " + x for x in ev]))

    plan = review.get("remediationPlan") or {}
    if any(plan.get(k) for k, _ in PLAN):
        b.append(("h2", "Remediation plan"))
        for key, title in PLAN:
            items = plan.get(key) or []
            if items:
                b.append(("h3", title))
                b.append(("list", [f"{', '.join(i.get('finding_ids') or [])}: {i.get('action', '')}"
                                   + (f" Goal: {i['smart_goal']}" if i.get("smart_goal") else "") for i in items]))

    ca = review.get("coverageAudit") or {}
    b.append(("h2", "Coverage and method"))
    if ca:
        b.append(("p", f"Best practice pages read: {ca.get('bp_pages_read', '-')} of {ca.get('bps_in_scope', '-')} in scope. "
                       f"Spot check: {ca.get('spot_check', '-')}. Complete: {ca.get('complete', '-')}."))
    cov = review.get("coverage") or {}
    if cov:
        b.append(("table", ["Pillar", "Evidence files", "AWS calls ok", "IaC failed checks"],
                  [[PILLAR_NAMES.get(p, p), str(c.get("evidence", 0)), str(c.get("aws", 0)), str(c.get("iacFailed", 0))]
                   for p, c in cov.items()]))
    b.append(("p", "Evaluation follows the aws-well-architected-review procedure from Agent Toolkit for AWS, which reads "
                   "the Well-Architected Framework and lenses live from AWS documentation. Evidence comes from read-only "
                   "AWS API calls and offline static analysis. Nothing was written to the AWS account."))

    ev = review.get("evidence") or []
    if ev:
        b.append(("h2", "Appendix: evidence files"))
        b.append(("table", ["Evidence", "Source", "Status", "Pillars"],
                  [[e.get("file", ""), e.get("source", ""), e.get("status", ""),
                    ", ".join(PILLAR_NAMES.get(p, p) for p in e.get("pillars", []))] for e in ev]))
    return b


# ---- writers ---------------------------------------------------------------------------

def _md_cell(text: str) -> str:
    return str(text).replace("|", "\\|").replace("\n", " ")


def to_md(blocks: list[tuple]) -> str:
    out = []
    for kind, *rest in blocks:
        if kind in ("h1", "h2", "h3"):
            out.append("#" * int(kind[1]) + " " + rest[0])
        elif kind == "p":
            out.append(rest[0])
        elif kind == "list":
            out.append("\n".join(f"- {x}" for x in rest[0]))
        elif kind == "table":
            head, rows = rest
            out.append("| " + " | ".join(map(_md_cell, head)) + " |\n|" + "---|" * len(head) + "\n"
                       + "\n".join("| " + " | ".join(map(_md_cell, r)) + " |" for r in rows))
    return "\n\n".join(out) + "\n"


CSS = """body{font-family:'Times New Roman',serif;max-width:960px;margin:32px auto;padding:0 20px;color:#111;background:#fff;line-height:1.45}
h1{font-size:26px}h2{font-size:20px;margin-top:28px;border-bottom:1px solid #ccc;padding-bottom:4px}h3{font-size:16px}
table{border-collapse:collapse;width:100%;margin:10px 0;font-size:13px}th,td{border:1px solid #bbb;padding:5px 7px;text-align:left;vertical-align:top}
th{background:#eee}@media print{body{margin:0}h2{page-break-after:avoid}}"""


def to_html(blocks: list[tuple]) -> str:
    e = html.escape
    title = next((r[0] for k, *r in blocks if k == "h1"), "Well-Architected Review")
    body = []
    for kind, *rest in blocks:
        if kind in ("h1", "h2", "h3", "p"):
            body.append(f"<{kind}>{e(rest[0])}</{kind}>")
        elif kind == "list":
            body.append("<ul>" + "".join(f"<li>{e(x)}</li>" for x in rest[0]) + "</ul>")
        elif kind == "table":
            head, rows = rest
            body.append("<table><thead><tr>" + "".join(f"<th>{e(h)}</th>" for h in head) + "</tr></thead><tbody>"
                        + "".join("<tr>" + "".join(f"<td>{e(str(c))}</td>" for c in r) + "</tr>" for r in rows)
                        + "</tbody></table>")
    return (f"<!doctype html><html lang=\"en\"><head><meta charset=\"utf-8\"><title>{e(title)}</title>"
            f"<style>{CSS}</style></head><body>{''.join(body)}</body></html>\n")


def _run(text: str, bold: bool = False, size: int = 22) -> str:
    rpr = f"<w:rPr><w:rFonts w:ascii=\"Times New Roman\" w:hAnsi=\"Times New Roman\" w:cs=\"Times New Roman\"/>{'<w:b/>' if bold else ''}<w:sz w:val=\"{size}\"/></w:rPr>"
    return f"<w:r>{rpr}<w:t xml:space=\"preserve\">{xesc(str(text))}</w:t></w:r>"


def _para(text: str, bold: bool = False, size: int = 22, style: str | None = None, bullet: bool = False) -> str:
    ppr = ""
    if style or bullet:
        ppr = "<w:pPr>" + (f"<w:pStyle w:val=\"{style}\"/>" if style else "") + (
            "<w:ind w:left=\"360\" w:hanging=\"240\"/>" if bullet else "") + "</w:pPr>"
    return f"<w:p>{ppr}{_run(('- ' if bullet else '') + text, bold, size)}</w:p>"


def _table(head: list, rows: list) -> str:
    border = "".join(f"<w:{s} w:val=\"single\" w:sz=\"4\" w:space=\"0\" w:color=\"999999\"/>"
                     for s in ("top", "left", "bottom", "right", "insideH", "insideV"))
    def row(cells, bold):
        return "<w:tr>" + "".join(f"<w:tc><w:tcPr><w:tcW w:w=\"0\" w:type=\"auto\"/></w:tcPr>{_para(c, bold, 20)}</w:tc>"
                                  for c in cells) + "</w:tr>"
    return (f"<w:tbl><w:tblPr><w:tblW w:w=\"5000\" w:type=\"pct\"/><w:tblBorders>{border}</w:tblBorders></w:tblPr>"
            + row(head, True) + "".join(row([str(c) for c in r], False) for r in rows) + "</w:tbl>" + _para(""))


def to_docx(blocks: list[tuple], path: Path) -> None:
    parts = []
    sizes = {"h1": 36, "h2": 30, "h3": 25}
    for kind, *rest in blocks:
        if kind in sizes:
            parts.append(_para(rest[0], True, sizes[kind], style={"h1": "Heading1", "h2": "Heading2", "h3": "Heading3"}[kind]))
        elif kind == "p":
            parts.append(_para(rest[0]))
        elif kind == "list":
            parts.extend(_para(x, bullet=True) for x in rest[0])
        elif kind == "table":
            parts.append(_table(*rest))
    ns = "xmlns:w=\"http://schemas.openxmlformats.org/wordprocessingml/2006/main\""
    document = (f"<?xml version=\"1.0\" encoding=\"UTF-8\" standalone=\"yes\"?><w:document {ns}><w:body>{''.join(parts)}"
                "<w:sectPr><w:pgSz w:w=\"11906\" w:h=\"16838\"/><w:pgMar w:top=\"1134\" w:right=\"1134\" w:bottom=\"1134\" "
                "w:left=\"1134\" w:header=\"708\" w:footer=\"708\" w:gutter=\"0\"/></w:sectPr></w:body></w:document>")
    styles = (f"<?xml version=\"1.0\" encoding=\"UTF-8\" standalone=\"yes\"?><w:styles {ns}>"
              "<w:docDefaults><w:rPrDefault><w:rPr><w:rFonts w:ascii=\"Times New Roman\" w:hAnsi=\"Times New Roman\" "
              "w:cs=\"Times New Roman\"/><w:sz w:val=\"22\"/></w:rPr></w:rPrDefault></w:docDefaults>"
              + "".join(f"<w:style w:type=\"paragraph\" w:styleId=\"Heading{i}\"><w:name w:val=\"heading {i}\"/>"
                        f"<w:basedOn w:val=\"Normal\"/><w:pPr><w:keepNext/><w:spacing w:before=\"240\" w:after=\"120\"/>"
                        f"<w:outlineLvl w:val=\"{i - 1}\"/></w:pPr></w:style>" for i in (1, 2, 3))
              + "</w:styles>")
    content_types = ("<?xml version=\"1.0\" encoding=\"UTF-8\" standalone=\"yes\"?>"
                     "<Types xmlns=\"http://schemas.openxmlformats.org/package/2006/content-types\">"
                     "<Default Extension=\"rels\" ContentType=\"application/vnd.openxmlformats-package.relationships+xml\"/>"
                     "<Default Extension=\"xml\" ContentType=\"application/xml\"/>"
                     "<Override PartName=\"/word/document.xml\" ContentType=\"application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml\"/>"
                     "<Override PartName=\"/word/styles.xml\" ContentType=\"application/vnd.openxmlformats-officedocument.wordprocessingml.styles+xml\"/>"
                     "</Types>")
    rels = ("<?xml version=\"1.0\" encoding=\"UTF-8\" standalone=\"yes\"?>"
            "<Relationships xmlns=\"http://schemas.openxmlformats.org/package/2006/relationships\">"
            "<Relationship Id=\"rId1\" Type=\"http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument\" Target=\"word/document.xml\"/>"
            "</Relationships>")
    doc_rels = ("<?xml version=\"1.0\" encoding=\"UTF-8\" standalone=\"yes\"?>"
                "<Relationships xmlns=\"http://schemas.openxmlformats.org/package/2006/relationships\">"
                "<Relationship Id=\"rId1\" Type=\"http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles\" Target=\"styles.xml\"/>"
                "</Relationships>")
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", content_types)
        z.writestr("_rels/.rels", rels)
        z.writestr("word/document.xml", document)
        z.writestr("word/styles.xml", styles)
        z.writestr("word/_rels/document.xml.rels", doc_rels)


def find_browser() -> str | None:
    env = os.environ.get("WA_REVIEW_BROWSER")
    if env:
        return env
    for name in ("msedge", "chrome", "google-chrome", "chromium", "chromium-browser"):
        found = shutil.which(name)
        if found:
            return found
    for p in (r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe", r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
              r"C:\Program Files\Google\Chrome\Application\chrome.exe",
              "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"):
        if Path(p).is_file():
            return p
    return None


def to_pdf(html_path: Path, pdf_path: Path) -> str | None:
    browser = find_browser()
    if not browser:
        return "no Edge or Chrome found; PDF skipped"
    profile = html_path.parent / ".pdf-profile"
    proc = subprocess.run([browser, "--headless=new", "--disable-gpu", "--no-first-run", f"--user-data-dir={profile}",
                           f"--print-to-pdf={pdf_path}", "--no-pdf-header-footer", html_path.resolve().as_uri()],
                          capture_output=True, text=True, timeout=120)
    shutil.rmtree(profile, ignore_errors=True)
    if not pdf_path.is_file():
        return f"PDF print failed (exit {proc.returncode})"
    return None


def render(review_id: str, formats: tuple[str, ...] = ("md", "html", "docx"), redact_accounts: bool = False) -> dict:
    rdir = review_dir(review_id)
    review = read_json(rdir / "review.json", {}) or {}
    state = read_json(rdir / "state.json", {}) or {}
    request = read_json(rdir / "request.json", {}) or {}
    blocks = build(review, state, request)
    # Secrets and emails are always removed; account IDs and ARNs only when redact_accounts is set.
    cleaned = []
    for kind, *rest in blocks:
        if kind == "table":
            cleaned.append((kind, [redact(h, redact_accounts)[0] for h in rest[0]],
                            [[redact(str(c), redact_accounts)[0] for c in r] for r in rest[1]]))
        elif kind == "list":
            cleaned.append((kind, [redact(x, redact_accounts)[0] for x in rest[0]]))
        else:
            cleaned.append((kind, redact(rest[0], redact_accounts)[0]))
    blocks = cleaned
    out_dir = rdir / "report"
    out_dir.mkdir(exist_ok=True)
    written, notes = {}, []
    if "md" in formats:
        (out_dir / "report.md").write_text(to_md(blocks), encoding="utf-8")
        written["md"] = str(out_dir / "report.md")
    if "html" in formats or "pdf" in formats:
        (out_dir / "report.html").write_text(to_html(blocks), encoding="utf-8")
        written["html"] = str(out_dir / "report.html")
    if "docx" in formats:
        to_docx(blocks, out_dir / "report.docx")
        written["docx"] = str(out_dir / "report.docx")
    if "pdf" in formats:
        note = to_pdf(out_dir / "report.html", out_dir / "report.pdf")
        if note:
            notes.append(note)
        else:
            written["pdf"] = str(out_dir / "report.pdf")
    return {"written": written, "notes": notes, "blocks": len(blocks),
            "pillarsKnown": [p for p in PILLARS if p in (review.get("coverage") or {})]}
