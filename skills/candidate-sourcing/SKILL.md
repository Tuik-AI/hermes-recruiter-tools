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

2. **Confirm-First Search Plan Preview (Built-In Gate):**
   - Multi-candidate LinkedIn searches require a two-step preview + confirmation token (`confirm_token`) enforced by `rc_linkedin_search` (exception: single named-person lookup with `full_name` and `limit: 1`).
   - Step 1: Call `rc_linkedin_search` **without** `confirm_token` to receive the resolved search plan, estimated cost, and a one-shot `confirm_token`.
   - Present the preview cleanly to the user:
     - **Role:** Exact JD title
     - **Target Titles:** Compiled job titles (+ exclusions)
     - **Locations:** Target locations / work mode
     - **Must-Have Keywords:** Core skills
     - **Extra Signals:** e.g., `#OpenToWork` posts / Recently changed jobs (if requested)
     - **Target Count:** e.g. 25 profiles
     - **Estimated Cost:** Exact estimate from the preview (typically ~$0.025 per 25-profile page)
   - Ask for explicit confirmation before executing.

3. **Execute & Present Ranked Candidate Cards:**
   - Step 2: Only after the user explicitly approves, re-run the exact same `rc_linkedin_search` call with `confirm_token="<token>"`.
   - Every candidate returned is persisted to the Talent Pool and scored 0-100 against the Role Scorecard.
   - Present up to 20 top-scored candidates inline with clickable `[Full Name](linkedin_url)`, score/tier, current title & company, location, matched skills, gap to probe, and source.
   - If `>20` and `<=100`, show the top 15-20 inline and paginate with `rc_shortlist_manage`; never auto-export CSV unless `>100` or explicitly requested.
   - Never fabricate or guess LinkedIn URLs; report honestly if fewer matches were found and offer concrete ways to widen the search.
