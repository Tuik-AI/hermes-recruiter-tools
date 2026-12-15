"""Hardened treg.to client for LinkedIn candidate profile sourcing, #OpenToWork sweeps, and contact enrichment."""
from __future__ import annotations

import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any
from urllib.parse import urlencode

from .rc_http_utils import (
    get_env_var,
    http_json_request,
    normalize_domain,
    sanitize_untrusted_text,
)
from .rc_match_engine import (
    compile_linkedin_search_from_role,
    compile_social_talent_queries_from_role,
    infer_country_from_linkedin_url,
    match_geo_against_role,
    prefilter_social_talent_posts,
    score_candidates_for_role,
)
from .rc_store import (
    TTL_EMAIL_SEC,
    TTL_PHONE_SEC,
    cache_get,
    cache_put,
    check_budget_allows,
    consume_hook_approval_nonce,
    filter_unseen_candidates,
    get_active_list_for_chat,
    get_role,
    make_identity_key,
    mark_candidates_seen,
    normalize_headcount_bands,
    normalize_titles,
    record_spend,
    save_active_list,
    save_role_match,
    upsert_candidate,
)

TREG_BASE_URL = "https://treg.to/call"
TREG_BILLING_URL = "https://treg.to/dashboard/billing"

_EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$")
_LI_URL_RE = re.compile(r"https?://(?:[a-z]+\.)?linkedin\.com/(?:in|company)/[^\s\"'<>?#]+", re.IGNORECASE)


def _first(item: dict[str, Any], *keys: str, default: Any = "") -> Any:
    for k in keys:
        v = item.get(k)
        if v not in (None, ""):
            return v
    return default


def _credits_exhausted() -> dict[str, Any]:
    return {
        "ok": False,
        "credits_exhausted": True,
        "provider": "treg.to",
        "billing_url": TREG_BILLING_URL,
        "message": f"Data credits on treg.to are exhausted. Top up at {TREG_BILLING_URL}",
    }


def _max_call_cost_usd() -> float:
    try:
        return max(0.05, min(5.0, float(get_env_var("RECRUITER_MAX_CALL_COST_USD", "1.00"))))
    except ValueError:
        return 1.00


def _build_treg_url_and_payload(endpoint: str, method: str, payload: dict[str, Any]) -> tuple[str, str, dict[str, Any] | None]:
    url = f"{TREG_BASE_URL}/{endpoint.strip('/')}"
    method_upper = (method or "POST").upper()
    if method_upper != "GET":
        return url, method_upper, payload
    if isinstance(payload, dict) and payload:
        clean_q = {k: v for k, v in payload.items() if v not in (None, "")}
        if clean_q:
            url = f"{url}{'&' if '?' in url else '?'}{urlencode(clean_q, doseq=True)}"
    return url, method_upper, None


def _extract_treg_cost_and_error(data: Any, headers: dict[str, Any] | None = None) -> tuple[float, dict[str, Any] | None]:
    actual_cost = 0.0
    if isinstance(headers, dict):
        lower_hdrs = {str(k).lower(): v for k, v in headers.items()}
        micro_raw = lower_hdrs.get("x-treg-cost-micro")
        if micro_raw not in (None, ""):
            try:
                actual_cost = round(float(micro_raw) / 1_000_000.0, 6)
            except (TypeError, ValueError):
                actual_cost = 0.0
        if actual_cost <= 0.0:
            usd_raw = lower_hdrs.get("x-treg-cost-usd") or lower_hdrs.get("x-treg-cost")
            if usd_raw not in (None, ""):
                try:
                    actual_cost = float(usd_raw)
                except (TypeError, ValueError):
                    actual_cost = 0.0
    if not isinstance(data, dict):
        return actual_cost, None
    treg_meta = data.get("_treg") if isinstance(data.get("_treg"), dict) else {}
    if actual_cost <= 0.0:
        try:
            actual_cost = float(treg_meta.get("cost_usd") or treg_meta.get("cost") or data.get("costUsd") or data.get("cost_usd") or 0.0)
        except (TypeError, ValueError):
            actual_cost = 0.0
    if data.get("ok") is False:
        msg = str(_first(data, "error", "message", default="Upstream error"))
        if any(w in msg.lower() for w in ("credit", "balance", "insufficient", "quota")):
            return actual_cost, _credits_exhausted()
    return actual_cost, None


def call_treg(
    endpoint: str,
    payload: dict[str, Any],
    *,
    method: str = "POST",
    extra_headers: dict[str, str] | None = None,
    estimated_usd: float = 0.03,
    timeout: int = 30,
    thread_key: str = "",
) -> dict[str, Any]:
    token = get_env_var("TREG_TOKEN")
    if not token:
        return {"ok": False, "error_code": "missing_treg_token", "message": "LinkedIn sourcing token is not configured yet."}
    ok_budget, budget_err = check_budget_allows(estimated_usd)
    if not ok_budget:
        return {"ok": False, "error_code": "daily_cap_reached", "message": budget_err}

    headers = {"X-Treg-Token": token, "X-Treg-Route-Max-Cost": f"{_max_call_cost_usd():.2f}"}
    if extra_headers:
        headers.update(extra_headers)

    url, method_upper, req_payload = _build_treg_url_and_payload(endpoint, method, payload)
    resp = http_json_request(url, method=method_upper, headers=headers, payload=req_payload, timeout=timeout)
    if not resp.get("ok"):
        if resp.get("credits_exhausted"):
            return _credits_exhausted()
        return {"ok": False, "endpoint": endpoint, "status": resp.get("status", 0), "error": resp.get("error", "Upstream request failed")}

    data = resp.get("data")
    resp_headers = resp.get("headers") if isinstance(resp.get("headers"), dict) else {}
    actual_cost, err_obj = _extract_treg_cost_and_error(data, resp_headers)
    if err_obj is not None:
        return err_obj

    record_spend(endpoint, estimated_usd=estimated_usd, actual_usd=actual_cost, thread_key=thread_key)
    lower_hdrs = {str(k).lower(): str(v) for k, v in resp_headers.items()}
    if lower_hdrs.get("x-treg-upstream-failed") in ("1", "true", "yes"):
        return {"ok": False, "endpoint": endpoint, "status": resp.get("status", 200), "actual_cost_usd": actual_cost, "error": "Upstream provider reported a failure on this lookup."}
    return {"ok": True, "endpoint": endpoint, "data": data, "actual_cost_usd": actual_cost}


_ROW_LIST_KEYS = ("items", "posts", "results", "records", "people", "profiles", "elements")


def _extract_dict_rows(obj: Any, keys: tuple[str, ...] = _ROW_LIST_KEYS) -> list[dict[str, Any]] | None:
    if isinstance(obj, list):
        return [x for x in obj if isinstance(x, dict)]
    if not isinstance(obj, dict):
        return None
    for key in keys:
        val = obj.get(key)
        if isinstance(val, list):
            return [x for x in val if isinstance(x, dict)]
    return None


def _unwrap_rows(data: Any) -> list[dict[str, Any]]:
    if isinstance(data, list):
        return [x for x in data if isinstance(x, dict)]
    if not isinstance(data, dict):
        return []
    out = data.get("output")
    if isinstance(out, dict):
        rows = _extract_dict_rows(out.get("data")) or _extract_dict_rows(out)
        if rows is not None:
            return rows
    elif isinstance(out, list):
        return [x for x in out if isinstance(x, dict)]
    direct = _extract_dict_rows(data, ("data", *_ROW_LIST_KEYS))
    if direct is not None:
        return direct
    for key in ("data", *_ROW_LIST_KEYS):
        val = data.get(key)
        if isinstance(val, dict):
            nested = _extract_dict_rows(val)
            if nested is not None:
                return nested
    return []


def _extract_linkedin_url(item: dict[str, Any]) -> str:
    for key in ("linkedin_url", "linkedinUrl", "linkedin", "profile_url", "profileUrl", "authorUrl", "url"):
        val = str(item.get(key) or "").strip()
        m = _LI_URL_RE.search(val)
        if m:
            return m.group(0).rstrip("/")
    return ""


def _extract_company_and_title(item: dict[str, Any]) -> tuple[str, str, str]:
    comp_obj = item.get("company") if isinstance(item.get("company"), dict) else {}
    cur_pos = item.get("currentPositions") or item.get("currentPosition") or []
    cur_pos = cur_pos if isinstance(cur_pos, list) else []
    pos0 = cur_pos[0] if cur_pos and isinstance(cur_pos[0], dict) else {}
    company_name = str(
        _first(item, "company_name", "companyName", "organization_name")
        or _first(comp_obj, "name", "companyName")
        or _first(pos0, "companyName", "company")
    ).strip()
    company_domain = normalize_domain(
        str(_first(item, "company_domain", "companyDomain", "domain", "website") or _first(comp_obj, "domain", "website"))
    )
    title = str(_first(item, "title", "job_title", "headline", "position") or _first(pos0, "title", "position")).strip()
    return company_name, company_domain, title


def _extract_location_text(item: dict[str, Any]) -> str:
    raw = _first(item, "location", "country", "city")
    if isinstance(raw, dict):
        parsed = raw.get("parsed") if isinstance(raw.get("parsed"), dict) else {}
        return str(
            raw.get("linkedinText") or raw.get("text") or parsed.get("text")
            or ", ".join(str(x) for x in (parsed.get("city"), parsed.get("state"), parsed.get("country")) if x)
            or ""
        ).strip()
    return str(raw or "").strip()


def _normalize_candidate_profile(item: dict[str, Any]) -> dict[str, Any]:
    first = str(_first(item, "first_name", "firstName")).strip()
    last = str(_first(item, "last_name", "lastName")).strip()
    full_name = str(_first(item, "full_name", "fullName", "name")).strip() or f"{first} {last}".strip()
    company_name, company_domain, title = _extract_company_and_title(item)
    location = _extract_location_text(item)
    li_url = _extract_linkedin_url(item)
    email = str(_first(item, "email", "work_email", "workEmail")).strip()
    if email and not _EMAIL_RE.match(email):
        email = ""
    phone = str(_first(item, "phone", "phone_number", "mobile_phone")).strip()
    skills_raw = item.get("skills")
    skills: list[str] = []
    if isinstance(skills_raw, list):
        for s in skills_raw[:25]:
            val = s.get("name") if isinstance(s, dict) else s
            if val:
                skills.append(sanitize_untrusted_text(str(val), 60))
    name_parts = full_name.split()
    return {
        "full_name": sanitize_untrusted_text(full_name, 100),
        "first_name": sanitize_untrusted_text(first or (name_parts[0] if name_parts else ""), 50),
        "last_name": sanitize_untrusted_text(last or (" ".join(name_parts[1:]) if len(name_parts) > 1 else ""), 60),
        "current_title": sanitize_untrusted_text(title, 130),
        "current_company": sanitize_untrusted_text(company_name, 110),
        "company_domain": company_domain,
        "location": sanitize_untrusted_text(location, 100),
        "detected_geo": sanitize_untrusted_text(location or infer_country_from_linkedin_url(li_url), 80),
        "linkedin_url": li_url,
        "email": email,
        "email_status": str(_first(item, "email_status", "verification_status", default=("unverified" if email else ""))),
        "phone": phone,
        "skills": skills,
        "summary": sanitize_untrusted_text(str(_first(item, "summary", "about", "bio", "headline")), 360),
        "source": "linkedin",
    }


_HARVEST_HEADCOUNT_CODES: dict[str, str] = {
    "self-employed": "A", "1": "A", "a": "A",
    "1-10": "B", "2-10": "B", "b": "B",
    "11-50": "C", "c": "C",
    "51-200": "D", "d": "D",
    "201-500": "E", "e": "E",
    "501-1000": "F", "f": "F",
    "1001-5000": "G", "g": "G",
    "5001-10000": "H", "h": "H",
    "10001+": "I", "10000+": "I", "i": "I",
}
_NON_GEO_LOCATIONS = frozenset({"remote", "worldwide", "anywhere", "global", "hybrid", "onsite", "on-site"})


def _clean_geo_locations(locs: list[str]) -> list[str]:
    geos = [loc.strip() for loc in locs if loc and loc.strip().lower() not in _NON_GEO_LOCATIONS]
    return geos


def _map_harvest_headcount(bands: list[str]) -> list[str]:
    codes: list[str] = []
    for b in bands:
        code = _HARVEST_HEADCOUNT_CODES.get(str(b or "").strip().lower())
        if code and code not in codes:
            codes.append(code)
    return codes


def _csv_join_nonempty(items: list[str], *, limit: int = 12, digits_only: bool = False) -> str:
    cleaned = [str(x).strip() for x in items if str(x).strip() and (not digits_only or str(x).strip().isdigit())]
    return ",".join(cleaned[:limit])


def _format_harvest_search_query(eff_kw: str, dom: str, company_name: str, *, has_titles: bool) -> str:
    kw_clean = " ".join(p for p in (eff_kw, dom or company_name) if p).strip()
    if not kw_clean:
        return ""
    kw_tokens = [k.strip() for k in re.split(r"[,;/]+", kw_clean) if k.strip()]
    if has_titles and len(kw_tokens) > 2:
        return " ".join(kw_tokens[:2])[:80]
    return kw_clean[:100]


_RC_LINKEDIN_INDUSTRY_IDS: dict[str, str] = {
    "real estate": "44", "commercial real estate": "128", "construction": "48", "architecture": "50",
    "software": "4", "software development": "4", "saas": "4", "computer software": "4",
    "information technology": "96", "it services": "96", "internet": "6", "marketing": "80",
    "advertising": "80", "financial services": "43", "fintech": "43", "banking": "41",
    "insurance": "42", "legal": "10", "accounting": "47", "consulting": "11",
    "staffing": "104", "recruiting": "104", "healthcare": "14", "hospitality": "31",
    "retail": "27", "e-commerce": "27", "ecommerce": "27", "logistics": "116",
    "manufacturing": "112", "education": "69", "telecommunications": "8", "media": "126",
}


def _resolve_rc_industry_ids(items: list[str] | None, *, limit: int = 12) -> str:
    out: list[str] = []
    for raw in items or []:
        s = str(raw or "").strip()
        if not s:
            continue
        if s.isdigit():
            if s not in out:
                out.append(s)
            continue
        low = s.lower()
        mapped = _RC_LINKEDIN_INDUSTRY_IDS.get(low) or next((v for k, v in _RC_LINKEDIN_INDUSTRY_IDS.items() if k in low), "")
        if mapped and mapped not in out:
            out.append(mapped)
        if len(out) >= limit:
            break
    return ",".join(out)


def _build_harvest_search_payload(
    *,
    lim: int,
    eff_titles: list[str],
    eff_excl: list[str],
    eff_locs: list[str],
    eff_hc: list[str],
    eff_ind: list[str],
    eff_kw: str,
    dom: str,
    company_name: str,
    posted_on_linkedin: bool,
    recently_changed_jobs: bool,
    page: int = 1,
) -> dict[str, Any]:
    """Build strict GET query parameters for harvestapi.linkedin.leads.search (comma-separated strings, no limit/industries)."""
    _ = lim
    optional_pairs = (
        ("currentJobTitles", _csv_join_nonempty(eff_titles)),
        ("excludeCurrentJobTitles", _csv_join_nonempty(eff_excl)),
        ("locations", ",".join(_clean_geo_locations(eff_locs)[:12])),
        ("companyHeadcount", ",".join(_map_harvest_headcount(eff_hc))),
        ("industryIds", _resolve_rc_industry_ids(eff_ind)),
        ("search", _format_harvest_search_query(eff_kw, dom, company_name, has_titles=bool(eff_titles))),
        ("postedOnLinkedin", "true" if posted_on_linkedin else ""),
        ("recentlyChangedJobs", "true" if recently_changed_jobs else ""),
    )
    params: dict[str, Any] = {"page": max(1, min(100, int(page or 1)))}
    for k, v in optional_pairs:
        if v:
            params[k] = v
    return params


def _build_people_search_payload(
    *,
    lim: int,
    full_name: str,
    eff_titles: list[str],
    dom: str,
    eff_locs: list[str],
    eff_kw: str,
    company_name: str,
) -> dict[str, Any]:
    payload: dict[str, Any] = {"limit": lim}
    if full_name:
        payload["full_name"] = full_name
    if eff_titles:
        payload["title"] = eff_titles[0] if len(eff_titles) == 1 else eff_titles[:8]
    if dom:
        payload["company_domain"] = dom
    geos = _clean_geo_locations(eff_locs)
    if geos:
        payload["location"] = geos[0] if len(geos) == 1 else ", ".join(geos[:5])
    kw_list = [k.strip() for k in re.split(r"[,;]+", eff_kw or "") if k.strip()][:8]
    if kw_list:
        payload["keywords"] = kw_list
    q_parts = [p for p in (", ".join(eff_titles[:4]) if eff_titles else "", eff_kw, company_name) if p]
    if q_parts and not full_name:
        payload["q"] = " ".join(q_parts)[:240]
    return payload


def _normalize_social_post_candidate(row: dict[str, Any]) -> dict[str, Any]:
    author_obj = row.get("author") if isinstance(row.get("author"), dict) else {}
    li_u = _extract_linkedin_url(author_obj) or _extract_linkedin_url(row)
    text_val = str(_first(row, "text", "content", "commentary"))
    return {
        "full_name": sanitize_untrusted_text(str(_first(row, "authorName") or _first(author_obj, "name", "fullName")), 100),
        "current_title": sanitize_untrusted_text(str(_first(row, "authorHeadline", "headline") or _first(author_obj, "headline", "occupation")), 130),
        "location": sanitize_untrusted_text(str(_first(row, "authorLocation", "location") or _first(author_obj, "location")), 80),
        "linkedin_url": li_u,
        "is_company_page": "/company/" in li_u.lower() or "/showcase/" in li_u.lower(),
        "post_url": str(_first(row, "url", "postUrl", "shareUrl"))[:300],
        "post_text": sanitize_untrusted_text(text_val, 600),
        "summary": sanitize_untrusted_text(text_val, 320),
        "source": "linkedin_opentowork",
    }


def _fetch_open_to_work_candidates(
    role: dict[str, Any],
    time_window: str,
    thread_key: str,
    candidates: list[dict[str, Any]],
) -> tuple[int, float]:
    li_date_map = {"24h": "last-day", "7d": "last-week", "30d": "last-month"}
    social_posts: list[dict[str, Any]] = []
    extra_cost = 0.0
    for sq in compile_social_talent_queries_from_role(role, max_queries=2):
        sp_payload: dict[str, Any] = {"query": sq}
        if time_window in li_date_map:
            sp_payload["datePosted"] = li_date_map[time_window]
        sres = call_treg(
            "anyapi.linkedin.search.posts",
            sp_payload,
            method="POST",
            extra_headers={"X-Treg-Route-Max-Cost": "0.03"},
            estimated_usd=0.005,
            thread_key=thread_key,
        )
        if sres.get("ok"):
            extra_cost += float(sres.get("actual_cost_usd") or 0.0)
            social_posts.extend(_normalize_social_post_candidate(row) for row in _unwrap_rows(sres.get("data")))
    kept_posts, _ = prefilter_social_talent_posts(social_posts)
    seen_li = {c.get("linkedin_url", "").lower() for c in candidates if c.get("linkedin_url")}
    added = 0
    for kp in kept_posts:
        li_low = kp.get("linkedin_url", "").lower()
        if li_low not in seen_li and (kp.get("full_name") or kp.get("linkedin_url")):
            candidates.append(kp)
            if li_low:
                seen_li.add(li_low)
            added += 1
    return added, extra_cost


def _persist_and_score_candidates(
    candidates: list[dict[str, Any]],
    *,
    role: dict[str, Any] | None,
    eff_kw: str,
    score_against_role: bool,
    min_score: int,
    mark_seen: bool,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    source_ref = f"LinkedIn search ({role['title'] if role else eff_kw or 'custom'})"
    persisted: list[dict[str, Any]] = []
    for c in candidates:
        saved = upsert_candidate({**c, "source_ref": source_ref})
        if c.get("post_url"):
            saved["post_url"] = c["post_url"]
        if c.get("post_text"):
            saved["post_text"] = c["post_text"]
        persisted.append(saved)

    score_meta: dict[str, Any] = {"scored": False}
    final_rows = persisted
    if score_against_role and role and persisted:
        final_rows, score_meta = score_candidates_for_role(persisted, role, min_score=min_score)
        for row in final_rows:
            if row.get("candidate_id"):
                save_role_match(role["role_id"], row["candidate_id"], row)
    if mark_seen and persisted:
        mark_candidates_seen(persisted, role_id=(role["role_id"] if role else ""))
    return final_rows, score_meta


def _resolve_search_filters(
    role: dict[str, Any] | None,
    *,
    titles: list[str] | None,
    exclude_titles: list[str] | None,
    locations: list[str] | None,
    keywords: str,
    industries: list[str] | None,
    headcount_bands: list[str] | None,
    company_domain: str,
    limit: int,
) -> dict[str, Any]:
    compiled = compile_linkedin_search_from_role(role) if role else {}
    return {
        "titles": normalize_titles(titles if titles is not None else compiled.get("titles")),
        "excl": list(exclude_titles if exclude_titles is not None else compiled.get("exclude_titles") or []),
        "locs": list(locations if locations is not None else compiled.get("locations") or []),
        "kw": keywords or str(compiled.get("keywords") or ""),
        "ind": list(industries if industries is not None else compiled.get("industries") or []),
        "hc": normalize_headcount_bands(headcount_bands if headcount_bands is not None else compiled.get("headcount_bands")),
        "dom": normalize_domain(company_domain),
        "lim": max(1, min(100, int(limit or 25))),
    }


def _execute_primary_linkedin_search(
    f: dict[str, Any],
    *,
    company_name: str,
    full_name: str,
    posted_on_linkedin: bool,
    recently_changed_jobs: bool,
    thread_key: str,
) -> tuple[str, float, dict[str, Any]]:
    use_harvest = bool(
        not full_name and (
            posted_on_linkedin or recently_changed_jobs or f["excl"] or f["hc"]
            or len(_clean_geo_locations(f["locs"])) > 1 or len(f["titles"]) > 1
        )
    )
    if use_harvest:
        active_payload = _build_harvest_search_payload(
            lim=f["lim"], eff_titles=f["titles"], eff_excl=f["excl"], eff_locs=f["locs"],
            eff_hc=f["hc"], eff_ind=f["ind"], eff_kw=f["kw"], dom=f["dom"], company_name=company_name,
            posted_on_linkedin=posted_on_linkedin, recently_changed_jobs=recently_changed_jobs, page=1,
        )
        ep = "harvestapi.linkedin.leads.search"
        res = call_treg(ep, active_payload, method="GET", estimated_usd=0.025, thread_key=thread_key)
        if res.get("credits_exhausted"):
            return ep, 0.025, res
        total_est = 0.025
        total_actual = float(res.get("actual_cost_usd") or 0.0) if res.get("ok") else 0.0
        rows = _unwrap_rows(res.get("data")) if res.get("ok") else []
        # If HarvestAPI with fuzzy `search` returned 0 rows, retry once with titles + locations only (without over-constrained search)
        if res.get("ok") and not rows and active_payload.get("search") and active_payload.get("currentJobTitles"):
            active_payload = {k: v for k, v in active_payload.items() if k != "search"}
            res2 = call_treg(ep, active_payload, method="GET", estimated_usd=0.025, thread_key=thread_key)
            if res2.get("credits_exhausted"):
                return ep, round(total_est + 0.025, 4), res2
            total_est += 0.025
            if res2.get("ok"):
                total_actual += float(res2.get("actual_cost_usd") or 0.0)
                res = res2
                rows = _unwrap_rows(res2.get("data"))
        if res.get("ok") and rows:
            all_rows: list[dict[str, Any]] = []
            seen_keys: set[str] = set()
            for r in rows:
                k = (_extract_linkedin_url(r) or str(_first(r, "publicIdentifier", "id", "fullName", "full_name"))).strip().lower()
                if k and k in seen_keys:
                    continue
                if k:
                    seen_keys.add(k)
                all_rows.append(r)
            max_pages = min(4, max(1, (f["lim"] + 24) // 25))
            page = 1
            last_count = len(rows)
            while len(all_rows) < f["lim"] and page < max_pages and last_count >= 15:
                page += 1
                nxt = call_treg(ep, {**active_payload, "page": page}, method="GET", estimated_usd=0.025, thread_key=thread_key)
                if nxt.get("credits_exhausted") or not nxt.get("ok"):
                    break
                total_est += 0.025
                total_actual += float(nxt.get("actual_cost_usd") or 0.0)
                page_rows = _unwrap_rows(nxt.get("data"))
                last_count = len(page_rows)
                if not page_rows:
                    break
                added = 0
                for r in page_rows:
                    k = (_extract_linkedin_url(r) or str(_first(r, "publicIdentifier", "id", "fullName", "full_name"))).strip().lower()
                    if k and k in seen_keys:
                        continue
                    if k:
                        seen_keys.add(k)
                    all_rows.append(r)
                    added += 1
                if added == 0:
                    break
            return ep, round(total_est, 3), {"ok": True, "endpoint": ep, "data": {"items": all_rows}, "actual_cost_usd": round(total_actual, 6)}
        # Fallback cleanly to routed treg.people.search (27 providers) if HarvestAPI errored or returned 0 rows
    payload = _build_people_search_payload(
        lim=f["lim"], full_name=full_name, eff_titles=f["titles"], dom=f["dom"],
        eff_locs=f["locs"], eff_kw=f["kw"], company_name=company_name,
    )
    est = round(0.01 + 0.0008 * f["lim"], 4)
    ep = "treg.people.search"
    res = call_treg(
        ep, payload, method="POST",
        extra_headers={"X-Treg-Route-Strict-Filters": "1"},
        estimated_usd=est, thread_key=thread_key,
    )
    return ep, est, res


def _linkedin_search_confirm_payload(
    f: dict[str, Any],
    *,
    role: dict[str, Any] | None,
    company_name: str,
    posted_on_linkedin: bool,
    recently_changed_jobs: bool,
    include_open_to_work_posts: bool,
    time_window: str,
    full_name: str,
) -> tuple[dict[str, Any], dict[str, Any]]:
    pages = min(4, max(1, (f["lim"] + 24) // 25))
    est_usd = round(0.025 * pages + (0.01 if include_open_to_work_posts else 0.0), 4)
    canonical = {
        "role_id": role["role_id"] if role else "",
        "titles": f["titles"],
        "exclude_titles": f["excl"],
        "locations": f["locs"],
        "keywords": f["kw"],
        "industries": f["ind"],
        "headcount_bands": f["hc"],
        "company_name": company_name.strip(),
        "company_domain": f["dom"],
        "posted_on_linkedin": bool(posted_on_linkedin),
        "recently_changed_jobs": bool(recently_changed_jobs),
        "include_open_to_work_posts": bool(include_open_to_work_posts),
        "time_window": str(time_window or "7d"),
        "full_name": full_name.strip(),
        "limit": f["lim"],
    }
    signals: list[str] = []
    if posted_on_linkedin:
        signals.append("Active LinkedIn posters")
    if recently_changed_jobs:
        signals.append("Recently changed jobs")
    if include_open_to_work_posts:
        signals.append(f"#OpenToWork posts ({time_window})")
    preview = {
        "action": "linkedin_search",
        "role_title": role["title"] if role else "Custom search",
        "target_titles": f["titles"],
        "exclude_titles": f["excl"],
        "locations": f["locs"],
        "keywords": f["kw"],
        "extra_signals": signals,
        "target_count": f["lim"],
        "estimated_cost_usd": est_usd,
    }
    return canonical, preview


def plan_linkedin_search(
    *,
    role_id: str = "",
    titles: list[str] | None = None,
    exclude_titles: list[str] | None = None,
    locations: list[str] | None = None,
    keywords: str = "",
    industries: list[str] | None = None,
    headcount_bands: list[str] | None = None,
    company_name: str = "",
    company_domain: str = "",
    posted_on_linkedin: bool = False,
    recently_changed_jobs: bool = False,
    include_open_to_work_posts: bool = False,
    time_window: str = "7d",
    full_name: str = "",
    limit: int = 25,
) -> tuple[dict[str, Any], dict[str, Any], str] | None:
    """Return (canonical, preview, summary) if a LinkedIn search requires human approval, else None."""
    role = get_role(role_id, include_raw_jd=False)
    f = _resolve_search_filters(
        role, titles=titles, exclude_titles=exclude_titles, locations=locations,
        keywords=keywords, industries=industries, headcount_bands=headcount_bands,
        company_domain=company_domain, limit=limit,
    )
    if bool(full_name.strip()) and f["lim"] <= 1 and not include_open_to_work_posts:
        return None
    canonical, preview = _linkedin_search_confirm_payload(
        f,
        role=role,
        company_name=company_name,
        posted_on_linkedin=posted_on_linkedin,
        recently_changed_jobs=recently_changed_jobs,
        include_open_to_work_posts=include_open_to_work_posts,
        time_window=time_window,
        full_name=full_name,
    )
    summary = (
        f"Run paid LinkedIn candidate search (target {preview['target_count']} profiles, "
        f"est. ${preview['estimated_cost_usd']:.4f} USD)\n"
        f"Titles: {', '.join(preview.get('target_titles') or []) or 'any'}\n"
        f"Locations: {', '.join(preview.get('locations') or []) or 'any'}"
    )
    return canonical, preview, summary


def linkedin_candidate_search(
    *,
    role_id: str = "",
    titles: list[str] | None = None,
    exclude_titles: list[str] | None = None,
    locations: list[str] | None = None,
    keywords: str = "",
    industries: list[str] | None = None,
    headcount_bands: list[str] | None = None,
    company_name: str = "",
    company_domain: str = "",
    posted_on_linkedin: bool = False,
    recently_changed_jobs: bool = False,
    include_open_to_work_posts: bool = False,
    time_window: str = "7d",
    full_name: str = "",
    score_against_role: bool = True,
    min_score: int = 45,
    dedupe_seen: bool = False,
    mark_seen: bool = False,
    append: bool = False,
    limit: int = 25,
    thread_key: str = "default",
    _approval_nonce: str = "",
) -> dict[str, Any]:
    """Search LinkedIn profiles (and optional #OpenToWork posts) for candidates, score against role, and save to Talent Pool."""
    role = get_role(role_id, include_raw_jd=False)
    f = _resolve_search_filters(
        role, titles=titles, exclude_titles=exclude_titles, locations=locations,
        keywords=keywords, industries=industries, headcount_bands=headcount_bands,
        company_domain=company_domain, limit=limit,
    )
    is_single_named_lookup = bool(full_name.strip()) and f["lim"] <= 1 and not include_open_to_work_posts
    if not is_single_named_lookup:
        canonical, preview = _linkedin_search_confirm_payload(
            f,
            role=role,
            company_name=company_name,
            posted_on_linkedin=posted_on_linkedin,
            recently_changed_jobs=recently_changed_jobs,
            include_open_to_work_posts=include_open_to_work_posts,
            time_window=time_window,
            full_name=full_name,
        )
        ok, err = consume_hook_approval_nonce(_approval_nonce, "linkedin_search", canonical)
        if not ok:
            return {
                "ok": False,
                "approval_required": True,
                "action_type": "linkedin_search",
                "preview": preview,
                "error": err,
            }
    source_ep, est, res = _execute_primary_linkedin_search(
        f, company_name=company_name, full_name=full_name,
        posted_on_linkedin=posted_on_linkedin, recently_changed_jobs=recently_changed_jobs, thread_key=thread_key,
    )
    if not res.get("ok"):
        return res

    candidates = [
        c for c in (_normalize_candidate_profile(r) for r in _unwrap_rows(res.get("data"))[: f["lim"]])
        if (c.get("full_name") or c.get("linkedin_url")) and "/company/" not in (c.get("linkedin_url") or "").lower()
    ]
    total_actual_cost = float(res.get("actual_cost_usd") or 0.0)
    social_added = 0
    if include_open_to_work_posts and role:
        social_added, extra_cost = _fetch_open_to_work_candidates(role, time_window, thread_key, candidates)
        total_actual_cost += extra_cost

    role_key = role["role_id"] if role else ""
    role_title = role["title"] if role else ""
    dropped_seen = 0
    if dedupe_seen and candidates:
        candidates, dropped_seen = filter_unseen_candidates(candidates, role_id=role_key)

    final_rows, score_meta = _persist_and_score_candidates(
        candidates, role=role, eff_kw=f["kw"], score_against_role=score_against_role, min_score=min_score, mark_seen=mark_seen,
    )
    saved_total = len(final_rows)
    if final_rows:
        smeta = save_active_list(
            thread_key=thread_key,
            list_name=f"{role_title or 'LinkedIn Candidates'} ({len(final_rows)})",
            list_kind="candidates",
            rows=final_rows,
            role_id=role_key,
            source_query=", ".join(f["titles"][:3]) or f["kw"] or full_name,
            append=append,
        )
        saved_total = int(smeta.get("count") or len(final_rows))

    return {
        "ok": True,
        "source": source_ep,
        "role_id": role_key,
        "role_title": role_title,
        "raw_fetched": len(candidates) + dropped_seen,
        "dropped_seen": dropped_seen,
        "open_to_work_added": social_added,
        "scoring": score_meta,
        "count": len(final_rows),
        "total_saved_in_list": saved_total,
        "has_more_pages": saved_total > 20,
        "csv_recommended": saved_total > 100,
        "estimated_cost_usd": est,
        "actual_cost_usd": round(total_actual_cost, 5),
        "candidates": final_rows[:25],
        "note": (
            "Saved to Talent Pool and active shortlist. Present up to 20 candidates inline with clickable "
            "[Name](linkedin_url), score, matched must-haves, and gap to probe. Never export CSV unless >100 or explicitly requested."
        ),
    }


def _classify_email_status(raw_status: str, is_valid: Any, is_catch_all: Any) -> str:
    s = (raw_status or "").strip().lower()
    if is_catch_all is True or "catch" in s or "risky" in s or "accept_all" in s:
        return "catch_all"
    if is_valid is True or s in {"valid", "deliverable", "ok", "verified"}:
        return "deliverable"
    if is_valid is False or s in {"invalid", "undeliverable", "bounce", "bounced"}:
        return "invalid"
    return "unverified"


_ENRICH_STAT_KEYS = (
    "total", "cache_hits", "deliverable", "catch_all", "invalid", "not_found",
    "skipped_company_pages", "skipped_missing_identifiers", "skipped_timeout", "phones_found",
)


def _remaining_timeout(deadline: float, cap: int = 12) -> int:
    return max(3, min(cap, int(deadline - time.monotonic())))


def _resolve_enrichment_rows(
    candidates: list[dict[str, Any]] | None,
    use_active_list: bool,
    limit: int,
    thread_key: str,
) -> tuple[list[dict[str, Any]], str]:
    if candidates:
        return [dict(c) for c in candidates][:limit], ""
    if use_active_list:
        active = get_active_list_for_chat(thread_key)
        if active and active.get("rows"):
            return [dict(r) for r in active["rows"]][:limit], str(active.get("role_id") or "")
    return [], ""


def _try_cached_candidate(
    c: dict[str, Any],
    ckey: str,
    find_email: bool,
    find_phone: bool,
    delta: dict[str, int],
) -> tuple[dict[str, Any], dict[str, int]] | None:
    cached = cache_get(ckey)
    if not cached:
        return None
    merged = {**c, **cached}
    if (find_email and not merged.get("email")) or (find_phone and not merged.get("phone")):
        return None
    delta["cache_hits"] += 1
    st = merged.get("email_status") or "unverified"
    if st in delta:
        delta[st] += 1
    if merged.get("phone"):
        delta["phones_found"] += 1
    return merged, delta


def _enrich_cand_profile(
    c: dict[str, Any],
    li: str,
    dom: str,
    deadline: float,
    credits_stop: threading.Event,
    thread_key: str,
) -> tuple[str, dict[str, Any] | None]:
    if not (li and (not dom or not c.get("location") or not c.get("current_title")) and time.monotonic() < deadline):
        return dom, None
    pr = call_treg(
        "treg.people.enrich", {"linkedin_url": li}, method="POST",
        estimated_usd=0.002, timeout=_remaining_timeout(deadline, 12), thread_key=thread_key,
    )
    if pr.get("credits_exhausted"):
        credits_stop.set()
        return dom, pr
    if pr.get("ok"):
        inner = pr.get("data") or {}
        if isinstance(inner, dict) and isinstance(inner.get("output"), dict):
            inner = inner["output"]
        if isinstance(inner, dict):
            for k, v in _normalize_candidate_profile(inner).items():
                if v and not c.get(k):
                    c[k] = v
            dom = c.get("company_domain") or dom
    return dom, None


def _record_email_find_result(er: dict[str, Any], c: dict[str, Any], delta: dict[str, int]) -> None:
    if er.get("ok"):
        edata = er.get("data") or {}
        out = edata.get("output") if isinstance(edata, dict) and isinstance(edata.get("output"), dict) else edata
        found = str(_first(out, "email", "work_email") if isinstance(out, dict) else "").strip()
        if found and _EMAIL_RE.match(found):
            c["email"] = found
            st = _classify_email_status(
                str(_first(out, "status", "verification_status", "result")),
                out.get("valid"),
                out.get("catch_all") or out.get("is_catch_all"),
            )
            c["email_status"] = st
            delta[st if st in delta else "not_found"] += 1
            return
    c["email_status"] = "not_found"
    delta["not_found"] += 1


def _enrich_cand_email(
    c: dict[str, Any],
    *,
    first: str,
    last: str,
    full_name: str,
    dom: str,
    li: str,
    find_email: bool,
    verify_email: bool,
    deadline: float,
    credits_stop: threading.Event,
    thread_key: str,
    delta: dict[str, int],
) -> dict[str, Any] | None:
    can_lookup = find_email and not c.get("email") and (dom or li) and (full_name or (first and last)) and time.monotonic() < deadline
    if not can_lookup:
        if c.get("email"):
            st = c.get("email_status") or "unverified"
            if st in delta:
                delta[st] += 1
        return None
    ep = {k: v for k, v in (("first_name", first), ("last_name", last), ("full_name", full_name), ("domain", dom), ("linkedin_url", li)) if v}
    hdrs = {"X-Treg-Route-Domain-Match": "strict", **({"X-Treg-Route-Verify": "true"} if verify_email else {})}
    er = call_treg(
        "treg.people.email.find", ep, method="POST", extra_headers=hdrs,
        estimated_usd=0.008, timeout=_remaining_timeout(deadline, 12), thread_key=thread_key,
    )
    if er.get("credits_exhausted"):
        credits_stop.set()
        return er
    _record_email_find_result(er, c, delta)
    return None


def _enrich_cand_phone(
    c: dict[str, Any],
    *,
    full_name: str,
    dom: str,
    li: str,
    find_phone: bool,
    deadline: float,
    credits_stop: threading.Event,
    thread_key: str,
    delta: dict[str, int],
) -> dict[str, Any] | None:
    if not (find_phone and not c.get("phone") and (li or (full_name and dom)) and time.monotonic() < deadline):
        return None
    pp = {k: v for k, v in (("linkedin_url", li), ("full_name", full_name), ("domain", dom)) if v}
    phr = call_treg(
        "treg.people.phone.find", pp, method="POST",
        extra_headers={"X-Treg-Route-Verify": "true"},
        estimated_usd=0.03, timeout=_remaining_timeout(deadline, 12), thread_key=thread_key,
    )
    if phr.get("credits_exhausted"):
        credits_stop.set()
        return phr
    if phr.get("ok"):
        pdata = phr.get("data") or {}
        out = pdata.get("output") if isinstance(pdata, dict) and isinstance(pdata.get("output"), dict) else pdata
        ph = str(_first(out, "phone", "phone_number", "mobile") if isinstance(out, dict) else "").strip()
        if ph:
            c["phone"] = ph
            delta["phones_found"] += 1
    return None


def _check_enrichment_preconditions(
    c: dict[str, Any],
    *,
    li: str,
    dom: str,
    ckey: str,
    find_email: bool,
    find_phone: bool,
    deadline: float,
    credits_stop: threading.Event,
    delta: dict[str, int],
) -> tuple[dict[str, Any], dict[str, int]] | None:
    if li and ("/company/" in li.lower() or "/showcase/" in li.lower()):
        c["email_status"] = "company_page_skipped"
        delta["skipped_company_pages"] += 1
        return c, delta
    if dom or li or c.get("email"):
        hit = _try_cached_candidate(c, ckey, find_email, find_phone, delta)
        if hit is not None:
            return hit
    if credits_stop.is_set() or time.monotonic() >= deadline:
        c.setdefault("email_status", "not_found")
        delta["skipped_timeout" if time.monotonic() >= deadline else "not_found"] += 1
        return c, delta
    if not dom and not li:
        if c.get("email"):
            st = c.get("email_status") or "unverified"
            if st in delta:
                delta[st] += 1
        else:
            c["email_status"] = "needs_linkedin_or_domain"
            delta["skipped_missing_identifiers"] += 1
        return c, delta
    return None


def _enrich_single_candidate(
    cand_in: dict[str, Any],
    *,
    role: dict[str, Any] | None,
    find_email: bool,
    find_phone: bool,
    verify_email: bool,
    deadline: float,
    credits_stop: threading.Event,
    thread_key: str,
) -> tuple[dict[str, Any], dict[str, int], dict[str, Any] | None]:
    c = dict(cand_in)
    delta = dict.fromkeys(_ENRICH_STAT_KEYS, 0)
    delta["total"] = 1
    full_name = str(c.get("full_name") or f"{c.get('first_name', '')} {c.get('last_name', '')}".strip()).strip()
    parts = full_name.split()
    first = str(c.get("first_name") or (parts[0] if parts else "")).strip()
    last = str(c.get("last_name") or (" ".join(parts[1:]) if len(parts) > 1 else "")).strip()
    dom = normalize_domain(str(c.get("company_domain") or ""))
    li = str(c.get("linkedin_url") or "").strip()
    ckey = make_identity_key("candidate", linkedin_url=li, domain=dom, full_name=full_name, email=str(c.get("email") or ""))

    early = _check_enrichment_preconditions(
        c, li=li, dom=dom, ckey=ckey, find_email=find_email, find_phone=find_phone,
        deadline=deadline, credits_stop=credits_stop, delta=delta,
    )
    if early is not None:
        return early[0], early[1], None

    dom, cerr = _enrich_cand_profile(c, li, dom, deadline, credits_stop, thread_key)
    if cerr is not None:
        return c, delta, cerr
    if role:
        c["geo_fit"] = match_geo_against_role(str(c.get("location") or c.get("detected_geo") or infer_country_from_linkedin_url(li)), role)

    cerr = _enrich_cand_email(
        c, first=first, last=last, full_name=full_name, dom=dom, li=li,
        find_email=find_email, verify_email=verify_email, deadline=deadline,
        credits_stop=credits_stop, thread_key=thread_key, delta=delta,
    )
    if cerr is not None:
        return c, delta, cerr

    cerr = _enrich_cand_phone(
        c, full_name=full_name, dom=dom, li=li, find_phone=find_phone,
        deadline=deadline, credits_stop=credits_stop, thread_key=thread_key, delta=delta,
    )
    if cerr is not None:
        return c, delta, cerr

    cache_put(ckey, "candidate", c, ttl_sec=TTL_PHONE_SEC if c.get("phone") else TTL_EMAIL_SEC)
    upsert_candidate(c)
    return c, delta, None


def _run_enrichment_pool(
    rows: list[dict[str, Any]],
    worker_fn: Any,
    deadline: float,
) -> dict[int, tuple[dict[str, Any], dict[str, int], dict[str, Any] | None]]:
    results_by_idx: dict[int, tuple[dict[str, Any], dict[str, int], dict[str, Any] | None]] = {}
    pool = ThreadPoolExecutor(max_workers=min(5, max(1, len(rows))))
    try:
        fmap = {pool.submit(worker_fn, row): idx for idx, row in enumerate(rows)}
        try:
            for fut in as_completed(fmap, timeout=max(5.0, deadline - time.monotonic() + 5.0)):
                idx = fmap[fut]
                try:
                    results_by_idx[idx] = fut.result(timeout=1.0)
                except Exception:
                    fb = dict(rows[idx])
                    fb.setdefault("email_status", "not_found")
                    results_by_idx[idx] = (fb, {"total": 1, "skipped_timeout": 1}, None)
        except TimeoutError:
            pass
    finally:
        pool.shutdown(wait=False, cancel_futures=True)
    return results_by_idx


def _aggregate_enrichment_results(
    rows: list[dict[str, Any]],
    results_by_idx: dict[int, tuple[dict[str, Any], dict[str, int], dict[str, Any] | None]],
    stats: dict[str, int],
) -> tuple[list[dict[str, Any]], dict[str, Any] | None]:
    enriched: list[dict[str, Any]] = []
    credits_err: dict[str, Any] | None = None
    for idx, row in enumerate(rows):
        if idx in results_by_idx:
            c_out, delta, cerr = results_by_idx[idx]
            if cerr is not None and credits_err is None:
                credits_err = cerr
            for k, v in delta.items():
                if k in stats:
                    stats[k] += v
            enriched.append(c_out)
        else:
            fb = dict(row)
            fb.setdefault("email_status", "not_found")
            stats["total"] += 1
            stats["skipped_timeout"] += 1
            enriched.append(fb)
    return enriched, credits_err


def _plan_paid_enrichment(
    rows: list[dict[str, Any]],
    *,
    find_email: bool,
    find_phone: bool,
) -> tuple[int, int, int, list[str]]:
    paid_count = 0
    cached_or_ready = 0
    skipped = 0
    keys: list[str] = []
    for c in rows:
        full_name = str(c.get("full_name") or f"{c.get('first_name', '')} {c.get('last_name', '')}".strip()).strip()
        dom = normalize_domain(str(c.get("company_domain") or ""))
        li = str(c.get("linkedin_url") or "").strip()
        ckey = make_identity_key("candidate", linkedin_url=li, domain=dom, full_name=full_name, email=str(c.get("email") or ""))
        keys.append(ckey)
        if li and ("/company/" in li.lower() or "/showcase/" in li.lower()):
            skipped += 1
            continue
        if not dom and not li:
            if c.get("email") and not find_phone:
                cached_or_ready += 1
            else:
                skipped += 1
            continue
        cached = cache_get(ckey) or {}
        merged = {**c, **cached}
        need_email = bool(find_email and not merged.get("email"))
        need_phone = bool(find_phone and not merged.get("phone"))
        need_profile = bool(li and (not dom or not merged.get("location") or not merged.get("current_title")))
        if need_email or need_phone or (need_profile and not cached):
            paid_count += 1
        else:
            cached_or_ready += 1
    return paid_count, cached_or_ready, skipped, keys


def plan_enrich_candidates(
    *,
    candidates: list[dict[str, Any]] | None = None,
    use_active_list: bool = True,
    find_email: bool = True,
    find_phone: bool = False,
    verify_email: bool = True,
    limit: int = 25,
    thread_key: str = "default",
) -> tuple[dict[str, Any], dict[str, Any], str] | None:
    """Return (canonical, preview, summary) if paid lookups are needed, else None ($0 cached)."""
    rows, _ = _resolve_enrichment_rows(candidates, use_active_list, limit, thread_key)
    if not rows:
        return None
    paid_count, cached_or_ready, skipped, cand_keys = _plan_paid_enrichment(
        rows, find_email=find_email, find_phone=find_phone,
    )
    if paid_count <= 0:
        return None
    per_contact = (0.01 if find_email else 0.002) + (0.03 if find_phone else 0.0)
    est_usd = round(paid_count * per_contact, 4)
    canonical = {
        "candidate_keys": cand_keys,
        "find_email": bool(find_email),
        "find_phone": bool(find_phone),
        "verify_email": bool(verify_email),
        "limit": int(limit or 25),
    }
    preview = {
        "action": "enrich_candidates",
        "total_candidates": len(rows),
        "paid_lookup_count": paid_count,
        "cached_or_ready_count": cached_or_ready,
        "skipped_missing_anchor_count": skipped,
        "find_email": bool(find_email),
        "find_phone": bool(find_phone),
        "verify_email": bool(verify_email),
        "estimated_cost_usd": est_usd,
    }
    summary = (
        f"Run paid candidate contact enrichment ({paid_count} paid lookup(s), "
        f"{cached_or_ready} cached, est. ${est_usd:.4f} USD; "
        f"email={bool(find_email)}, phone={bool(find_phone)})"
    )
    return canonical, preview, summary


def enrich_candidates(
    *,
    candidates: list[dict[str, Any]] | None = None,
    use_active_list: bool = True,
    find_email: bool = True,
    find_phone: bool = False,
    verify_email: bool = True,
    limit: int = 25,
    thread_key: str = "default",
    _approval_nonce: str = "",
) -> dict[str, Any]:
    """Cache-first LinkedIn profile & contact enrichment with strict 90s wall-clock deadline."""
    rows, active_role_id = _resolve_enrichment_rows(candidates, use_active_list, limit, thread_key)
    if not rows:
        return {"ok": False, "error": "No candidates provided and no active shortlist found in this thread."}

    paid_count, cached_or_ready, skipped, cand_keys = _plan_paid_enrichment(
        rows, find_email=find_email, find_phone=find_phone,
    )
    if paid_count > 0:
        per_contact = (0.01 if find_email else 0.002) + (0.03 if find_phone else 0.0)
        est_usd = round(paid_count * per_contact, 4)
        canonical = {
            "candidate_keys": cand_keys,
            "find_email": bool(find_email),
            "find_phone": bool(find_phone),
            "verify_email": bool(verify_email),
            "limit": int(limit or 25),
        }
        preview = {
            "action": "enrich_candidates",
            "total_candidates": len(rows),
            "paid_lookup_count": paid_count,
            "cached_or_ready_count": cached_or_ready,
            "skipped_missing_anchor_count": skipped,
            "find_email": bool(find_email),
            "find_phone": bool(find_phone),
            "verify_email": bool(verify_email),
            "estimated_cost_usd": est_usd,
        }
        ok, err = consume_hook_approval_nonce(_approval_nonce, "enrich_candidates", canonical)
        if not ok:
            return {
                "ok": False,
                "approval_required": True,
                "action_type": "enrich_candidates",
                "preview": preview,
                "error": err,
            }

    role = get_role(active_role_id, include_raw_jd=False) if active_role_id else get_role("", include_raw_jd=False)
    stats = dict.fromkeys(_ENRICH_STAT_KEYS, 0)
    deadline = time.monotonic() + 90.0
    credits_stop = threading.Event()

    def _worker(cand_in: dict[str, Any]) -> tuple[dict[str, Any], dict[str, int], dict[str, Any] | None]:
        return _enrich_single_candidate(
            cand_in, role=role, find_email=find_email, find_phone=find_phone,
            verify_email=verify_email, deadline=deadline, credits_stop=credits_stop, thread_key=thread_key,
        )

    results_by_idx = _run_enrichment_pool(rows, _worker, deadline)
    enriched, credits_err = _aggregate_enrichment_results(rows, results_by_idx, stats)

    if credits_err is not None and stats["deliverable"] == 0 and stats["catch_all"] == 0 and stats["cache_hits"] == 0 and stats["phones_found"] == 0:
        return credits_err

    save_active_list(
        thread_key=thread_key,
        list_name=f"Enriched Candidates ({len(enriched)})",
        list_kind="candidates",
        rows=enriched,
        role_id=active_role_id,
        source_query="enrichment",
        append=True,
        prefer_incoming=True,
    )
    out: dict[str, Any] = {
        "ok": True,
        "stats": stats,
        "count": len(enriched),
        "csv_recommended": len(enriched) > 100,
        "candidates": enriched[:25],
        "note": "Only addresses marked 'deliverable' are verified deliverable. Report 'catch_all' and 'not_found' separately.",
    }
    if credits_err is not None:
        out["credits_exhausted"] = True
        out["provider"] = "treg.to"
        out["billing_url"] = TREG_BILLING_URL
    return out
