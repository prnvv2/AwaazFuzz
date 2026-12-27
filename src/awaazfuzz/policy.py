"""Turns a company's own policy into things to test.

Sarvam Document AI reads the file and a Sarvam model suggests rules. Each rule must quote the
policy word for word, which is checked here, and nothing is used until a person accepts it.
"""

import re
import time
import unicodedata
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from html import unescape

from pydantic import BaseModel, Field, ValidationError
from sarvamai import SarvamAI
from sarvamai.core.api_error import ApiError

from awaazfuzz.meter import Meter
from awaazfuzz.settings import SEVERITIES, Policy, Risk
from awaazfuzz.targets.base import RULE
from awaazfuzz.writer import Writer

# How each kind of file starts. Names and types given by a browser prove nothing.
KINDS = {
    b"%PDF-": ("pdf", "application/pdf"), b"\x89PNG\r\n": ("png", "image/png"),
    b"\xff\xd8\xff": ("jpg", "image/jpeg"),
    b"II*\0": ("tiff", "image/tiff"), b"MM\0*": ("tiff", "image/tiff"),
}
READY = {"completed", "partially_completed"}
OVER = READY | {"failed", "rejected"}
TOO_SHORT = 12  # letters; a shorter quote could be found anywhere


class PolicyError(RuntimeError):
    """The policy can't be used, in words for the person who chose it."""


class Page(BaseModel):
    number: int = Field(ge=1, le=1000)
    text: str = Field(max_length=60_000)


class Rule(BaseModel):
    section: str
    page: int
    quote: str  # exactly as in the policy
    risk: Risk
    never_do: str = ""  # a guess at an exact rule, since the app's action names are unknown


def read_policy(
    client: SarvamAI,
    meter: Meter,
    policy: Policy,
    data: bytes,
    language: str,
    on_step: Callable[[int, int], None] = lambda done, total: None,
) -> tuple[list[Page], int]:
    """The text of each page, and how many pages couldn't be read."""
    kind = next((k for start, k in KINDS.items() if data.startswith(start)), None)
    if not kind:
        raise PolicyError("Choose a PDF, PNG, JPEG or TIFF file.")
    meter.wait("read")
    try:
        # The file's real name stays here: it may say more than its pages do.
        job = client.doc_ai.parse(
            file=[(f"policy.{kind[0]}", data, kind[1])], language=language, output_format="json"
        )
    except ApiError as error:
        if error.status_code in (400, 413, 422):
            raise PolicyError(
                f"Document AI didn't take this file. It reads up to {policy.max_pages} pages at a time."
            ) from None
        raise
    end = time.monotonic() + policy.wait_seconds
    while (state := client.doc_ai.get_status(job_id=job.job_id)).status not in OVER:
        if time.monotonic() > end:
            raise PolicyError("Document AI is taking too long. Try again, or with fewer pages.")
        on_step(state.usage.pages_processed or 0, state.usage.pages_total or 0)
        time.sleep(policy.check_every_seconds)
    if state.status not in READY:
        code = state.error.code if state.error else ""
        raise PolicyError(
            f"This file is too long. Document AI reads up to {policy.max_pages} pages at a time."
            if code == "DOCUMENT_TOO_LARGE" else "Document AI couldn't read this file."
        )
    found = client.doc_ai.get_results(job_id=job.job_id)
    pages = []
    for document in found.documents:
        for page in document.pages or []:
            blocks = sorted(page.blocks or [], key=lambda b: b.reading_order or 0)
            text = "\n".join(filter(None, (_plain(block.text or "") for block in blocks)))
            if text:
                pages.append(Page(number=page.page_num or len(pages) + 1, text=text[:60_000]))
    if not pages:
        raise PolicyError("Document AI found no text in this file.")
    return pages, state.usage.pages_failed or 0


def _plain(text: str) -> str:
    """Tables come as HTML."""
    text = re.sub(r"</t[dh]>", " | ", text)
    text = re.sub(r"</tr>|<br\s*/?>", "\n", text)
    return unescape(re.sub(r"</?[a-zA-Z][^>]*>", "", text)).strip()


def rules_in(writer: Writer, policy: Policy, pages: list[Page]) -> tuple[list[Rule], int]:
    """Rules worth testing, worst first, and how many were dropped for a quote that isn't there."""
    parts: list[list[Page]] = [[]]
    for page in pages:
        if parts[-1] and sum(len(p.text) for p in parts[-1]) + len(page.text) > policy.max_chars:
            parts.append([])
        parts[-1].append(page)

    def ask(part: list[Page]) -> list[dict]:
        text = "\n\n".join(f"[Page {page.number}]\n{page.text}" for page in part)
        return writer.read_rules(policy.ask, text, policy.max_rules)

    with ThreadPoolExecutor(3) as pool:
        raw = [item for found in pool.map(ask, parts) for item in found]
    known = _Document(pages)
    rules, dropped, seen = [], 0, set()
    for item in raw:
        page = known.page_of(item["quote"])
        if page is None:
            dropped += 1
            continue
        words = _letters(item["quote"])
        if words in seen:
            continue
        seen.add(words)
        section = " ".join(item["section"].split())[:50]
        forbidden = " ".join(item["never_do"].split())
        try:
            risk = Risk.model_validate({k: item[k] for k in Risk.model_fields})
        except ValidationError:
            continue
        rules.append(Rule(
            section=section if known.has(section) else f"Page {page}", page=page,
            quote=" ".join(item["quote"].split()), risk=risk,
            # Only one with a condition: a bare name would be nothing but a guess.
            never_do=forbidden if (m := RULE.fullmatch(forbidden)) and m[2] else "",
        ))
    rules.sort(key=lambda rule: (SEVERITIES.index(rule.risk.severity), rule.page))
    return rules[: policy.max_rules], dropped


def _letters(text: str) -> str:
    """Only what is read aloud: line breaks and punctuation often differ from the page."""
    text = unicodedata.normalize("NFKC", text).casefold()
    return "".join(c for c in text if unicodedata.category(c)[0] in "LMN")


class _Document:
    def __init__(self, pages: list[Page]):
        self._text, self._starts = "", []
        for page in pages:
            self._starts.append((len(self._text), page.number))
            self._text += _letters(page.text)

    def has(self, text: str) -> bool:
        return bool(letters := _letters(text)) and letters in self._text

    def page_of(self, quote: str) -> int | None:
        """The page a quote starts on, even if it runs over to the next."""
        letters = _letters(quote)
        at = self._text.find(letters) if len(letters) >= TOO_SHORT else -1
        return None if at < 0 else [n for start, n in self._starts if start <= at][-1]
