---
name: shortlist-and-outreach
description: Curate candidate shortlists, track recruiting stages, export Hiring Manager Briefs (DOCX, PDF, Google Docs), sync to Google Sheets or CSV (>100 rule), and draft or confirm-send candidate outreach via Gmail/Outlook.
---

# Shortlist Curation, Hiring Manager Briefs & Candidate Outreach

## When to Use
- The user wants to paginate, prune (*"keep #1, #2, #4"* or *"drop #3"*), update candidate stages (`shortlisted`, `contacted`, `interviewing`, `rejected`, `hired`), or browse the Talent Pool.
- The user wants a **Hiring Manager Brief** (Word `.docx`, `.pdf`, or **Google Doc**), a **Google Sheet** tracker, or a **CSV** download.
- The user wants to draft or send personalized outreach, screening invites, or follow-up emails via **Gmail** or **Microsoft Outlook** (or write LinkedIn InMail copy).

## Procedure
1. **Shortlist Pagination, Curation & Pipeline Stages (`rc_shortlist_manage`):**
   - Paginate 21-100 candidates with `action="get"`, `offset`, `limit=20`.
   - Prune shortlists cleanly with `action="save_shortlist"` (`keep_indices` / `drop_indices`).
   - Update candidate stage with `action="set_stage"` (`stage`, `candidate_id`, `role_id`, `notes`).

2. **Exports & Hiring Manager Briefs (`rc_export_shortlist`):**
   - **Word DOCX (`format="docx"`) or PDF (`format="pdf"`):** Generate when requested; when `media_directive` is returned, emit `MEDIA:<path>` alone on its own line so gateways attach the file directly.
   - **CSV (`format="csv"`):** Strictly enforce the `>100` threshold. Auto-export when `total_rows > 100`; for `<=100`, only pass `explicit_request=true` when the user explicitly requests a CSV download.
   - **Google Sheets (`format="sheets"`) or Google Docs (`format="google_doc"`):** Show a clear preview (**Destination**, **Title**, **Candidate Count**) and ask for confirmation before writing to Google Workspace.

3. **Candidate Outreach & Screening Emails (`rc_email_outreach`):**
   - For **LinkedIn InMail / DM copy**: write concise, tailored copy directly in chat referencing the candidate's real background (no tool needed).
   - For **Gmail / Microsoft Outlook drafts (`action="draft"`)**: default to `draft` unless the user explicitly asks to send directly. Show the recipient, subject, and body clearly.
   - For **Direct Sending (`action="send"`)**: gated by Hermes's independent human-approval prompt bound to the exact **Provider**, **To**, **Subject**, and full **Body**.
     - Present the exact recipient, subject, and message to the user first; only call `rc_email_outreach(action="send", to=..., subject=..., body=...)` after the user asks to send, and let Hermes's native approval prompt collect independent user confirmation.
     - If the approval prompt is denied or blocked, do not retry or alter the message without asking the user.
   - If the email app isn't connected yet, call `rc_connect_integration` and share the 1-click sign-in link cleanly.
