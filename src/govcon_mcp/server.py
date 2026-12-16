from __future__ import annotations

import asyncio
from datetime import date, timedelta
import functools
import html
import json
import re
from typing import Any

import httpx
from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

from govcon_mcp import __version__

USER_AGENT = "govcon-mcp-server victor.berg@vimplement.com"

SAM_SEARCH_URL = "https://sam.gov/api/prod/sgs/v1/search/"
SAM_DETAIL_URL = "https://sam.gov/api/prod/opps/v2/opportunities/{opp_id}"
USA_URL = "https://api.usaspending.gov/api/v2/search/spending_by_award/"
TED_URL = "https://api.ted.europa.eu/v3/notices/search"
FR_URL = "https://www.federalregister.gov/api/v1/documents.json"

MAX_LIMIT = 50
MAX_DAYS_BACK = 3650
SAM_DETAIL_CONCURRENCY = 8
SAM_MAX_CANDIDATES = 75
USA_DEFAULT_DAYS_BACK = 365
TED_DEFAULT_DAYS_BACK = 60

_WS_RE = re.compile(r"\s+")
_TAG_RE = re.compile(r"<[^>]+>")
_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
_PHONE_RE = re.compile(r"(?:\+?1[-.\s]?)?(?:\(\d{3}\)|\d{3})[-.\s]?\d{3}[-.\s]?\d{4}")
_NOISE_NAME_RE = re.compile(r",?\s*(?:PHONE|TEL|EMAIL|E-MAIL)\b.*$", re.IGNORECASE)
_NAICS_RE = re.compile(r"^\d{2,6}$")
_ISO3_RE = re.compile(r"^[A-Z]{3}$")
_CPV_RE = re.compile(r"^\d{8}$")
_SLUG_SEP_RE = re.compile(r"[\s_]+")
_DEPT_OF_RE = re.compile(r"^department-of-(?:the-)?(.+)$")

SAM_NOTICE_TYPES = {
    "o": "Solicitation",
    "k": "Combined Synopsis/Solicitation",
    "p": "Presolicitation",
    "r": "Sources Sought",
    "s": "Special Notice",
    "a": "Award Notice",
    "g": "Sale of Surplus Property",
    "i": "Intent to Bundle Requirements",
    "u": "Justification (J&A)",
}

USA_AWARD_TYPES = {
    "contracts": ["A", "B", "C", "D"],
    "grants": ["02", "03", "04", "05"],
    "idvs": ["IDV_A", "IDV_B", "IDV_B_A", "IDV_B_B", "IDV_B_C", "IDV_C", "IDV_D", "IDV_E"],
}

USA_BASE_FIELDS = (
    "Award ID",
    "Recipient Name",
    "Start Date",
    "End Date",
    "Award Amount",
    "Awarding Agency",
    "Awarding Sub Agency",
    "Description",
    "Place of Performance State Code",
    "generated_internal_id",
)

TED_FIELDS = (
    "publication-number",
    "publication-date",
    "notice-title",
    "buyer-name",
    "buyer-country",
    "buyer-email",
    "classification-cpv",
    "deadline-receipt-tender-date-lot",
    "estimated-value-glo",
    "estimated-value-cur-glo",
    "estimated-value-proc",
    "estimated-value-cur-proc",
    "estimated-value-lot",
    "estimated-value-cur-lot",
    "notice-type",
    "procedure-type",
)

TED_LANG_PREF = ("eng", "nob", "nor", "swe", "dan", "deu", "fra")

FR_FIELDS = (
    "document_number",
    "title",
    "type",
    "subtype",
    "executive_order_number",
    "publication_date",
    "effective_on",
    "comments_close_on",
    "agencies",
    "significant",
    "abstract",
    "action",
    "cfr_references",
    "docket_ids",
    "citation",
    "html_url",
)

FR_DOC_TYPE_ALIASES = {
    "RULE": "RULE",
    "FINAL RULE": "RULE",
    "FINAL_RULE": "RULE",
    "PRORULE": "PRORULE",
    "PROPOSED RULE": "PRORULE",
    "PROPOSED_RULE": "PRORULE",
    "NOTICE": "NOTICE",
    "PRESDOCU": "PRESDOCU",
    "PRESIDENTIAL DOCUMENT": "PRESDOCU",
    "PRESIDENTIAL_DOCUMENT": "PRESDOCU",
    "EXECUTIVE ORDER": "PRESDOCU",
}

FR_AGENCY_ALIASES = {
    "sec": "securities-and-exchange-commission",
    "fda": "food-and-drug-administration",
    "epa": "environmental-protection-agency",
    "ftc": "federal-trade-commission",
    "dod": "defense-department",
    "doj": "justice-department",
    "doc": "commerce-department",
    "doe": "energy-department",
    "hhs": "health-and-human-services-department",
    "dhs": "homeland-security-department",
    "dot": "transportation-department",
    "dol": "labor-department",
    "dos": "state-department",
    "usda": "agriculture-department",
    "hud": "housing-and-urban-development-department",
    "doi": "interior-department",
    "va": "veterans-affairs-department",
    "ed": "education-department",
    "treas": "treasury-department",
    "cfpb": "consumer-financial-protection-bureau",
    "fcc": "federal-communications-commission",
    "cftc": "commodity-futures-trading-commission",
    "fdic": "federal-deposit-insurance-corporation",
    "ferc": "federal-energy-regulatory-commission",
    "occ": "comptroller-of-the-currency",
    "irs": "internal-revenue-service",
    "faa": "federal-aviation-administration",
    "osha": "occupational-safety-and-health-administration",
    "uspto": "patent-and-trademark-office",
}

READ_ONLY = ToolAnnotations(
    readOnlyHint=True,
    destructiveHint=False,
    idempotentHint=True,
    openWorldHint=True,
)

mcp = MCPServer("govcon-mcp-server", version=__version__)


def _json(data: dict[str, Any]) -> str:
    return json.dumps(data, ensure_ascii=False, separators=(",", ":"))


def _clamp(value: int, low: int, high: int) -> int:
    return max(low, min(high, value))


def _clean(val: Any, max_len: int | None = None) -> str | None:
    if val is None:
        return None
    text = _WS_RE.sub(" ", str(val)).strip()
    if not text:
        return None
    return text[:max_len] if max_len else text


def _split_csv(raw: str) -> list[str]:
    return list(dict.fromkeys(part.strip() for part in raw.split(",") if part.strip()))


def _validate_naics(raw: str) -> tuple[list[str], str | None]:
    codes = _split_csv(raw)
    bad = [c for c in codes if not _NAICS_RE.match(c)]
    if bad:
        return [], f"Invalid NAICS code(s): {', '.join(bad)}. Expected 2 to 6 digits."
    return codes, None


def _client(headers: dict[str, str] | None = None, timeout: float = 25.0) -> httpx.AsyncClient:
    merged = {"User-Agent": USER_AGENT}
    if headers:
        merged.update(headers)
    return httpx.AsyncClient(headers=merged, timeout=timeout, follow_redirects=True)


def _handle_http_errors(fn: Any) -> Any:
    @functools.wraps(fn)
    async def wrapper(*args: Any, **kwargs: Any) -> str:
        try:
            return await fn(*args, **kwargs)
        except httpx.HTTPStatusError as exc:
            return _json({"error": f"Upstream returned HTTP {exc.response.status_code}."})
        except httpx.RequestError as exc:
            return _json({"error": f"Network request failed: {type(exc).__name__}."})
        except ValueError:
            return _json({"error": "Upstream returned an invalid JSON response."})

    return wrapper


def _strip_html(raw: str | None, max_len: int = 1000) -> str | None:
    if not raw:
        return None
    return _clean(html.unescape(_TAG_RE.sub(" ", str(raw))), max_len)


def _extract_sam_contact(poc: dict[str, Any]) -> dict[str, str | None]:
    raw_name = str(poc.get("fullName") or "").strip()
    email = _clean(poc.get("email"))
    phone = _clean(poc.get("phone"))
    if not email and raw_name:
        match = _EMAIL_RE.search(raw_name)
        if match:
            email = match.group(0)
    if not phone and raw_name:
        match = _PHONE_RE.search(raw_name)
        if match:
            phone = match.group(0)
    return {
        "type": str(poc.get("type") or "primary").lower(),
        "name": _NOISE_NAME_RE.sub("", raw_name).strip(" ,;-") or None,
        "title": _clean(poc.get("title")),
        "email": email.lower() if email else None,
        "phone": phone,
    }


def _org_levels(hierarchy: list[dict[str, Any]] | None) -> tuple[str | None, str | None, str | None]:
    by_level: dict[int, str] = {}
    for entry in hierarchy or []:
        lvl = entry.get("level")
        name = _clean(entry.get("name"))
        if isinstance(lvl, int) and name and lvl not in by_level:
            by_level[lvl] = name
    return by_level.get(1), by_level.get(2), by_level.get(3)


def _format_pop(pop: Any) -> str | None:
    if not isinstance(pop, dict):
        return None
    parts: list[str] = []
    for key in ("city", "state", "country"):
        val = pop.get(key)
        if isinstance(val, dict):
            val = val.get("name") or val.get("code")
        cleaned = _clean(val)
        if cleaned:
            parts.append(cleaned)
    zip_code = _clean(pop.get("zip"))
    if zip_code:
        parts.append(zip_code)
    return ", ".join(parts) or None


def _normalize_sam_opportunity(search_item: dict[str, Any], detail: dict[str, Any] | None) -> dict[str, Any]:
    opp_id = str(search_item.get("_id") or "").strip()
    det = detail or {}
    data2 = det.get("data2") or {}
    sol = data2.get("solicitation") or {}
    deadlines = sol.get("deadlines") or {}

    type_obj = search_item.get("type") or {}
    type_code = str(type_obj.get("code") or data2.get("type") or "").strip().lower() or None
    type_label = _clean(type_obj.get("value")) or (SAM_NOTICE_TYPES.get(type_code) if type_code else None)
    dept, agency, office = _org_levels(search_item.get("organizationHierarchy"))

    naics_codes: list[str] = []
    for entry in data2.get("naics") or []:
        raw_codes = entry.get("code")
        for code in raw_codes if isinstance(raw_codes, list) else [raw_codes]:
            cleaned = _clean(code)
            if cleaned and cleaned not in naics_codes:
                naics_codes.append(cleaned)

    contacts = [_extract_sam_contact(p) for p in (data2.get("pointOfContact") or []) if isinstance(p, dict)]
    contacts.sort(key=lambda c: 0 if c["type"] == "primary" else 1)
    primary = contacts[0] if contacts else {}

    fallback_email = None
    for cand in (det.get("modifiedBy"), det.get("createdBy")):
        if cand and "@" in str(cand):
            fallback_email = str(cand).strip().lower()
            break

    desc_raw = None
    det_descs = det.get("description") or []
    if det_descs and isinstance(det_descs, list):
        desc_raw = det_descs[0].get("body")
    if not desc_raw:
        srch_descs = search_item.get("descriptions") or []
        if srch_descs and isinstance(srch_descs, list):
            desc_raw = srch_descs[0].get("content")

    award = data2.get("award") or search_item.get("award") or {}
    award_amount = award.get("amount") if isinstance(award, dict) else None
    awardee = (award.get("awardee") or {}).get("name") if isinstance(award, dict) and isinstance(award.get("awardee"), dict) else None

    set_aside = _clean(sol.get("setAside"))
    if set_aside and set_aside.upper() == "NONE":
        set_aside = "NONE"

    return {
        "opportunity_id": opp_id,
        "solicitation_number": _clean(data2.get("solicitationNumber") or search_item.get("solicitationNumber")),
        "title": _clean(data2.get("title") or search_item.get("title")) or "",
        "notice_type_code": type_code,
        "notice_type": type_label,
        "department": dept,
        "agency": agency,
        "office": office,
        "naics_code": naics_codes[0] if naics_codes else None,
        "naics_codes": naics_codes,
        "psc_code": _clean(data2.get("classificationCode")),
        "set_aside": set_aside,
        "posted_date": _clean(det.get("postedDate") or search_item.get("publishDate")),
        "modified_date": _clean(det.get("modifiedDate") or search_item.get("modifiedDate")),
        "response_deadline": _clean(deadlines.get("response") or search_item.get("responseDate")),
        "place_of_performance": _format_pop(data2.get("placeOfPerformance")),
        "contact_name": primary.get("name"),
        "contact_title": primary.get("title"),
        "contact_email": primary.get("email") or fallback_email,
        "contact_phone": primary.get("phone"),
        "contacts": contacts,
        "award_amount": award_amount,
        "awardee": _clean(awardee),
        "description": _strip_html(desc_raw),
        "url": f"https://sam.gov/opp/{opp_id}/view" if opp_id else None,
    }


async def _fetch_sam_detail(
    client: httpx.AsyncClient,
    sem: asyncio.Semaphore,
    opp_id: str,
) -> dict[str, Any] | None:
    async with sem:
        try:
            resp = await client.get(SAM_DETAIL_URL.format(opp_id=opp_id), timeout=15.0)
            if resp.status_code == 200:
                return resp.json()
        except (httpx.HTTPError, ValueError):
            return None
        return None


@mcp.tool(annotations=READ_ONLY)
@_handle_http_errors
async def search_sam_gov_contracts(
    query: str = "",
    naics: str = "",
    notice_type: str = "",
    set_aside: str = "",
    limit: int = 10,
) -> str:
    """Search active SAM.gov federal contract opportunities with contracting officer contacts."""
    cap = _clamp(limit, 1, MAX_LIMIT)
    naics_codes, err = _validate_naics(naics)
    if err:
        return _json({"error": err})

    types = [t.lower() for t in _split_csv(notice_type)]
    bad_types = [t for t in types if t not in SAM_NOTICE_TYPES]
    if bad_types:
        return _json({"error": f"Invalid notice_type: {', '.join(bad_types)}. Expected one of {sorted(SAM_NOTICE_TYPES)}."})

    sa = set_aside.strip().lower()
    # Fetch extra candidates when filtering by set_aside because SAM search omits setAside metadata.
    fetch_size = min(100, max(25, cap * 3)) if sa else cap
    params: dict[str, Any] = {
        "index": "opp",
        "page": 0,
        "size": fetch_size,
        "sort": "-modifiedDate",
        "mode": "search",
        "is_active": "true",
    }
    if query.strip():
        params["q"] = query.strip()
    if naics_codes:
        params["naics"] = ",".join(naics_codes)
    if types:
        params["notice_type"] = ",".join(types)

    headers = {"Accept": "application/hal+json, application/json, */*"}
    async with _client(headers=headers, timeout=20.0) as client:
        resp = await client.get(SAM_SEARCH_URL, params=params)
        resp.raise_for_status()
        payload = resp.json()

        raw_items = (payload.get("_embedded") or {}).get("results") or []
        seen: set[str] = set()
        candidates: list[dict[str, Any]] = []
        candidate_cap = min(cap * 3 if sa else cap, SAM_MAX_CANDIDATES)
        for item in raw_items:
            opp_id = str(item.get("_id") or "").strip()
            if not opp_id or opp_id in seen:
                continue
            seen.add(opp_id)
            candidates.append(item)
            if len(candidates) >= candidate_cap:
                break

        sem = asyncio.Semaphore(SAM_DETAIL_CONCURRENCY)
        details = await asyncio.gather(
            *(_fetch_sam_detail(client, sem, str(c.get("_id") or "").strip()) for c in candidates)
        )

    results: list[dict[str, Any]] = []
    for raw, det in zip(candidates, details):
        row = _normalize_sam_opportunity(raw, det)
        if sa and sa not in (row["set_aside"] or "").lower():
            continue
        results.append(row)
        if len(results) >= cap:
            break

    total_records = (payload.get("page") or {}).get("totalElements")
    return _json(
        {
            "source": "SAM.gov",
            "total_records": total_records if total_records is not None else len(results),
            "returned": len(results),
            "results": results,
        }
    )


@mcp.tool(annotations=READ_ONLY)
@_handle_http_errors
async def search_usaspending_awards(
    query: str = "",
    naics: str = "",
    award_type: str = "contracts",
    limit: int = 10,
) -> str:
    """Search USASpending.gov federal awards (contracts, grants, or idvs) over the past 365 days."""
    cap = _clamp(limit, 1, MAX_LIMIT)
    atype = award_type.strip().lower() or "contracts"
    if atype not in USA_AWARD_TYPES:
        return _json({"error": f"award_type must be one of {sorted(USA_AWARD_TYPES)}."})

    naics_codes, err = _validate_naics(naics)
    if err:
        return _json({"error": err})

    today = date.today()
    start = (today - timedelta(days=USA_DEFAULT_DAYS_BACK)).isoformat()
    end = today.isoformat()

    filters: dict[str, Any] = {
        "award_type_codes": USA_AWARD_TYPES[atype],
        "time_period": [{"start_date": start, "end_date": end}],
    }
    if query.strip():
        filters["keywords"] = [query.strip()]
    if naics_codes:
        filters["naics_codes"] = naics_codes

    extra_fields = ("Award Type",) if atype == "grants" else ("Contract Award Type", "naics_code")
    body = {
        "fields": list(USA_BASE_FIELDS + extra_fields),
        "filters": filters,
        "limit": cap,
        "page": 1,
        "sort": "Award Amount",
        "order": "desc",
    }

    async with _client(headers={"Accept": "application/json"}, timeout=25.0) as client:
        resp = await client.post(USA_URL, json=body)
        resp.raise_for_status()
        data = resp.json()

    results: list[dict[str, Any]] = []
    for raw in (data.get("results") or [])[:cap]:
        gen_id = _clean(raw.get("generated_internal_id"))
        amt_raw = raw.get("Award Amount")
        try:
            amount = round(float(amt_raw), 2) if amt_raw is not None else None
        except (TypeError, ValueError):
            amount = None
        results.append(
            {
                "award_id": _clean(raw.get("Award ID")),
                "internal_id": gen_id or _clean(raw.get("internal_id")),
                "award_category": atype,
                "award_type": _clean(raw.get("Contract Award Type") or raw.get("Award Type")),
                "recipient_name": _clean(raw.get("Recipient Name")),
                "award_amount_usd": amount,
                "awarding_agency": _clean(raw.get("Awarding Agency")),
                "awarding_sub_agency": _clean(raw.get("Awarding Sub Agency")),
                "naics_code": _clean(raw.get("naics_code")),
                "start_date": _clean(raw.get("Start Date")),
                "end_date": _clean(raw.get("End Date")),
                "state": _clean(raw.get("Place of Performance State Code")),
                "description": _clean(raw.get("Description"), 600),
                "url": f"https://www.usaspending.gov/award/{gen_id}" if gen_id else None,
            }
        )

    return _json(
        {
            "source": "USASpending.gov",
            "award_type": atype,
            "time_period": {"start": start, "end": end},
            "returned": len(results),
            "results": results,
        }
    )


def _pick_lang_text(val: Any) -> str | None:
    if isinstance(val, str):
        return val.strip() or None
    if isinstance(val, list):
        return next((s for item in val if (s := _pick_lang_text(item))), None)
    if isinstance(val, dict):
        for lang in TED_LANG_PREF:
            if lang in val and (s := _pick_lang_text(val[lang])):
                return s
        return next((s for item in val.values() if (s := _pick_lang_text(item))), None)
    return None


def _first_str(val: Any) -> str | None:
    if isinstance(val, str):
        return val.strip() or None
    if isinstance(val, list):
        return next((str(item).strip() for item in val if item is not None and str(item).strip()), None)
    return None


def _first_float(val: Any) -> float | None:
    if isinstance(val, (int, float)):
        return float(val)
    if isinstance(val, list):
        return next((n for item in val if (n := _first_float(item)) is not None), None)
    if isinstance(val, str):
        try:
            return float(val.replace(",", "").strip())
        except ValueError:
            return None
    return None


def _first_non_null(*values: Any) -> Any:
    return next((v for v in values if v is not None), None)


def _ted_or_clause(field: str, values: list[str]) -> str:
    if len(values) == 1:
        return f"{field} = {values[0]}"
    return "(" + " OR ".join(f"{field} = {v}" for v in values) + ")"


def _as_list(val: Any) -> list[Any]:
    if val is None:
        return []
    return val if isinstance(val, list) else [val]


@mcp.tool(annotations=READ_ONLY)
@_handle_http_errors
async def search_eu_ted_tenders(
    query: str = "",
    country: str = "",
    cpv: str = "",
    limit: int = 10,
) -> str:
    """Search active EU and EEA public procurement tenders on TED API v3 (past 60 days)."""
    cap = _clamp(limit, 1, MAX_LIMIT)
    countries = [c.upper() for c in _split_csv(country)]
    bad_countries = [c for c in countries if not _ISO3_RE.match(c)]
    if bad_countries:
        return _json({"error": f"Invalid ISO-3 country code(s): {', '.join(bad_countries)} (e.g. NOR, DEU, FRA)."})

    cpv_codes = _split_csv(cpv)
    bad_cpv = [c for c in cpv_codes if not _CPV_RE.match(c)]
    if bad_cpv:
        return _json({"error": f"Invalid CPV code(s): {', '.join(bad_cpv)}. Expected 8 digits."})

    start = (date.today() - timedelta(days=TED_DEFAULT_DAYS_BACK)).strftime("%Y%m%d")
    clauses = [f"publication-date >= {start}"]
    if countries:
        clauses.append(_ted_or_clause("buyer-country", countries))
    if cpv_codes:
        clauses.append(_ted_or_clause("classification-cpv", cpv_codes))
    cleaned_query = query.replace('"', "").replace("\\", "").strip()
    if cleaned_query:
        clauses.append(f'FT ~ "{cleaned_query}"')
    ted_query = " AND ".join(clauses) + " SORT BY publication-date DESC"

    body = {
        "query": ted_query,
        "fields": list(TED_FIELDS),
        "page": 1,
        "limit": cap,
        "scope": "ACTIVE",
    }
    async with _client(headers={"Accept": "application/json"}, timeout=25.0) as client:
        resp = await client.post(TED_URL, json=body)
        resp.raise_for_status()
        data = resp.json()

    results: list[dict[str, Any]] = []
    for raw in (data.get("notices") or [])[:cap]:
        pub_num = str(raw.get("publication-number") or "").strip()
        cpvs = list(dict.fromkeys(str(c).strip() for c in _as_list(raw.get("classification-cpv")) if str(c).strip()))
        buyer_countries = list(
            dict.fromkeys(str(c).strip().upper() for c in _as_list(raw.get("buyer-country")) if str(c).strip())
        )
        emails = list(
            dict.fromkeys(
                s for e in _as_list(raw.get("buyer-email")) if "@" in (s := str(e).strip().lower())
            )
        )
        pub_date = _first_str(raw.get("publication-date"))
        deadline = _first_str(raw.get("deadline-receipt-tender-date-lot"))
        results.append(
            {
                "publication_number": pub_num,
                "title": _pick_lang_text(raw.get("notice-title")) or "",
                "buyer_name": _pick_lang_text(raw.get("buyer-name")),
                "buyer_country": buyer_countries[0] if buyer_countries else None,
                "buyer_email": emails[0] if emails else None,
                "notice_type": _first_str(raw.get("notice-type")),
                "procedure_type": _first_str(raw.get("procedure-type")),
                "cpv_code": cpvs[0] if cpvs else None,
                "cpv_codes": cpvs[:10],
                "estimated_value": _first_non_null(
                    _first_float(raw.get("estimated-value-glo")),
                    _first_float(raw.get("estimated-value-proc")),
                    _first_float(raw.get("estimated-value-lot")),
                ),
                "currency": _first_non_null(
                    _first_str(raw.get("estimated-value-cur-glo")),
                    _first_str(raw.get("estimated-value-cur-proc")),
                    _first_str(raw.get("estimated-value-cur-lot")),
                ),
                "publication_date": pub_date[:10] if pub_date else None,
                "submission_deadline": deadline[:10] if deadline else None,
                "url": f"https://ted.europa.eu/en/notice/-/detail/{pub_num}" if pub_num else None,
            }
        )

    total_matches = data.get("totalNoticeCount")
    return _json(
        {
            "source": "EU TED",
            "ted_query": ted_query,
            "total_matches": int(total_matches) if total_matches is not None else len(results),
            "returned": len(results),
            "results": results,
        }
    )


def _normalize_agency_slug(raw: str) -> str:
    slug = _SLUG_SEP_RE.sub("-", raw.strip().lower()).strip("-")
    if not slug:
        return ""
    if slug in FR_AGENCY_ALIASES:
        return FR_AGENCY_ALIASES[slug]
    match = _DEPT_OF_RE.match(slug)
    return f"{match.group(1)}-department" if match else slug


def _format_cfr(ref: Any) -> str | None:
    if isinstance(ref, str):
        return _clean(ref)
    if not isinstance(ref, dict):
        return None
    title = _clean(ref.get("title"))
    if not title:
        return None
    if part := _clean(ref.get("part")):
        return f"{title} CFR {part}"
    if chapter := _clean(ref.get("chapter")):
        return f"{title} CFR Ch. {chapter}"
    return f"{title} CFR"


@mcp.tool(annotations=READ_ONLY)
@_handle_http_errors
async def search_federal_register(
    query: str = "",
    document_type: str = "",
    agency: str = "",
    days_back: int = 60,
    limit: int = 10,
) -> str:
    """Search US Federal Register rules, proposed rules, notices, and presidential documents."""
    cap = _clamp(limit, 1, MAX_LIMIT)
    window = _clamp(days_back, 1, MAX_DAYS_BACK)

    doc_types: list[str] = []
    for raw_type in _split_csv(document_type):
        mapped = FR_DOC_TYPE_ALIASES.get(raw_type.upper())
        if not mapped:
            return _json({"error": f"Invalid document_type: {raw_type}. Expected RULE, PRORULE, NOTICE, or PRESDOCU."})
        if mapped not in doc_types:
            doc_types.append(mapped)

    agencies = list(dict.fromkeys(slug for a in _split_csv(agency) if (slug := _normalize_agency_slug(a))))

    today = date.today()
    start_dt = (today - timedelta(days=window)).isoformat()
    end_dt = today.isoformat()

    params: list[tuple[str, str]] = [
        ("per_page", str(cap)),
        ("page", "1"),
        ("order", "newest"),
        ("conditions[publication_date][gte]", start_dt),
    ]
    if query.strip():
        params.append(("conditions[term]", query.strip()))
    for dtype in doc_types:
        params.append(("conditions[type][]", dtype))
    for slug in agencies:
        params.append(("conditions[agencies][]", slug))
    for field in FR_FIELDS:
        params.append(("fields[]", field))

    async with _client(headers={"Accept": "application/json"}, timeout=25.0) as client:
        resp = await client.get(FR_URL, params=params)
        resp.raise_for_status()
        data = resp.json()

    results: list[dict[str, Any]] = []
    for raw in (data.get("results") or [])[:cap]:
        agency_names = list(
            dict.fromkeys(
                name
                for ag in (raw.get("agencies") or [])
                if isinstance(ag, dict) and (name := _clean(ag.get("name") or ag.get("raw_name")))
            )
        )
        cfr_refs = list(dict.fromkeys(c for ref in (raw.get("cfr_references") or []) if (c := _format_cfr(ref))))
        dockets = list(dict.fromkeys(d for item in (raw.get("docket_ids") or []) if (d := _clean(item))))
        sig = raw.get("significant")
        results.append(
            {
                "document_number": _clean(raw.get("document_number")) or "",
                "title": _clean(raw.get("title")) or "",
                "type": _clean(raw.get("type")),
                "subtype": _clean(raw.get("subtype")),
                "executive_order_number": _clean(raw.get("executive_order_number")),
                "publication_date": _clean(raw.get("publication_date")),
                "effective_on": _clean(raw.get("effective_on")),
                "comments_close_on": _clean(raw.get("comments_close_on")),
                "agencies": agency_names,
                "significant": sig if isinstance(sig, bool) else None,
                "abstract": _clean(raw.get("abstract"), 800),
                "action": _clean(raw.get("action")),
                "cfr_references": cfr_refs,
                "docket_ids": dockets,
                "citation": _clean(raw.get("citation")),
                "url": _clean(raw.get("html_url")),
            }
        )

    total = data.get("count")
    return _json(
        {
            "source": "Federal Register",
            "date_range": {"start": start_dt, "end": end_dt},
            "total_matches": int(total) if total is not None else len(results),
            "returned": len(results),
            "results": results,
        }
    )


def main() -> None:
    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
