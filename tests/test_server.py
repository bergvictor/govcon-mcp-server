from __future__ import annotations

import asyncio
import json
from typing import Any, Callable

import httpx
import pytest

from govcon_mcp import server


def _patch_http(
    monkeypatch: pytest.MonkeyPatch,
    handler: Callable[[httpx.Request], httpx.Response],
) -> None:
    def fake_client(headers: dict[str, str] | None = None, timeout: float = 25.0) -> httpx.AsyncClient:
        merged = {"User-Agent": server.USER_AGENT}
        if headers:
            merged.update(headers)
        return httpx.AsyncClient(transport=httpx.MockTransport(handler), headers=merged, timeout=timeout)

    monkeypatch.setattr(server, "_client", fake_client)


def test_sam_gov_enrichment_set_aside_and_fallback(monkeypatch: pytest.MonkeyPatch) -> None:
    seen_ua: list[str] = []
    seen_urls: list[str] = []

    search_payload = {
        "page": {"totalElements": 3},
        "_embedded": {
            "results": [
                {
                    "_id": "opp-1",
                    "title": "Cloud Security Support",
                    "solicitationNumber": "SOL-001",
                    "type": {"code": "o", "value": "Solicitation"},
                    "organizationHierarchy": [
                        {"level": 1, "name": "DEPT OF DEFENSE"},
                        {"level": 2, "name": "DEPT OF THE AIR FORCE"},
                        {"level": 3, "name": "FA8726"},
                    ],
                },
                {
                    "_id": "opp-1",
                    "title": "Duplicate",
                },
                {
                    "_id": "opp-2",
                    "title": "Other Notice",
                    "type": {"code": "o"},
                },
                {
                    "_id": "opp-3",
                    "title": "Detail Missing",
                    "type": {"code": "o"},
                    "descriptions": [{"content": "<p>Fallback &amp; snippet</p>"}],
                },
            ]
        },
    }
    detail_1 = {
        "postedDate": "2026-12-10",
        "modifiedBy": "backup@us.af.mil",
        "description": [{"body": "<p>Zero trust <b>migration</b>.</p>"}],
        "data2": {
            "naics": [{"code": ["541512", "541519"]}],
            "classificationCode": "D310",
            "solicitation": {
                "setAside": "SBA",
                "deadlines": {"response": "2027-01-15"},
            },
            "placeOfPerformance": {
                "city": {"name": "Hanscom AFB"},
                "state": {"code": "MA"},
                "country": {"code": "USA"},
                "zip": "01731",
            },
            "pointOfContact": [
                {"type": "secondary", "fullName": "Alt Person", "email": "alt@us.af.mil"},
                {"type": "primary", "fullName": "Jane Doe, PHONE: (781) 555-0100, EMAIL: jane.doe@us.af.mil"},
            ],
        },
    }
    detail_2 = {
        "createdBy": "creator@gsa.gov",
        "data2": {"solicitation": {"setAside": "NONE"}},
    }

    def handler(req: httpx.Request) -> httpx.Response:
        seen_ua.append(req.headers["user-agent"])
        seen_urls.append(str(req.url))
        if "/sgs/v1/search/" in req.url.path:
            assert req.url.params["q"] == "cloud"
            assert req.url.params["naics"] == "541512"
            assert req.url.params["notice_type"] == "o"
            return httpx.Response(200, json=search_payload)
        if req.url.path.endswith("/opp-1"):
            return httpx.Response(200, json=detail_1)
        if req.url.path.endswith("/opp-2"):
            return httpx.Response(200, json=detail_2)
        return httpx.Response(404)

    _patch_http(monkeypatch, handler)

    filtered = json.loads(
        asyncio.run(server.search_sam_gov_contracts(query="cloud", naics="541512", notice_type="O", set_aside="sba"))
    )
    assert filtered["total_records"] == 3
    assert filtered["returned"] == 1
    hit = filtered["results"][0]
    assert hit["opportunity_id"] == "opp-1"
    assert hit["contact_name"] == "Jane Doe"
    assert hit["contact_email"] == "jane.doe@us.af.mil"
    assert hit["contact_phone"] == "(781) 555-0100"
    assert hit["naics_codes"] == ["541512", "541519"]
    assert hit["department"] == "DEPT OF DEFENSE"
    assert hit["place_of_performance"] == "Hanscom AFB, MA, USA, 01731"
    assert hit["description"] == "Zero trust migration ."
    assert hit["url"] == "https://sam.gov/opp/opp-1/view"
    assert all(ua == server.USER_AGENT for ua in seen_ua)

    unfiltered = json.loads(
        asyncio.run(server.search_sam_gov_contracts(query="cloud", naics="541512", notice_type="o", limit=10))
    )
    assert [r["opportunity_id"] for r in unfiltered["results"]] == ["opp-1", "opp-2", "opp-3"]
    assert unfiltered["results"][1]["contact_email"] == "creator@gsa.gov"
    assert unfiltered["results"][2]["description"] == "Fallback & snippet"


def test_usaspending_contracts_and_grants(monkeypatch: pytest.MonkeyPatch) -> None:
    bodies: list[dict[str, Any]] = []

    def handler(req: httpx.Request) -> httpx.Response:
        body = json.loads(req.content)
        bodies.append(body)
        if "Award Type" in body["fields"]:
            return httpx.Response(
                200,
                json={
                    "results": [
                        {
                            "Award ID": "GR-1",
                            "Recipient Name": "State Univ",
                            "Award Amount": 250000,
                            "Award Type": "Project Grant",
                            "generated_internal_id": "ASST_NON_GR1",
                        }
                    ]
                },
            )
        return httpx.Response(
            200,
            json={
                "results": [
                    {
                        "Award ID": "W912-26-C-0001",
                        "Recipient Name": "Acme Federal LLC",
                        "Award Amount": 1234567.891,
                        "Awarding Agency": "Department of Defense",
                        "Awarding Sub Agency": "Department of the Army",
                        "Contract Award Type": "Definitive Contract",
                        "naics_code": "541511",
                        "Start Date": "2026-03-01",
                        "End Date": "2027-02-28",
                        "Place of Performance State Code": "VA",
                        "Description": "Software engineering.",
                        "generated_internal_id": "CONT_AWD_123",
                    }
                ]
            },
        )

    _patch_http(monkeypatch, handler)

    res = json.loads(asyncio.run(server.search_usaspending_awards(query="software", naics="541511", limit=999)))
    assert bodies[0]["limit"] == 50
    assert bodies[0]["filters"]["award_type_codes"] == ["A", "B", "C", "D"]
    assert bodies[0]["filters"]["naics_codes"] == ["541511"]
    assert "naics_code" in bodies[0]["fields"]
    hit = res["results"][0]
    assert hit["recipient_name"] == "Acme Federal LLC"
    assert hit["award_amount_usd"] == 1234567.89
    assert hit["naics_code"] == "541511"
    assert hit["url"] == "https://www.usaspending.gov/award/CONT_AWD_123"

    grants = json.loads(asyncio.run(server.search_usaspending_awards(award_type="grants", limit=0)))
    assert bodies[1]["limit"] == 1
    assert bodies[1]["filters"]["award_type_codes"] == ["02", "03", "04", "05"]
    assert grants["results"][0]["award_type"] == "Project Grant"


def test_eu_ted_tenders(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: dict[str, Any] = {}

    def handler(req: httpx.Request) -> httpx.Response:
        captured.update(json.loads(req.content))
        return httpx.Response(
            200,
            json={
                "totalNoticeCount": 42,
                "notices": [
                    {
                        "publication-number": "123456-2026",
                        "publication-date": "2026-12-12+01:00",
                        "notice-title": {"nob": "Skyplattform", "eng": "Cloud Platform"},
                        "buyer-name": {"nob": ["Digitaliseringsdirektoratet"]},
                        "buyer-country": ["nor"],
                        "buyer-email": ["TENDER@DIGDIR.NO"],
                        "classification-cpv": ["72000000", "72200000"],
                        "deadline-receipt-tender-date-lot": ["2027-01-20T12:00:00Z"],
                        "estimated-value-glo": 0,
                        "estimated-value-cur-glo": "NOK",
                        "notice-type": "cn-standard",
                        "procedure-type": "open",
                    }
                ],
            },
        )

    _patch_http(monkeypatch, handler)

    res = json.loads(asyncio.run(server.search_eu_ted_tenders(query='cloud "ops"', country="nor,deu", cpv="72000000")))
    assert "(buyer-country = NOR OR buyer-country = DEU)" in captured["query"]
    assert "classification-cpv = 72000000" in captured["query"]
    assert 'FT ~ "cloud ops"' in captured["query"]
    assert captured["query"].endswith("SORT BY publication-date DESC")
    assert captured["scope"] == "ACTIVE"
    assert res["total_matches"] == 42
    hit = res["results"][0]
    assert hit["title"] == "Cloud Platform"
    assert hit["buyer_name"] == "Digitaliseringsdirektoratet"
    assert hit["buyer_email"] == "tender@digdir.no"
    assert hit["estimated_value"] == 0.0
    assert hit["publication_date"] == "2026-12-12"
    assert hit["submission_deadline"] == "2027-01-20"
    assert hit["url"] == "https://ted.europa.eu/en/notice/-/detail/123456-2026"


def test_federal_register(monkeypatch: pytest.MonkeyPatch) -> None:
    seen_params: list[tuple[str, str]] = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen_params.extend(req.url.params.multi_items())
        return httpx.Response(
            200,
            json={
                "count": 1,
                "results": [
                    {
                        "document_number": "2026-28001",
                        "title": "Procurement Cybersecurity Rule",
                        "type": "Rule",
                        "subtype": None,
                        "executive_order_number": None,
                        "publication_date": "2026-12-01",
                        "effective_on": "2027-02-01",
                        "comments_close_on": "2027-01-01",
                        "agencies": [{"name": "Department of Defense", "slug": "defense-department"}],
                        "significant": True,
                        "abstract": "Updates safeguarding clauses.",
                        "action": "Final rule.",
                        "cfr_references": [{"title": 48, "part": 52}],
                        "docket_ids": ["FAR-2026-0001"],
                        "citation": "91 FR 55000",
                        "html_url": "https://www.federalregister.gov/d/2026-28001",
                    }
                ],
            },
        )

    _patch_http(monkeypatch, handler)

    res = json.loads(
        asyncio.run(
            server.search_federal_register(
                query="cybersecurity",
                document_type="final rule, PRESDOCU",
                agency="dod, Department of Energy",
                days_back=30,
                limit=5,
            )
        )
    )
    assert ("conditions[term]", "cybersecurity") in seen_params
    assert ("conditions[type][]", "RULE") in seen_params
    assert ("conditions[type][]", "PRESDOCU") in seen_params
    assert ("conditions[agencies][]", "defense-department") in seen_params
    assert ("conditions[agencies][]", "energy-department") in seen_params
    assert ("fields[]", "cfr_references") in seen_params
    hit = res["results"][0]
    assert hit["document_number"] == "2026-28001"
    assert hit["cfr_references"] == ["48 CFR 52"]
    assert hit["comments_close_on"] == "2027-01-01"
    assert hit["url"] == "https://www.federalregister.gov/d/2026-28001"


def test_validation_and_http_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    assert "error" in json.loads(asyncio.run(server.search_sam_gov_contracts(naics="abc")))
    assert "error" in json.loads(asyncio.run(server.search_sam_gov_contracts(notice_type="z")))
    assert "error" in json.loads(asyncio.run(server.search_usaspending_awards(award_type="loans")))
    assert "error" in json.loads(asyncio.run(server.search_usaspending_awards(naics="1234567")))
    assert "error" in json.loads(asyncio.run(server.search_eu_ted_tenders(country="NO")))
    assert "error" in json.loads(asyncio.run(server.search_eu_ted_tenders(cpv="7200")))
    assert "error" in json.loads(asyncio.run(server.search_federal_register(document_type="BOGUS")))

    _patch_http(monkeypatch, lambda req: httpx.Response(503))
    assert "HTTP 503" in json.loads(asyncio.run(server.search_federal_register()))["error"]

    def fail_net(req: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("boom", request=req)

    _patch_http(monkeypatch, fail_net)
    assert "ConnectError" in json.loads(asyncio.run(server.search_eu_ted_tenders()))["error"]

    _patch_http(monkeypatch, lambda req: httpx.Response(200, content=b"<html>oops</html>"))
    assert "invalid JSON" in json.loads(asyncio.run(server.search_usaspending_awards()))["error"]


def test_mcp_registers_four_read_only_tools() -> None:
    tools = asyncio.run(server.mcp.list_tools())
    assert {t.name for t in tools} == {
        "search_sam_gov_contracts",
        "search_usaspending_awards",
        "search_eu_ted_tenders",
        "search_federal_register",
    }
    for tool in tools:
        assert tool.annotations is not None
        assert tool.annotations.read_only_hint is True
        assert tool.annotations.destructive_hint is False
        assert tool.annotations.idempotent_hint is True
        assert tool.annotations.open_world_hint is True
