# Recruiter Tools for Hermes Agent

End-to-end recruiting toolkit for [Hermes Agent](https://github.com/NousResearch/hermes-agent): multi-format Job Description and CV ingestion, a local SQLite talent pool, bidirectional candidate-to-job matching, Hiring Manager Brief exports (DOCX, PDF, CSV, Google Docs, Google Sheets), and optional Gmail/Outlook CV pulling, outreach, and LinkedIn sourcing/enrichment — with built-in confirm-first approval gates before sending emails or spending data credits.

## What's Included

- **11 recruiting tools (`recruiter_tools` toolset):**
  - `rc_role_manage` — Create, list, switch, auto-identify by natural language, and calibrate open Job Descriptions (learnings, disqualifiers, golden candidate examples).
  - `rc_ingest_document` — Ingest and auto-classify uploaded files (PDF, DOCX, DOC, RTF, ODT, TXT, MD, CSV, XLSX, scanned CV images, ZIP batches), Google Doc URLs, or pasted text, with automatic CV-to-Job matching.
  - `rc_match_candidates` — Bidirectional candidate-to-job matching: rank pooled candidates for a target role (`job_to_candidates`) or match CV(s) against all open roles (`cv_to_jobs`).
  - `rc_shortlist_manage` — Paginate, curate (`keep_indices` / `drop_indices`), search your local talent pool, and update candidate pipeline stages (`new`, `shortlisted`, `contacted`, `interviewing`, `rejected`, `hired`).
  - `rc_export_shortlist` — Export shortlists as Word `.docx` or `.pdf` Hiring Manager Briefs (pure Python, zero office suite required), CSV (auto-suggested when `>100` candidates or explicitly requested), Google Docs, or Google Sheets.
  - `rc_email_pull_cvs` — Pull and parse applicant CV attachments and inline applicant emails from connected Gmail or Microsoft Outlook via Composio, with processed-message deduplication and auto-matching.
  - `rc_email_outreach` — Draft (default) or send personalized outreach, screening invites, or follow-up emails via Gmail or Microsoft Outlook. Direct sending requires a built-in one-shot confirmation token.
  - `rc_linkedin_search` — Source LinkedIn profiles and optional `#OpenToWork` signals via `treg.to`, score against your role, and save to the local talent pool. Multi-candidate searches require a built-in one-shot confirmation token.
  - `rc_enrich_candidates` — Cache-first LinkedIn profile enrichment and work email/phone lookup & verification via `treg.to` (180-day email cache, 90-day phone cache, 365-day profile cache so repeat lookups cost `$0`). Paid lookups require a built-in one-shot confirmation token.
  - `rc_integrations_status` — Inspect connection health for Gmail, Microsoft Outlook, Google Sheets, Google Docs, and Google Drive.
  - `rc_connect_integration` — Generate a 1-click Composio OAuth sign-in link for Gmail, Microsoft Outlook, Google Sheets, Google Docs, or Google Drive.
- **5 bundled Hermes skills** (automatically registered as `recruiter-tools:<skill>`):
  - `role-intake`
  - `cv-screening`
  - `candidate-sourcing`
  - `contact-enrichment`
  - `shortlist-and-outreach`

## Installation

Install from the Hermes Plugin Catalog:

```bash
hermes plugins install recruiter-tools
```

Or install directly from GitHub:

```bash
hermes plugins install https://github.com/Tuik-AI/hermes-recruiter-tools
```

Requires Hermes Agent `>=0.23.0`. Only one extra Python dependency (`defusedxml>=0.7.1,<1.0`) is installed automatically by Hermes.

## Quickstart (Zero API Keys Required for Local Workflows)

You can start immediately with **zero external API keys**:

1. Paste or upload a Job Description (`PDF`, `DOCX`, `TXT`, `MD`, or `CSV`) and ask Hermes to save it as an open role.
2. Upload candidate CVs (single files, ZIP batches, or candidate CSV/XLSX spreadsheets) and ask Hermes to screen and rank them against your open roles.
3. Curate your shortlist, update pipeline stages, and export a formatted **Word `.docx`** or **PDF Hiring Manager Brief**.

## Optional API Keys & Configuration

All secrets are read strictly through Hermes's profile-scoped secret store (`agent.secret_scope.get_secret`) — set them in your active Hermes profile environment (`hermes config` / profile `.env`). This plugin never reads `.env` files directly.

| Environment Variable | Optional? | Purpose |
| --- | --- | --- |
| `OPENROUTER_API_KEY` | Optional | Enables LLM-assisted CV/JD extraction, AI rubric re-scoring, and Vision OCR for scanned PDFs/images. Without it, deterministic local parsing and matching still work offline. |
| `TREG_TOKEN` | Optional | Enables LinkedIn candidate sourcing (`rc_linkedin_search`) and profile/email/phone enrichment (`rc_enrich_candidates`) via [treg.to](https://treg.to). |
| `COMPOSIO_API_KEY` | Optional | Enables 1-click OAuth connections for Gmail, Microsoft Outlook, Google Docs, Google Sheets, and Google Drive via [Composio](https://composio.dev). |
| `RECRUITER_DAILY_CAP_USD` | Optional | Optional daily USD spend cap for `treg.to` calls (default: unlimited; set e.g. `5.00`). |
| `RECRUITER_MAX_CALL_COST_USD` | Optional | Per-call USD ceiling passed to `treg.to` (default: `1.00`, clamped `0.05`–`5.00`). |
| `RECRUITER_ALLOWED_UPLOAD_DIRS` | Optional | Path-separated list of extra local directories allowed for `rc_ingest_document(file_path=...)` (e.g. `~/Documents/CVs:~/Downloads`). |
| `RECRUITER_EXTRACT_MODEL` | Optional | OpenRouter model for structured CV/JD extraction (default: `deepseek/deepseek-v4.1-flash-1017`). |
| `RECRUITER_SCORER_MODEL` | Optional | OpenRouter model for candidate rubric scoring (default: `deepseek/deepseek-v4.1-flash-1017`). |
| `RECRUITER_VISION_MODEL` | Optional | OpenRouter vision model for scanned PDF/image OCR (default: `google/gemini-4-hydrogen`). |

## Built-In Confirm-First Safety Gates

To prevent accidental email sends or unexpected data-credit charges, three high-impact actions enforce a two-step preview + one-shot `confirm_token` handshake in code:

1. **Direct email sending (`rc_email_outreach(action="send")`)** — First call returns a full preview (`provider`, `to`, `subject`, `body`) and a 10-minute one-shot `confirm_token` bound by SHA-256 hash to those exact parameters. Only re-calling with the matching `confirm_token` sends the email (`action="draft"` and `action="list_drafts"` do not require confirmation).
2. **Multi-candidate LinkedIn searches (`rc_linkedin_search`)** — First call returns the compiled search plan, estimated cost, and a one-shot `confirm_token`. Single named-person lookups (`full_name` with `limit=1`) execute directly.
3. **Paid contact enrichment (`rc_enrich_candidates`)** — Local cache hits (`$0`) run immediately. If any candidate needs a paid `treg.to` lookup, the first call returns exact paid vs. cached counts, estimated cost, and a one-shot `confirm_token`.

Tokens are single-use (consumed atomically in SQLite) and rejected if any parameter changes between preview and execution.

## Security, Storage & External Service Disclosures

In accordance with Hermes Plugin Catalog guidelines:

- **Local storage:** Stores roles, parsed candidate profiles, match scorecards, active shortlists, identity cache, spend ledger, pending confirmation tokens, unpacked uploads, email CV inbox attachments, and generated DOCX/PDF/CSV exports exclusively inside Hermes's profile-scoped plugin data directory (`<hermes-home>/plugin-data/recruiter-tools/`).
- **File read boundaries:** `rc_ingest_document` restricts local file reads to the plugin data directory, the active Hermes profile's cache/upload folders (`cache`, `document_cache`, `image_cache`, `audio_cache`, `uploads`), and any directories explicitly opt-in via `RECRUITER_ALLOWED_UPLOAD_DIRS`. Relative traversal (`..`), `file://` URIs, `.ssh`, and sensitive config/database filenames (`.env`, `auth.json`, `config.yaml`, `state.db`, `recruiting.db`) are always rejected. ZIP archives enforce zip-slip path containment, a 30-file limit, and a 25 MB uncompressed cap.
- **External network calls (all optional and user-triggered):**
  - `https://openrouter.ai/api/v1` — only when `OPENROUTER_API_KEY` is configured and document extraction, OCR, or LLM scoring is invoked.
  - `https://treg.to/call/*` — only when `TREG_TOKEN` is configured and `rc_linkedin_search` or `rc_enrich_candidates` is invoked (after confirmation for paid runs).
  - `https://backend.composio.dev/api/v3` and `https://connect.composio.dev/mcp` — only when `COMPOSIO_API_KEY` is configured and email/Google Workspace tools are invoked.
  - Attachment downloads enforce HTTPS/HTTP SSRF blocking against loopback, RFC1918 private ranges, link-local metadata IPs (`169.254.169.254`), and `.local`/`.internal` hostnames.
- **Optional local system binaries:** When parsing PDFs, `rc_doc_parser` optionally invokes `pdftotext` (and `pdftoppm` when scanned-PDF Vision OCR is enabled with `OPENROUTER_API_KEY`) via `subprocess.run` without a shell (`shell=False`) and with strict timeouts. If those binaries are not installed, extraction falls back cleanly.
- **Untrusted document hardening:** Resume/JD/email text is stripped of zero-width stealth characters and common prompt-injection directives, CSV exports escape spreadsheet formula prefixes (`=`, `+`, `-`, `@`), and HTTP error outputs redact configured secrets and JWTs.
- **No telemetry, no background daemons, no self-updating code.**

## License

MIT — see [LICENSE](LICENSE).
