---
name: candidate-sourcing
description: Source matching LinkedIn profiles and active #OpenToWork talent signals for a saved Job Description via treg.to with confirm-first spend previews.
---

# LinkedIn Candidate Sourcing

## When to Use
- The user asks to find candidates or LinkedIn profiles for a saved Job Description or ad-hoc role criteria.
- The user wants active `#OpenToWork`, recently-changed-jobs, or active-poster talent signals on LinkedIn.

## Procedure
1. **Resolve the Exact Job Description First:**
   - Call `rc_role_manage(action="identify", query=...)` (or `action="get"` for the active role).
   - If multiple open roles are ambiguous, ask the user to pick the exact role first before previewing a search plan.
   - If no role exists yet, gather role title, top 3-5 must-have skills, location/remote mode, and seniority (and offer to save it as an Open Role).

2. **Confirm-First Search Plan Preview (Built-In Human Approval Gate):**
   - Multi-candidate LinkedIn searches escalate to Hermes's independent human-approval prompt bound to the exact compiled search plan and estimated USD cost (exception: single named-person lookup with `full_name` and `limit: 1`).
   - Present the planned search parameters cleanly to the user before running:
     - **Role:** Exact JD title
     - **Target Titles:** Compiled job titles (+ exclusions)
     - **Locations:** Target locations / work mode
     - **Must-Have Keywords:** Core skills
     - **Extra Signals:** e.g., `#OpenToWork` posts / Recently changed jobs (if requested)
     - **Target Count:** e.g. 25 profiles
     - **Estimated Cost:** Typically ~$0.025 per 25-profile page
   - Wait for explicit confirmation before calling `rc_linkedin_search`; Hermes's approval prompt enforces independent human sign-off before any paid API request runs.

3. **Execute & Present Ranked Candidate Cards:**
   - Every candidate returned is persisted to the Talent Pool and scored 0-100 against the Role Scorecard.
   - Present up to 20 top-scored candidates inline with clickable `[Full Name](linkedin_url)`, score/tier, current title & company, location, matched skills, gap to probe, and source.
   - If `>20` and `<=100`, show the top 15-20 inline and paginate with `rc_shortlist_manage`; never auto-export CSV unless `>100` or explicitly requested.
   - Never fabricate or guess LinkedIn URLs; report honestly if fewer matches were found and offer concrete ways to widen the search.
