---
name: role-intake
description: Ingest, parse, save, identify, switch, and calibrate open Job Descriptions (PDF, DOCX, DOC, CSV, Google Docs, URLs, or pasted text).
---

# Role Intake & Job Description Identification

## When to Use
- The user uploads or pastes a Job Description (PDF, DOCX, DOC, RTF, TXT, CSV of roles, Google Doc URL, or careers page URL).
- The user refers to a role in natural language (*"the Python role"*, *"Lisbon marketing job"*, *"that JD I uploaded"*) and you need to identify the exact saved JD.
- The user wants to view, switch, edit, calibrate (*"more like #2"*, *"exclude consultancies"*), pause, fill, or delete an open role.

## Procedure
1. **Ingesting a New Job Description:**
   - **Uploaded file, Google Doc URL, or pasted text:** Call `rc_ingest_document` with `expected_type="auto"` (or `"job_description"` if explicitly stated) and `save_to_db=true`.
   - **Public career page URL:** Extract the page text first (if web extraction is available), then pass it to `rc_ingest_document(raw_text=..., expected_type="job_description")`.
   - Present the saved **Role Scorecard** cleanly:
     - **Role:** Title (Department / Client if present)
     - **Location & Mode:** Cities/countries + Remote/Hybrid/Onsite
     - **Experience & Seniority:** Level + years requested
     - **Must-Have Skills:** Crisp comma-separated list
     - **Nice-to-Have Skills:** Crisp list (if any)
     - **Target LinkedIn Titles:** Primary + adjacent titles
   - Invite the user to tweak any criteria or jump into LinkedIn sourcing, inbox CV scanning, or Talent Pool matching.

2. **Automatic JD Identification:**
   - Before running any search or CV-matching request where the role isn't already explicitly specified by ID, call `rc_role_manage(action="identify", query="<user phrase>")`.
   - **If `status == "matched"`:** Clearly announce the chosen role (e.g. `Using **Senior Python Engineer, Lisbon (Hybrid)**`) and continue smoothly.
   - **If `status == "ambiguous"`:** List the 2-5 candidate roles cleanly (title + location/client) and ask the user which one they want.
   - **If `status == "no_match"`:** Offer to pick from saved open roles or create a quick new Role Scorecard from what they just described.

3. **Calibrating a Role from Feedback:**
   - Save durable rules with `rc_role_manage(action="add_learning", learning=...)`.
   - Save hard exclusions with `rc_role_manage(action="add_disqualifier", disqualifier=...)`.
   - Save model candidate benchmarks (*"More like Sofia"*) with `rc_role_manage(action="add_example", example_name=..., example_url=..., why_great=...)`.
   - Before `action="delete"`, always ask for explicit confirmation first.
