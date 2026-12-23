"""The catch-all driver: any application site without a driver of its own (BambooHR, ADP,
Oleeo, company career pages, ...).

It only relies on what every web form has: labelled inputs, selects, radios, checkboxes,
file boxes, and buttons. Labels come from <label for>, a wrapping <label>, aria
attributes, or the nearest question text above the field. From the job page it presses
the Apply button; Next / Continue move through the steps; the page with a Submit (or
Apply / Send) button and no Next is the final page, which only an approved submit() presses.
Accounts follow Ali's process: register with his email and the first password slot the site
accepts (1, then 2, then 3), remember it, and sign in with it next time. CAPTCHAs are never
touched: Ali is pinged.
"""

import re
from pathlib import Path

from playwright.sync_api import Page

from interniq import config, db, discord_bot, outlook
from interniq.applier import eightfold as ef
from interniq.applier.workday import Blocked, best_option, password_slots, wait_out_bot_check
from interniq.elevate.apply import merge

SITE = "generic"
SHOWS_FILES_ON_REVIEW = True
APPLY_TEXT = re.compile(r"^\s*(apply|apply now|apply online|apply (for|to) (this )?(job|position|role)|"
                        r"start (your )?application|i'?m interested|complete your application|"
                        r"(continue|resume) (your |my )?application)\s*$", re.I)
NEXT_TEXT = re.compile(r"^\s*((apply|continue) (without (an )?account|as (a )?guest)|next|next page|continue|save (and|&) continue|save (and|&) next|proceed|next step|"
                       r"complete your application|(continue|resume) (your |my )?application)\s*[>›»]?\s*$", re.I)
SUBMIT_TEXT = re.compile(r"^\s*(submit|submit (my |your )?application|apply|send( my)? application|"
                         r"complete application|finish)\s*$", re.I)
SUBMITTED_TEXT = ["thank you for applying", "thank you for submitting", "thank you for your application", "thanks for applying",
                  "application has been submitted", "application was submitted", "application submitted",
                  "successfully submitted", "we have received your application", "we received your application",
                  "your application has been received", "thank you for your interest"]
_job_title = {"text": ""}

field, describe = ef.field, ef.describe
fill_text = ef.fill_text
set_date = ef.set_date

# Fields whose label the Eightfold reader couldn't find (no <label for>, no aria) get the
# question text around them: a wrapping <label>, or the nearest short text block above.
LABEL_JS = r"""
() => {
  const text = e => (e ? e.innerText.replace(/\s+/g, ' ').trim() : '');
  const out = {};
  for (const el of document.querySelectorAll('[data-iiq]')) {
    let t = '';
    if (el.type === 'radio') {
      const group = el.closest('[role="radiogroup"], fieldset');
      t = (group && (group.getAttribute('aria-label') || text(group.querySelector('legend')) ||
        (group.getAttribute('aria-labelledby') || '').split(/\s+/).filter(Boolean)
          .map(i => text(document.getElementById(i))).join(' '))) || '';
    }
    if (!t && el.type !== 'radio') {
      // The widest ancestor that holds only this field: its <label>/<legend> is the question.
      let box = el.parentElement, own = null;
      for (let i = 0; i < 6 && box && box.querySelectorAll('[data-iiq]').length <= 1; i++, box = box.parentElement) own = box;
      const tag = own && [...own.querySelectorAll('label, legend')].find(l => text(l) && !l.contains(el) && !/^(browse|choose file)/i.test(text(l)));
      t = text(tag) || text(el.closest('label')) || '';
      if (!t && own) t = text(own).slice(0, 200);
    }
    out[el.dataset.iiq] = t.slice(0, 300);
  }
  return out;
}
"""

# Fixes for what the Eightfold reader gets wrong on other sites: radios whose <label> wraps
# the input (options and value from the label text), and "menu selects" (BambooHR): a hidden,
# empty <select> next to a visible toggle button that opens a menu of options.
FIX_JS = r"""
() => {
  const text = e => (e ? e.innerText.replace(/\s+/g, ' ').trim() : '');
  const radioLabel = r => text((r.id && document.querySelector(`label[for="${CSS.escape(r.id)}"]`)) || r.closest('label')) || r.value;
  const out = {};
  for (const el of document.querySelectorAll('[data-iiq]')) {
    const id = el.dataset.iiq;
    if (el.type === 'radio') {
      const group = [...document.querySelectorAll(`input[type="radio"][name="${CSS.escape(el.name)}"]`)];
      const on = group.find(r => r.checked);
      out[id] = {options: group.map(radioLabel), value: on ? radioLabel(on) : ''};
    } else if (el.tagName === 'SELECT' && !el.offsetWidth) {
      let box = el.parentElement, toggle = null;
      for (let i = 0; i < 4 && box && !toggle; i++, box = box.parentElement)
        toggle = [...box.querySelectorAll('button[aria-haspopup]')].find(b => b.offsetWidth);
      if (!toggle) continue;
      toggle.dataset.iiqToggle = id;
      const shown = text(toggle);
      out[id] = {menu: true, value: /^[-–—\s]*select[-–—\s]*$/i.test(shown) ? '' : shown};
    }
  }
  return out;
}
"""


# Ant Design dropdowns (Dayforce): a styled box around an invisible search input, with only
# the options on screen in the page. They get field ids after the normal ones.
ANT_JS = r"""
() => {
  const text = e => (e ? e.innerText.replace(/\s+/g, ' ').trim() : '');
  const out = [];
  let n = 0;
  for (const el of document.querySelectorAll('.ant-select')) {
    const input = el.querySelector('input');
    if (!el.offsetWidth || !input || el.classList.contains('ant-select-disabled')) continue;
    const id = 'a' + (++n);
    input.dataset.iiq = id;
    el.dataset.iiqToggle = id;
    el.dataset.iiqAnt = '1';
    const item = el.closest('.ant-form-item');
    const label = text(item && item.querySelector('label')) || el.getAttribute('aria-label') ||
      input.getAttribute('aria-label') || '';
    out.push({id, label, kind: 'select', required: input.getAttribute('aria-required') === 'true',
              value: text(el.querySelector('.ant-select-selection-item'))});
  }
  return out;
}
"""


def ant_items(page: Page, field_id: str):
    """The options on screen of this dropdown only (another one may still be closing)."""
    listbox = page.locator(f'[data-iiq-toggle="{field_id}"] input').first.get_attribute("aria-controls", timeout=5000)
    return page.locator(f'.ant-select-dropdown:has([id="{listbox}"]) .ant-select-item-option:visible')


def is_ant(page: Page, field_id: str) -> bool:
    return page.locator(f'[data-iiq-toggle="{field_id}"][data-iiq-ant]').count() > 0


_ant_options: dict[tuple, list[str]] = {}  # (site, label) -> options, for this run


def ant_open(page: Page, field_id: str, search: str = "", texts: bool = False) -> list:
    """Open the dropdown; returns its options (long lists only show the first ones, so a
    searchable box can be narrowed by typing)."""
    toggle = page.locator(f'[data-iiq-toggle="{field_id}"]')
    toggle.scroll_into_view_if_needed(timeout=5000)
    toggle.locator(".ant-select-selector").click(timeout=5000)
    if search:
        page.keyboard.type(search, delay=40)
    page.wait_for_timeout(700)
    items = ant_items(page, field_id)
    return items.all_inner_texts() if texts else items.all()


def ant_close(page: Page) -> None:
    page.keyboard.press("Escape")
    page.wait_for_timeout(400)


def ant_select(page: Page, field_id: str, value: str) -> str:
    box = page.locator(f'[data-iiq-toggle="{field_id}"]')
    shown = lambda: box.locator(".ant-select-selection-item").first.inner_text().strip() \
        if box.locator(".ant-select-selection-item").count() else ""
    if shown() and best_option([shown()], value) == shown():
        return f"ok (already {shown()!r}; left alone)"
    names = []
    searches = ["", value] if box.locator("input:not([readonly])").count() else [""]
    for search in searches:
        found = [re.sub(r"\s+", " ", t).strip() for t in ant_open(page, field_id, search, texts=True)]
        choice = best_option(found, value)
        if choice:
            ant_items(page, field_id).nth(found.index(choice)).click(timeout=5000)
            page.wait_for_timeout(800)
            return f"ok (selected {choice!r})" if shown() == choice else f"selection didn't stick (shows {shown()!r})"
        names = names or found
        ant_close(page)
    return f"no option matches {value!r}; options are: {names[:60]}"


def menu_options(page: Page, field_id: str, close: bool = True) -> list:
    toggle = page.locator(f'[data-iiq-toggle="{field_id}"]')
    toggle.scroll_into_view_if_needed()
    toggle.click()
    page.wait_for_timeout(1000)
    items = [o for o in page.locator('[role="menuitem"], [role="option"]').all() if o.is_visible()]
    if close:
        page.keyboard.press("Escape")
        page.wait_for_timeout(300)
    return items


def select_option(page: Page, field_id: str, value: str) -> str:
    if is_ant(page, field_id):
        return ant_select(page, field_id, value)
    if not page.locator(f'[data-iiq="{field_id}"], [data-iiq-toggle="{field_id}"]').count():
        return f"no field {field_id!r} on the page; use the ids from read_page"
    if not page.locator(f'[data-iiq-toggle="{field_id}"]').count():
        return ef.select_option(page, field_id, value)
    shown = page.evaluate(FIX_JS).get(field_id, {}).get("value", "")
    if shown and best_option([shown], value) == shown:
        # Re-picking a country resets the province list, so a set value is left alone.
        return f"ok (already {shown!r}; left alone)"
    items = menu_options(page, field_id, close=False)
    names = [re.sub(r"\s+", " ", o.inner_text()).strip() for o in items]
    choice = best_option(names, value)
    if not choice:
        page.keyboard.press("Escape")
        return f"no option matches {value!r}; options are: {names[:60]}"
    items[names.index(choice)].click()
    page.wait_for_timeout(800)
    got = page.evaluate(FIX_JS).get(field_id, {}).get("value", "")
    return f"ok (selected {choice!r})" if got == choice else f"selection didn't stick (shows {got!r})"


def select_search(page: Page, field_id: str, value: str) -> str:
    """Type-to-search boxes: type, then pick the matching suggestion (the site only counts
    a picked suggestion, not typed text)."""
    if page.locator(f'[data-iiq-toggle="{field_id}"]').count():
        return select_option(page, field_id, value)
    box = field(page, field_id)
    box.click()
    box.fill("")
    box.press_sequentially(value, delay=60)
    page.wait_for_timeout(2000)
    options = [o for o in page.locator('[role="option"]').all() if o.is_visible()]
    names = [re.sub(r"\s+", " ", o.inner_text()).strip() for o in options]
    choice = best_option(names, value) if names else None
    if not choice:
        page.keyboard.press("Escape")
        return f"no suggestion matches {value!r}; suggestions were {names[:15]}"
    options[names.index(choice)].click()
    page.wait_for_timeout(1000)
    got = box.input_value()
    bad = box.get_attribute("aria-invalid") == "true"
    return f"ok (picked {choice!r})" if got.strip() and not bad else f"picked {choice!r} but the box shows {got!r}"


# Buttons that add a repeating entry ("Add another", "+ Add education").
ADD_JS = r"""
() => {
  const out = [];
  let n = 0;
  document.querySelectorAll('[data-iiq-btn]').forEach(e => e.removeAttribute('data-iiq-btn'));
  for (const b of document.querySelectorAll('button, a[role="button"], [role="button"]')) {
    const t = (b.innerText || b.getAttribute('aria-label') || '').replace(/\s+/g, ' ').trim();
    if (!b.offsetWidth || !/^\+?\s*add\b/i.test(t) || t.length > 60) continue;
    b.dataset.iiqBtn = 'b' + (++n);
    out.push({id: b.dataset.iiqBtn, label: t});
  }
  return out;
}
"""


def buttons(page: Page) -> list:
    return page.locator("button:visible, input[type=submit]:visible, input[type=button]:visible, "
                        "a[role='button']:visible, [role='button']:visible").all()


def button_text(b) -> str:
    return re.sub(r"\s+", " ", (b.inner_text() or b.get_attribute("value") or b.get_attribute("aria-label") or "")).strip()


def step_name(page: Page) -> str:
    heads = [h.strip() for h in page.locator("h1:visible, h2:visible, legend:visible").all_inner_texts() if h.strip()]
    return heads[0][:80] if heads else "Application"


def read_page(page: Page) -> dict:
    page.wait_for_timeout(1500)
    accept_consent(page)
    send_code_to_email(page)
    # An "Apply now" form that opens as a popup: its fields count (other popups are
    # consents and code boxes, handled above).
    page.evaluate("""() => { window.__iiqDialogs = [...document.querySelectorAll('[role="dialog"]')].some(d =>
        d.offsetWidth && d.querySelectorAll('input:not([type=hidden]), select, textarea').length >= 3); }""")
    ant = page.evaluate(ANT_JS)
    ant_ids = {f["id"] for f in ant}
    fields = [f for f in page.evaluate(ef.READ_FIELDS_JS) if f["id"] not in ant_ids]
    guesses = page.evaluate(LABEL_JS)
    fixes = page.evaluate(FIX_JS)
    for f in ant:
        key = (host(page), f["label"])
        if key in _ant_options and not re.search(r"state|province|region", f["label"], re.I):
            f["options"] = _ant_options[key]  # each list is opened once: long ones are heavy to draw
        else:
            try:
                f["options"] = [re.sub(r"\s+", " ", t).strip() for t in ant_open(page, f["id"], texts=True)][:60]
                ant_close(page)
                if f["options"]:
                    _ant_options[key] = f["options"]
            except Exception:  # covered by an overlay: leave it unread
                f["options"] = []
        if len(f["options"]) >= 8:
            f["note"] = "long list, only the first options are shown; select_option finds the others by name"
    for f in fields:
        fix = fixes.get(f["id"], {})
        if fix.get("menu"):
            f["value"] = fix["value"]
            f["options"] = [re.sub(r"\s+", " ", o.inner_text()).strip() for o in menu_options(page, f["id"])][:60]
        elif "options" in fix:
            f["options"], f["value"] = fix["options"], fix["value"]
        if f["kind"] == "select" and "options" not in f:
            try:
                f["options"] = ef.combobox_options(page, f["id"])[:60]
            except Exception:  # covered by an overlay (e.g. after a submit): leave it unread
                f["options"] = []
        if f["kind"] == "select" and not f.get("options") and not fix.get("menu"):
            f["note"] = "type-to-search box: use select_search with the value"
        f.pop("list", None)
        weak = (not f["label"] or f["kind"] in ("radio", "file") or re.fullmatch(r"[\w\[\].-]+", f["label"])
                or len(f["label"]) > 60 and any(o in f["label"] for o in (f.get("options") or [])[1:3]))
        if weak and guesses.get(f["id"]):
            f["label"] = guesses[f["id"]]
        if f["kind"] == "file":
            f["label"] = (guesses.get(f["id"]) or "File upload")[:200]
            f["note"] = "upload only the document this box's label names"
            f["value"] = ", ".join(field(page, f["id"]).evaluate("e => [...e.files].map(x => x.name)"))
    fields += ant
    if password_page(page):
        fields = [f for f in fields if "password" not in f["label"].lower()]
    errors = sorted(set(page.evaluate(ef.ERRORS_JS)))[:15]
    fields += hidden_questions(page, errors, fields)
    _labels.update({f["id"]: f["label"] for f in fields})
    return {"step": step_name(page), "fields": fields, "add_buttons": page.evaluate(ADD_JS), "errors": errors}


_labels: dict[str, str] = {}  # field id -> question, from the last read_page


def choose_radio(page: Page, field_id: str, value: str) -> str:
    """Radio labels may be <label for>, a wrapping <label>, or the value attribute. Sites
    that redraw their radios (ADP) lose the field's tag, so the choice is then found by
    the question text and the answer text."""
    if field_id.startswith("q") or not field(page, field_id).count():
        return choose_radio_by_text(page, _labels.get(field_id, ""), value)
    name = field(page, field_id).get_attribute("name")
    group = page.locator(f'input[type="radio"][name="{name}"]').all()
    labels = [r.evaluate("""r => {
        const l = (r.id && document.querySelector(`label[for="${CSS.escape(r.id)}"]`)) || r.closest('label');
        return (l ? l.innerText : (r.getAttribute('aria-label') || r.value || '')).replace(/\\s+/g, ' ').trim(); }""")
              for r in group]
    choice = best_option(labels, value)
    if not choice:
        return f"no choice matches {value!r}; choices are: {labels}"
    radio = group[labels.index(choice)]
    try:
        radio.check(force=True, timeout=3000)
    except Exception:  # a styled radio hides the real input off screen: click its label
        target = radio.evaluate_handle("""r => (r.id && document.querySelector(`label[for="${CSS.escape(r.id)}"]`))
            || r.closest('label') || r.parentElement""").as_element()
        target.scroll_into_view_if_needed()
        target.click()
        page.wait_for_timeout(500)
    return "ok" if radio.is_checked() else f"clicked {choice!r} but it isn't selected"


def hidden_questions(page: Page, errors: list[str], fields: list[dict]) -> list[dict]:
    """Questions the site says are unanswered but that no field matches: their choices live
    inside custom components (ADP). Found by the question text and the radios right below
    it; answered with choose_radio (which then clicks by text)."""
    known = " ".join(f["label"] for f in fields).lower()
    extra = []
    for n, question in enumerate(e for e in errors if e.strip().endswith("?")):
        if question[:40].lower() in known:
            continue
        anchor = page.get_by_text(question[:80], exact=False).first
        if not anchor.count() or not anchor.bounding_box():
            continue
        top = anchor.bounding_box()["y"]
        names = []
        for radio in page.get_by_role("radio").all():
            box = radio.bounding_box()
            if box and top < box["y"] < top + 160:
                names.append(re.sub(r"\s+", " ", radio.get_attribute("aria-label") or radio.inner_text() or "").strip())
        if names:
            extra.append({"id": f"q{n + 1}", "kind": "radio", "label": question, "required": True,
                          "options": [x for x in names if x], "value": ""})
    return extra


def choose_radio_by_text(page: Page, question: str, value: str) -> str:
    """The radio named `value` right below the question text (role queries reach into
    custom elements)."""
    if not question:
        return "that question is gone; call read_page and use the new id"
    anchor = page.get_by_text(question[:80], exact=False).first
    if not anchor.count():
        return f"couldn't find the question {question[:60]!r} on the page"
    anchor.scroll_into_view_if_needed()
    top = anchor.bounding_box()["y"]
    pattern = re.compile(rf"^\s*{re.escape(value.strip())}\s*$", re.I)
    below = []
    for radio in page.get_by_role("radio", name=pattern).all():
        box = radio.bounding_box()
        if box and box["y"] > top - 5:
            below.append((box["y"], radio))
    if not below:
        return f"no {value!r} choice found under {question[:60]!r}"
    radio = min(below, key=lambda pair: pair[0])[1]
    radio.click(force=True)
    page.wait_for_timeout(600)
    checked = radio.get_attribute("aria-checked") == "true" or radio.evaluate("e => !!e.checked")
    return f"ok (picked {value!r})" if checked else f"clicked {value!r} under the question; it doesn't read as selected"


_held: dict[str, list[str]] = {}  # field id -> paths uploaded into it this run


def set_checkbox(page: Page, field_id: str, checked: bool, option: str | None = None) -> str:
    """Styled checkboxes hide the real input (outside the viewport or zero size): click its
    label, or the visible text next to it, instead."""
    try:
        return ef.set_checkbox(page, field_id, checked, option)
    except Exception:
        pass
    box = field(page, field_id)
    if box.is_checked() == checked:
        return "ok"
    target = box.evaluate_handle("""e => (e.id && document.querySelector(`label[for="${CSS.escape(e.id)}"]`))
        || e.closest('label') || e.parentElement""").as_element()
    if target is None:
        return "couldn't reach the checkbox or its label"
    target.scroll_into_view_if_needed()
    target.click()
    page.wait_for_timeout(600)
    return "ok" if box.is_checked() == checked else "clicked its label but the box didn't change"


def upload(page: Page, field_id: str, path: str) -> str:
    name = path.replace("\\", "/").rsplit("/", 1)[-1]
    box = field(page, field_id)
    held = box.evaluate("e => [...e.files].map(x => x.name)")
    merged_note = ""
    if held and not box.get_attribute("multiple"):
        earlier = _held.get(field_id, [])
        if not earlier and (Path(path).parent / held[0]).exists():  # a saved draft kept our earlier file
            earlier = [str(Path(path).parent / held[0])]
        if not earlier or "resume" in " ".join(earlier + [path]).lower():
            return f"that box already holds {held}; not replacing it with {name}"
        # One box for "other documents": join the extra documents into one PDF (the resume
        # always keeps its own box).
        merged = Path(earlier[0]).with_name("Ali_Alanizi_Cover_Letter_and_Transcript.pdf")
        merge(earlier + [path], merged)
        _held[field_id] = earlier + [path]
        path, name = str(merged), merged.name
        merged_note = (f" The box takes one file, so {', '.join(Path(x).name for x in _held[field_id])} were joined "
                       f"into {name}: call record_unsure so the card says so.")
    else:
        _held[field_id] = [path]
    box.set_input_files(path)
    for _ in range(10):
        page.wait_for_timeout(1500)
        if name.rsplit(".", 1)[0] in page.locator("body").inner_text() or \
                name in (field(page, field_id).evaluate("e => [...e.files].map(x => x.name)") if field(page, field_id).count() else []):
            return (f"ok ({name} uploaded). Some sites parse a resume and re-fill fields: "
                    "call read_page and check them." + merged_note)
    return "upload didn't show up on the page; do NOT upload again, call record_unsure instead"


def press_add(page: Page, button_id: str) -> str:
    button = page.locator(f'[data-iiq-btn="{button_id}"]')
    if not button.count():
        return "that button is gone; read the page again"
    button.click()
    page.wait_for_timeout(2000)
    return "ok"


# ---------- moving through the application ----------

def visible_inputs(page: Page) -> int:
    return page.locator("input:visible:not([type=hidden]):not([type=search]):not([type=submit]):not([type=button])"
                        ":not([type=image]):not([type=reset]), textarea:visible, select:visible").count()


def password_page(page: Page) -> bool:
    return page.locator("input[type=password]:visible").count() > 0


def open_application(page: Page, job_url: str) -> None:
    _job_url["url"] = job_url
    _consented.clear()
    _held.clear()
    page.goto(job_url, wait_until="domcontentloaded")
    page.wait_for_timeout(6000)
    wait_out_bot_check(page, "opening the job page")
    _job_title["text"] = job_heading(page) or page.title().split(" | ")[0].split(" - ")[0].strip()
    dismiss_cookies(page)
    if visible_inputs(page) >= 3 or password_page(page):
        return  # the form (or a sign-in) is already on the page
    apply = [b for b in page.locator("a:visible").all() + buttons(page) if APPLY_TEXT.match(button_text(b))]
    if not apply:
        raise Blocked("No Apply button on the job page (closed posting, or the site needs its own driver)")
    href = apply[0].get_attribute("href")
    if href and not href.startswith(("#", "javascript")) and apply[0].get_attribute("target") == "_blank":
        page.goto(page.url.split("#")[0] if href.startswith("?") else href, wait_until="domcontentloaded")
    else:
        apply[0].click()
    page.wait_for_timeout(6000)
    dismiss_cookies(page)
    accept_consent(page)
    if not (captcha_box(page) and (visible_inputs(page) >= 3 or password_page(page))):
        wait_out_bot_check(page, "opening the application")  # a box inside a form waits for its button


# ---------- "I'm not a robot" box inside the form ----------
# Some forms (BambooHR) put a reCAPTCHA checkbox next to Submit. Ali ticks it himself, and
# a tick expires after about two minutes, so it's only asked for when he taps Submit.

def captcha_box(page: Page):
    for frame in page.frames:
        if "size=invisible" in frame.url:
            continue  # only a badge in the corner: there's no box to tick
        if re.search(r"recaptcha/(api2|enterprise)/anchor", frame.url) or ("hcaptcha" in frame.url and "checkbox" in frame.url):
            try:
                if frame.frame_element().is_visible():
                    return frame
            except Exception:  # the frame was removed while we looked (the page re-rendered)
                continue
    return None


def captcha_ticked(page: Page) -> bool:
    frame = captcha_box(page)
    if frame is None:
        return True
    box = frame.locator("#recaptcha-anchor, #checkbox").first
    return box.count() > 0 and box.get_attribute("aria-checked") == "true"


def card_notes(page: Page) -> list[str]:
    notes = [f"**Consent accepted automatically:** {c}" for c in _consented]
    if captcha_box(page) is None:
        return notes
    return notes + ["**🤖 This form has an \"I'm not a robot\" box next to Submit.** Tick it in the InternIQ window, "
            "then tap ✅ Submit within 2 minutes (a tick expires). If it isn't ticked when you tap, I'll ping you "
            "and press Submit as soon as you tick it."]


def wait_for_tick(page: Page, message: str = "Approved. Now tick \"I'm not a robot\" at the bottom of the form "
                                             "in the InternIQ window; I press Submit right after.") -> None:
    if captcha_ticked(page):
        return
    discord_bot.call(discord_bot.send("DISCORD_QUESTIONS_CHANNEL_ID", f"🤖 {message}"))
    for _ in range(180):  # up to 30 minutes
        page.wait_for_timeout(2000)
        if captcha_ticked(page):
            page.wait_for_timeout(1000)
            return
    raise Blocked("The \"I'm not a robot\" box was not ticked in time; nothing was sent")


COOKIE_TEXT = re.compile(r"^\s*(reject (all|optional)( cookies)?|necessary (cookies )?only|only necessary|"
                         r"accept (only )?necessary( cookies)?|decline( all)?)\b", re.I)


def dismiss_cookies(page: Page) -> None:
    """Cookie banners cover buttons; the choice that shares the least is picked."""
    for b in page.locator("button:visible, a[role='button']:visible").all():
        text = button_text(b)
        # A bare "Reject" only counts inside something that talks about cookies.
        if COOKIE_TEXT.match(text) or (re.fullmatch(r"(reject|decline)", text, re.I) and b.evaluate(
                "e => { for (let i = 0, x = e; i < 6 && x; i++, x = x.parentElement)"
                " if (/cookie/i.test(x.innerText) && x.innerText.length < 1500) return true; return false; }")):
            b.click()
            page.wait_for_timeout(1000)
            return


GENERIC_HEADING = re.compile(r"^(careers?|career cent(re|er)|jobs?|job search|search jobs|current openings|"
                             r"join (us|our team)|opportunities|apply( now| here| online)?|application( form)?|"
                             r"job application|submit your application)$", re.I)


def mentions_title(page: Page, posting_title: str) -> bool:
    """General "Apply" pages (one form for every role) may not show the job as a heading;
    the page still names it somewhere, often in a role dropdown."""
    from interniq.applier.workday import titles_match

    text = page.locator("body").inner_text()
    options = page.evaluate("() => [...document.querySelectorAll('option, [role=option]')].map(o => o.textContent.trim())")
    if any(titles_match(posting_title, chunk) for chunk in [text[:20000]] + options):
        return True
    # One form for every role on the employer's own site (the posting's link): the words
    # that set this job apart ("Technical" in "AI Developer Intern (Technical stream)")
    # must all be on the page.
    from interniq.elevate import clean_title
    if host(page).removeprefix("www.") != _job_url["url"].split("/")[2].removeprefix("www."):
        return False
    distinctive = [w for w in re.findall(r"[a-z]+", clean_title(posting_title).lower())
                   if w not in COMMON_TITLE_WORDS and len(w) > 2]
    page_words = set(re.findall(r"[a-z]+", text.lower()))
    return bool(distinctive) and all(w in page_words for w in distinctive)


def choose_role(page: Page, posting_title: str) -> None:
    """"What stream / role are you applying to?" pages show cards before the form: click
    the card that names this posting's distinctive word ("Technical")."""
    from interniq.elevate import clean_title

    if visible_inputs(page) >= 3:
        return
    words = [w for w in re.findall(r"[a-z]+", clean_title(posting_title).lower())
             if w not in COMMON_TITLE_WORDS and len(w) > 2]
    for word in words:
        cards = page.get_by_text(re.compile(rf"^\s*{word}\s*$", re.I)).all()
        for card in cards:
            if card.is_visible():
                card.click()
                page.wait_for_timeout(3000)
                print(f"  picked the {word!r} option on the page")
                return


COMMON_TITLE_WORDS = {"intern", "internship", "student", "coop", "co", "op", "stream", "the", "and", "for",
                      "developer", "development", "software", "engineer", "engineering", "summer", "winter",
                      "fall", "spring", "program", "position", "role", "junior", "associate", "analyst", "ai",
                      "term", "month", "months"}


def job_heading(page: Page) -> str:
    """The job's own heading. Some sites (ADP) show a generic "Career Centre" heading while
    the job loads, so wait up to 15 s for a specific one."""
    for _ in range(15):
        heads = [h.strip() for h in page.locator("h1:visible, h2:visible").all_inner_texts() if h.strip()]
        specific = [h for h in heads if not GENERIC_HEADING.match(h)]
        if specific:
            return specific[0]
        page.wait_for_timeout(1000)
    return ""


# Privacy / terms popups that block the application are accepted (Ali's standing decision,
# 2026-11-02) and listed on the approval card. Marketing opt-ins are never accepted.
CONSENT_DIALOG = re.compile(r"privacy|consent|terms|personal information|data protection", re.I)
CONSENT_BUTTON = re.compile(r"^\s*(consent( (&|and) continue)?|i agree|agree( (&|and) continue)?|i accept|"
                            r"accept( (&|and) continue)?|acknowledge|ok,? i understand)\s*$", re.I)
_consented: list[str] = []


def accept_consent(page: Page) -> None:
    for dialog in page.locator(POPUPS).all():
        text = re.sub(r"\s+", " ", dialog.inner_text())
        if not CONSENT_DIALOG.search(text) or re.search(
                r"marketing|newsletter|sms|text message", text[:400], re.I):  # a full statement mentions them in passing
            continue
        try:
            button = next((b for b in dialog.locator("button:visible, [role='button']:visible").all()
                           if CONSENT_BUTTON.match(button_text(b))), None)
        except Exception:  # part of a popup that just closed
            continue
        if button is None:
            continue
        title = text[:90]
        button.click()
        page.wait_for_timeout(2000)
        _consented.append(f"Accepted on: {title}")
        print(f"  accepted a consent popup ({title[:60]})")
        return  # the popup (and its nested parts) are gone now


POPUPS = ('[role="dialog"]:visible, [aria-modal="true"]:visible, .modal:visible, sdf-focus-pane:visible, '
          '[class*="dialog" i]:visible, [class*="modal" i]:visible')
SEND_TEXT = re.compile(r"^\s*(send( code)?|send verification code|next|continue)\s*$", re.I)


def send_code_to_email(page: Page) -> None:
    """"Where should we send your verification code?" popups: pick Ali's email (the agent
    reads codes from his Outlook), never his phone, and press Send."""
    email = config.require("APPLY_EMAIL")
    for popup in page.locator(POPUPS).all():
        try:
            text = popup.inner_text()
        except Exception:
            continue
        if not re.search(r"verification code|security code|one[- ]time", text, re.I) or email not in text:
            continue
        popup.get_by_text(email, exact=False).first.click()
        page.wait_for_timeout(800)
        send = next((b for b in popup.locator("button:visible, [role='button']:visible").all()
                     if SEND_TEXT.match(button_text(b))), None)
        if send is None:
            raise Blocked("The verification code popup has no Send button")
        send.click()
        page.wait_for_timeout(5000)
        print("  verification code: chose the email address and pressed Send")
        return


def page_job_title(page: Page) -> str:
    return _job_title["text"]


# ---------- accounts (Ali's process) ----------
# No saved account for the site: register with APPLY_EMAIL and SITE_PASSWORD_1; if the site
# calls it too weak, slot 2, then slot 3. The slot that worked is remembered per site and is
# the only one tried at the next sign-in. Passwords are never printed or shown to the model.
REGISTER_TEXT = re.compile(r"^\s*(register|create (an |your )?account|sign up|new (user|candidate)|"
                           r"create profile|join now)\b", re.I)
SIGN_IN_TEXT = re.compile(r"^\s*(log ?in|sign ?in|continue|submit|next)\s*$", re.I)
WEAK_TEXT = re.compile(r"password.{0,80}(must|should|at least|weak|too short|requirement|contain|invalid)|"
                       r"(must|should).{0,40}password", re.I)
MAX_SLOT = 3
_register = {"slot": 0}


def host(page: Page) -> str:
    return page.url.split("/")[2]


def password_boxes(page: Page) -> list:
    return page.locator("input[type=password]:visible").all()


def register_form(page: Page) -> bool:
    return len(password_boxes(page)) >= 2  # password + confirm password


LOGIN_LINK_TEXT = re.compile(r"^\s*(log ?in|sign ?in)\s*$", re.I)


def ensure_signed_in(page: Page) -> None:
    if not password_page(page):
        return
    remembered = db.get_setting(db.connect(), f"password_slot:{host(page)}", "")
    if register_form(page):
        if not remembered:
            return  # a new account: the filler fills the form and next_page sets the password
        # The site opened on Register, but the account exists: go to its login instead.
        links = [b for b in page.locator("a:visible").all() + buttons(page) if LOGIN_LINK_TEXT.match(button_text(b))]
        if not links:
            raise Blocked(f"{host(page)} shows Register, the account exists, and there's no Login link")
        links[0].click()
        page.wait_for_timeout(5000)
    if remembered:
        sign_in(page, int(remembered))
        return
    links = [b for b in page.locator("a:visible").all() + buttons(page) if REGISTER_TEXT.match(button_text(b))]
    if not links:
        raise Blocked(f"{host(page)} shows a sign-in with no saved account and no Register link")
    links[0].click()
    page.wait_for_timeout(5000)
    dismiss_cookies(page)
    if not register_form(page) and password_page(page):
        raise Blocked(f"Register on {host(page)} didn't open a form with password and confirm boxes")
    print(f"  no saved account on {host(page)}: registering")


VERIFY_TEXT = re.compile(r"verification link|verify your email|confirm your email|activate your account", re.I)
_job_url = {"url": ""}


def verify_email_if_asked(page: Page) -> bool:
    """A new account that must be confirmed by email: follow the link from Ali's Outlook, then
    go back to the job. Returns True when it did."""
    if not VERIFY_TEXT.search(page.locator("body").inner_text()[:3000]):
        return False
    link = outlook.verification_link(page.context)
    if not link:
        raise Blocked(f"{host(page)} sent a verification email, but no matching link arrived in Outlook")
    page.goto(link, wait_until="domcontentloaded")
    page.wait_for_timeout(6000)
    print(f"  email verified for {host(page)} (link from Outlook)")
    open_application(page, _job_url["url"])
    if password_page(page) and not register_form(page):
        remembered = db.get_setting(db.connect(), f"password_slot:{host(page)}", "")
        if remembered:
            sign_in(page, int(remembered))
    return True


def sign_in(page: Page, slot: int) -> None:
    password = dict(password_slots()).get(slot)
    if not password:
        raise Blocked(f"SITE_PASSWORD_{slot} is empty")
    user = page.locator("input[type=email]:visible, input[name*=user i]:visible, input[name*=mail i]:visible, "
                        "input[id*=user i]:visible, input[id*=mail i]:visible, input[name*=login i]:visible").first
    user.fill(config.require("APPLY_EMAIL"))
    password_boxes(page)[0].fill(password)
    button = next((b for b in buttons(page) if SIGN_IN_TEXT.match(button_text(b))), None)
    if button is None:
        raise Blocked(f"No Log in button on {host(page)}")
    wait_for_tick(page, f"Tick \"I'm not a robot\" on the {host(page)} sign-in page in the InternIQ window; "
                        "I sign in right after.")
    button.click()
    page.wait_for_timeout(7000)
    if verify_email_if_asked(page):
        return
    if password_page(page):
        raise Blocked(f"Signing in to {host(page)} with password slot {slot} didn't work; stopped (no retries)")
    print(f"  signed in to {host(page)}")


def fill_new_password(page: Page) -> None:
    slots = dict(password_slots())
    slot = _register["slot"] + 1
    if slot > MAX_SLOT or slot not in slots:
        raise Blocked(f"{host(page)} refused password slots 1 to {slot - 1}; set a stronger SITE_PASSWORD")
    _register["slot"] = slot
    for box in password_boxes(page):
        box.fill(slots[slot])
    print(f"  new account password: slot {slot}")


PRIVACY_LINK_TEXT = re.compile(r"^\s*(read and accept|review and accept)\b.{0,60}(privacy|terms|consent)", re.I)


def accept_privacy_link(page: Page) -> None:
    """SuccessFactors keeps its privacy statement behind a link that opens an Accept popup."""
    link = next((a for a in page.locator("a:visible").all() if PRIVACY_LINK_TEXT.match(button_text(a))), None)
    if link is not None:
        link.click()
        page.wait_for_timeout(4000)
        accept_consent(page)


def register(page: Page, button) -> None:
    """Press Register, moving to the next slot while the site calls the password too weak."""
    _register["slot"] = 0
    accept_privacy_link(page)
    while True:
        fill_new_password(page)
        wait_for_tick(page, f"I'm creating your account on {host(page)}. Tick \"I'm not a robot\" in the InternIQ "
                            "window; I press Create Account right after.")
        button.click()
        page.wait_for_timeout(6000)
        if captcha_box(page) is None:  # a box still in the form means the site answered with errors
            wait_out_bot_check(page, "creating the account")
        if not register_form(page):
            db.set_setting(db.connect(), f"password_slot:{host(page)}", str(_register["slot"]))
            print(f"  account created on {host(page)} (slot {_register['slot']} remembered)")
            verify_email_if_asked(page)
            return
        errors = " ".join(page.evaluate(ef.ERRORS_JS))
        if re.search(r"already (exists|registered|in use)|account with this email", errors, re.I):
            raise Blocked(f"{host(page)} says an account already exists for this email; "
                          "tell me which password slot it uses (or reset it)")
        if not WEAK_TEXT.search(errors):
            raise Blocked(f"Registration on {host(page)} didn't go through: {errors[:250] or 'no message'}")
        button = next((b for b in buttons(page) if REGISTER_TEXT.match(button_text(b)) or NEXT_TEXT.match(button_text(b))), None)
        if button is None:
            raise Blocked(f"The Register button on {host(page)} disappeared")


POPUP_NEXT_TEXT = re.compile(r"^\s*(verify|confirm|submit code|verify code|next|continue|ok)\s*$", re.I)


def popup_button(page: Page):
    """An open popup with fields (an emailed code box) is answered with its own button,
    never with the page's buttons behind it."""
    for popup in page.locator(POPUPS).all():
        try:
            if not popup.locator("input:visible").count():
                continue
            found = [b for b in popup.locator("button:visible, [role='button']:visible").all()
                     if POPUP_NEXT_TEXT.match(button_text(b))]
        except Exception:
            continue
        if found:
            return found[0]
    return None


def next_button(page: Page):
    in_popup = popup_button(page)
    if in_popup is not None:
        return in_popup
    pattern = REGISTER_TEXT if register_form(page) else NEXT_TEXT
    found = [b for b in buttons(page) if pattern.match(button_text(b)) or NEXT_TEXT.match(button_text(b))]
    return found[-1] if found else None


def submit_button(page: Page):
    found = [b for b in buttons(page) if SUBMIT_TEXT.match(button_text(b))]
    return found[-1] if found else None


def is_review(page: Page) -> bool:
    """The final page: a Submit-like button, no Next, and an actual form. (A job description
    page has an Apply button too, but no fields.)"""
    # Sites with a Submit per section (Oleeo) land here once per section: each press gets its
    # own approval card, and the page after it a new one (Approval 2).
    return submit_button(page) is not None and next_button(page) is None and visible_inputs(page) >= 1


def next_page(page: Page) -> str:
    if is_review(page):
        raise Blocked("Refusing to press anything on the final page; only an approved submit may")
    dismiss_cookies(page)  # a banner can come back on a later page and cover the button
    heading = step_name(page)
    button = next_button(page)
    if button is None:
        raise Blocked(f"No Next / Continue / Submit button on {heading!r}; this site needs a closer look")
    before = [f["label"] for f in page.evaluate(ef.READ_FIELDS_JS)]
    if register_form(page):
        register(page, button)
    else:
        button.click()
        page.wait_for_timeout(5000)
        wait_out_bot_check(page, "moving to the next page")
    send_code_to_email(page)
    ensure_signed_in(page)
    after = step_name(page)
    changed = [f["label"] for f in page.evaluate(ef.READ_FIELDS_JS)] != before
    return after + " (next)" if changed and after == heading else after


def files_on_review(page: Page, expected: list[str], timeout_s: int = 10) -> list[str]:
    text = page.locator("body").inner_text()
    held = page.evaluate("() => [...document.querySelectorAll('input[type=file]')].flatMap(e => [...e.files].map(x => x.name))")
    return [n for n in expected if n.rsplit(".", 1)[0] not in text and n not in held]


def submitted(page: Page) -> bool:
    text = page.locator("body").inner_text().lower()
    return any(phrase in text for phrase in SUBMITTED_TEXT)


class SiteRefusedBot(Blocked):
    """The employer's site turned away the automated browser at submit (Lever's "error
    verifying your application", Patry's "spam check"). Never worked around: Ali gets a
    submit-it-yourself card instead."""


BOT_REFUSAL = re.compile(r"spam check|error verifying your application|verify (that )?you are (a )?human|"
                         r"automated (submission|request|traffic)|unusual activity|suspicious activity|"
                         r"bot (detected|activity)", re.I)


def refused_as_bot(page: Page) -> str:
    try:
        text = page.locator("body").inner_text()
    except Exception:
        return ""
    line = next((ln.strip() for ln in text.splitlines() if BOT_REFUSAL.search(ln)), "")
    return line[:250]


def submit(page: Page, posting_id: int) -> bool:
    """Press the final button once, only if Ali approved (checked here)."""
    app = db.get_application(db.connect(), posting_id)
    if not app or app["state"] != "approved":
        raise PermissionError(f"Application {posting_id} is not approved; refusing to submit")
    if submit_button(page) is None:
        raise Blocked("The Submit button is gone (session may have timed out)")
    dismiss_cookies(page)
    wait_for_tick(page)
    button = submit_button(page)
    if button is None:  # Ali pressed it himself while we waited
        return submitted(page)
    button.scroll_into_view_if_needed()
    button.click()
    page.wait_for_timeout(8000)
    wait_out_bot_check(page, "submitting")
    shown = page.locator('[role="alert"]:visible, [role="status"]:visible, [aria-live]:visible, '
                         '[class*="success" i]:visible, [class*="toast" i]:visible').all_inner_texts()
    print(f"  after Submit the page shows: {' | '.join(t.strip() for t in shown if t.strip())[:300] or '(no message)'}")
    if not submitted(page) and (why := refused_as_bot(page)):
        raise SiteRefusedBot(why)
    return submitted(page)


def after_submit_page(page: Page) -> dict | None:
    """After a press with no confirmation: the form's own errors stop the run; a new page
    with questions gets an Approval 2 card; anything else is left to the confirmation check."""
    try:
        snapshot = read_page(page)
    except Exception as e:  # the page is changing under us: let the confirmation check decide
        print(f"  couldn't read the page after Submit ({type(e).__name__}); checking for a confirmation")
        return None
    if snapshot["errors"] and submit_button(page) is not None:
        raise Blocked(f"The site refused the submit: {'; '.join(snapshot['errors'])[:300]}")
    return snapshot if snapshot["fields"] and not submitted(page) and is_review(page) else None


def confirmed_elsewhere(page: Page) -> bool:
    return submitted(page)
