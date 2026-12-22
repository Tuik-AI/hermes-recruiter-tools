<h1 align="center">🤝 Recruiter Tools for Hermes Agent</h1>

<p align="center">
  <strong>Turn Hermes Agent into a full recruiting assistant that works right out of the box.</strong><br/>
  Read job descriptions and resumes, rank candidates both ways, export Word or PDF hiring briefs, pull inbox CVs, and source on LinkedIn with built-in approval checks.
</p>

<p align="center">
  <a href="#-what-it-does">What It Does</a> •
  <a href="#-quick-install">Install</a> •
  <a href="#-start-in-2-minutes-no-api-keys-needed">Start Free</a> •
  <a href="#-optional-accounts--settings">Optional Accounts</a> •
  <a href="#-privacy--safety-disclosures">Privacy &amp; Safety</a>
</p>

---

Screening resumes, juggling job descriptions, and putting together clean shortlists for hiring managers eats up hours every week.

We built **Recruiter Tools** at [tuik.ai](https://tuik.ai) to give [Hermes Agent](https://github.com/NousResearch/hermes-agent) everything needed for everyday recruiting in one clean plugin. Drop job descriptions and CVs into chat, rank candidates with honest gap notes, and export polished Word or PDF hiring briefs immediately with **zero extra API keys**. When you are ready, connect Gmail, Outlook, Google Drive, or LinkedIn sourcing with built-in approval checks before anything sends or spends credits.

---

## 🧭 Quick Navigation

| I want to... | Go here |
|---|---|
| See everything this plugin lets Hermes do | [What It Does](#-what-it-does) |
| Install it in Hermes Agent | [Quick Install](#-quick-install) |
| Try it right away with zero extra keys | [Start in 2 Minutes](#-start-in-2-minutes-no-api-keys-needed) |
| Connect Gmail, Outlook, Google Docs, or LinkedIn | [Optional Accounts & Settings](#-optional-accounts--settings) |
| Read the approval and privacy disclosures | [Privacy & Safety Disclosures](#-privacy--safety-disclosures) |

---

## ✨ What It Does

Once installed, Hermes gains 11 recruiting capabilities and 5 built-in recruiting guides so you can just chat naturally:

### 📋 Organize open roles in seconds
- Drop a job description in almost any format (PDF, Word `.docx`/`.doc`, text, spreadsheet, Google Doc link, or pasted text) and Hermes turns it into a clean role scorecard.
- Refer to roles naturally (*"the Lisbon Python role"*) and fine-tune what you care about over time (must-haves, dealbreakers, and examples of ideal hires).

### 📄 Read messy CVs and match in both directions
- Upload single resumes, ZIP folders of CVs, CSV/Excel candidate lists, or photos of printed resumes.
- Rank your saved talent pool for a specific opening, or drop a great CV and ask which of your open roles fits them best. Every match includes clear strengths, honest gaps, and tailored screening questions.

### 📑 Curate shortlists and export hiring manager briefs
- Keep track of candidate stages (`new`, `shortlisted`, `contacted`, `interviewing`, `rejected`, `hired`) inside your private local talent pool.
- Export clean **Word (`.docx`)** and **PDF Hiring Manager Briefs** (no Word or Office install needed), CSV spreadsheets (suggested automatically for lists over 100 people), or sync straight to Google Docs and Google Sheets.

### 📬 Pull inbox resumes and draft outreach (Optional)
- Connect **Gmail, Microsoft Outlook, Google Docs, Google Sheets, and Google Drive** with 1-click sign-in links.
- Pull incoming applicant CV attachments and emailed applications automatically without importing the same email twice.
- Draft personalized outreach, interview invites, or follow-ups in Gmail or Outlook. Sending an email directly always asks for your explicit approval first.

### 🔎 Source LinkedIn profiles and verify contact info (Optional)
- Turn your role scorecard into targeted LinkedIn searches (including optional `#OpenToWork` sweeps) and score matches automatically.
- Look up verified work emails and phone numbers, caching results locally (up to 180 days for emails, 90 days for phones, and 365 days for profiles) so repeat checks cost `$0`.

---

## 🚀 Quick Install

Install from the Hermes Plugin Catalog:

```bash
hermes plugins install recruiter-tools
```

Or install directly from GitHub:

```bash
hermes plugins install https://github.com/Tuik-AI/hermes-recruiter-tools
```

Requires Hermes Agent `>=0.23.0`. Installs cleanly with only one tiny XML helper (`defusedxml`).

---

## ⚡ Start in 2 Minutes (No API Keys Needed)

You can use local screening and shortlist exports immediately with **zero extra accounts**:

1. Paste or upload a job description (`PDF`, `DOCX`, `TXT`, `MD`, or `CSV`) and ask Hermes to save it as an open role.
2. Upload candidate resumes (single files, ZIP folders, or CSV/Excel lists) and ask Hermes to screen and rank them.
3. Review the shortlist, update candidate stages, and ask for a **Word (`.docx`)** or **PDF Hiring Manager Brief**.

---

## 🔑 Optional Accounts & Settings

Add any of these optional keys in your Hermes profile settings (`hermes config` or your profile's `.env`) whenever you want extra features:

| Setting | Optional? | What it adds |
|---|---|---|
| `OPENROUTER_API_KEY` | Optional | Smarter CV/JD extraction, AI candidate scoring, and reading photographed or scanned resumes via [OpenRouter](https://openrouter.ai/settings/keys). Without it, local parsing and matching still work offline. |
| `TREG_TOKEN` | Optional | LinkedIn candidate search and verified work email/phone lookups via [treg.to](https://go.treg.to/marco). |
| `COMPOSIO_API_KEY` | Optional | 1-click sign-in for Gmail, Microsoft Outlook, Google Docs, Google Sheets, and Google Drive via [Composio](https://app.composio.dev). |
| `RECRUITER_DAILY_CAP_USD` | Optional | Optional daily dollar cap on `treg.to` lookups (for example `5.00`). |
| `RECRUITER_MAX_CALL_COST_USD` | Optional | Per-search dollar limit passed to `treg.to` (default `1.00`, between `0.05` and `5.00`). |
| `RECRUITER_ALLOWED_UPLOAD_DIRS` | Optional | Extra local folders Hermes is allowed to read resumes from (for example `~/Documents/CVs:~/Downloads`). |
| `RECRUITER_EXTRACT_MODEL` | Optional | Custom OpenRouter model for reading CVs and job descriptions. |
| `RECRUITER_SCORER_MODEL` | Optional | Custom OpenRouter model for scoring candidates. |
| `RECRUITER_VISION_MODEL` | Optional | Custom OpenRouter model for reading scanned or photographed resumes. |

---

## 🛡️ Built-In Approval Checks

Three higher-impact actions always pause and ask you to approve the exact preview before anything happens:

1. **Sending emails directly:** Shows the exact provider, recipient, subject, and message body before sending. Changing even one character requires a fresh approval. (Creating drafts does not send anything.)
2. **Multi-candidate LinkedIn searches:** Shows the search filters and estimated dollar cost before running. (Looking up one specific named person runs right away.)
3. **Paid contact lookups:** Cached contacts (`$0`) return immediately. Whenever a lookup needs paid `treg.to` credits, Hermes shows how many contacts are cached vs paid along with the estimated cost first.

In unattended or background runs where you are not there to approve, these actions stay blocked automatically so nothing sends or spends credits behind your back.

---

## 🔒 Privacy & Safety Disclosures

In accordance with Hermes Plugin Catalog guidelines:

- **Where your data lives:** Roles, candidate profiles, match scores, shortlists, contact cache, spend records, uploaded resumes, email attachments, and exported DOCX/PDF/CSV files are saved strictly inside your active Hermes profile's plugin folder (`<hermes-home>/plugin-data/recruiter-tools/`).
- **File access limits:** Resume uploads only read from the plugin folder, your active Hermes profile's upload/cache folders, and any folders you explicitly list in `RECRUITER_ALLOWED_UPLOAD_DIRS`. Sensitive files (like `.env`, `auth.json`, `config.yaml`, `state.db`) and path tricks (`..`) are always blocked. ZIP uploads are capped at 30 files and 25 MB uncompressed.
- **External services (optional and only when you ask):**
  - `openrouter.ai`: only when `OPENROUTER_API_KEY` is set and you run AI extraction, scoring, or scanned resume reading.
  - `treg.to`: only when `TREG_TOKEN` is set and you run LinkedIn sourcing or contact enrichment (with approval for paid batches).
  - `composio.dev`: only when `COMPOSIO_API_KEY` is set and you connect or use Gmail, Outlook, or Google Workspace.
  - All web requests block internal/private network addresses and refuse redirecting credentials to a different website.
- **Local PDF helpers:** When reading PDFs, the plugin uses `pdftotext` (and `pdftoppm` for scanned PDFs when OpenRouter is enabled) directly if installed on your system, with strict timeouts, and falls back cleanly if they are not present.
- **Content protection:** Incoming resumes, job descriptions, and emails are cleaned of hidden prompt-override text, CSV exports neutralize spreadsheet formulas, and error messages hide configured keys.
- **No tracking, no background daemons, no self-updating.**

---

## 👋 Want a Ready-to-Run Telegram or Slack Bot?

If you want a dedicated 24/7 Recruiter Agent running in Telegram or Slack without wiring it up by hand, check out the free self-hosted template at [tuik.ai/agents/recruiter-agent](https://tuik.ai/agents/recruiter-agent).

## License

MIT. See [LICENSE](LICENSE).
