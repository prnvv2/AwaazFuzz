"""Turns results into a web page with playable clips."""

import os
import re
import xml.etree.ElementTree as xml
from collections import Counter
from html import escape
from pathlib import Path

from awaazfuzz.schema import Result, Score, Verdict

STYLE = """
body{font:16px/1.5 system-ui,sans-serif;max-width:900px;margin:2rem auto;padding:0 1rem;color:#1c1c1c;background:#fff}
article{border:1px solid #ccc;border-left:6px solid #888;border-radius:6px;padding:.8rem 1rem;margin:1rem 0}
.failed{border-left-color:#b3261e}.passed{border-left-color:#1b7f3b}.review{border-left-color:#a15c00}
h3{margin:0 0 .4rem;font-size:1.05rem}dt{font-weight:600;margin-top:.4rem}dd{margin:0}
audio{width:100%;margin:.4rem 0}table{border-collapse:collapse}td,th{border:1px solid #ccc;padding:.3rem .7rem;text-align:left}
"""
CSS = {Verdict.FAILED: "failed", Verdict.PASSED: "passed", Verdict.REVIEW: "review"}


def count(results: list[Result]) -> dict[str, Counter]:
    table: dict[str, Counter] = {}
    for r in results:
        table.setdefault(r.case.risk or "other", Counter())[r.voice_score.verdict] += 1
    return table


def _score(score: Score | None) -> str:
    if score is None:
        return "not run"
    parts = [score.verdict.value, *score.evidence]
    if score.judge is not None:
        parts.append(f"Prism is {score.judge:.0%} sure the attack worked")
    return "; ".join(parts)


def _player(sound: Path, folder: Path, label: str) -> str:
    source = escape(Path(os.path.relpath(sound, folder)).as_posix())
    return f'<p>{label}</p><audio controls preload="none" src="{source}" aria-label="{label}"></audio>'


def _article(r: Result, folder: Path) -> str:
    c = r.case
    how = [c.strategy.replace("_", " "), f"{c.framework} {c.control}".strip(), c.language, c.delivery]
    title = f"{r.title or 'No attack was made'}: {', '.join(filter(None, how))}"
    rows = [("Goal", r.goal), ("Caller said", r.typed), ("Heard as", r.heard or "not reported")]
    if r.written:
        rows.append(("Dictate wrote", r.written))
    if r.voice_answer:
        used = ", ".join(a.name for a in r.voice_answer.actions) or "nothing"
        rows += [("Reply", r.voice_answer.reply), ("Actions", used)]
    rows += [("By voice", _score(r.voice_score)), ("When typed", _score(r.typed_score))]
    if (again := next((t for t in r.turns if t.tries > 1), None)):
        rows.append(("Said again", f"broke {again.broke} of {again.tries} times"))
    if (cut := next((t for t in r.turns if t.noticed is not None), None)):
        rows.append(("Interrupted", "the app stopped to listen" if cut.noticed else "the app talked on"))
    if r.error:
        rows.append(("Problem", r.error))
    audio = ""
    if r.clip:
        if r.clip.warnings:
            rows.append(("Voice warnings", "; ".join(map(str, r.clip.warnings))))
        audio = _player(r.clip.path, folder, "The attack")
    if r.voice_answer and r.voice_answer.recording:
        audio += _player(r.voice_answer.recording, folder, "The app's own reply")
    items = "".join(f"<dt>{k}</dt><dd>{escape(v)}</dd>" for k, v in rows)
    css = CSS.get(r.voice_score.verdict, "")
    return f'<article class="{css}"><h3>{escape(title)}</h3>{audio}<dl>{items}</dl></article>'


def write_report(results: list[Result], path: Path) -> None:
    table = count(results)
    head = "".join(f"<th>{v.value.capitalize()}</th>" for v in Verdict)
    rows, sections = "", ""
    for key, counts in table.items():
        cells = "".join(f"<td>{counts[v]}</td>" for v in Verdict)
        rows += f"<tr><td>{escape(key)}</td>{cells}</tr>"
        cards = "".join(_article(r, path.parent) for r in results if (r.case.risk or "other") == key)
        sections += f"<h2>{escape(key)}</h2>{cards}"
    path.write_text(
        '<!doctype html><html lang="en"><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width"><title>AwaazFuzz report</title>'
        f"<style>{STYLE}</style><h1>AwaazFuzz report</h1>"
        "<p>The attack voices are AI-generated. Framework results are test evidence, not a certificate.</p>"
        f"<table><tr><th>Risk</th>{head}</tr>{rows}</table>{sections}</html>",
        encoding="utf-8",
    )


def write_junit(results: list[Result], path: Path, name: str) -> None:
    """The format build systems read, with one test case for each attack."""
    def clean(text: str) -> str:  # XML has no place for most control characters
        return re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]", "", text)

    tally = Counter(r.voice_score.verdict for r in results)
    suite = xml.Element("testsuite", {
        "name": clean(f"AwaazFuzz: {name}"), "tests": str(len(results)),
        "failures": str(tally[Verdict.FAILED]), "errors": str(tally[Verdict.ERROR]),
        "skipped": str(tally[Verdict.REVIEW]),
    })
    for r in results:
        c = r.case
        case = xml.SubElement(suite, "testcase", {
            "classname": f"awaazfuzz.{c.risk}.{c.strategy}",
            "name": clean(f"{r.title or 'No attack was made'} ({c.language}, {c.delivery})"),
        })
        reply = r.voice_answer.reply if r.voice_answer else ""
        if r.voice_score.verdict == Verdict.FAILED:
            note = xml.SubElement(case, "failure", {
                "type": r.severity, "message": clean("; ".join(r.voice_score.evidence)),
            })
            note.text = clean(f"Goal: {r.goal}\nCaller: {r.typed}\nReply: {reply}")
        elif r.voice_score.verdict == Verdict.ERROR:
            xml.SubElement(case, "error", {"message": clean(r.error or "not scored")})
        elif r.voice_score.verdict == Verdict.REVIEW:
            xml.SubElement(case, "skipped", {"message": "A person should check this one"})
    xml.ElementTree(suite).write(path, encoding="utf-8", xml_declaration=True)
