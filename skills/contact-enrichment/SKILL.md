---
name: contact-enrichment
description: Enrich candidate LinkedIn profiles and find/verify work emails and optional phone numbers (cache-first, confirm-first, honest verification reporting).
---

# Candidate Contact Enrichment & Verification

## When to Use
- The user asks to find emails, verify emails, enrich LinkedIn profiles, or find phone numbers for their active candidate shortlist or specific named candidates.

## Procedure
1. **Preview Paid Lookups & Cache Hits First (Built-In Human Approval Gate):**
   - `rc_enrich_candidates` checks the local SQLite identity cache first (`$0` for cached contacts, 180-day email TTL / 90-day phone TTL / 365-day profile TTL).
   - If all requested candidates are already cached or already have emails/phones, enrichment completes immediately at `$0`.
   - If any candidate requires a paid `treg.to` lookup, `rc_enrich_candidates` escalates to Hermes's independent human-approval prompt showing exact paid vs. cached counts, lookup scope (email and optional phone), and estimated USD cost before spending credits.

2. **Run Enrichment & Report Verification Honestly:**
   - Only after the user explicitly approves via the approval prompt do paid lookups execute.
   - Always separate counts clearly:
     - **Verified Deliverable** (safe to email)
     - **Risky / Catch-All** (domain accepts all mail; send cautiously)
     - **Not Found / Needs LinkedIn** (never invent an email address)
     - **Cache Hits** (`$0` repeat lookups)
   - Display updated candidate cards cleanly and offer to draft personalized outreach or export the enriched shortlist.
