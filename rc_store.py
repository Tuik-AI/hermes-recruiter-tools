"""SQLite workspace state for recruiter-agent.

Stores:
- Open Roles / Job Descriptions (up to 25 active roles, Active Focus Role, calibration learnings, golden candidates, disqualifiers)
- Private Candidate Talent Pool (parsed CVs, LinkedIn profiles, CSV imports, email applicants — deduplicated)
- Bidirectional Role <-> Candidate match scorecards
- Thread/chat active candidate shortlists with cron-to-chat digest bridge
- Rolling-window seen_candidates & seen_email_messages deduplication
- Identity cache (email 180d, phone 90d, profile 365d) so repeat enrichments cost $0
- Daily USD spend ledger for treg.to budget enforcement
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import sqlite3
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .rc_http_utils import (
    get_data_dir,
    get_env_var,
    normalize_domain,
    sanitize_multiline_doc,
    sanitize_untrusted_text,
)

CONFIRM_TOKEN_TTL_SEC = 600

MAX_OPEN_ROLES = 25
MAX_LEARNINGS = 12
MAX_LEARNING_CHARS = 600
MAX_GOLDEN_CANDIDATES = 15
MAX_DISQUALIFIERS = 25
DEFAULT_DAILY_CAP_USD = 0.0

TTL_EMAIL_SEC = 180 * 86400
TTL_PHONE_SEC = 90 * 86400
TTL_PROFILE_SEC = 365 * 86400

VALID_ROLE_STATUSES = frozenset({"open", "paused", "filled", "archived"})
VALID_WORK_MODES = frozenset({"remote", "hybrid", "onsite", "flexible"})
VALID_STAGES = frozenset({"new", "shortlisted", "contacted", "interviewing", "rejected", "hired"})

_SIZE_SYNONYMS: dict[str, list[str]] = {
    "micro": ["1-10"],
    "seed": ["1-10", "11-50"],
    "startup": ["1-10", "11-50", "51-200"],
    "startups": ["1-10", "11-50", "51-200"],
    "smb": ["11-50", "51-200"],
    "scaleup": ["51-200", "201-500"],
    "mid-market": ["51-200", "201-500", "501-1000"],
    "enterprise": ["1001-5000", "5001-10000", "10001+"],
}

_TITLE_EXPANSIONS: dict[str, str] = {
    "swe": "Software Engineer",
    "sde": "Software Engineer",
    "fe": "Frontend Engineer",
    "be": "Backend Engineer",
    "fs": "Full Stack Engineer",
    "pm": "Product Manager",
    "tpm": "Technical Program Manager",
    "em": "Engineering Manager",
    "vp eng": "VP of Engineering",
    "cto": "Chief Technology Officer",
    "cpo": "Chief Product Officer",
    "ae": "Account Executive",
    "sdr": "Sales Development Representative",
    "bdr": "Business Development Representative",
    "csm": "Customer Success Manager",
    "ux": "UX Designer",
    "mle": "Machine Learning Engineer",
    "ds": "Data Scientist",
    "devops": "DevOps Engineer",
    "sre": "Site Reliability Engineer",
}


def _db_path() -> Path:
    override = os.environ.get("RECRUITER_DB_PATH", "").strip()
    return Path(override) if override else (get_data_dir() / "recruiting.db")


def _connect() -> sqlite3.Connection:
    p = _db_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(p), timeout=10.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=5000")
    _init_schema(conn)
    return conn


def _init_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS roles (
            role_id TEXT PRIMARY KEY,
            title TEXT NOT NULL,
            department TEXT DEFAULT '',
            client_name TEXT DEFAULT '',
            status TEXT NOT NULL DEFAULT 'open',
            is_active INTEGER NOT NULL DEFAULT 0,
            source_type TEXT DEFAULT 'manual',
            source_ref TEXT DEFAULT '',
            summary TEXT DEFAULT '',
            raw_jd_text TEXT DEFAULT '',
            seniority TEXT DEFAULT '',
            work_mode TEXT DEFAULT 'flexible',
            min_years_exp REAL,
            max_years_exp REAL,
            compensation_range TEXT DEFAULT '',
            must_have_skills TEXT DEFAULT '[]',
            nice_to_have_skills TEXT DEFAULT '[]',
            target_titles TEXT DEFAULT '[]',
            adjacent_titles TEXT DEFAULT '[]',
            exclude_titles TEXT DEFAULT '[]',
            locations TEXT DEFAULT '[]',
            languages TEXT DEFAULT '[]',
            industries TEXT DEFAULT '[]',
            target_companies TEXT DEFAULT '[]',
            exclude_companies TEXT DEFAULT '[]',
            headcount_bands TEXT DEFAULT '[]',
            disqualifiers TEXT DEFAULT '[]',
            golden_candidates TEXT DEFAULT '[]',
            learnings TEXT DEFAULT '[]',
            search_clusters TEXT DEFAULT '[]',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS candidates (
            candidate_id TEXT PRIMARY KEY,
            dedupe_key TEXT UNIQUE,
            full_name TEXT NOT NULL DEFAULT '',
            first_name TEXT DEFAULT '',
            last_name TEXT DEFAULT '',
            email TEXT DEFAULT '',
            email_status TEXT DEFAULT '',
            phone TEXT DEFAULT '',
            linkedin_url TEXT DEFAULT '',
            portfolio_url TEXT DEFAULT '',
            location TEXT DEFAULT '',
            detected_geo TEXT DEFAULT '',
            current_title TEXT DEFAULT '',
            current_company TEXT DEFAULT '',
            company_domain TEXT DEFAULT '',
            years_experience REAL,
            skills TEXT DEFAULT '[]',
            languages TEXT DEFAULT '[]',
            education TEXT DEFAULT '[]',
            work_history TEXT DEFAULT '[]',
            certifications TEXT DEFAULT '[]',
            summary TEXT DEFAULT '',
            raw_cv_text TEXT DEFAULT '',
            cv_file_path TEXT DEFAULT '',
            source TEXT DEFAULT 'upload',
            source_ref TEXT DEFAULT '',
            stage TEXT DEFAULT 'new',
            notes TEXT DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS role_matches (
            role_id TEXT NOT NULL,
            candidate_id TEXT NOT NULL,
            match_score INTEGER NOT NULL DEFAULT 0,
            tier TEXT DEFAULT 'stretch',
            matched_must_haves TEXT DEFAULT '[]',
            missing_must_haves TEXT DEFAULT '[]',
            why_fit TEXT DEFAULT '',
            gaps_and_risks TEXT DEFAULT '',
            screening_questions TEXT DEFAULT '[]',
            outreach_angle TEXT DEFAULT '',
            geo_fit TEXT DEFAULT 'unknown',
            injection_flagged INTEGER DEFAULT 0,
            stage TEXT DEFAULT 'new',
            scored_at TEXT NOT NULL,
            PRIMARY KEY (role_id, candidate_id)
        );

        CREATE TABLE IF NOT EXISTS active_lists (
            thread_key TEXT PRIMARY KEY,
            list_name TEXT NOT NULL,
            list_kind TEXT NOT NULL,
            role_id TEXT DEFAULT '',
            source_query TEXT DEFAULT '',
            rows_json TEXT NOT NULL,
            chat_id TEXT DEFAULT '',
            delivered_via TEXT DEFAULT '',
            updated_at REAL NOT NULL
        );

        CREATE TABLE IF NOT EXISTS seen_candidates (
            seen_key TEXT PRIMARY KEY,
            role_id TEXT DEFAULT '',
            platform TEXT DEFAULT '',
            profile_url TEXT DEFAULT '',
            full_name TEXT DEFAULT '',
            verdict TEXT DEFAULT '',
            first_seen_at REAL NOT NULL,
            last_seen_at REAL NOT NULL
        );

        CREATE TABLE IF NOT EXISTS seen_email_messages (
            message_id TEXT PRIMARY KEY,
            provider TEXT NOT NULL DEFAULT 'gmail',
            subject TEXT DEFAULT '',
            sender TEXT DEFAULT '',
            candidate_ids TEXT DEFAULT '[]',
            processed_at REAL NOT NULL
        );

        CREATE TABLE IF NOT EXISTS identity_cache (
            cache_key TEXT PRIMARY KEY,
            kind TEXT NOT NULL,
            payload_json TEXT NOT NULL,
            expires_at REAL NOT NULL,
            updated_at REAL NOT NULL
        );

        CREATE TABLE IF NOT EXISTS spend_ledger (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            day_utc TEXT NOT NULL,
            endpoint TEXT NOT NULL,
            estimated_usd REAL NOT NULL DEFAULT 0.0,
            actual_usd REAL NOT NULL DEFAULT 0.0,
            thread_key TEXT DEFAULT '',
            created_at REAL NOT NULL
        );

        CREATE TABLE IF NOT EXISTS pending_confirmations (
            token TEXT PRIMARY KEY,
            action_type TEXT NOT NULL,
            payload_hash TEXT NOT NULL,
            preview_json TEXT NOT NULL,
            expires_at REAL NOT NULL,
            created_at REAL NOT NULL
        );
        """
    )
    conn.commit()


def _utc_iso() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _today_utc() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%d")


def _json_list(val: Any) -> list[Any]:
    if isinstance(val, list):
        return val
    if isinstance(val, str) and val.strip():
        try:
            parsed = json.loads(val)
            return parsed if isinstance(parsed, list) else []
        except Exception:
            return []
    return []


def _slugify(text: str, max_len: int = 56) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", (text or "").lower()).strip("-")
    return slug[:max_len].strip("-") or f"role-{int(time.time())}"


def normalize_headcount_bands(raw_sizes: list[str] | str | None) -> list[str]:
    if not raw_sizes:
        return []
    items = [raw_sizes] if isinstance(raw_sizes, str) else list(raw_sizes)
    out: list[str] = []
    for item in items:
        s = str(item or "").strip()
        if not s:
            continue
        low = s.lower()
        if low in _SIZE_SYNONYMS:
            for band in _SIZE_SYNONYMS[low]:
                if band not in out:
                    out.append(band)
        elif re.match(r"^\d+\s*[-–]\s*\d+$", s) or s.endswith("+"):
            clean = s.replace("–", "-").replace(" ", "")
            if clean not in out:
                out.append(clean)
        elif s not in out:
            out.append(s)
    return out


def normalize_titles(raw_titles: list[str] | str | None) -> list[str]:
    if not raw_titles:
        return []
    items = [raw_titles] if isinstance(raw_titles, str) else list(raw_titles)
    out: list[str] = []
    for t in items:
        clean = " ".join(str(t or "").split()).strip()
        if not clean:
            continue
        if clean not in out:
            out.append(clean)
        expanded = _TITLE_EXPANSIONS.get(clean.lower())
        if expanded and expanded not in out:
            out.append(expanded)
    return out


def _clean_str_list(items: list[Any] | str | None, *, max_items: int = 40, max_chars: int = 120) -> list[str]:
    if not items:
        return []
    seq = [items] if isinstance(items, str) else list(items)
    out: list[str] = []
    seen: set[str] = set()
    for item in seq:
        clean = sanitize_untrusted_text(str(item or ""), max_chars)
        if clean and clean.lower() not in seen:
            seen.add(clean.lower())
            out.append(clean)
        if len(out) >= max_items:
            break
    return out


def _normalize_golden_candidates(raw: list[Any] | None) -> list[dict[str, Any]]:
    if not raw:
        return []
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in raw:
        if isinstance(item, str) and item.strip():
            item = {"name": "", "url": "", "why_great": item.strip()}
        if not isinstance(item, dict):
            continue
        name = sanitize_untrusted_text(str(item.get("name") or item.get("full_name") or ""), 100)
        url = str(item.get("url") or item.get("linkedin_url") or "").strip()[:300]
        why = sanitize_untrusted_text(str(item.get("why_great") or item.get("reason") or ""), 320)
        if not (name or url or why):
            continue
        key = (url or f"{name}|{why[:80]}").lower()
        if key in seen:
            continue
        seen.add(key)
        out.append({"name": name, "url": url, "why_great": why, "added_at": str(item.get("added_at") or _utc_iso())})
    return out[-MAX_GOLDEN_CANDIDATES:]


def _row_to_role(row: sqlite3.Row, *, include_raw_jd: bool = False) -> dict[str, Any]:
    out: dict[str, Any] = {
        "role_id": row["role_id"],
        "title": row["title"],
        "department": row["department"],
        "client_name": row["client_name"],
        "status": row["status"],
        "is_active": bool(row["is_active"]),
        "source_type": row["source_type"],
        "source_ref": row["source_ref"],
        "summary": row["summary"],
        "seniority": row["seniority"],
        "work_mode": row["work_mode"],
        "min_years_exp": row["min_years_exp"],
        "max_years_exp": row["max_years_exp"],
        "compensation_range": row["compensation_range"],
        "must_have_skills": _json_list(row["must_have_skills"]),
        "nice_to_have_skills": _json_list(row["nice_to_have_skills"]),
        "target_titles": _json_list(row["target_titles"]),
        "adjacent_titles": _json_list(row["adjacent_titles"]),
        "exclude_titles": _json_list(row["exclude_titles"]),
        "locations": _json_list(row["locations"]),
        "languages": _json_list(row["languages"]),
        "industries": _json_list(row["industries"]),
        "target_companies": _json_list(row["target_companies"]),
        "exclude_companies": _json_list(row["exclude_companies"]),
        "headcount_bands": _json_list(row["headcount_bands"]),
        "disqualifiers": _json_list(row["disqualifiers"]),
        "golden_candidates": _json_list(row["golden_candidates"]),
        "learnings": _json_list(row["learnings"]),
        "search_clusters": _json_list(row["search_clusters"]),
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }
    if include_raw_jd:
        out["raw_jd_text"] = row["raw_jd_text"] or ""
    return out


def list_roles(*, status: str = "", include_raw_jd: bool = False) -> dict[str, Any]:
    with _connect() as conn:
        if status and status.lower() in VALID_ROLE_STATUSES:
            rows = conn.execute(
                "SELECT * FROM roles WHERE status = ? ORDER BY is_active DESC, updated_at DESC",
                (status.lower(),),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM roles ORDER BY is_active DESC, CASE status WHEN 'open' THEN 0 WHEN 'paused' THEN 1 ELSE 2 END, updated_at DESC"
            ).fetchall()
        roles = [_row_to_role(r, include_raw_jd=include_raw_jd) for r in rows]
    active = next((r for r in roles if r["is_active"]), next((r for r in roles if r["status"] == "open"), roles[0] if roles else None))
    open_count = sum(1 for r in roles if r["status"] == "open")
    return {
        "ok": True,
        "count": len(roles),
        "open_count": open_count,
        "max_open_roles": MAX_OPEN_ROLES,
        "active_role_id": active["role_id"] if active else None,
        "active_role": active,
        "roles": roles,
    }


def get_role(role_id: str = "", *, include_raw_jd: bool = True) -> dict[str, Any] | None:
    rid = (role_id or "").strip().lower()
    with _connect() as conn:
        if rid:
            row = conn.execute("SELECT * FROM roles WHERE role_id = ?", (rid,)).fetchone()
        else:
            row = conn.execute("SELECT * FROM roles WHERE is_active = 1 LIMIT 1").fetchone()
            if not row:
                row = conn.execute("SELECT * FROM roles WHERE status = 'open' ORDER BY updated_at DESC LIMIT 1").fetchone()
        return _row_to_role(row, include_raw_jd=include_raw_jd) if row else None


def _resolve_target_role_id(
    existing: dict[str, dict[str, Any]],
    role_id: str,
    clean_title: str,
    client_name: str,
    locations: list[str] | None,
) -> str:
    explicit = (role_id or "").strip().lower()
    if explicit:
        return explicit
    norm_t = clean_title.lower()
    norm_c = sanitize_untrusted_text(client_name, 80).lower()
    in_loc = str(locations[0]).strip().lower() if isinstance(locations, list) and locations else ""
    for r in existing.values():
        if not norm_t or r["title"].lower() != norm_t:
            continue
        if norm_c and r["client_name"].lower() != norm_c:
            continue
        existing_locs = [str(loc).strip().lower() for loc in (r.get("locations") or [])]
        if in_loc and existing_locs and in_loc not in existing_locs:
            continue
        return r["role_id"]
    loc_hint = (locations[0] if isinstance(locations, list) and locations else "") or client_name
    base_slug = _slugify(f"{clean_title} {loc_hint}" if loc_hint else clean_title)
    cand = base_slug
    suffix = 2
    while cand in existing:
        cand = f"{base_slug[:48]}-{suffix}"
        suffix += 1
    return cand


def _dump_role_list_field(value: Any, prev: dict[str, Any], key: str, cleaner: Any) -> str:
    items = cleaner(value) if value is not None else prev.get(key, [])
    return json.dumps(items, ensure_ascii=False)


def _pick_role_str(fields: dict[str, Any], prev: dict[str, Any], key: str, max_len: int = 0) -> str:
    raw = str(fields.get(key) or prev.get(key) or "")
    return sanitize_untrusted_text(raw, max_len) if max_len else raw


def _serialize_role_list_columns(fields: dict[str, Any], prev: dict[str, Any], final_title: str) -> tuple[str, ...]:
    target_titles = fields["target_titles"]
    final_target_titles = normalize_titles(target_titles) if target_titles is not None else prev.get("target_titles", [])
    if not final_target_titles and final_title:
        final_target_titles = normalize_titles([final_title])
    clusters = fields["search_clusters"] if fields["search_clusters"] is not None else prev.get("search_clusters", [])
    return (
        _dump_role_list_field(fields["must_have_skills"], prev, "must_have_skills", _clean_str_list),
        _dump_role_list_field(fields["nice_to_have_skills"], prev, "nice_to_have_skills", _clean_str_list),
        json.dumps(final_target_titles, ensure_ascii=False),
        _dump_role_list_field(fields["adjacent_titles"], prev, "adjacent_titles", normalize_titles),
        _dump_role_list_field(fields["exclude_titles"], prev, "exclude_titles", _clean_str_list),
        _dump_role_list_field(fields["locations"], prev, "locations", _clean_str_list),
        _dump_role_list_field(fields["languages"], prev, "languages", lambda v: _clean_str_list(v, max_items=15, max_chars=40)),
        _dump_role_list_field(fields["industries"], prev, "industries", _clean_str_list),
        _dump_role_list_field(fields["target_companies"], prev, "target_companies", _clean_str_list),
        _dump_role_list_field(fields["exclude_companies"], prev, "exclude_companies", _clean_str_list),
        _dump_role_list_field(fields["headcount_bands"], prev, "headcount_bands", normalize_headcount_bands),
        _dump_role_list_field(fields["disqualifiers"], prev, "disqualifiers", lambda v: _clean_str_list(v, max_items=MAX_DISQUALIFIERS, max_chars=240)),
        _dump_role_list_field(fields["golden_candidates"], prev, "golden_candidates", _normalize_golden_candidates),
        json.dumps(prev.get("learnings", []), ensure_ascii=False),
        json.dumps(clusters, ensure_ascii=False),
    )


def _build_role_upsert_params(
    *,
    target_id: str,
    clean_title: str,
    prev: dict[str, Any],
    active_flag: int,
    now_iso: str,
    fields: dict[str, Any],
) -> tuple[Any, ...]:
    final_title = clean_title or prev.get("title") or target_id.replace("-", " ").title()
    final_status = (_pick_role_str(fields, prev, "status") or "open").strip().lower()
    if final_status not in VALID_ROLE_STATUSES:
        final_status = "open"
    final_wm = (_pick_role_str(fields, prev, "work_mode") or "flexible").strip().lower()
    if final_wm not in VALID_WORK_MODES:
        final_wm = "flexible"
    raw_jd_text = fields["raw_jd_text"]
    clean_raw_jd, _ = sanitize_multiline_doc(raw_jd_text, 16000) if raw_jd_text else (prev.get("raw_jd_text", ""), False)
    min_y = fields["min_years_exp"]
    max_y = fields["max_years_exp"]
    return (
        target_id,
        final_title,
        _pick_role_str(fields, prev, "department", 80),
        _pick_role_str(fields, prev, "client_name", 80),
        final_status,
        active_flag,
        _pick_role_str(fields, prev, "source_type") or "manual",
        _pick_role_str(fields, prev, "source_ref", 200),
        _pick_role_str(fields, prev, "summary", 900),
        clean_raw_jd,
        _pick_role_str(fields, prev, "seniority", 40),
        final_wm,
        min_y if min_y is not None else prev.get("min_years_exp"),
        max_y if max_y is not None else prev.get("max_years_exp"),
        _pick_role_str(fields, prev, "compensation_range", 100),
        *_serialize_role_list_columns(fields, prev, final_title),
        prev.get("created_at") or now_iso,
        now_iso,
    )


def upsert_role(
    *,
    role_id: str = "",
    title: str = "",
    department: str = "",
    client_name: str = "",
    status: str = "open",
    source_type: str = "manual",
    source_ref: str = "",
    summary: str = "",
    raw_jd_text: str = "",
    seniority: str = "",
    work_mode: str = "",
    min_years_exp: float | None = None,
    max_years_exp: float | None = None,
    compensation_range: str = "",
    must_have_skills: list[str] | None = None,
    nice_to_have_skills: list[str] | None = None,
    target_titles: list[str] | None = None,
    adjacent_titles: list[str] | None = None,
    exclude_titles: list[str] | None = None,
    locations: list[str] | None = None,
    languages: list[str] | None = None,
    industries: list[str] | None = None,
    target_companies: list[str] | None = None,
    exclude_companies: list[str] | None = None,
    headcount_bands: list[str] | None = None,
    disqualifiers: list[str] | None = None,
    golden_candidates: list[dict[str, Any]] | None = None,
    search_clusters: list[dict[str, Any]] | None = None,
    set_active: bool = True,
) -> dict[str, Any]:
    with _connect() as conn:
        rows = conn.execute("SELECT * FROM roles").fetchall()
        existing = {r["role_id"]: _row_to_role(r, include_raw_jd=True) for r in rows}
        clean_title = sanitize_untrusted_text(title, 120)
        target_id = _resolve_target_role_id(existing, role_id, clean_title, client_name, locations)

        open_roles = [r for r in existing.values() if r["status"] == "open"]
        if target_id not in existing and len(open_roles) >= MAX_OPEN_ROLES:
            return {
                "ok": False,
                "error": f"You already have {MAX_OPEN_ROLES} open roles. Archive or fill one before adding another.",
            }

        prev = existing.get(target_id, {})
        if set_active or not existing:
            conn.execute("UPDATE roles SET is_active = 0")
            active_flag = 1
        else:
            active_flag = 1 if prev.get("is_active") else 0

        params = _build_role_upsert_params(
            target_id=target_id,
            clean_title=clean_title,
            prev=prev,
            active_flag=active_flag,
            now_iso=_utc_iso(),
            fields={
                "department": department,
                "client_name": client_name,
                "status": status,
                "source_type": source_type,
                "source_ref": source_ref,
                "summary": summary,
                "raw_jd_text": raw_jd_text,
                "seniority": seniority,
                "work_mode": work_mode,
                "min_years_exp": min_years_exp,
                "max_years_exp": max_years_exp,
                "compensation_range": compensation_range,
                "must_have_skills": must_have_skills,
                "nice_to_have_skills": nice_to_have_skills,
                "target_titles": target_titles,
                "adjacent_titles": adjacent_titles,
                "exclude_titles": exclude_titles,
                "locations": locations,
                "languages": languages,
                "industries": industries,
                "target_companies": target_companies,
                "exclude_companies": exclude_companies,
                "headcount_bands": headcount_bands,
                "disqualifiers": disqualifiers,
                "golden_candidates": golden_candidates,
                "search_clusters": search_clusters,
            },
        )
        conn.execute(
            """
            INSERT INTO roles (
                role_id, title, department, client_name, status, is_active,
                source_type, source_ref, summary, raw_jd_text,
                seniority, work_mode, min_years_exp, max_years_exp, compensation_range,
                must_have_skills, nice_to_have_skills, target_titles, adjacent_titles, exclude_titles,
                locations, languages, industries, target_companies, exclude_companies,
                headcount_bands, disqualifiers, golden_candidates, learnings, search_clusters,
                created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(role_id) DO UPDATE SET
                title=excluded.title,
                department=excluded.department,
                client_name=excluded.client_name,
                status=excluded.status,
                is_active=excluded.is_active,
                source_type=excluded.source_type,
                source_ref=excluded.source_ref,
                summary=excluded.summary,
                raw_jd_text=excluded.raw_jd_text,
                seniority=excluded.seniority,
                work_mode=excluded.work_mode,
                min_years_exp=excluded.min_years_exp,
                max_years_exp=excluded.max_years_exp,
                compensation_range=excluded.compensation_range,
                must_have_skills=excluded.must_have_skills,
                nice_to_have_skills=excluded.nice_to_have_skills,
                target_titles=excluded.target_titles,
                adjacent_titles=excluded.adjacent_titles,
                exclude_titles=excluded.exclude_titles,
                locations=excluded.locations,
                languages=excluded.languages,
                industries=excluded.industries,
                target_companies=excluded.target_companies,
                exclude_companies=excluded.exclude_companies,
                headcount_bands=excluded.headcount_bands,
                disqualifiers=excluded.disqualifiers,
                golden_candidates=excluded.golden_candidates,
                learnings=excluded.learnings,
                search_clusters=excluded.search_clusters,
                updated_at=excluded.updated_at
            """,
            params,
        )
        conn.commit()
    return {"ok": True, "role_id": target_id, "role": get_role(target_id, include_raw_jd=False), **list_roles()}


def switch_active_role(role_id: str) -> dict[str, Any]:
    rid = (role_id or "").strip().lower()
    with _connect() as conn:
        row = conn.execute("SELECT role_id FROM roles WHERE role_id = ?", (rid,)).fetchone()
        if not row:
            return {"ok": False, "error": f"Role '{rid}' was not found."}
        conn.execute("UPDATE roles SET is_active = 0")
        conn.execute("UPDATE roles SET is_active = 1, updated_at = ? WHERE role_id = ?", (_utc_iso(), rid))
        conn.commit()
    return list_roles()


def delete_role(role_id: str) -> dict[str, Any]:
    rid = (role_id or "").strip().lower()
    with _connect() as conn:
        row = conn.execute("SELECT role_id, is_active FROM roles WHERE role_id = ?", (rid,)).fetchone()
        if not row:
            return {"ok": False, "error": f"Role '{rid}' was not found."}
        conn.execute("DELETE FROM roles WHERE role_id = ?", (rid,))
        conn.execute("DELETE FROM role_matches WHERE role_id = ?", (rid,))
        if row["is_active"]:
            nxt = conn.execute("SELECT role_id FROM roles WHERE status = 'open' ORDER BY updated_at DESC LIMIT 1").fetchone()
            if nxt:
                conn.execute("UPDATE roles SET is_active = 1 WHERE role_id = ?", (nxt["role_id"],))
        conn.commit()
    return {"ok": True, "deleted": rid, **list_roles()}


def add_role_learning(learning: str, role_id: str = "") -> dict[str, Any]:
    clean = sanitize_untrusted_text(learning, MAX_LEARNING_CHARS)
    if not clean:
        return {"ok": False, "error": "Learning text cannot be empty."}
    role = get_role(role_id, include_raw_jd=False)
    if not role:
        return {"ok": False, "error": "No open role saved yet."}
    learnings = [item for item in role["learnings"] if item.lower() != clean.lower()]
    learnings.append(clean)
    learnings = learnings[-MAX_LEARNINGS:]
    with _connect() as conn:
        conn.execute(
            "UPDATE roles SET learnings = ?, updated_at = ? WHERE role_id = ?",
            (json.dumps(learnings, ensure_ascii=False), _utc_iso(), role["role_id"]),
        )
        conn.commit()
    return {"ok": True, "role_id": role["role_id"], "title": role["title"], "learnings": learnings}


def add_role_disqualifier(pattern: str, role_id: str = "") -> dict[str, Any]:
    clean = sanitize_untrusted_text(pattern, 240)
    if not clean:
        return {"ok": False, "error": "Disqualifier text cannot be empty."}
    role = get_role(role_id, include_raw_jd=False)
    if not role:
        return {"ok": False, "error": "No open role saved yet."}
    existing = [x for x in role["disqualifiers"] if x.lower() != clean.lower()]
    existing.append(clean)
    existing = existing[-MAX_DISQUALIFIERS:]
    with _connect() as conn:
        conn.execute(
            "UPDATE roles SET disqualifiers = ?, updated_at = ? WHERE role_id = ?",
            (json.dumps(existing, ensure_ascii=False), _utc_iso(), role["role_id"]),
        )
        conn.commit()
    return {"ok": True, "role_id": role["role_id"], "title": role["title"], "disqualifiers": existing}


def add_role_golden_candidate(*, name: str = "", url: str = "", why_great: str = "", role_id: str = "") -> dict[str, Any]:
    entry = _normalize_golden_candidates([{"name": name, "url": url, "why_great": why_great}])
    if not entry:
        return {"ok": False, "error": "Provide at least a candidate name, LinkedIn URL, or why_great note."}
    role = get_role(role_id, include_raw_jd=False)
    if not role:
        return {"ok": False, "error": "No open role saved yet."}
    merged = _normalize_golden_candidates([*role["golden_candidates"], *entry])
    with _connect() as conn:
        conn.execute(
            "UPDATE roles SET golden_candidates = ?, updated_at = ? WHERE role_id = ?",
            (json.dumps(merged, ensure_ascii=False), _utc_iso(), role["role_id"]),
        )
        conn.commit()
    return {"ok": True, "role_id": role["role_id"], "title": role["title"], "golden_candidates": merged}


# ── Candidates Talent Pool ───────────────────────────────────────────────────────────────────

def _canonical_url_key(url: str) -> str:
    u = (url or "").strip().lower().split("?", 1)[0].split("#", 1)[0].rstrip("/")
    u = re.sub(r"^https?://(?:[a-z]+\.)?linkedin\.com/", "https://linkedin.com/", u)
    u = re.sub(r"^https?://(?:www\.)?(?:twitter|x)\.com/", "https://x.com/", u)
    return u


def _candidate_dedupe_key(cand: dict[str, Any]) -> str:
    em = str(cand.get("email") or "").strip().lower()
    if em:
        return f"em:{em}"
    li = _canonical_url_key(str(cand.get("linkedin_url") or cand.get("profile_url") or ""))
    if li and "linkedin.com/in/" in li:
        return f"li:{li}"
    name = re.sub(r"\s+", " ", str(cand.get("full_name") or "").strip().lower())
    comp = re.sub(r"\s+", " ", str(cand.get("current_company") or cand.get("company_name") or "").strip().lower())
    if name and comp:
        return f"nm:{name}|{comp}"
    raw_txt = str(cand.get("raw_cv_text") or cand.get("summary") or "")
    digest = hashlib.sha256(f"{name}|{raw_txt[:1200]}".encode("utf-8", errors="ignore")).hexdigest()[:16]
    return f"cv:{name or 'unknown'}:{digest}"


def _row_to_candidate(row: sqlite3.Row, *, include_raw_cv: bool = False) -> dict[str, Any]:
    out: dict[str, Any] = {
        "candidate_id": row["candidate_id"],
        "full_name": row["full_name"],
        "first_name": row["first_name"],
        "last_name": row["last_name"],
        "email": row["email"],
        "email_status": row["email_status"],
        "phone": row["phone"],
        "linkedin_url": row["linkedin_url"],
        "portfolio_url": row["portfolio_url"],
        "location": row["location"],
        "detected_geo": row["detected_geo"],
        "current_title": row["current_title"],
        "current_company": row["current_company"],
        "company_domain": row["company_domain"],
        "years_experience": row["years_experience"],
        "skills": _json_list(row["skills"]),
        "languages": _json_list(row["languages"]),
        "education": _json_list(row["education"]),
        "work_history": _json_list(row["work_history"]),
        "certifications": _json_list(row["certifications"]),
        "summary": row["summary"],
        "cv_file_path": row["cv_file_path"],
        "source": row["source"],
        "source_ref": row["source_ref"],
        "stage": row["stage"],
        "notes": row["notes"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }
    if include_raw_cv:
        out["raw_cv_text"] = row["raw_cv_text"] or ""
    return out


def _pick_candidate_field(
    cand: dict[str, Any],
    prev: dict[str, Any],
    field: str,
    fallback_keys: tuple[str, ...] = (),
    max_len: int = 160,
) -> str:
    for k in (field, *fallback_keys):
        v = str(cand.get(k) or "").strip()
        if v:
            return sanitize_untrusted_text(v, max_len)
    return str(prev.get(field) or "")


def _parse_years_experience(cand: dict[str, Any], prev: dict[str, Any]) -> float | None:
    years_val = cand.get("years_experience")
    if years_val is None or years_val == "":
        return prev.get("years_experience")
    try:
        return round(float(years_val), 1)
    except (TypeError, ValueError):
        return prev.get("years_experience")


def _pick_raw_candidate_str(cand: dict[str, Any], prev: dict[str, Any], *keys: str, default: str = "", limit: int = 300) -> str:
    for k in keys:
        val = str(cand.get(k) or "").strip()
        if val:
            return val[:limit]
    return str(prev.get(keys[0]) or default).strip()[:limit]


def _serialize_candidate_list_columns(cand: dict[str, Any], prev: dict[str, Any]) -> tuple[str, str, str, str, str]:
    skills_in = _clean_str_list(cand.get("skills"), max_items=50, max_chars=80)
    merged_skills = list(dict.fromkeys([*(prev.get("skills") or []), *skills_in]))[:50]
    langs_in = _clean_str_list(cand.get("languages"), max_items=15, max_chars=40)
    merged_langs = list(dict.fromkeys([*(prev.get("languages") or []), *langs_in]))[:15]
    edu = cand.get("education") if cand.get("education") is not None else prev.get("education", [])
    work = cand.get("work_history") if cand.get("work_history") is not None else prev.get("work_history", [])
    certs = _clean_str_list(cand.get("certifications"), max_items=15) if cand.get("certifications") is not None else prev.get("certifications", [])
    return (
        json.dumps(merged_skills, ensure_ascii=False),
        json.dumps(merged_langs, ensure_ascii=False),
        json.dumps(edu, ensure_ascii=False),
        json.dumps(work, ensure_ascii=False),
        json.dumps(certs, ensure_ascii=False),
    )


def _build_candidate_upsert_params(
    cid: str,
    dkey: str,
    cand: dict[str, Any],
    prev: dict[str, Any],
    full_name: str,
    first: str,
    last: str,
    now_iso: str,
) -> tuple[Any, ...]:
    clean_raw_cv, _ = (
        sanitize_multiline_doc(str(cand.get("raw_cv_text") or ""), 20000)
        if cand.get("raw_cv_text")
        else (prev.get("raw_cv_text", ""), False)
    )
    stage = _pick_raw_candidate_str(cand, prev, "stage", default="new", limit=24).lower()
    if stage not in VALID_STAGES:
        stage = "new"
    return (
        cid,
        dkey,
        full_name or prev.get("full_name", ""),
        first or prev.get("first_name", ""),
        last or prev.get("last_name", ""),
        _pick_raw_candidate_str(cand, prev, "email", limit=160),
        _pick_raw_candidate_str(cand, prev, "email_status", limit=40),
        _pick_raw_candidate_str(cand, prev, "phone", limit=60),
        _pick_raw_candidate_str(cand, prev, "linkedin_url", "profile_url", limit=300),
        _pick_raw_candidate_str(cand, prev, "portfolio_url", limit=300),
        _pick_candidate_field(cand, prev, "location", max_len=120),
        _pick_candidate_field(cand, prev, "detected_geo", ("location",), max_len=80),
        _pick_candidate_field(cand, prev, "current_title", ("title", "headline"), max_len=140),
        _pick_candidate_field(cand, prev, "current_company", ("company_name", "company"), max_len=120),
        normalize_domain(_pick_raw_candidate_str(cand, prev, "company_domain", limit=160)),
        _parse_years_experience(cand, prev),
        *_serialize_candidate_list_columns(cand, prev),
        _pick_candidate_field(cand, prev, "summary", max_len=600),
        clean_raw_cv,
        _pick_raw_candidate_str(cand, prev, "cv_file_path", limit=400),
        _pick_raw_candidate_str(cand, prev, "source", default="upload", limit=40),
        _pick_candidate_field(cand, prev, "source_ref", max_len=200),
        stage,
        _pick_candidate_field(cand, prev, "notes", max_len=500),
        prev.get("created_at") or now_iso,
        now_iso,
    )


def upsert_candidate(cand: dict[str, Any]) -> dict[str, Any]:
    full_name = sanitize_untrusted_text(str(cand.get("full_name") or cand.get("name") or ""), 120)
    parts = full_name.split()
    first = sanitize_untrusted_text(str(cand.get("first_name") or (parts[0] if parts else "")), 50)
    last = sanitize_untrusted_text(str(cand.get("last_name") or (" ".join(parts[1:]) if len(parts) > 1 else "")), 60)
    dkey = _candidate_dedupe_key({**cand, "full_name": full_name})
    cid = str(cand.get("candidate_id") or "").strip() or f"cand_{hashlib.sha256(dkey.encode()).hexdigest()[:12]}"

    with _connect() as conn:
        existing_row = conn.execute(
            "SELECT * FROM candidates WHERE dedupe_key = ? OR candidate_id = ? LIMIT 1",
            (dkey, cid),
        ).fetchone()
        prev = _row_to_candidate(existing_row, include_raw_cv=True) if existing_row else {}
        if prev:
            cid = prev["candidate_id"]
            dkey = existing_row["dedupe_key"]

        params = _build_candidate_upsert_params(cid, dkey, cand, prev, full_name, first, last, _utc_iso())
        conn.execute(
            """
            INSERT INTO candidates (
                candidate_id, dedupe_key, full_name, first_name, last_name,
                email, email_status, phone, linkedin_url, portfolio_url,
                location, detected_geo, current_title, current_company, company_domain,
                years_experience, skills, languages, education, work_history, certifications,
                summary, raw_cv_text, cv_file_path, source, source_ref, stage, notes,
                created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(candidate_id) DO UPDATE SET
                full_name=CASE WHEN excluded.full_name != '' THEN excluded.full_name ELSE candidates.full_name END,
                first_name=CASE WHEN excluded.first_name != '' THEN excluded.first_name ELSE candidates.first_name END,
                last_name=CASE WHEN excluded.last_name != '' THEN excluded.last_name ELSE candidates.last_name END,
                email=CASE WHEN excluded.email != '' THEN excluded.email ELSE candidates.email END,
                email_status=CASE WHEN excluded.email_status != '' THEN excluded.email_status ELSE candidates.email_status END,
                phone=CASE WHEN excluded.phone != '' THEN excluded.phone ELSE candidates.phone END,
                linkedin_url=CASE WHEN excluded.linkedin_url != '' THEN excluded.linkedin_url ELSE candidates.linkedin_url END,
                portfolio_url=CASE WHEN excluded.portfolio_url != '' THEN excluded.portfolio_url ELSE candidates.portfolio_url END,
                location=CASE WHEN excluded.location != '' THEN excluded.location ELSE candidates.location END,
                detected_geo=CASE WHEN excluded.detected_geo != '' THEN excluded.detected_geo ELSE candidates.detected_geo END,
                current_title=CASE WHEN excluded.current_title != '' THEN excluded.current_title ELSE candidates.current_title END,
                current_company=CASE WHEN excluded.current_company != '' THEN excluded.current_company ELSE candidates.current_company END,
                company_domain=CASE WHEN excluded.company_domain != '' THEN excluded.company_domain ELSE candidates.company_domain END,
                years_experience=COALESCE(excluded.years_experience, candidates.years_experience),
                skills=excluded.skills,
                languages=excluded.languages,
                education=excluded.education,
                work_history=excluded.work_history,
                certifications=excluded.certifications,
                summary=CASE WHEN excluded.summary != '' THEN excluded.summary ELSE candidates.summary END,
                raw_cv_text=CASE WHEN length(excluded.raw_cv_text) > length(candidates.raw_cv_text) THEN excluded.raw_cv_text ELSE candidates.raw_cv_text END,
                cv_file_path=CASE WHEN excluded.cv_file_path != '' THEN excluded.cv_file_path ELSE candidates.cv_file_path END,
                source=CASE WHEN candidates.source = '' THEN excluded.source ELSE candidates.source END,
                source_ref=CASE WHEN excluded.source_ref != '' THEN excluded.source_ref ELSE candidates.source_ref END,
                stage=excluded.stage,
                notes=CASE WHEN excluded.notes != '' THEN excluded.notes ELSE candidates.notes END,
                updated_at=excluded.updated_at
            """,
            params,
        )
        conn.commit()
        saved_row = conn.execute("SELECT * FROM candidates WHERE candidate_id = ?", (cid,)).fetchone()
    return _row_to_candidate(saved_row, include_raw_cv=False) if saved_row else {"candidate_id": cid}


def list_candidates(
    *,
    source: str = "",
    stage: str = "",
    query: str = "",
    limit: int = 50,
    offset: int = 0,
    include_raw_cv: bool = False,
) -> list[dict[str, Any]]:
    src = (source or "").strip().lower()
    st = (stage or "").strip().lower()
    q = f"%{query.strip().lower()}%" if query else ""
    lim = max(1, min(200, int(limit or 50)))
    off = max(0, int(offset or 0))
    with _connect() as conn:
        rows = conn.execute(
            """
            SELECT * FROM candidates
            WHERE (? = '' OR source = ?)
              AND (? = '' OR stage = ?)
              AND (
                  ? = ''
                  OR lower(full_name) LIKE ?
                  OR lower(current_title) LIKE ?
                  OR lower(skills) LIKE ?
                  OR lower(location) LIKE ?
                  OR lower(summary) LIKE ?
              )
            ORDER BY updated_at DESC LIMIT ? OFFSET ?
            """,
            (src, src, st, st, q, q, q, q, q, q, lim, off),
        ).fetchall()
    return [_row_to_candidate(r, include_raw_cv=include_raw_cv) for r in rows]


def get_candidates_by_ids(candidate_ids: list[str], *, include_raw_cv: bool = True) -> list[dict[str, Any]]:
    ids = [str(c).strip() for c in candidate_ids if str(c).strip()]
    if not ids:
        return []
    with _connect() as conn:
        rows = conn.execute(
            "SELECT * FROM candidates WHERE candidate_id IN (SELECT value FROM json_each(?))",
            (json.dumps(ids),),
        ).fetchall()
    by_id = {r["candidate_id"]: _row_to_candidate(r, include_raw_cv=include_raw_cv) for r in rows}
    return [by_id[i] for i in ids if i in by_id]


def update_candidate_stage(candidate_id: str, stage: str, *, notes: str = "", role_id: str = "") -> dict[str, Any]:
    st = (stage or "").strip().lower()
    if st not in VALID_STAGES:
        return {"ok": False, "error": f"Stage must be one of: {', '.join(sorted(VALID_STAGES))}."}
    with _connect() as conn:
        row = conn.execute("SELECT candidate_id, full_name FROM candidates WHERE candidate_id = ?", (candidate_id,)).fetchone()
        if not row:
            return {"ok": False, "error": f"Candidate '{candidate_id}' not found."}
        if notes:
            conn.execute(
                "UPDATE candidates SET stage = ?, notes = ?, updated_at = ? WHERE candidate_id = ?",
                (st, sanitize_untrusted_text(notes, 500), _utc_iso(), candidate_id),
            )
        else:
            conn.execute(
                "UPDATE candidates SET stage = ?, updated_at = ? WHERE candidate_id = ?",
                (st, _utc_iso(), candidate_id),
            )
        if role_id:
            conn.execute(
                "UPDATE role_matches SET stage = ? WHERE role_id = ? AND candidate_id = ?",
                (st, role_id, candidate_id),
            )
        conn.commit()
    return {"ok": True, "candidate_id": candidate_id, "full_name": row["full_name"], "stage": st}


def count_candidates() -> int:
    with _connect() as conn:
        row = conn.execute("SELECT COUNT(*) FROM candidates").fetchone()
    return int(row[0] or 0) if row else 0


# ── Role <-> Candidate Matches ───────────────────────────────────────────────────────────────

def save_role_match(role_id: str, candidate_id: str, score_data: dict[str, Any]) -> None:
    with _connect() as conn:
        conn.execute(
            """
            INSERT INTO role_matches (
                role_id, candidate_id, match_score, tier,
                matched_must_haves, missing_must_haves, why_fit, gaps_and_risks,
                screening_questions, outreach_angle, geo_fit, injection_flagged, stage, scored_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(role_id, candidate_id) DO UPDATE SET
                match_score=excluded.match_score,
                tier=excluded.tier,
                matched_must_haves=excluded.matched_must_haves,
                missing_must_haves=excluded.missing_must_haves,
                why_fit=excluded.why_fit,
                gaps_and_risks=excluded.gaps_and_risks,
                screening_questions=excluded.screening_questions,
                outreach_angle=excluded.outreach_angle,
                geo_fit=excluded.geo_fit,
                injection_flagged=excluded.injection_flagged,
                scored_at=excluded.scored_at
            """,
            (
                role_id,
                candidate_id,
                max(0, min(100, int(score_data.get("match_score") or 0))),
                str(score_data.get("tier") or "stretch")[:24],
                json.dumps(_clean_str_list(score_data.get("matched_must_haves"), max_items=12), ensure_ascii=False),
                json.dumps(_clean_str_list(score_data.get("missing_must_haves"), max_items=12), ensure_ascii=False),
                sanitize_untrusted_text(str(score_data.get("why_fit") or ""), 240),
                sanitize_untrusted_text(str(score_data.get("gaps_and_risks") or ""), 240),
                json.dumps(_clean_str_list(score_data.get("screening_questions"), max_items=4, max_chars=200), ensure_ascii=False),
                sanitize_untrusted_text(str(score_data.get("outreach_angle") or ""), 240),
                str(score_data.get("geo_fit") or "unknown")[:32],
                1 if score_data.get("injection_flagged") else 0,
                str(score_data.get("stage") or "new")[:24],
                _utc_iso(),
            ),
        )
        conn.commit()


# ── Active Shortlist & Session Chat Resolution ───────────────────────────────────────────────

def resolve_chat_id_for_thread(thread_key: str) -> str:
    tkey = (thread_key or "").strip()
    if not tkey or tkey == "default" or os.environ.get("RECRUITER_DB_PATH", "").strip():
        return ""
    try:
        from gateway.session_context import get_session_env

        cid = str(get_session_env("HERMES_SESSION_CHAT_ID", "") or "").strip()
        if cid and not cid.startswith("local-"):
            return cid
    except Exception:
        pass
    return ""


def _row_merge_key(row: dict[str, Any]) -> str:
    cid = str(row.get("candidate_id") or "").strip()
    if cid:
        return f"cid:{cid}"
    li = _canonical_url_key(str(row.get("linkedin_url") or row.get("profile_url") or ""))
    if li:
        return f"li:{li}"
    em = str(row.get("email") or "").strip().lower()
    if em:
        return f"em:{em}"
    nm = re.sub(r"\s+", " ", str(row.get("full_name") or row.get("name") or "").strip().lower())
    comp = re.sub(r"\s+", " ", str(row.get("current_company") or row.get("company_name") or "").strip().lower())
    return f"nm:{nm}|{comp}" if (nm or comp) else ""


def merge_candidate_rows(
    existing: list[dict[str, Any]],
    incoming: list[dict[str, Any]],
    *,
    prefer_incoming: bool = False,
) -> list[dict[str, Any]]:
    merged: dict[str, dict[str, Any]] = {}
    order: list[str] = []
    for idx, row in enumerate([*existing, *incoming]):
        if not isinstance(row, dict):
            continue
        key = _row_merge_key(row) or f"anon:{idx}"
        if key not in merged:
            merged[key] = dict(row)
            order.append(key)
        else:
            prev = merged[key]
            combined = dict(prev)
            for k, v in row.items():
                if v not in (None, "", [], {}):
                    if k == "match_score":
                        try:
                            combined[k] = max(int(prev.get(k) or 0), int(v))
                        except (TypeError, ValueError):
                            combined[k] = v
                    elif prefer_incoming or not prev.get(k):
                        combined[k] = v
            merged[key] = combined
    out = [merged[k] for k in order]
    if any(isinstance(r.get("match_score"), (int, float)) for r in out):
        out.sort(key=lambda r: int(r.get("match_score") or 0), reverse=True)
    return out


_AUTO_APPEND_WINDOW_SEC = 180.0


def save_active_list(
    *,
    thread_key: str,
    list_name: str,
    list_kind: str = "candidates",
    rows: list[dict[str, Any]],
    role_id: str = "",
    source_query: str = "",
    append: bool = False,
    replace: bool = False,
    prefer_incoming: bool = False,
    chat_id: str = "",
    delivered_via: str = "",
) -> dict[str, Any]:
    tkey = (thread_key or "default").strip() or "default"
    now = time.time()
    prev = get_active_list(tkey)
    same_burst = bool(
        not replace
        and prev
        and prev.get("rows")
        and prev.get("list_kind") == list_kind
        and (now - float(prev.get("updated_at") or 0.0)) <= _AUTO_APPEND_WINDOW_SEC
    )
    do_merge = bool(append or same_burst)
    final_rows = list(rows)
    final_query = source_query
    if do_merge and prev and prev.get("rows"):
        final_rows = merge_candidate_rows(prev["rows"], final_rows, prefer_incoming=prefer_incoming)
        prev_q = str(prev.get("source_query") or "").strip()
        if prev_q and source_query and source_query not in prev_q:
            final_query = f"{prev_q} + {source_query}"
    cid = (chat_id or "").strip() or resolve_chat_id_for_thread(tkey)
    dvia = (delivered_via or ("cron" if tkey.startswith("local-") else "chat")).strip()
    final_name = sanitize_untrusted_text(list_name or f"Candidates ({len(final_rows)})", 90)
    if do_merge:
        base_label = re.sub(r"\s*\(\d+\)\s*$", "", final_name).strip() or "Candidates"
        final_name = f"{base_label} ({len(final_rows)})"
    with _connect() as conn:
        conn.execute(
            """
            INSERT INTO active_lists (thread_key, list_name, list_kind, role_id, source_query, rows_json, chat_id, delivered_via, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(thread_key) DO UPDATE SET
                list_name=excluded.list_name,
                list_kind=excluded.list_kind,
                role_id=CASE WHEN excluded.role_id != '' THEN excluded.role_id ELSE active_lists.role_id END,
                source_query=excluded.source_query,
                rows_json=excluded.rows_json,
                chat_id=CASE WHEN excluded.chat_id != '' THEN excluded.chat_id ELSE active_lists.chat_id END,
                delivered_via=CASE WHEN excluded.delivered_via != '' THEN excluded.delivered_via ELSE active_lists.delivered_via END,
                updated_at=excluded.updated_at
            """,
            (
                tkey,
                final_name,
                list_kind,
                role_id,
                sanitize_untrusted_text(final_query, 300),
                json.dumps(final_rows, ensure_ascii=False),
                cid,
                dvia,
                time.time(),
            ),
        )
        conn.commit()
    return {"thread_key": tkey, "list_name": final_name, "list_kind": list_kind, "role_id": role_id, "count": len(final_rows)}


def get_active_list(thread_key: str) -> dict[str, Any] | None:
    tkey = (thread_key or "default").strip() or "default"
    with _connect() as conn:
        row = conn.execute("SELECT * FROM active_lists WHERE thread_key = ?", (tkey,)).fetchone()
    if not row:
        return None
    return {
        "thread_key": row["thread_key"],
        "list_name": row["list_name"],
        "list_kind": row["list_kind"],
        "role_id": row["role_id"],
        "source_query": row["source_query"],
        "chat_id": row["chat_id"],
        "delivered_via": row["delivered_via"],
        "rows": _json_list(row["rows_json"]),
        "updated_at": row["updated_at"],
    }


def get_active_list_for_chat(thread_key: str, *, list_key: str = "") -> dict[str, Any] | None:
    if list_key and list_key.strip():
        return get_active_list(list_key.strip())
    direct = get_active_list(thread_key)
    if direct and direct.get("rows"):
        return direct
    cid = resolve_chat_id_for_thread(thread_key)
    with _connect() as conn:
        row = None
        if cid:
            row = conn.execute(
                "SELECT * FROM active_lists WHERE chat_id = ? ORDER BY updated_at DESC LIMIT 1",
                (cid,),
            ).fetchone()
        if row is None:
            row = conn.execute("SELECT * FROM active_lists ORDER BY updated_at DESC LIMIT 1").fetchone()
    if not row:
        return None
    return {
        "thread_key": row["thread_key"],
        "list_name": row["list_name"],
        "list_kind": row["list_kind"],
        "role_id": row["role_id"],
        "source_query": row["source_query"],
        "chat_id": row["chat_id"],
        "delivered_via": row["delivered_via"],
        "rows": _json_list(row["rows_json"]),
        "updated_at": row["updated_at"],
    }


def list_saved_lists(*, limit: int = 15, chat_id: str = "") -> list[dict[str, Any]]:
    with _connect() as conn:
        if chat_id:
            rows = conn.execute(
                "SELECT thread_key, list_name, list_kind, role_id, source_query, delivered_via, rows_json, updated_at "
                "FROM active_lists WHERE chat_id = ? OR chat_id = '' ORDER BY updated_at DESC LIMIT ?",
                (chat_id, int(limit or 15)),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT thread_key, list_name, list_kind, role_id, source_query, delivered_via, rows_json, updated_at "
                "FROM active_lists ORDER BY updated_at DESC LIMIT ?",
                (int(limit or 15),),
            ).fetchall()
    return [
        {
            "list_key": r["thread_key"],
            "list_name": r["list_name"],
            "list_kind": r["list_kind"],
            "role_id": r["role_id"],
            "source_query": r["source_query"],
            "delivered_via": r["delivered_via"],
            "count": len(_json_list(r["rows_json"])),
            "updated_at": r["updated_at"],
        }
        for r in rows
    ]


# ── Seen Deduplication (Candidates & Email Messages) ─────────────────────────────────────────

def filter_unseen_candidates(rows: list[dict[str, Any]], *, role_id: str = "", lookback_days: int = 30) -> tuple[list[dict[str, Any]], int]:
    cutoff = time.time() - max(1, int(lookback_days or 30)) * 86400.0
    with _connect() as conn:
        if role_id:
            seen = {
                str(r[0])
                for r in conn.execute(
                    "SELECT seen_key FROM seen_candidates WHERE role_id = ? AND last_seen_at >= ?",
                    (role_id, cutoff),
                ).fetchall()
            }
        else:
            seen = {
                str(r[0])
                for r in conn.execute(
                    "SELECT seen_key FROM seen_candidates WHERE last_seen_at >= ?",
                    (cutoff,),
                ).fetchall()
            }
    kept: list[dict[str, Any]] = []
    dropped = 0
    for r in rows:
        k = _row_merge_key(r)
        if k and k in seen:
            dropped += 1
        else:
            kept.append(r)
    return kept, dropped


def mark_candidates_seen(rows: list[dict[str, Any]], *, role_id: str = "", verdict: str = "surfaced") -> int:
    now = time.time()
    count = 0
    with _connect() as conn:
        for r in rows:
            k = _row_merge_key(r)
            if not k:
                continue
            conn.execute(
                """
                INSERT INTO seen_candidates (seen_key, role_id, platform, profile_url, full_name, verdict, first_seen_at, last_seen_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(seen_key) DO UPDATE SET
                    last_seen_at=excluded.last_seen_at,
                    verdict=excluded.verdict
                """,
                (
                    k,
                    role_id,
                    str(r.get("source") or r.get("platform") or "")[:32],
                    str(r.get("linkedin_url") or r.get("profile_url") or "")[:300],
                    sanitize_untrusted_text(str(r.get("full_name") or ""), 100),
                    verdict[:32],
                    now,
                    now,
                ),
            )
            count += 1
        conn.commit()
    return count


def is_email_message_seen(message_id: str) -> bool:
    mid = (message_id or "").strip()
    if not mid:
        return False
    with _connect() as conn:
        row = conn.execute("SELECT 1 FROM seen_email_messages WHERE message_id = ?", (mid,)).fetchone()
    return row is not None


def mark_email_message_seen(message_id: str, *, provider: str = "gmail", subject: str = "", sender: str = "", candidate_ids: list[str] | None = None) -> None:
    mid = (message_id or "").strip()
    if not mid:
        return
    with _connect() as conn:
        conn.execute(
            """
            INSERT INTO seen_email_messages (message_id, provider, subject, sender, candidate_ids, processed_at)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(message_id) DO UPDATE SET
                candidate_ids=excluded.candidate_ids,
                processed_at=excluded.processed_at
            """,
            (
                mid,
                provider[:24],
                sanitize_untrusted_text(subject, 200),
                sanitize_untrusted_text(sender, 160),
                json.dumps(list(candidate_ids or []), ensure_ascii=False),
                time.time(),
            ),
        )
        conn.commit()


# ── Identity Cache & Daily Budget Ledger ─────────────────────────────────────────────────────

def make_identity_key(kind: str, *, linkedin_url: str = "", domain: str = "", full_name: str = "", email: str = "") -> str:
    if email:
        return f"{kind}:em:{email.strip().lower()}"
    li = _canonical_url_key(linkedin_url)
    if li:
        return f"{kind}:li:{li}"
    dom = normalize_domain(domain)
    nm = re.sub(r"\s+", " ", (full_name or "").strip().lower())
    return f"{kind}:nm:{nm}|{dom}"


def cache_get(cache_key: str) -> dict[str, Any] | None:
    if not cache_key:
        return None
    now = time.time()
    with _connect() as conn:
        row = conn.execute(
            "SELECT payload_json, expires_at FROM identity_cache WHERE cache_key = ?",
            (cache_key,),
        ).fetchone()
    if not row or float(row["expires_at"] or 0) <= now:
        return None
    try:
        data = json.loads(row["payload_json"])
        return data if isinstance(data, dict) else None
    except Exception:
        return None


def cache_put(cache_key: str, kind: str, payload: dict[str, Any], *, ttl_sec: int = TTL_PROFILE_SEC) -> None:
    if not cache_key or not isinstance(payload, dict):
        return
    now = time.time()
    with _connect() as conn:
        conn.execute(
            """
            INSERT INTO identity_cache (cache_key, kind, payload_json, expires_at, updated_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(cache_key) DO UPDATE SET
                payload_json=excluded.payload_json,
                expires_at=excluded.expires_at,
                updated_at=excluded.updated_at
            """,
            (cache_key, kind, json.dumps(payload, ensure_ascii=False), now + max(60, int(ttl_sec)), now),
        )
        conn.commit()


def _daily_cap_usd() -> float:
    raw = get_env_var("RECRUITER_DAILY_CAP_USD", "").strip().lower()
    if not raw or raw in {"0", "0.0", "0.00", "none", "off", "false", "unlimited"}:
        return 0.0
    try:
        val = float(raw)
        return val if val > 0.0 else 0.0
    except ValueError:
        return 0.0


def get_daily_spend_usd() -> float:
    today = _today_utc()
    with _connect() as conn:
        row = conn.execute(
            "SELECT SUM(CASE WHEN actual_usd > 0 THEN actual_usd ELSE estimated_usd END) FROM spend_ledger WHERE day_utc = ?",
            (today,),
        ).fetchone()
    return float(row[0] or 0.0) if row else 0.0


def check_budget_allows(estimated_usd: float) -> tuple[bool, str]:
    cap = _daily_cap_usd()
    if cap <= 0.0:
        return True, ""
    spent = get_daily_spend_usd()
    if spent + max(0.0, float(estimated_usd or 0.0)) > cap:
        return False, f"Daily data sourcing budget cap (${cap:.2f}) reached (spent today: ${spent:.2f})."
    return True, ""


def record_spend(endpoint: str, *, estimated_usd: float = 0.0, actual_usd: float = 0.0, thread_key: str = "") -> None:
    with _connect() as conn:
        conn.execute(
            "INSERT INTO spend_ledger (day_utc, endpoint, estimated_usd, actual_usd, thread_key, created_at) VALUES (?, ?, ?, ?, ?, ?)",
            (_today_utc(), endpoint[:120], float(estimated_usd or 0.0), float(actual_usd or 0.0), thread_key[:120], time.time()),
        )
        conn.commit()


# ── Built-in One-Shot Preview / Confirmation Tokens ──────────────────────────────────────────

def _confirmation_payload_hash(action_type: str, canonical_payload: dict[str, Any]) -> str:
    blob = json.dumps({"action_type": action_type, "payload": canonical_payload}, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def stage_confirmation(
    action_type: str,
    canonical_payload: dict[str, Any],
    preview: dict[str, Any],
    *,
    ttl_sec: int = CONFIRM_TOKEN_TTL_SEC,
) -> dict[str, Any]:
    """Create a one-shot confirmation token bound to exact action parameters."""
    now = time.time()
    ttl = max(60, int(ttl_sec or CONFIRM_TOKEN_TTL_SEC))
    token = f"rc_confirm_{secrets.token_hex(8)}"
    payload_hash = _confirmation_payload_hash(action_type, canonical_payload)
    with _connect() as conn:
        conn.execute("DELETE FROM pending_confirmations WHERE expires_at < ?", (now,))
        conn.execute(
            """
            INSERT INTO pending_confirmations (token, action_type, payload_hash, preview_json, expires_at, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (token, action_type, payload_hash, json.dumps(preview, ensure_ascii=False), now + ttl, now),
        )
        conn.commit()
    return {
        "ok": False,
        "confirmation_required": True,
        "action_type": action_type,
        "confirm_token": token,
        "expires_in_seconds": ttl,
        "preview": preview,
        "instructions": (
            "Show this preview to the user and ask for explicit approval before proceeding. "
            "After the user approves, re-run this exact tool call with confirm_token set to the token above."
        ),
    }


def consume_confirmation(
    token: str,
    action_type: str,
    canonical_payload: dict[str, Any],
) -> tuple[bool, str]:
    """Atomically verify and consume a staged one-shot confirmation token."""
    tok = (token or "").strip()
    if not tok:
        return False, "Missing confirm_token."
    expected_hash = _confirmation_payload_hash(action_type, canonical_payload)
    now = time.time()
    with _connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(
            "SELECT action_type, payload_hash, expires_at FROM pending_confirmations WHERE token = ?",
            (tok,),
        ).fetchone()
        if not row:
            conn.commit()
            return False, "Invalid or already used confirm_token. Run without confirm_token first to generate a fresh preview."
        if float(row["expires_at"]) < now:
            conn.execute("DELETE FROM pending_confirmations WHERE token = ?", (tok,))
            conn.commit()
            return False, "That confirm_token expired. Run without confirm_token first to generate a fresh preview."
        if str(row["action_type"]) != action_type or str(row["payload_hash"]) != expected_hash:
            conn.commit()
            return False, "Action parameters changed since preview — confirm_token does not match. Run without confirm_token to preview the updated action."
        conn.execute("DELETE FROM pending_confirmations WHERE token = ?", (tok,))
        conn.commit()
    return True, ""
