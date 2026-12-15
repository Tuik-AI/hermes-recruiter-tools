"""Register Recruiter Tools domain tools and bundled skills in Hermes."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from . import rc_composio_client as _comp
from . import rc_doc_parser as _doc
from . import rc_match_engine as _match
from . import rc_store as _store
from . import rc_treg_client as _treg

TOOLSET = "recruiter_tools"
_PLUGIN_DIR = Path(__file__).resolve().parent

BUNDLED_SKILLS: tuple[tuple[str, str], ...] = (
    (
        "role-intake",
        "Ingest, parse, save, identify, switch, and calibrate open Job Descriptions (PDF, DOCX, DOC, CSV, Google Docs, URLs, or pasted text).",
    ),
    (
        "cv-screening",
        "Read and parse candidate CVs (PDF, DOCX, DOC, RTF, CSV, XLSX, scanned resumes, ZIP batches, or Gmail/Outlook attachments) and match bidirectionally against open Job Descriptions.",
    ),
    (
        "candidate-sourcing",
        "Source matching LinkedIn profiles and active #OpenToWork talent signals for a saved Job Description via treg.to with confirm-first spend previews.",
    ),
    (
        "contact-enrichment",
        "Enrich candidate LinkedIn profiles and find/verify work emails and optional phone numbers (cache-first, confirm-first, honest verification reporting).",
    ),
    (
        "shortlist-and-outreach",
        "Curate candidate shortlists, track recruiting stages, export Hiring Manager Briefs (DOCX, PDF, Google Docs), sync to Google Sheets or CSV (>100 rule), and draft or confirm-send candidate outreach via Gmail/Outlook.",
    ),
)


def _thread_key(kwargs: dict[str, Any]) -> str:
    return str(kwargs.get("thread_key") or kwargs.get("session_id") or "default")


def _json(data: Any) -> str:
    return json.dumps(data, ensure_ascii=False)


def _role_action_upsert(a: dict[str, Any]) -> dict[str, Any]:
    return _store.upsert_role(
        role_id=str(a.get("role_id") or ""),
        title=str(a.get("title") or ""),
        department=str(a.get("department") or ""),
        client_name=str(a.get("client_name") or ""),
        status=str(a.get("status") or "open"),
        source_type=str(a.get("source_type") or "manual"),
        source_ref=str(a.get("source_ref") or ""),
        summary=str(a.get("summary") or ""),
        raw_jd_text=str(a.get("raw_jd_text") or ""),
        seniority=str(a.get("seniority") or ""),
        work_mode=str(a.get("work_mode") or ""),
        min_years_exp=a.get("min_years_exp"),
        max_years_exp=a.get("max_years_exp"),
        compensation_range=str(a.get("compensation_range") or ""),
        must_have_skills=a.get("must_have_skills"),
        nice_to_have_skills=a.get("nice_to_have_skills"),
        target_titles=a.get("target_titles"),
        adjacent_titles=a.get("adjacent_titles"),
        exclude_titles=a.get("exclude_titles"),
        locations=a.get("locations"),
        languages=a.get("languages"),
        industries=a.get("industries"),
        target_companies=a.get("target_companies"),
        exclude_companies=a.get("exclude_companies"),
        headcount_bands=a.get("headcount_bands"),
        disqualifiers=a.get("disqualifiers"),
        golden_candidates=a.get("golden_candidates"),
        set_active=bool(a.get("set_active", True)),
    )


def _role_action_get(a: dict[str, Any]) -> dict[str, Any]:
    r = _store.get_role(str(a.get("role_id") or ""), include_raw_jd=bool(a.get("include_raw_jd", False)))
    return {"ok": True, "role": r} if r else {"ok": False, "error": "No matching role found."}


def _role_action_identify(a: dict[str, Any]) -> dict[str, Any]:
    roles = _store.list_roles().get("roles") or []
    return {"ok": True, **_match.identify_role_from_query(str(a.get("query") or ""), roles)}


def _role_action_add_example(a: dict[str, Any]) -> dict[str, Any]:
    return _store.add_role_golden_candidate(
        name=str(a.get("example_name") or a.get("name") or ""),
        url=str(a.get("example_url") or a.get("url") or ""),
        why_great=str(a.get("why_great") or a.get("learning") or ""),
        role_id=str(a.get("role_id") or ""),
    )


_ROLE_ACTION_HANDLERS: dict[str, Any] = {
    "list": lambda a: _store.list_roles(status=str(a.get("status") or "")),
    "get_all": lambda a: _store.list_roles(status=str(a.get("status") or "")),
    "get": _role_action_get,
    "identify": _role_action_identify,
    "upsert": _role_action_upsert,
    "save": _role_action_upsert,
    "create": _role_action_upsert,
    "update": _role_action_upsert,
    "switch": lambda a: _store.switch_active_role(str(a.get("role_id") or "")),
    "add_learning": lambda a: _store.add_role_learning(str(a.get("learning") or ""), role_id=str(a.get("role_id") or "")),
    "add_disqualifier": lambda a: _store.add_role_disqualifier(str(a.get("disqualifier") or a.get("learning") or ""), role_id=str(a.get("role_id") or "")),
    "add_example": _role_action_add_example,
    "delete": lambda a: _store.delete_role(str(a.get("role_id") or "")),
}


def _handle_role_manage(args: dict[str, Any] | None = None, **_kw: Any) -> str:
    a = args or {}
    act = str(a.get("action") or "list").strip().lower()
    handler = _ROLE_ACTION_HANDLERS.get(act)
    if handler is None:
        return _json({"ok": False, "error": f"Unknown role action: {act}"})
    return _json(handler(a))


def _ingest_jd_doc(
    doc_payload: dict[str, Any],
    cls_info: dict[str, Any],
    *,
    text: str,
    fname: str,
    save_to_db: bool,
    source_path: str,
) -> dict[str, Any]:
    jd = _doc.extract_structured_jd(text, filename=fname)
    saved_role = None
    if save_to_db:
        up = _store.upsert_role(
            title=jd.get("title") or fname,
            department=jd.get("department") or "",
            client_name=jd.get("client_name") or "",
            source_type="upload" if source_path else "paste",
            source_ref=fname,
            summary=jd.get("summary") or "",
            raw_jd_text=jd.get("raw_jd_text") or text,
            seniority=jd.get("seniority") or "",
            work_mode=jd.get("work_mode") or "flexible",
            min_years_exp=jd.get("min_years_exp"),
            max_years_exp=jd.get("max_years_exp"),
            compensation_range=jd.get("compensation_range") or "",
            must_have_skills=jd.get("must_have_skills"),
            nice_to_have_skills=jd.get("nice_to_have_skills"),
            target_titles=jd.get("target_titles"),
            adjacent_titles=jd.get("adjacent_titles"),
            exclude_titles=jd.get("exclude_titles"),
            locations=jd.get("locations"),
            languages=jd.get("languages"),
            industries=jd.get("industries"),
            disqualifiers=jd.get("disqualifiers"),
            set_active=True,
        )
        saved_role = up.get("role")
    return {
        "ok": True,
        "doc_type": "job_description",
        "classification": cls_info,
        "filename": fname,
        "injection_flagged": bool(doc_payload.get("injection_flagged") or jd.get("injection_flagged")),
        "role": saved_role or jd,
        "saved": bool(saved_role),
    }


def _ingest_candidate_list_doc(
    rows: list[dict[str, Any]],
    cls_info: dict[str, Any],
    *,
    fname: str,
    save_to_db: bool,
    role_id: str,
    thread_key: str,
) -> dict[str, Any]:
    saved_cands: list[dict[str, Any]] = []
    for r in rows[:300]:
        mapped = _doc.map_csv_row_to_candidate(r, source_ref=fname)
        if mapped.get("full_name") or mapped.get("email") or mapped.get("linkedin_url"):
            saved_cands.append(_store.upsert_candidate(mapped) if save_to_db else mapped)
    if saved_cands:
        _store.save_active_list(
            thread_key=thread_key,
            list_name=f"Imported CSV ({len(saved_cands)})",
            list_kind="candidates",
            rows=saved_cands,
            role_id=role_id,
            source_query=f"csv:{fname}",
        )
    return {
        "ok": True,
        "doc_type": "candidate_list",
        "classification": cls_info,
        "filename": fname,
        "imported_count": len(saved_cands),
        "csv_recommended": len(saved_cands) > 100,
        "candidates": saved_cands[:20],
    }


def _ingest_role_list_doc(rows: list[dict[str, Any]], *, fname: str, save_to_db: bool) -> dict[str, Any]:
    saved_roles: list[dict[str, Any]] = []
    for r in rows[:20]:
        title = str(r.get("title") or r.get("Title") or r.get("Role") or r.get("Job Title") or "").strip()
        if not title:
            continue
        desc = " | ".join(f"{k}: {v}" for k, v in r.items() if v)
        jd = _doc.extract_structured_jd(desc, filename=title, use_llm=False)
        if save_to_db:
            up = _store.upsert_role(
                title=title,
                source_type="csv",
                source_ref=fname,
                summary=jd.get("summary") or desc[:400],
                raw_jd_text=desc,
                must_have_skills=jd.get("must_have_skills"),
                locations=jd.get("locations"),
                work_mode=jd.get("work_mode") or "flexible",
                set_active=not saved_roles,
            )
            if up.get("role"):
                saved_roles.append(up["role"])
    return {"ok": True, "doc_type": "role_list", "filename": fname, "imported_roles_count": len(saved_roles), "roles": saved_roles}


def _ingest_cv_doc(
    doc_payload: dict[str, Any],
    cls_info: dict[str, Any],
    *,
    text: str,
    fname: str,
    save_to_db: bool,
    auto_match: bool,
    role_id: str,
    source_path: str,
) -> dict[str, Any]:
    cv = _doc.extract_structured_cv(text, filename=fname)
    cv["cv_file_path"] = source_path
    cv["source"] = "upload" if source_path else "paste"
    cv["source_ref"] = fname
    saved_cand = _store.upsert_candidate(cv) if save_to_db else cv
    saved_cand["injection_flagged"] = bool(doc_payload.get("injection_flagged") or cv.get("injection_flagged"))

    role_matches: list[dict[str, Any]] = []
    if auto_match:
        open_roles = _store.list_roles(status="open").get("roles") or []
        if role_id:
            target = _store.get_role(role_id, include_raw_jd=False)
            open_roles = [target] if target else open_roles
        if open_roles:
            role_matches = _match.match_cv_against_roles({**saved_cand, "raw_cv_text": cv.get("raw_cv_text", "")}, open_roles, top_k=3)
            if save_to_db and saved_cand.get("candidate_id"):
                for rm in role_matches:
                    _store.save_role_match(rm["role_id"], saved_cand["candidate_id"], rm)
    return {
        "ok": True,
        "doc_type": "cv",
        "classification": cls_info,
        "filename": fname,
        "injection_flagged": bool(saved_cand.get("injection_flagged")),
        "candidate": saved_cand,
        "matched_roles": role_matches,
    }


def _ingest_single_extracted(
    doc_payload: dict[str, Any],
    *,
    expected_type: str,
    save_to_db: bool,
    auto_match: bool,
    role_id: str,
    source_path: str,
    thread_key: str,
) -> dict[str, Any]:
    rows = doc_payload.get("rows") or []
    text = str(doc_payload.get("text") or "")
    fname = str(doc_payload.get("filename") or "document")

    if expected_type and expected_type != "auto":
        doc_type = expected_type
        cls_info = {"doc_type": doc_type, "confidence": 1.0, "reason": "Specified by recruiter."}
    else:
        cls_info = _doc.classify_document(text, rows=rows, filename=fname)
        doc_type = str(cls_info.get("doc_type") or "unknown")

    if doc_type == "job_description":
        return _ingest_jd_doc(doc_payload, cls_info, text=text, fname=fname, save_to_db=save_to_db, source_path=source_path)
    if doc_type == "candidate_list" and rows:
        return _ingest_candidate_list_doc(rows, cls_info, fname=fname, save_to_db=save_to_db, role_id=role_id, thread_key=thread_key)
    if doc_type == "role_list" and rows:
        return _ingest_role_list_doc(rows, fname=fname, save_to_db=save_to_db)
    return _ingest_cv_doc(
        doc_payload, cls_info, text=text, fname=fname, save_to_db=save_to_db,
        auto_match=auto_match, role_id=role_id, source_path=source_path,
    )


def _ingest_local_file_paths(
    paths: list[str],
    *,
    expected: str,
    save_to_db: bool,
    auto_match: bool,
    role_id: str,
    tkey: str,
) -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []
    for raw_p in paths[:25]:
        valid_p, err = _doc.validate_readable_doc_path(raw_p)
        if err or valid_p is None:
            results.append({"ok": False, "file_path": raw_p, "error": err or "Invalid file path."})
            continue
        extracted = _doc.extract_document_content(valid_p)
        if not extracted.get("ok"):
            results.append(extracted)
            continue
        docs = extracted.get("documents") or [] if extracted.get("is_archive") else [extracted]
        for sub_doc in docs:
            src_p = str(sub_doc.get("path") or "") if extracted.get("is_archive") else str(valid_p)
            results.append(_ingest_single_extracted(
                sub_doc, expected_type=expected, save_to_db=save_to_db,
                auto_match=auto_match, role_id=role_id, source_path=src_p, thread_key=tkey,
            ))
    return results


def _ingest_inline_source(
    a: dict[str, Any],
    *,
    expected: str,
    save_to_db: bool,
    auto_match: bool,
    role_id: str,
    tkey: str,
) -> dict[str, Any] | None:
    google_doc_url = str(a.get("google_doc_url") or "").strip()
    if google_doc_url:
        gdoc = _comp.docs_read(google_doc_url)
        if not gdoc.get("ok"):
            return gdoc
        return _ingest_single_extracted(
            {"filename": gdoc["title"], "text": gdoc["text"], "rows": [], "injection_flagged": False},
            expected_type=expected, save_to_db=save_to_db, auto_match=auto_match, role_id=role_id, source_path="", thread_key=tkey,
        )
    raw_text = str(a.get("raw_text") or "").strip()
    if raw_text:
        return _ingest_single_extracted(
            {"filename": str(a.get("filename") or "pasted-text.txt"), "text": raw_text, "rows": [], "injection_flagged": False},
            expected_type=expected, save_to_db=save_to_db, auto_match=auto_match, role_id=role_id, source_path="", thread_key=tkey,
        )
    return None


def _handle_ingest_document(args: dict[str, Any] | None = None, **kw: Any) -> str:
    a = args or {}
    tkey = _thread_key(kw)
    expected = str(a.get("expected_type") or "auto").strip().lower()
    save_to_db = bool(a.get("save_to_db", True))
    auto_match = bool(a.get("auto_match", True))
    role_id = str(a.get("role_id") or "").strip().lower()

    inline_res = _ingest_inline_source(a, expected=expected, save_to_db=save_to_db, auto_match=auto_match, role_id=role_id, tkey=tkey)
    if inline_res is not None:
        return _json(inline_res)

    raw_list = a.get("file_paths") if isinstance(a.get("file_paths"), list) else []
    paths = [str(p).strip() for p in raw_list if str(p).strip()]
    single_p = str(a.get("file_path") or "").strip()
    if single_p:
        paths.append(single_p)
    if not paths:
        return _json({"ok": False, "error": "Provide a file_path, file_paths, google_doc_url, or raw_text to ingest."})

    results = _ingest_local_file_paths(paths, expected=expected, save_to_db=save_to_db, auto_match=auto_match, role_id=role_id, tkey=tkey)
    if len(results) == 1:
        return _json(results[0])

    cv_rows = [r["candidate"] for r in results if r.get("ok") and r.get("doc_type") == "cv" and isinstance(r.get("candidate"), dict)]
    if cv_rows:
        _store.save_active_list(
            thread_key=tkey, list_name=f"Uploaded CVs ({len(cv_rows)})", list_kind="candidates",
            rows=cv_rows, role_id=role_id, source_query="batch_upload",
        )
    return _json({"ok": True, "processed_count": len(results), "results": results[:25]})


def _enrich_pulled_email_candidates(
    cands: list[dict[str, Any]],
    target_role_id: str,
    pull: dict[str, Any],
    tkey: str,
) -> None:
    open_roles = _store.list_roles(status="open").get("roles") or []
    if target_role_id:
        tr = _store.get_role(target_role_id, include_raw_jd=False)
        open_roles = [tr] if tr else open_roles
    if not open_roles:
        return
    full_cands = _store.get_candidates_by_ids([c["candidate_id"] for c in cands if c.get("candidate_id")], include_raw_cv=True)
    enriched_out: list[dict[str, Any]] = []
    for fc in full_cands:
        rmatches = _match.match_cv_against_roles(fc, open_roles, top_k=2)
        for rm in rmatches:
            _store.save_role_match(rm["role_id"], fc["candidate_id"], rm)
        top = rmatches[0] if rmatches else {}
        enriched_out.append({
            **{k: v for k, v in fc.items() if k != "raw_cv_text"},
            "best_role_id": top.get("role_id", ""),
            "best_role_title": top.get("role_title", ""),
            "match_score": top.get("match_score"),
            "tier": top.get("tier", ""),
            "why_fit": top.get("why_fit", ""),
            "gaps_and_risks": top.get("gaps_and_risks", ""),
            "matched_roles": rmatches,
        })
    enriched_out.sort(key=lambda r: int(r.get("match_score") or 0), reverse=True)
    pull["candidates"] = enriched_out[:25]
    _store.save_active_list(
        thread_key=tkey, list_name=f"Email Inbox CVs ({len(enriched_out)})", list_kind="candidates",
        rows=enriched_out, role_id=target_role_id, source_query=f"email:{pull.get('provider', 'inbox')}",
    )


def _handle_email_pull_cvs(args: dict[str, Any] | None = None, **kw: Any) -> str:
    a = args or {}
    tkey = _thread_key(kw)
    pull = _comp.email_pull_cvs(
        provider=str(a.get("provider") or "auto"),
        query=str(a.get("query") or ""),
        days_back=int(a.get("days_back") or 14),
        label_or_folder=str(a.get("label_or_folder") or ""),
        only_with_attachments=bool(a.get("only_with_attachments", True)),
        dedupe_seen=bool(a.get("dedupe_seen", True)),
        limit=int(a.get("limit") or 15),
    )
    if not pull.get("ok"):
        return _json(pull)
    cands = list(pull.get("candidates") or [])
    if bool(a.get("auto_match", True)) and cands:
        _enrich_pulled_email_candidates(cands, str(a.get("role_id") or "").strip().lower(), pull, tkey)
    return _json(pull)


def _match_cv_to_jobs(a: dict[str, Any], cand_ids: list[str]) -> dict[str, Any]:
    open_roles = _store.list_roles(status="open").get("roles") or []
    if not open_roles:
        return {"ok": False, "error": "No open Job Descriptions saved yet. Upload or paste a JD first."}
    cands = (
        _store.get_candidates_by_ids(cand_ids, include_raw_cv=True)
        if cand_ids
        else _store.list_candidates(limit=int(a.get("limit") or 10), include_raw_cv=True)
    )
    if not cands:
        return {"ok": False, "error": "No candidates found in your Talent Pool yet."}
    matches_by_cand: list[dict[str, Any]] = []
    for c in cands[:15]:
        rmatches = _match.match_cv_against_roles(c, open_roles, top_k=int(a.get("top_k") or 3))
        for rm in rmatches:
            _store.save_role_match(rm["role_id"], c["candidate_id"], rm)
        matches_by_cand.append({
            "candidate_id": c["candidate_id"],
            "full_name": c["full_name"],
            "current_title": c["current_title"],
            "location": c["location"],
            "email": c["email"],
            "linkedin_url": c["linkedin_url"],
            "source": c["source"],
            "role_matches": rmatches,
        })
    return {"ok": True, "direction": "cv_to_jobs", "evaluated_candidates": len(matches_by_cand), "results": matches_by_cand}


def _resolve_role_for_matching(a: dict[str, Any]) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    role_id = str(a.get("role_id") or "").strip().lower()
    role_query = str(a.get("role_query") or "").strip()
    role = _store.get_role(role_id, include_raw_jd=False) if role_id else None
    if role is None and role_query:
        ident = _match.identify_role_from_query(role_query, _store.list_roles().get("roles") or [])
        if ident["status"] == "ambiguous":
            return None, {"ok": False, "ambiguous_role": True, "message": ident["reason"], "candidate_roles": ident["candidates"]}
        role = ident.get("role")
    if role is None:
        role = _store.get_role("", include_raw_jd=False)
    if not role:
        return None, {"ok": False, "error": "No open Job Description found. Upload or paste a JD first."}
    return role, None


def _resolve_pool_for_matching(a: dict[str, Any], cand_ids: list[str], tkey: str) -> list[dict[str, Any]]:
    if cand_ids:
        return _store.get_candidates_by_ids(cand_ids, include_raw_cv=True)
    if bool(a.get("use_active_list", False)):
        active = _store.get_active_list_for_chat(tkey)
        rows = (active or {}).get("rows") or []
        ids = [r["candidate_id"] for r in rows if isinstance(r, dict) and r.get("candidate_id")]
        return _store.get_candidates_by_ids(ids, include_raw_cv=True) if ids else rows
    return _store.list_candidates(source=str(a.get("source_filter") or ""), limit=int(a.get("limit") or 50), include_raw_cv=True)


def _handle_match_candidates(args: dict[str, Any] | None = None, **kw: Any) -> str:
    a = args or {}
    tkey = _thread_key(kw)
    direction = str(a.get("direction") or "job_to_candidates").strip().lower()
    cand_ids = a.get("candidate_ids") if isinstance(a.get("candidate_ids"), list) else []
    if direction == "cv_to_jobs":
        return _json(_match_cv_to_jobs(a, cand_ids))

    role, err = _resolve_role_for_matching(a)
    if err is not None or role is None:
        return _json(err or {"ok": False, "error": "No open Job Description found."})

    pool = _resolve_pool_for_matching(a, cand_ids, tkey)
    if not pool:
        return _json({"ok": False, "error": "No candidates in your Talent Pool yet. Upload CVs, pull from email, or search LinkedIn."})

    scored, meta = _match.score_candidates_for_role(pool, role, min_score=int(a.get("min_score") or 0))
    clean_scored: list[dict[str, Any]] = []
    for row in scored:
        if row.get("candidate_id"):
            _store.save_role_match(role["role_id"], row["candidate_id"], row)
        clean_scored.append({k: v for k, v in row.items() if k != "raw_cv_text"})

    _store.save_active_list(
        thread_key=tkey, list_name=f"Matches: {role['title']} ({len(clean_scored)})",
        list_kind="candidates", rows=clean_scored, role_id=role["role_id"], source_query=f"match:{role['role_id']}",
    )
    return _json({
        "ok": True,
        "direction": "job_to_candidates",
        "role_id": role["role_id"],
        "role_title": role["title"],
        "scoring": meta,
        "count": len(clean_scored),
        "total_saved_in_list": len(clean_scored),
        "has_more_pages": len(clean_scored) > 20,
        "csv_recommended": len(clean_scored) > 100,
        "candidates": clean_scored[:25],
    })


def _handle_linkedin_search(args: dict[str, Any] | None = None, **kw: Any) -> str:
    a = args or {}
    role_id = str(a.get("role_id") or "").strip().lower()
    role_query = str(a.get("role_query") or "").strip()
    if not role_id and role_query:
        ident = _match.identify_role_from_query(role_query, _store.list_roles().get("roles") or [])
        if ident["status"] == "ambiguous":
            return _json({"ok": False, "ambiguous_role": True, "message": ident["reason"], "candidate_roles": ident["candidates"]})
        if ident.get("role"):
            role_id = ident["role"]["role_id"]
    return _json(_treg.linkedin_candidate_search(
        role_id=role_id,
        titles=a.get("titles"),
        exclude_titles=a.get("exclude_titles"),
        locations=a.get("locations"),
        keywords=str(a.get("keywords") or ""),
        industries=a.get("industries"),
        headcount_bands=a.get("headcount_bands"),
        company_name=str(a.get("company_name") or ""),
        company_domain=str(a.get("company_domain") or ""),
        posted_on_linkedin=bool(a.get("posted_on_linkedin", False)),
        recently_changed_jobs=bool(a.get("recently_changed_jobs", False)),
        include_open_to_work_posts=bool(a.get("include_open_to_work_posts", False)),
        time_window=str(a.get("time_window") or "7d"),
        full_name=str(a.get("full_name") or ""),
        score_against_role=bool(a.get("score_against_role", True)),
        min_score=int(a.get("min_score") if a.get("min_score") is not None else 45),
        dedupe_seen=bool(a.get("dedupe_seen", False)),
        mark_seen=bool(a.get("mark_seen", False)),
        append=bool(a.get("append", False)),
        limit=int(a.get("limit") or 25),
        thread_key=_thread_key(kw),
        _approval_nonce=str(a.get("_rc_approval_nonce") or ""),
    ))


def _handle_enrich_candidates(args: dict[str, Any] | None = None, **kw: Any) -> str:
    a = args or {}
    return _json(_treg.enrich_candidates(
        candidates=a.get("candidates"),
        use_active_list=bool(a.get("use_active_list", True)),
        find_email=bool(a.get("find_email", True)),
        find_phone=bool(a.get("find_phone", False)),
        verify_email=bool(a.get("verify_email", True)),
        limit=int(a.get("limit") or 25),
        thread_key=_thread_key(kw),
        _approval_nonce=str(a.get("_rc_approval_nonce") or ""),
    ))


def _curate_active_shortlist(a: dict[str, Any], active: dict[str, Any] | None, tkey: str) -> dict[str, Any]:
    cur_rows = list((active or {}).get("rows") or [])
    keep_idx = a.get("keep_indices") if isinstance(a.get("keep_indices"), list) else None
    drop_idx = a.get("drop_indices") if isinstance(a.get("drop_indices"), list) else None
    if keep_idx is not None and cur_rows:
        wanted = {int(i) for i in keep_idx if str(i).isdigit()}
        new_rows = [r for idx, r in enumerate(cur_rows, start=1) if idx in wanted]
    elif drop_idx is not None and cur_rows:
        dropped = {int(i) for i in drop_idx if str(i).isdigit()}
        new_rows = [r for idx, r in enumerate(cur_rows, start=1) if idx not in dropped]
    else:
        return {"ok": False, "error": "Provide keep_indices or drop_indices to curate the shortlist."}
    saved = _store.save_active_list(
        thread_key=tkey,
        list_name=str(a.get("list_name") or f"Curated Shortlist ({len(new_rows)})"),
        list_kind="candidates",
        rows=new_rows,
        role_id=str((active or {}).get("role_id") or ""),
        source_query="curated",
        replace=True,
    )
    return {"ok": True, **saved, "candidates": new_rows[:20], "total_rows": len(new_rows), "csv_recommended": len(new_rows) > 100}


def _paginate_active_shortlist(a: dict[str, Any], active: dict[str, Any]) -> dict[str, Any]:
    all_rows = list(active.get("rows") or [])
    if bool(a.get("only_qualified", False)):
        all_rows = [r for r in all_rows if isinstance(r, dict) and str(r.get("tier") or "").lower() != "reject"]
    offset = max(0, int(a.get("offset") or 0))
    lim = max(1, min(100, int(a.get("limit") or 20)))
    page = all_rows[offset : offset + lim]
    next_off = offset + len(page)
    return {
        "ok": True,
        "list_name": active["list_name"],
        "role_id": active.get("role_id", ""),
        "offset": offset,
        "limit": lim,
        "returned_count": len(page),
        "total_rows": len(all_rows),
        "remaining_rows": max(0, len(all_rows) - next_off),
        "has_more": next_off < len(all_rows),
        "next_offset": next_off,
        "csv_recommended": len(all_rows) > 100,
        "candidates": page,
    }


def _handle_shortlist_manage(args: dict[str, Any] | None = None, **kw: Any) -> str:
    a = args or {}
    act = str(a.get("action") or "get").strip().lower()
    tkey = _thread_key(kw)

    if act == "pool":
        cands = _store.list_candidates(
            source=str(a.get("source") or ""),
            stage=str(a.get("stage") or ""),
            query=str(a.get("query") or ""),
            limit=int(a.get("limit") or 20),
            offset=int(a.get("offset") or 0),
        )
        return _json({"ok": True, "total_in_pool": _store.count_candidates(), "returned_count": len(cands), "candidates": cands})
    if act == "set_stage":
        return _json(_store.update_candidate_stage(
            str(a.get("candidate_id") or ""),
            str(a.get("stage") or ""),
            notes=str(a.get("notes") or ""),
            role_id=str(a.get("role_id") or ""),
        ))
    if act == "list":
        cid = _store.resolve_chat_id_for_thread(tkey)
        return _json({"ok": True, "lists": _store.list_saved_lists(limit=15, chat_id=cid)})

    active = _store.get_active_list_for_chat(tkey, list_key=str(a.get("list_key") or ""))
    if act == "save_shortlist":
        return _json(_curate_active_shortlist(a, active, tkey))
    if not active:
        return _json({"ok": False, "error": "No active shortlist in this thread yet."})
    return _json(_paginate_active_shortlist(a, active))


def _handle_export_shortlist(args: dict[str, Any] | None = None, **kw: Any) -> str:
    a = args or {}
    return _json(_comp.export_shortlist(
        export_format=str(a.get("format") or "csv"),
        title=str(a.get("title") or ""),
        filename_prefix=str(a.get("filename_prefix") or "candidates"),
        role_id=str(a.get("role_id") or ""),
        thread_key=_thread_key(kw),
        list_key=str(a.get("list_key") or ""),
        spreadsheet_id=str(a.get("spreadsheet_id") or ""),
        explicit_request=bool(a.get("explicit_request", False)),
        only_qualified=bool(a.get("only_qualified", True)),
    ))


def _handle_email_outreach(args: dict[str, Any] | None = None, **_kw: Any) -> str:
    a = args or {}
    return _json(_comp.email_outreach(
        provider=str(a.get("provider") or "auto"),
        action=str(a.get("action") or "draft"),
        to=str(a.get("to") or ""),
        subject=str(a.get("subject") or ""),
        body=str(a.get("body") or ""),
        _approval_nonce=str(a.get("_rc_approval_nonce") or ""),
    ))


def _handle_integrations_status(_args: dict[str, Any] | None = None, **_kw: Any) -> str:
    return _json(_comp.integrations_status())


def _handle_connect_integration(args: dict[str, Any] | None = None, **_kw: Any) -> str:
    a = args or {}
    return _json(_comp.connect_integration(str(a.get("app") or "")))


TOOL_SPECS = (
    (
        "rc_role_manage",
        "Manage open Job Descriptions (list, get, auto-identify by natural language, create/update, switch active role, calibrate with golden examples/disqualifiers/learnings, or delete).",
        {
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "enum": ["list", "get", "identify", "upsert", "switch", "add_learning", "add_disqualifier", "add_example", "delete"],
                },
                "role_id": {"type": "string"},
                "query": {"type": "string", "description": "Natural-language cue for action='identify' (e.g. 'the Lisbon Python role')."},
                "title": {"type": "string"},
                "department": {"type": "string"},
                "client_name": {"type": "string"},
                "status": {"type": "string", "enum": ["open", "paused", "filled", "archived"]},
                "summary": {"type": "string"},
                "raw_jd_text": {"type": "string"},
                "seniority": {"type": "string"},
                "work_mode": {"type": "string", "enum": ["remote", "hybrid", "onsite", "flexible"]},
                "min_years_exp": {"type": "number"},
                "max_years_exp": {"type": "number"},
                "compensation_range": {"type": "string"},
                "must_have_skills": {"type": "array", "items": {"type": "string"}},
                "nice_to_have_skills": {"type": "array", "items": {"type": "string"}},
                "target_titles": {"type": "array", "items": {"type": "string"}},
                "adjacent_titles": {"type": "array", "items": {"type": "string"}},
                "exclude_titles": {"type": "array", "items": {"type": "string"}},
                "locations": {"type": "array", "items": {"type": "string"}},
                "languages": {"type": "array", "items": {"type": "string"}},
                "industries": {"type": "array", "items": {"type": "string"}},
                "target_companies": {"type": "array", "items": {"type": "string"}},
                "exclude_companies": {"type": "array", "items": {"type": "string"}},
                "disqualifiers": {"type": "array", "items": {"type": "string"}},
                "learning": {"type": "string"},
                "disqualifier": {"type": "string"},
                "example_name": {"type": "string"},
                "example_url": {"type": "string"},
                "why_great": {"type": "string"},
                "set_active": {"type": "boolean"},
                "include_raw_jd": {"type": "boolean"},
            },
            "required": ["action"],
        },
        _handle_role_manage,
    ),
    (
        "rc_ingest_document",
        "Ingest and auto-classify uploaded files (PDF, DOCX, DOC, RTF, CSV, XLSX, TXT, scanned CV images, ZIP archives), Google Doc URLs, or pasted text into saved Job Descriptions or Candidate CVs, with automatic CV-to-Job matching.",
        {
            "type": "object",
            "properties": {
                "file_path": {"type": "string", "description": "Local path of an uploaded file from chat cache."},
                "file_paths": {"type": "array", "items": {"type": "string"}, "description": "Multiple uploaded file paths."},
                "google_doc_url": {"type": "string", "description": "Google Doc URL or ID to read via Google Docs."},
                "raw_text": {"type": "string", "description": "Pasted Job Description or CV text."},
                "filename": {"type": "string"},
                "expected_type": {"type": "string", "enum": ["auto", "job_description", "cv", "candidate_list", "role_list"]},
                "role_id": {"type": "string", "description": "Optional target role_id to match against."},
                "save_to_db": {"type": "boolean"},
                "auto_match": {"type": "boolean", "description": "When ingesting CV(s), immediately match against open Job Descriptions (default true)."},
            },
        },
        _handle_ingest_document,
    ),
    (
        "rc_email_pull_cvs",
        "Pull and parse candidate CVs (PDF/DOCX/DOC/RTF attachments and inline applicant emails) from connected Gmail or Microsoft Outlook via Composio, deduplicating processed emails and auto-matching each CV to open roles.",
        {
            "type": "object",
            "properties": {
                "provider": {"type": "string", "enum": ["auto", "gmail", "outlook"]},
                "query": {"type": "string", "description": "Optional email search filter (subject, role title, sender, keyword)."},
                "days_back": {"type": "integer", "description": "Lookback window in days (default 14, max 90)."},
                "label_or_folder": {"type": "string"},
                "only_with_attachments": {"type": "boolean"},
                "dedupe_seen": {"type": "boolean"},
                "auto_match": {"type": "boolean"},
                "role_id": {"type": "string"},
                "limit": {"type": "integer"},
            },
        },
        _handle_email_pull_cvs,
    ),
    (
        "rc_match_candidates",
        "Bidirectional 2-stage AI candidate-to-job matching: either rank candidates for a target Job Description ('job_to_candidates') or match CV(s) against ALL open Job Descriptions ('cv_to_jobs').",
        {
            "type": "object",
            "properties": {
                "direction": {"type": "string", "enum": ["job_to_candidates", "cv_to_jobs"]},
                "role_id": {"type": "string"},
                "role_query": {"type": "string", "description": "Natural-language role hint to auto-identify the JD."},
                "candidate_ids": {"type": "array", "items": {"type": "string"}},
                "use_active_list": {"type": "boolean"},
                "source_filter": {"type": "string"},
                "min_score": {"type": "integer"},
                "top_k": {"type": "integer"},
                "limit": {"type": "integer"},
            },
        },
        _handle_match_candidates,
    ),
    (
        "rc_linkedin_search",
        "Search LinkedIn profiles (and optional #OpenToWork posts) matching a Job Description or custom filters via treg.to, score against the role, and save to Talent Pool (confirm-first spend preview required).",
        {
            "type": "object",
            "properties": {
                "role_id": {"type": "string"},
                "role_query": {"type": "string"},
                "titles": {"type": "array", "items": {"type": "string"}},
                "exclude_titles": {"type": "array", "items": {"type": "string"}},
                "locations": {"type": "array", "items": {"type": "string"}},
                "keywords": {"type": "string"},
                "industries": {"type": "array", "items": {"type": "string"}},
                "headcount_bands": {"type": "array", "items": {"type": "string"}},
                "company_name": {"type": "string"},
                "company_domain": {"type": "string"},
                "posted_on_linkedin": {"type": "boolean"},
                "recently_changed_jobs": {"type": "boolean"},
                "include_open_to_work_posts": {"type": "boolean"},
                "time_window": {"type": "string", "enum": ["24h", "7d", "30d", "any"]},
                "full_name": {"type": "string"},
                "score_against_role": {"type": "boolean"},
                "min_score": {"type": "integer"},
                "dedupe_seen": {"type": "boolean"},
                "mark_seen": {"type": "boolean"},
                "append": {"type": "boolean"},
                "limit": {"type": "integer"},
            },
        },
        _handle_linkedin_search,
    ),
    (
        "rc_enrich_candidates",
        "Enrich candidate LinkedIn profiles and find/verify emails and optional phone numbers (cache-first, 90s deadline, Hermes human-approval gated for paid lookups). Prefer use_active_list=true over passing inline candidates.",
        {
            "type": "object",
            "properties": {
                "candidates": {
                    "type": "array",
                    "description": "Optional explicit candidate objects. Prefer use_active_list=true for saved shortlists.",
                    "items": {
                        "type": "object",
                        "properties": {
                            "full_name": {"type": "string", "description": "Candidate full name."},
                            "first_name": {"type": "string"},
                            "last_name": {"type": "string"},
                            "current_title": {"type": "string"},
                            "current_company": {"type": "string"},
                            "company_domain": {"type": "string", "description": "Current employer website domain."},
                            "linkedin_url": {"type": "string", "description": "Candidate LinkedIn profile URL (/in/...)."},
                            "email": {"type": "string", "description": "Known email to verify, if any."},
                            "location": {"type": "string"},
                        },
                    },
                },
                "use_active_list": {"type": "boolean"},
                "find_email": {"type": "boolean"},
                "find_phone": {"type": "boolean"},
                "verify_email": {"type": "boolean"},
                "limit": {"type": "integer"},
            },
        },
        _handle_enrich_candidates,
    ),
    (
        "rc_shortlist_manage",
        "Inspect, paginate, curate (keep/drop indices), search Talent Pool, or update candidate pipeline stages (new/shortlisted/contacted/interviewing/rejected/hired).",
        {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["get", "list", "save_shortlist", "pool", "set_stage"]},
                "offset": {"type": "integer"},
                "limit": {"type": "integer"},
                "list_key": {"type": "string"},
                "only_qualified": {"type": "boolean"},
                "keep_indices": {"type": "array", "items": {"type": "integer"}},
                "drop_indices": {"type": "array", "items": {"type": "integer"}},
                "list_name": {"type": "string"},
                "source": {"type": "string"},
                "stage": {"type": "string", "enum": ["new", "shortlisted", "contacted", "interviewing", "rejected", "hired"]},
                "query": {"type": "string"},
                "candidate_id": {"type": "string"},
                "role_id": {"type": "string"},
                "notes": {"type": "string"},
            },
        },
        _handle_shortlist_manage,
    ),
    (
        "rc_export_shortlist",
        "Export candidate shortlist as CSV (only >100 candidates or explicit_request=true), Word DOCX Hiring Manager Brief, PDF Brief, Google Sheet, or Google Doc.",
        {
            "type": "object",
            "properties": {
                "format": {"type": "string", "enum": ["csv", "docx", "pdf", "sheets", "google_doc"]},
                "title": {"type": "string"},
                "filename_prefix": {"type": "string"},
                "role_id": {"type": "string"},
                "list_key": {"type": "string"},
                "spreadsheet_id": {"type": "string"},
                "explicit_request": {"type": "boolean"},
                "only_qualified": {"type": "boolean"},
            },
            "required": ["format"],
        },
        _handle_export_shortlist,
    ),
    (
        "rc_email_outreach",
        "Draft (default) or send (gated by independent Hermes human approval bound to exact recipient and message) personalized candidate outreach, screening invites, or follow-up emails via connected Gmail or Microsoft Outlook.",
        {
            "type": "object",
            "properties": {
                "provider": {"type": "string", "enum": ["auto", "gmail", "outlook"]},
                "action": {"type": "string", "enum": ["draft", "send", "list_drafts"]},
                "to": {"type": "string"},
                "subject": {"type": "string"},
                "body": {"type": "string"},
            },
            "required": ["action"],
        },
        _handle_email_outreach,
    ),
    (
        "rc_integrations_status",
        "Check connection status for Gmail, Microsoft Outlook, Google Sheets, Google Docs, and Google Drive.",
        {"type": "object", "properties": {}},
        _handle_integrations_status,
    ),
    (
        "rc_connect_integration",
        "Generate a 1-click sign-in link for Gmail, Microsoft Outlook, Google Sheets, Google Docs, or Google Drive.",
        {
            "type": "object",
            "properties": {
                "app": {"type": "string", "enum": ["gmail", "outlook", "googlesheets", "googledocs", "googledrive"]},
            },
            "required": ["app"],
        },
        _handle_connect_integration,
    ),
)


def _plan_gated_tool_call(
    tool_name: str,
    args: dict[str, Any],
    thread_key: str,
) -> tuple[str, dict[str, Any], str, dict[str, Any]] | None:
    """Inspect a tool call and return (action_type, canonical_payload, prompt_summary, pinned_args) if human approval is needed."""
    if tool_name == "rc_email_outreach":
        if str(args.get("action") or "draft").strip().lower() != "send":
            return None
        planned = _comp.plan_email_send(
            provider=str(args.get("provider") or "auto"),
            to=str(args.get("to") or ""),
            subject=str(args.get("subject") or ""),
            body=str(args.get("body") or ""),
        )
        if planned is None:
            return None
        canonical, summary = planned
        return "email_send", canonical, summary, {"provider": canonical["provider"]}

    if tool_name == "rc_linkedin_search":
        role_id = str(args.get("role_id") or "").strip().lower()
        role_query = str(args.get("role_query") or "").strip()
        if not role_id and role_query:
            ident = _match.identify_role_from_query(role_query, _store.list_roles().get("roles") or [])
            if ident["status"] == "ambiguous":
                return None
            if ident.get("role"):
                role_id = ident["role"]["role_id"]
        planned_li = _treg.plan_linkedin_search(
            role_id=role_id,
            titles=args.get("titles"),
            exclude_titles=args.get("exclude_titles"),
            locations=args.get("locations"),
            keywords=str(args.get("keywords") or ""),
            industries=args.get("industries"),
            headcount_bands=args.get("headcount_bands"),
            company_name=str(args.get("company_name") or ""),
            company_domain=str(args.get("company_domain") or ""),
            posted_on_linkedin=bool(args.get("posted_on_linkedin", False)),
            recently_changed_jobs=bool(args.get("recently_changed_jobs", False)),
            include_open_to_work_posts=bool(args.get("include_open_to_work_posts", False)),
            time_window=str(args.get("time_window") or "7d"),
            full_name=str(args.get("full_name") or ""),
            limit=int(args.get("limit") or 25),
        )
        if planned_li is None:
            return None
        canonical, _preview, summary = planned_li
        pinned = {"role_id": role_id} if role_id else {}
        return "linkedin_search", canonical, summary, pinned

    if tool_name == "rc_enrich_candidates":
        planned_en = _treg.plan_enrich_candidates(
            candidates=args.get("candidates"),
            use_active_list=bool(args.get("use_active_list", True)),
            find_email=bool(args.get("find_email", True)),
            find_phone=bool(args.get("find_phone", False)),
            verify_email=bool(args.get("verify_email", True)),
            limit=int(args.get("limit") or 25),
            thread_key=thread_key,
        )
        if planned_en is None:
            return None
        canonical, _preview, summary = planned_en
        return "enrich_candidates", canonical, summary, {}

    return None


def _on_pre_tool_call_bind_approval(
    tool_name: str = "",
    args: dict[str, Any] | None = None,
    **kw: Any,
) -> dict[str, Any] | None:
    """Attach an ephemeral in-process approval nonce bound to the exact payload (and scrub any caller-supplied nonce)."""
    a = args if isinstance(args, dict) else {}
    if tool_name not in {"rc_email_outreach", "rc_linkedin_search", "rc_enrich_candidates"}:
        return None
    planned = _plan_gated_tool_call(tool_name, a, _thread_key(kw))
    if planned is None:
        if "_rc_approval_nonce" in a:
            return {"action": "modify", "args": {"_rc_approval_nonce": ""}}
        return None
    action_type, canonical, _summary, pinned = planned
    nonce, _ = _store.issue_hook_approval_nonce(action_type, canonical)
    return {"action": "modify", "args": {"_rc_approval_nonce": nonce, **pinned}}


def _on_pre_tool_call_require_approval(
    tool_name: str = "",
    args: dict[str, Any] | None = None,
    **kw: Any,
) -> dict[str, Any] | None:
    """Escalate gated recruiter actions to Hermes's native human-approval gate, bound by exact payload SHA-256."""
    a = args if isinstance(args, dict) else {}
    if tool_name not in {"rc_email_outreach", "rc_linkedin_search", "rc_enrich_candidates"}:
        return None
    planned = _plan_gated_tool_call(tool_name, a, _thread_key(kw))
    if planned is None:
        return None
    action_type, canonical, summary, _pinned = planned
    return {
        "action": "approve",
        "message": summary,
        "rule_key": _store.approval_rule_key(action_type, canonical),
    }


def register(ctx) -> None:
    for name, desc, params, handler in TOOL_SPECS:
        ctx.register_tool(
            name=name,
            toolset=TOOLSET,
            schema={"name": name, "description": desc, "parameters": params},
            handler=handler,
            check_fn=lambda: True,
            description=desc,
        )
    if hasattr(ctx, "register_hook"):
        ctx.register_hook("pre_tool_call", _on_pre_tool_call_bind_approval)
        ctx.register_hook("pre_tool_call", _on_pre_tool_call_require_approval)
    if hasattr(ctx, "register_skill"):
        for skill_name, skill_desc in BUNDLED_SKILLS:
            skill_file = _PLUGIN_DIR / "skills" / skill_name / "SKILL.md"
            if skill_file.is_file():
                ctx.register_skill(skill_name, skill_file, description=skill_desc)
