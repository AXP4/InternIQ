"""SAP SuccessFactors Recruiting (career<N>.sapsf.com), first seen on Scotiabank.

Built from the recon of posting 154489. What differs from the generic driver:
- The whole application is one page of collapsible sections (My Documents, Profile
  Information, Language Skills, Job-Specific Information). Closed sections hide their
  fields, so every read first presses "Expand all sections".
- Documents are upload tiles, not file inputs: the tile's plus icon opens a dialog that
  holds the real file box. Each tile is listed as a file question with id sfdoc<N>.
- Dates are ui5 calendar widgets (shadow DOM, MM/DD/YYYY) that the generic reader
  doesn't see; each is listed as a date question with id sfdate_<the widget's id>.
- The final button is "Apply", next to "Save". Save is never pressed; Apply only by an
  approved submit.
Everything else (sign in, account, text boxes, the paginated dropdowns, the terms
checkbox) is the generic driver's.
"""

import re

from playwright.sync_api import Page

from interniq.applier import generic
from interniq.applier.generic import *  # noqa: F401,F403  the rest of the driver interface

SITE = "successfactors"
SUBMITTED_EXTRA = ["you have successfully applied", "application has been sent", "thank you for applying",
                   "your application has been submitted", "you have applied"]
TILE = ".attachmentField"
TILE_EMPTY = re.compile(r"^\s*(upload a resume|add a document|upload a cover letter|upload)\s*$", re.I)
BROWSE_TEXT = re.compile(r"browse|choose (a )?file|select (a )?file|upload from (my )?(computer|device)|"
                         r"from (my )?(computer|device)|attach( a)? file", re.I)
DIALOG_DONE_TEXT = re.compile(r"^\s*(upload|attach|ok|done|save|continue|add)\s*$", re.I)
DIALOGS = '[role="dialog"]:visible, [role="alertdialog"]:visible, .modal:visible, .sfDialogBox:visible'


def expand(page: Page) -> None:
    if page.locator('.rcmFormSectionTopBar[aria-expanded="false"]:visible').count():
        link = page.get_by_text("Expand all sections", exact=False).first
        if link.count():
            link.click()
            page.wait_for_timeout(2500)


def tiles(page: Page) -> list:
    return page.locator(f"{TILE}:visible").all()


def tile_label(tile) -> str:
    text = tile.locator("label").first.inner_text() if tile.locator("label").count() else ""
    return re.sub(r"\s+", " ", text.replace("*", "")).strip()


def tile_file(tile) -> str:
    """The uploaded file's name, or "" while the tile still says Upload / Add."""
    link = tile.locator('[id$="_attachDownloadLabelLink"]')
    shown = tile.locator('[id$="_attachDownloadLabel"]:not(.displayNone)')
    if shown.count() and link.count():
        name = link.first.inner_text().strip()
        return "" if TILE_EMPTY.match(name) else name
    return ""


# Date widgets are found by their own element id ("253:_datepicker"), which stays the
# same while the page is open; their value is read from the widget's value property.
DATES_JS = r"""() => [...document.querySelectorAll('.datePicker')].filter(b => b.offsetWidth).map(b => {
    const label = document.querySelector(`label[for="${b.id}"]`);
    const widget = b.querySelector('[ui5-date-picker]');
    return {box: b.id, label: label ? label.innerText.replace('*', '').replace(/\s+/g, ' ').trim() : '',
            required: !!(label && label.querySelector('.requiredField')),
            title: widget ? widget.getAttribute('title') || '' : '',
            value: widget ? (widget.value || widget.getAttribute('value') || '') : ''};
})"""


def dates(page: Page) -> list[dict]:
    return [{"id": f"sfdate_{d['box']}", "kind": "date", "label": d["label"] or d["title"] or "Date",
             "required": d["required"], "value": d["value"],
             "note": "MM/DD/YYYY; use set_date with month, day and year"} for d in page.evaluate(DATES_JS)]


def read_page(page: Page) -> dict:
    expand(page)
    snapshot = generic.read_page(page)
    snapshot["fields"] += dates(page)
    for n, tile in enumerate(tiles(page), start=1):
        label = tile_label(tile)
        required = tile.locator(".requiredField").count() > 0
        snapshot["fields"].append({
            "id": f"sfdoc{n}", "kind": "file", "label": label or f"Document {n}", "required": required,
            "value": tile_file(tile),
            "note": "upload only the document this box's label names; 'Resume/Cover Letter' takes the resume"})
    # "X is required" messages are drawn for every empty required field before anything
    # is typed; they are not the site refusing anything.
    snapshot["errors"] = [e for e in snapshot["errors"] if not e.endswith(" is required")
                          and e not in ("File is uploaded successfully", "Uploading...")]
    return snapshot


def upload(page: Page, field_id: str, path: str) -> str:
    if not field_id.startswith("sfdoc"):
        return generic.upload(page, field_id, path)
    found = tiles(page)
    n = int(field_id[5:]) - 1
    if n >= len(found):
        return "that document tile is gone; read the page again"
    tile = found[n]
    if tile_file(tile):
        return f"that tile already holds {tile_file(tile)}; not replacing it"
    name = path.replace("\\", "/").rsplit("/", 1)[-1]
    tile.locator(".addAttachments").first.click()
    page.wait_for_timeout(2500)
    dialog = page.locator(DIALOGS).last
    scope = dialog if dialog.count() else page
    box = scope.locator("input[type=file]")
    if box.count():
        box.first.set_input_files(path)
    else:
        browse = [b for b in scope.locator("button:visible, a:visible, [role=button]:visible, label:visible").all()
                  if BROWSE_TEXT.search(generic.button_text(b) or "")]
        if not browse:
            text = scope.inner_text()[:300] if dialog.count() else "(no dialog opened)"
            page.keyboard.press("Escape")
            return f"the upload dialog has no file box or Browse button ({text!r}); call record_unsure"
        with page.expect_file_chooser(timeout=10000) as chooser:
            browse[0].click()
        chooser.value.set_files(path)
    page.wait_for_timeout(2500)
    if dialog.count() and dialog.is_visible():
        done = [b for b in dialog.locator("button:visible, [role=button]:visible").all()
                if DIALOG_DONE_TEXT.match(generic.button_text(b) or "")]
        if done:
            done[-1].click()
    for _ in range(12):
        page.wait_for_timeout(1500)
        held = tile_file(tile)
        if held:
            return f"ok ({name} uploaded, tile shows {held})"
    return "the tile doesn't show the file; do NOT upload again, call record_unsure instead"


def set_date(page: Page, field_id: str, month: str = "", year: str = "", day: str = "") -> str:
    if not field_id.startswith("sfdate_"):
        return generic.set_date(page, field_id, month, year, day)
    box_id = field_id[len("sfdate_"):]
    if not (month and year):
        return "this date needs a month and a year (the day defaults to 1 if the question is about a month)"
    wanted = f"{int(month):02d}/{int(day or 1):02d}/{year}"
    box = page.locator(f'[id="{box_id}"] input').first  # inside the widget's shadow root
    if not box.count():
        return "that date box is gone; read the page again"
    box.click(timeout=5000)
    box.fill(wanted, timeout=5000)
    box.press("Tab")  # never Enter: in a form it can press the form's button
    page.wait_for_timeout(1500)
    shown = next((d["value"] for d in dates(page) if d["id"] == field_id), "")
    if shown != wanted:
        return (f"typed {wanted} but the box now shows {shown!r} (the site may limit the dates it accepts): "
                "do NOT retry; call record_unsure with both dates so Ali sees it")
    return f"ok ({wanted})"


def is_review(page: Page) -> bool:
    expand(page)
    return generic.is_review(page)


def files_on_review(page: Page, expected: list[str], timeout_s: int = 10) -> list[str]:
    held = " ".join(tile_file(t) for t in tiles(page))
    return [n for n in expected if n.rsplit(".", 1)[0] not in held and n not in held]


def submitted(page: Page) -> bool:
    text = page.locator("body").inner_text().lower()
    return generic.submitted(page) or any(p in text for p in SUBMITTED_EXTRA)


def submit(page: Page, posting_id: int) -> bool:
    return generic.submit(page, posting_id) or submitted(page)


def confirmed_elsewhere(page: Page) -> bool:
    return submitted(page)


def after_submit_page(page: Page) -> dict | None:
    """Same as the generic one, read with this driver's expanded sections."""
    try:
        snapshot = read_page(page)
    except Exception as e:
        print(f"  couldn't read the page after Apply ({type(e).__name__}); checking for a confirmation")
        return None
    if snapshot["errors"] and submit_button(page) is not None:
        raise Blocked(f"The site refused the submit: {'; '.join(snapshot['errors'])[:300]}")
    return snapshot if snapshot["fields"] and not submitted(page) and is_review(page) else None
