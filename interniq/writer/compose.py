"""Asks Claude to plan and write one application package.

Claude reads the posting plus Ali's rules, facts, letter template, and approved
example letters, then returns structured JSON: the resume focus and the cover
letter paragraphs. The big, unchanging context goes in a
cached system prompt, so only the posting is new on each call.
"""

import json
from datetime import date
from typing import Literal

import anthropic
from pydantic import BaseModel, Field
from pypdf import PdfReader

from interniq import usage
from interniq import config

RULES = config.ROOT / "RULES.md"
FACTS = config.ROOT / "config" / "profile_facts.md"
TEMPLATE = config.ROOT / "config" / "letter_template.md"
EXAMPLES = config.ROOT / "data" / "base" / "example_letters"

INSTRUCTIONS = """You write internship application packages for Ali Alanizi, a third year
Software Engineering student at the University of Calgary. For each posting you choose the
focus phrase for his resume profile line and write his cover letter in his voice. The
documents never state a term length: Ali is available May 2027 through August 2028 (January 2027
only for a posting that itself starts in January; each posting message gives the start to use).

Follow RULES.md (screening context, availability, resume profile line), the cover letter
template and its writing rules, and the tone of the approved example letters. Claim only what is
in profile_facts.md. The example letters show tone and structure; never reuse a
company specific line from them. Their Re: lines and closing sentences are outdated (they
state term lengths and a May 2027 start): never copy those; write the Re: line and the
closing from the template (the start given with the posting, through August 2028, no term length).

Letter paragraphs: plain sentences, 4 or 5 paragraphs, fitting one page with the header
(about 330 to 400 words total). You may wrap a project name in <i></i> and the availability
phrase in the closing paragraph in <b></b>; use no other markup. Never use a dash of any kind
in the paragraphs, including hyphens in compound words. Where a dash would feel natural, write
two sentences instead of stringing clauses together with commas. The re_line and footer_label
keep the employer's official spelling of the job title (for example "Co-op"), minus the Elevate
program codes. The salutation and signature are added for you.

If anything about the posting is unclear (a question the letter must answer,
a requirement Ali may not meet, an unusual file naming rule), still write the best package
you can and explain it in notes_for_ali."""


class Package(BaseModel):
    ai_stance: Literal["positive", "neutral", "negative"] = Field(description="The posting's stance on AI assisted development, per the AI workflow mention rule in the letter template.")
    resume_focus: str = Field(description="Focus phrase for the resume profile line: one of the phrases listed in RULES.md section 3.")
    recipient_team: str = Field(description='Bold first recipient line, e.g. "Hiring Team, DataHub" or "Hiring Team".')
    company_name: str = Field(description='Company as it should appear in the address block, e.g. "Pason Systems".')
    company_location: str = Field(description='City and province or country, e.g. "Calgary, AB".')
    re_line: str = Field(description='The job title only, no term, e.g. "Re: Software Developer Intern, DataHub". Strip Elevate program codes like ENSF ENEL from the title.')
    footer_label: str = Field(description='Short company and role for the footer, e.g. "Pason Systems, Software Developer Intern (DataHub)".')
    paragraphs: list[str] = Field(description="The letter body paragraphs, 4 or 5.")
    learning_gaps: list[str] = Field(description="Tools or skills the posting asks for that Ali does not have, named in the letter as what he would be learning.")
    resume_file_name: str = Field(description='"Ali_Alanizi_Resume.pdf" unless the posting specifies a naming convention.')
    cover_letter_file_name: str = Field(description='"Ali_Alanizi_Cover_Letter.pdf" unless the posting specifies a naming convention.')
    notes_for_ali: list[str] = Field(description="Anything Ali should check or decide. Empty list if nothing.")


def example_letters() -> str:
    parts = []
    for pdf in sorted(EXAMPLES.glob("*.pdf")):
        text = "\n".join(page.extract_text() for page in PdfReader(pdf).pages)
        parts.append(f'<example_letter file="{pdf.name}">\n{text}\n</example_letter>')
    return "\n\n".join(parts)


def system_prompt() -> list[dict]:
    """Instructions plus all reference files, marked for prompt caching."""
    text = "\n\n".join([
        INSTRUCTIONS,
        f"<rules_md>\n{RULES.read_text(encoding='utf-8')}\n</rules_md>",
        f"<profile_facts_md>\n{FACTS.read_text(encoding='utf-8')}\n</profile_facts_md>",
        f"<letter_template_md>\n{TEMPLATE.read_text(encoding='utf-8')}\n</letter_template_md>",
        example_letters(),
    ])
    return [{"type": "text", "text": text, "cache_control": {"type": "ephemeral"}}]


def posting_message(posting: dict, letter_wanted: bool, previous: dict | None = None,
                    feedback: str | None = None) -> str:
    fields = {
        k: posting.get(k)
        for k in ["id", "title", "org", "division", "location", "term", "term_start", "duration",
                  "deadline", "procedure", "materials", "additional_info", "description", "qualifications"]
    }
    today = date.today()
    task = (
        "Write the package for this posting." if letter_wanted else
        "This posting does not ask for a cover letter, so don't write one: return an empty "
        "paragraphs list. Still choose the resume focus, and fill the other fields."
    )
    if previous and feedback:
        task = (
            f"<previous_draft>\n{json.dumps(previous, indent=1, ensure_ascii=False)}\n</previous_draft>\n\n"
            f"Ali reviewed the previous draft and asked for this change:\n<ali_feedback>\n{feedback}\n"
            "</ali_feedback>\n\nReturn the full revised package. Change what he asked for and keep "
            "everything else from the previous draft unless the change requires it. If his request "
            "would break a rule or claim something not in profile_facts.md, follow the rules and "
            "explain in notes_for_ali."
        )
    from interniq.writer.checks import start
    return (
        f"Today's date is {today:%B} {today.day}, {today:%Y}.\n"
        f"Ali's start for this posting: {start(posting)} (use it in the closing sentence).\n\n"
        f"<posting>\n{json.dumps(fields, indent=1, ensure_ascii=False)}\n</posting>\n\n{task}"
    )


class Composer:
    """One conversation per posting, so fix requests keep the earlier draft in context."""

    def __init__(self, posting: dict, letter_wanted: bool = True, previous: dict | None = None,
                 feedback: str | None = None):
        self.client = usage.client()
        self.system = system_prompt()
        self.messages = [{"role": "user", "content": posting_message(posting, letter_wanted, previous, feedback)}]

    def _ask(self) -> Package:
        response = self.client.beta.messages.parse(
            model=config.WRITE_MODEL,
            max_tokens=16000,
            system=self.system,
            messages=self.messages,
            output_config={"effort": "high"},
            output_format=Package,
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
        )
        if response.stop_reason in ("refusal", "max_tokens"):
            raise RuntimeError(f"Claude stopped early ({response.stop_reason}); no package written")
        self.messages.append({"role": "assistant", "content": response.content})
        return response.parsed_output

    def draft(self) -> Package:
        return self._ask()

    def fix(self, problems: list[str]) -> Package:
        self.messages.append({
            "role": "user",
            "content": "The automatic checks found these problems. Return the full corrected package.\n- "
                       + "\n- ".join(problems),
        })
        return self._ask()
