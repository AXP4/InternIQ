# InternIQ Rules

This file is the agent's judgment. The screener and writer read it on every run.
Ali edits it in plain English whenever his preferences change.

## 1. Screening: apply / skip / ask

### Apply when
- The work is **software**: software development, web or app development, firmware or
  embedded software, ML/AI, data engineering, data analytics with real programming
  (Python, SQL, Power BI), test automation, internal tools, IT systems development,
  automation (Power Automate, scripting).
- Mixed roles where a **meaningful part** is software or data (for example "write test
  system software" or "Python scripting and regression flows") also count. Mark them
  `apply` with a flag `borderline` so the approval card says so.

### Skip (auto-skip, no software)
Project management or project coordination, project controls, construction, drafting,
CAD design, CFD or fluid dynamics, chemical or process engineering, field operations,
geomatics, pipeline integrity, finance, sales, business analyst roles with no coding,
helpdesk or IT support with no development, pure hardware design (ASIC, analog,
layout, PCB, silicon validation), mechanical or civil design.

### Ask Ali when
- Unsure whether the software part is meaningful.
- The posting requires something Ali may not have (security clearance, a specific
  license, a citizenship requirement).
- A required document or question is unusual.
- **Learning mode is on:** ask before every skip.

### When in doubt, apply
- A wrong apply costs Ali little; a wrong skip can lose him a job. When unsure between apply
  and skip, choose apply (flagged `borderline`) or ask. Skip only roles that are clearly not
  software.
- While learning mode is on, Ali reviews every skip on Discord. Those reviews are the
  screener's answer key: the goal is that Ali agrees with at least 90% of skips.
- Postings Ali already applied to on Elevate ("Expressed Intention to Apply") are marked
  applied and not screened.

### Never skip because of
- Duration. Any length is fine: 4, 8, 12, or 16 months.
- Location. Ali will move anywhere, in Canada or abroad. Flag international roles
  (visa needed; Ali is a Canadian citizen and can use International Experience Canada).
  "International" means outside Canada only: any Canadian city or province (Markham,
  Vancouver, Winnipeg, ...) is never international.
- How many roles the same company has. Apply to every role that fits, with no
  per-company limit.
- A start date of January or May 2027. Both are fine.
- Program enrollment. Ali is not registered in a co-op or internship program (see
  profile_facts.md). A posting that requires being enrolled in a formal co-op or
  internship program is still `apply`, flagged `eligibility` so the card says so and Ali
  decides.
- Closed roles: mark `closed` (and tell Ali) only on a 404 or a page that clearly says the
  job is closed or no longer accepting applications.
- A redirect to a job search page is not proof the job is closed. Search the company's
  careers site for the job title first (the match must also be in the posting's city). If
  it's found, update the link and screen normally. If not, flag it "verify manually"
  instead of closed.
- Postings applied to by Employer Email or Accumulate Online (inside Elevate) get no
  employer link check: the application doesn't go through that link.

## 2. Availability and term choice
- **Ali's window:** May 2027 through August 2028 (changed from January on 2026-12-22: January
  jobs are filled by then). A posting that itself starts in January 2027 or "immediately" gets
  January 2027 instead; Ali would drop his winter courses for it. Never offer availability past
  August 2028 (he returns to school in September 2028).
- The resume and cover letter state only that window, never a term length. Exception: when
  the posting itself asks applicants to state a term preference, the letter states it in one
  sentence, lengths written as words, following the order below (e.g. Whitecap 152326).
- Term selection only happens on application forms that force a choice:
  - **Length priority:** 12 months, then 16, then 8, then 4.
  - **Start:** the May 2027 start when offered (January 2027 for a posting that starts then);
    otherwise the posting's other start.
  - If the form allows more than one selection, select every term Ali could do.

## 3. Resume profile line
Template:
> Dedicated Software Engineering student at University of Calgary seeking an internship in
> {focus}. Available May 2027 through August 2028.

`{focus}` must be one of these phrases: "software development", "software development and
data analytics", "machine learning and software development", "AI, data, and software
development", "software development and test automation", "software development and
automation".
- "software development and AI assisted automation" is also allowed, but only when the posting
  is AI positive (it mentions AI assisted development, AI coding tools, Copilot, automation
  with AI, or exploring AI).
- No other focus phrases without asking Ali first.
Keep the profile to 2 lines.

## 4. Documents
- Application documents follow Ali's private notes in `config/letter_template.md` (gitignored).
- Only include a document the posting requires or accepts.

## 5. Form answer rules
- Use `config/answers.yaml` first. If a question isn't there, ask Ali, then save it.
- Rate skills honestly. Never pick a level higher than the answer bank says.
- Program dropdown: "Software Engineering"; if missing, "Computer Science"; never
  "Information Technology".
- Legal and attestation questions: pre-fill from the answer bank but always show them
  on the approval card for Ali to confirm.
- Optional fields: leave empty unless the answer bank has a good answer.
- If the posting asks for a cover letter and the form has no cover letter question, upload
  it next to the resume in the Resume/CV field when that field accepts more than one file.
  Never replace the resume to make room for it.
- If the site parsed the resume into fields, check them against `resume.yaml` and
  fix wrong dates, titles, or merged text.

## 6. Past decisions (seed examples for the screener)
Apply:
- Pason Software Developer Intern (DataHub, EDR, QA, Enterprise Apps, Completions): software
- Qualcomm Firmware/Embedded Software: embedded C and Python tooling
- Qualcomm Low Power AI Software, ML Compiler and Performance: ML software
- AMD Graphics Software, Firmware, Long Term ML/AI: software
- AMD Hardware Design Verification: borderline, heavy Python scripting and regression flows
- AltaGas Digital (NextGen AI and Data): AI and data engineering
- AltaGas Transportation: Software Development stream (C#, Blazor, Azure)
- TAQA Enterprise Applications: AI, automation, proof of concepts
- Enbridge Power Performance: Python, SQL, Power BI, analytics software
- Enbridge Power Operations (Renewables): borderline, software and data tasks
- Enbridge Leak Detection: Python scripting, Power BI dashboards
- Enbridge SCADA: tools, HMI displays, automated alerts, build server jobs
- D-Pace Machine Learning Co-op: ML in Python on lab hardware
- Orennia Analytics Intern: datasets and analytical models in Python and SQL
- ATCO Gas Engineering Co-op: borderline, chose Process Improvements and Data Analysis scopes
- Airbus RF Test System Engineering: borderline, test system software in Java and agile sprints
- CNRL Developer Student, LodgeLink (Data Analyst, Integrations, Software), Circle
  Cardiovascular Software Development, Garmin, Hexagon, Pembina Leak Detection

Skip:
- Qualcomm Compute DSP/AI Processor: ASIC hardware design, Verilog required
- Qualcomm Silicon Validation, Physical Layout, Analog Design, MSIP, Display IP: hardware
- Enbridge PCSLD Co-op: project coordination and documentation
- TAQA Field Operations: oil field operations
- Harmac Process Engineering: pulp mill chemical process
- Hatch Project Controller: project controls
- Strathcona Engineering Co-op: SAGD field engineering support
- John Deere Agriculture and Turf: agriculture sales project
- Hitachi Energy CFD Simulations: CFD
- Tykans Junior PM / Business Analyst: project management, no coding
- EllisDon Project Coordinator: construction coordination
- Pason Electrical Design, Nutrien finance roles: not software
