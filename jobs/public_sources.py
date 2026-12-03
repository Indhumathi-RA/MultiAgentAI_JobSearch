from __future__ import annotations

from dataclasses import dataclass
from concurrent.futures import ThreadPoolExecutor
from html.parser import HTMLParser
import json
import logging
import os
import re
import ssl
from typing import Any, Callable
from urllib.error import URLError
from urllib.parse import quote, urljoin, urlsplit
from urllib.request import Request, urlopen
import xml.etree.ElementTree as ET

import certifi
from sqlalchemy import or_, select
from sqlalchemy.exc import SQLAlchemyError

from database.connection import SessionLocal
from database.models import Job
from config import JOB_PROCESSING_ENABLED
from jobs.locations import location_matches_region

logger = logging.getLogger(__name__)
MAX_RESPONSE_BYTES = 25_000_000
REQUEST_TIMEOUT_SECONDS = 20


def process_pending_jobs() -> int:
    from jobs.worker import process_pending_jobs as worker

    return worker()


_DEFAULT_SOURCE_CONFIGS: dict[str, list[dict[str, str]]] = {
    "WORKDAY_BOARDS": [
        {"tenant": "aia", "site": "External", "company": "AIA"},
        {"tenant": "hkex", "site": "HKEXCareerPage", "company": "HKEX"},
    ],
    "CAREER_PAGE_SOURCES": [
        {
            "name": "hsbc",
            "company": "HSBC",
            "url": "https://mycareer.hsbc.com/en_GB/external",
        },
        {
            "name": "hang-seng-bank",
            "company": "Hang Seng Bank",
            "url": "https://www.hangseng.com/en-hk/about/careers/job-openings",
        },
        {
            "name": "bank-of-china-hong-kong",
            "company": "Bank of China (Hong Kong)",
            "url": "https://careers.pageuppeople.com/798/cw/en/listing/",
            "parser": "pageup",
        },
        {
            "name": "pccw",
            "company": "PCCW",
            "url": "https://www.pccw.com/careers/index.page?locale=en",
        },
        {
            "name": "hong-kong-jockey-club-it",
            "company": "Hong Kong Jockey Club",
            "url": "https://careers.hkjc.com/go/Information-Technology-Jobs/9779666/",
            "parser": "hkjc",
        },
        {
            "name": "hong-kong-jockey-club-charities",
            "company": "Hong Kong Jockey Club",
            "url": "https://careers.hkjc.com/go/Charities-and-Community-Jobs/9779966/",
            "parser": "hkjc",
        },
        {
            "name": "hong-kong-jockey-club-racing",
            "company": "Hong Kong Jockey Club",
            "url": "https://careers.hkjc.com/go/Racing-Jobs/7951610/",
            "parser": "hkjc",
        },
        {
            "name": "mtr",
            "company": "MTR Corporation",
            "url": "https://careers.mtr.com.hk/careersection/mtr_external/joblist.ftl",
        },
        {
            "name": "cathay-pacific",
            "company": "Cathay Pacific",
            "url": "https://careers.cathaypacific.com/en/careers/jobs",
        },
        {
            "name": "hong-kong-government",
            "company": "Hong Kong Government",
            "url": "https://csboa1.csb.gov.hk/csboa/jve/JVE_001_text.action",
            "parser": "government",
        },
    ],
}


@dataclass(frozen=True)
class PublicJob:
    external_id: str | None
    company: str
    role: str
    description: str
    url: str
    location: str | None = None


class _TextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []

    def handle_data(self, data: str) -> None:
        self.parts.append(data)


class _JsonLdExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.capture_json_ld = False
        self.current_script: list[str] = []
        self.documents: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag.lower() != "script":
            return
        attributes = dict(attrs)
        self.capture_json_ld = (
            (attributes.get("type") or "").split(";", 1)[0].strip().lower()
            == "application/ld+json"
        )
        if self.capture_json_ld:
            self.current_script = []

    def handle_data(self, data: str) -> None:
        if self.capture_json_ld:
            self.current_script.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() == "script" and self.capture_json_ld:
            self.documents.append("".join(self.current_script))
            self.current_script = []
            self.capture_json_ld = False


class _VacancyTableExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.in_row = False
        self.in_cell = False
        self.in_anchor = False
        self.cells: list[tuple[str, str]] = []
        self.cell_text: list[str] = []
        self.anchor_text: list[str] = []
        self.rows: list[list[tuple[str, str]]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag = tag.lower()
        if tag == "tr":
            self.in_row = True
            self.cells = []
        elif tag in {"td", "th"} and self.in_row:
            self.in_cell = True
            self.cell_text = []
            self.anchor_text = []
            self.link_url = ""
        elif tag == "a" and self.in_cell:
            self.in_anchor = True
            self.anchor_text = []
            href = dict(attrs).get("href")
            self.link_url = href or ""

    def handle_data(self, data: str) -> None:
        if self.in_cell:
            self.cell_text.append(data)
        if self.in_anchor:
            self.anchor_text.append(data)

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        if tag == "a" and self.in_anchor:
            self.in_anchor = False
        elif tag in {"td", "th"} and self.in_cell:
            link = " ".join(" ".join(self.anchor_text).split())
            text = link or " ".join(" ".join(self.cell_text).split())
            self.cells.append((text, self.link_url if link else ""))
            self.in_cell = False
            self.in_anchor = False
        elif tag == "tr" and self.in_row:
            if self.cells:
                self.rows.append(self.cells)
            self.in_row = False


def _plain_text(value: Any) -> str:
    if not isinstance(value, str):
        return ""
    parser = _TextExtractor()
    parser.feed(value)
    return " ".join(" ".join(parser.parts).split())


def _optional_text(value: Any) -> str:
    if isinstance(value, list):
        return ", ".join(filter(None, (_plain_text(item) for item in value)))
    return _plain_text(value)


def _normalize_record(
    *,
    external_id: Any,
    company: Any,
    role: Any,
    description: Any,
    url: Any,
    details: list[tuple[str, Any]] | None = None,
    location: Any = None,
) -> PublicJob | None:
    company_text = _plain_text(company)
    role_text = _plain_text(role)
    description_text = _plain_text(description)
    url_text = _plain_text(url)
    try:
        parsed_url = urlsplit(url_text)
    except ValueError:
        return None
    if (
        not company_text
        or not role_text
        or not description_text
        or parsed_url.scheme not in {"http", "https"}
        or not parsed_url.netloc
        or len(url_text) > 2048
    ):
        return None

    extra_details = [
        f"{label}: {text}"
        for label, value in (details or [])
        if (text := _optional_text(value))
    ]
    if extra_details:
        description_text = f"{description_text}\n\n" + "\n".join(extra_details)
    location_text = _optional_text(location)
    if not location_text:
        location_text = next(
            (
                _optional_text(value)
                for label, value in (details or [])
                if label.casefold() == "location" and _optional_text(value)
            ),
            "",
        )

    normalized_id = str(external_id).strip() if external_id is not None else ""
    if len(normalized_id) > 255:
        return None
    return PublicJob(
        external_id=normalized_id or None,
        company=company_text[:200],
        role=role_text[:200],
        description=description_text,
        url=url_text,
        location=location_text[:200] or None,
    )


def parse_arbeitnow(payload: Any) -> list[PublicJob]:
    if not isinstance(payload, dict) or not isinstance(payload.get("data"), list):
        raise ValueError("Arbeitnow returned an unexpected response shape.")

    jobs = []
    for record in payload["data"]:
        if not isinstance(record, dict):
            continue
        job = _normalize_record(
            external_id=record.get("slug"),
            company=record.get("company_name"),
            role=record.get("title"),
            description=record.get("description"),
            url=record.get("url"),
            details=[
                ("Location", record.get("location")),
                ("Tags", record.get("tags")),
                ("Job types", record.get("job_types")),
                ("Remote", "yes" if record.get("remote") is True else ""),
            ],
            location=record.get("location"),
        )
        if job is not None:
            jobs.append(job)
        else:
            logger.warning("Skipped an invalid listing from Arbeitnow.")
    return jobs


def parse_jobicy(payload: Any) -> list[PublicJob]:
    if not isinstance(payload, dict) or not isinstance(payload.get("jobs"), list):
        raise ValueError("Jobicy returned an unexpected response shape.")

    jobs = []
    for record in payload["jobs"]:
        if not isinstance(record, dict):
            continue
        job = _normalize_record(
            external_id=record.get("id"),
            company=record.get("companyName"),
            role=record.get("jobTitle"),
            description=record.get("jobDescription") or record.get("jobExcerpt"),
            url=record.get("url"),
            details=[
                ("Location", record.get("jobGeo")),
                ("Job type", record.get("jobType")),
                ("Level", record.get("jobLevel")),
                ("Industry", record.get("jobIndustry")),
            ],
            location=record.get("jobGeo"),
        )
        if job is not None:
            jobs.append(job)
        else:
            logger.warning("Skipped an invalid listing from Jobicy.")
    return jobs


def parse_remoteok(payload: Any) -> list[PublicJob]:
    if not isinstance(payload, list):
        raise ValueError("Remote OK returned an unexpected response shape.")

    jobs = []
    for record in payload:
        if not isinstance(record, dict):
            continue
        if record.get("legal") and not record.get("id"):
            continue
        job = _normalize_record(
            external_id=record.get("id"),
            company=record.get("company"),
            role=record.get("position"),
            description=record.get("description"),
            url=record.get("url"),
            details=[
                ("Location", record.get("location")),
                ("Tags", record.get("tags")),
            ],
            location=record.get("location"),
        )
        if job is not None:
            jobs.append(job)
        else:
            logger.warning("Skipped an invalid listing from Remote OK.")
    return jobs


def _local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1].split(":")[-1].lower()


def _xml_child_text(element: ET.Element, *names: str) -> str:
    expected_names = {name.lower() for name in names}
    for child in element.iter():
        if _local_name(child.tag) in expected_names:
            text = " ".join("".join(child.itertext()).split())
            if text:
                return text
    return ""


def _xml_direct_child_text(element: ET.Element, name: str) -> str:
    for child in element:
        if _local_name(child.tag) == name.lower():
            text = " ".join("".join(child.itertext()).split())
            if text:
                return text
    return ""


def _xml_link(element: ET.Element) -> str:
    for child in element.iter():
        if _local_name(child.tag) != "link":
            continue
        href = child.attrib.get("href")
        if href and child.attrib.get("rel", "alternate") == "alternate":
            return href
        if child.text and child.text.strip():
            return child.text.strip()
    return ""


def parse_rss(
    payload: str | bytes,
    company: str | None = None,
    source_name: str = "RSS",
) -> list[PublicJob]:
    try:
        root = ET.fromstring(payload)
    except ET.ParseError as error:
        raise ValueError("RSS feed returned malformed XML.") from error

    channel = next(
        (node for node in root.iter() if _local_name(node.tag) in {"channel", "feed"}),
        root,
    )
    default_company = (
        _plain_text(company)
        or _xml_direct_child_text(channel, "title")
        or source_name
    )
    entries = [
        node
        for node in root.iter()
        if _local_name(node.tag) in {"item", "entry"}
    ]

    jobs = []
    for entry in entries:
        role = _xml_child_text(entry, "title")
        description = _xml_child_text(
            entry,
            "encoded",
            "description",
            "summary",
            "content",
        )
        item_company = _xml_child_text(
            entry,
            "company",
            "companyname",
            "hiringorganization",
            "organization",
        )
        job = _normalize_record(
            external_id=_xml_child_text(entry, "guid", "id"),
            company=item_company or default_company,
            role=role,
            description=description,
            url=_xml_link(entry),
            details=[
                ("Location", _xml_child_text(entry, "location", "joblocation", "region")),
            ],
            location=_xml_child_text(entry, "location", "joblocation", "region"),
        )
        if job is not None:
            jobs.append(job)
        else:
            logger.warning("Skipped an invalid listing from RSS source %s.", source_name)
    return jobs


def parse_greenhouse(payload: Any, company: str) -> list[PublicJob]:
    if not isinstance(payload, dict) or not isinstance(payload.get("jobs"), list):
        raise ValueError("Greenhouse returned an unexpected response shape.")

    jobs = []
    for record in payload["jobs"]:
        if not isinstance(record, dict):
            continue
        location = record.get("location")
        job = _normalize_record(
            external_id=record.get("id"),
            company=company,
            role=record.get("title"),
            description=record.get("content"),
            url=record.get("absolute_url"),
            details=[
                ("Location", location.get("name") if isinstance(location, dict) else ""),
            ],
            location=location.get("name") if isinstance(location, dict) else None,
        )
        if job is not None:
            jobs.append(job)
        else:
            logger.warning("Skipped an invalid listing from Greenhouse.")
    return jobs


def parse_lever(payload: Any, company: str) -> list[PublicJob]:
    if not isinstance(payload, list):
        raise ValueError("Lever returned an unexpected response shape.")

    jobs = []
    for record in payload:
        if not isinstance(record, dict):
            continue
        categories = record.get("categories")
        if not isinstance(categories, dict):
            categories = {}
        job = _normalize_record(
            external_id=record.get("id"),
            company=company,
            role=record.get("text"),
            description=record.get("descriptionPlain") or record.get("description"),
            url=record.get("hostedUrl"),
            details=[
                ("Location", categories.get("location")),
                ("Team", categories.get("team")),
                ("Commitment", categories.get("commitment")),
            ],
            location=categories.get("location"),
        )
        if job is not None:
            jobs.append(job)
        else:
            logger.warning("Skipped an invalid listing from Lever.")
    return jobs


def _jsonld_job_postings(value: Any) -> list[dict[str, Any]]:
    if isinstance(value, list):
        return [job for item in value for job in _jsonld_job_postings(item)]
    if not isinstance(value, dict):
        return []

    postings = []
    job_type = value.get("@type")
    if "JobPosting" in (job_type if isinstance(job_type, list) else [job_type]):
        postings.append(value)
    graph = value.get("@graph")
    if graph is not None:
        postings.extend(_jsonld_job_postings(graph))
    return postings


def _jsonld_company(posting: dict[str, Any], fallback: str) -> str:
    organization = posting.get("hiringOrganization")
    if isinstance(organization, list):
        organization = organization[0] if organization else None
    if isinstance(organization, dict):
        return organization.get("name") or fallback
    return fallback


def _jsonld_location(posting: dict[str, Any]) -> str:
    locations = posting.get("jobLocation", [])
    if isinstance(locations, dict):
        locations = [locations]
    if not isinstance(locations, list):
        locations = []

    rendered = []
    for location in locations:
        if not isinstance(location, dict):
            continue
        address = location.get("address", location)
        if isinstance(address, dict):
            fields = [
                address.get("addressLocality"),
                address.get("addressRegion"),
                address.get("addressCountry"),
            ]
            rendered.append(", ".join(str(item) for item in fields if item))
    return "; ".join(rendered)


def parse_career_page(
    payload: str | bytes,
    company: str,
    page_url: str,
) -> list[PublicJob]:
    parser = _JsonLdExtractor()
    parser.feed(payload.decode("utf-8", "replace") if isinstance(payload, bytes) else payload)
    jobs = []
    for document in parser.documents:
        try:
            parsed = json.loads(document)
        except json.JSONDecodeError:
            logger.warning("Skipped malformed JSON-LD on career page for %s.", company)
            continue
        for posting in _jsonld_job_postings(parsed):
            location = _jsonld_location(posting)
            hiring_org = posting.get("hiringOrganization")
            job = _normalize_record(
                external_id=posting.get("identifier", {}).get("value")
                if isinstance(posting.get("identifier"), dict)
                else posting.get("identifier"),
                company=_jsonld_company(posting, company),
                role=posting.get("title"),
                description=posting.get("description"),
                url=posting.get("url") or page_url,
                details=[
                    ("Location", location),
                    ("Employment type", posting.get("employmentType")),
                ],
                location=location,
            )
            if job is not None:
                jobs.append(job)
            else:
                logger.warning("Skipped an incomplete job posting on %s.", company)
    if not jobs:
        logger.warning(
            "Career page for %s exposed no usable JSON-LD job postings.",
            company,
        )
    return jobs


def parse_workday(
    payload: Any,
    company: str,
    base_url: str,
) -> list[PublicJob]:
    if not isinstance(payload, dict) or not isinstance(payload.get("jobPostings"), list):
        raise ValueError("Workday returned an unexpected job-search response shape.")

    jobs = []
    for record in payload["jobPostings"]:
        if not isinstance(record, dict):
            continue
        bullet_fields = record.get("bulletFields")
        if not isinstance(bullet_fields, list):
            bullet_fields = []
        location = record.get("locationsText")
        job = _normalize_record(
            external_id=next(
                (
                    str(value).removeprefix("⋅").strip()
                    for value in bullet_fields
                    if isinstance(value, str) and value.strip()
                ),
                record.get("externalPath"),
            ),
            company=company,
            role=record.get("title"),
            description=record.get("title"),
            url=urljoin(base_url, record.get("externalUrl") or record.get("externalPath", "")),
            details=[
                ("Location", location),
                ("Employment type", record.get("timeType")),
                ("Posted", record.get("postedOn")),
            ],
            location=location,
        )
        if job is not None:
            jobs.append(job)
        else:
            logger.warning("Skipped an invalid Workday listing for %s.", company)
    return jobs


def parse_government_vacancies(payload: str | bytes, page_url: str) -> list[PublicJob]:
    parser = _VacancyTableExtractor()
    parser.feed(payload.decode("utf-8", "replace") if isinstance(payload, bytes) else payload)
    jobs = []
    for row in parser.rows:
        values = [text for text, _ in row]
        if len(values) < 6:
            continue
        department, role, job_number, salary, education = values[:5]
        url = next(
            (urljoin(page_url, link) for _, link in row if link),
            "",
        )
        if not url or not job_number.isdigit():
            continue
        description = (
            f"Department: {department}\n"
            f"Salary: {salary}\n"
            f"Academic requirement: {education}\n"
            f"Closing date: {values[6] if len(values) > 6 else values[5]}"
        )
        job = _normalize_record(
            external_id=job_number,
            company="Hong Kong Government",
            role=role,
            description=description,
            url=url,
            location="Hong Kong",
        )
        if job is not None:
            jobs.append(job)
    return jobs


def _parse_linked_job_table(
    payload: str | bytes,
    company: str,
    page_url: str,
    *,
    source: str,
    location_required: bool,
) -> list[PublicJob]:
    parser = _VacancyTableExtractor()
    parser.feed(payload.decode("utf-8", "replace") if isinstance(payload, bytes) else payload)
    jobs = []
    for row in parser.rows:
        job_link = next(
            (
                (text, link)
                for text, link in row
                if link and re.search(r"/job/", urlsplit(link).path, re.IGNORECASE)
            ),
            None,
        )
        if job_link is None:
            continue
        role, relative_url = job_link
        url = urljoin(page_url, relative_url)
        path = urlsplit(url).path
        external_id_match = (
            re.search(r"/job/(\d+)/", path, re.IGNORECASE)
            if source == "pageup"
            else re.search(r"/(\d+)/?$", path)
        )
        if source == "pageup":
            department = next(
                (text for text, link in row if text and not link and text != role),
                "",
            )
            description = f"Department: {department}" if department else role
            location = "Hong Kong"
        else:
            location = next(
                (text for text, _ in row if location_matches_region(text)),
                None,
            )
            department = next(
                (text for text, _ in row if text and text != role and text != location),
                "",
            )
            description = "\n".join(
                part
                for part in (
                    f"Department: {department}" if department else "",
                    f"Location: {location}" if location else "",
                )
                if part
            )
        if location_required and not location:
            continue
        job = _normalize_record(
            external_id=external_id_match.group(1) if external_id_match else None,
            company=company,
            role=role,
            description=description,
            url=url,
            location=location,
        )
        if job is not None:
            jobs.append(job)
        else:
            logger.warning("Skipped an invalid listing from %s.", source)
    return jobs


def parse_pageup(payload: str | bytes, company: str, page_url: str) -> list[PublicJob]:
    return _parse_linked_job_table(
        payload,
        company,
        page_url,
        source="pageup",
        location_required=False,
    )


def parse_hkjc(payload: str | bytes, company: str, page_url: str) -> list[PublicJob]:
    return _parse_linked_job_table(
        payload,
        company,
        page_url,
        source="hkjc",
        location_required=True,
    )


def _career_detail_description(payload: bytes) -> str:
    text = _plain_text(payload.decode("utf-8", "replace"))
    for marker in ("Responsibilities:", "The Job", "Job Description:"):
        if marker in text:
            text = text.split(marker, 1)[1]
            break
    for marker in ("Apply Now!", "Apply now »", "Back to Search Results"):
        if marker in text:
            text = text.split(marker, 1)[0]
            break
    return text.strip()[:20_000]


def _fetch_career_job_details(jobs: list[PublicJob]) -> list[PublicJob]:
    def fetch_detail(job: PublicJob) -> PublicJob:
        try:
            description = _career_detail_description(_fetch_html(job.url))
        except (URLError, TimeoutError, OSError, UnicodeError, ValueError):
            logger.exception(
                "Could not retrieve career-page job details for %s (%s).",
                job.company,
                job.role,
            )
            return job
        return PublicJob(
            external_id=job.external_id,
            company=job.company,
            role=job.role,
            description=description or job.description,
            url=job.url,
            location=job.location,
        )

    with ThreadPoolExecutor(max_workers=5) as executor:
        return list(executor.map(fetch_detail, jobs))


def _fetch_pageup_jobs(url: str, company: str) -> list[PublicJob]:
    return _fetch_career_job_details(parse_pageup(_fetch_html(url), company, url))


def _fetch_hkjc_jobs(url: str, company: str) -> list[PublicJob]:
    return _fetch_career_job_details(parse_hkjc(_fetch_html(url), company, url))


def _fetch_json(url: str) -> Any:
    request = Request(
        url,
        headers={
            "Accept": "application/json",
            "User-Agent": "AIJobAgent/1.0",
        },
    )
    tls_context = ssl.create_default_context(cafile=certifi.where())
    with urlopen(
        request,
        timeout=REQUEST_TIMEOUT_SECONDS,
        context=tls_context,
    ) as response:
        body = response.read(MAX_RESPONSE_BYTES + 1)
    if len(body) > MAX_RESPONSE_BYTES:
        raise ValueError(f"Public feed response exceeded {MAX_RESPONSE_BYTES} bytes.")
    return json.loads(body)


def _post_json(url: str, payload: dict[str, Any]) -> Any:
    request = Request(
        url,
        data=json.dumps(payload).encode(),
        headers={
            "Accept": "application/json",
            "Content-Type": "application/json",
            "User-Agent": "AIJobAgent/1.0",
        },
        method="POST",
    )
    tls_context = ssl.create_default_context(cafile=certifi.where())
    with urlopen(
        request,
        timeout=REQUEST_TIMEOUT_SECONDS,
        context=tls_context,
    ) as response:
        body = response.read(MAX_RESPONSE_BYTES + 1)
    if len(body) > MAX_RESPONSE_BYTES:
        raise ValueError(f"Public feed response exceeded {MAX_RESPONSE_BYTES} bytes.")
    return json.loads(body)


def _fetch_xml(url: str) -> bytes:
    request = Request(
        url,
        headers={
            "Accept": "application/rss+xml, application/atom+xml, application/xml, text/xml",
            "User-Agent": "AIJobAgent/1.0",
        },
    )
    tls_context = ssl.create_default_context(cafile=certifi.where())
    with urlopen(
        request,
        timeout=REQUEST_TIMEOUT_SECONDS,
        context=tls_context,
    ) as response:
        body = response.read(MAX_RESPONSE_BYTES + 1)
    if len(body) > MAX_RESPONSE_BYTES:
        raise ValueError(f"Public feed response exceeded {MAX_RESPONSE_BYTES} bytes.")
    return body


def _fetch_html(url: str) -> bytes:
    request = Request(
        url,
        headers={
            "Accept": "text/html, application/xhtml+xml",
            "User-Agent": "AIJobAgent/1.0",
        },
    )
    tls_context = ssl.create_default_context(cafile=certifi.where())
    with urlopen(
        request,
        timeout=REQUEST_TIMEOUT_SECONDS,
        context=tls_context,
    ) as response:
        body = response.read(MAX_RESPONSE_BYTES + 1)
    if len(body) > MAX_RESPONSE_BYTES:
        raise ValueError(f"Career page response exceeded {MAX_RESPONSE_BYTES} bytes.")
    return body


def _fetch_workday_jobs(tenant: str, site: str, company: str) -> list[PublicJob]:
    api_base = f"https://{tenant}.wd3.myworkdayjobs.com/wday/cxs/{tenant}/{quote(site, safe='')}"
    search_response = _post_json(
        f"{api_base}/jobs",
        {"appliedFacets": {}, "limit": 20, "offset": 0, "searchText": ""},
    )
    if not isinstance(search_response, dict) or not isinstance(
        search_response.get("jobPostings"), list
    ):
        raise ValueError("Workday returned an unexpected job-search response shape.")

    def find_hong_kong_facet(facets: Any) -> str | None:
        if not isinstance(facets, list):
            return None
        for facet in facets:
            if not isinstance(facet, dict):
                continue
            values = facet.get("values")
            if facet.get("facetParameter") == "locationCountry" and isinstance(values, list):
                for value in values:
                    if (
                        isinstance(value, dict)
                        and isinstance(value.get("id"), str)
                        and location_matches_region(value.get("descriptor"))
                    ):
                        return value["id"]
            nested_value = find_hong_kong_facet(values)
            if nested_value:
                return nested_value
        return None

    hong_kong_facet = find_hong_kong_facet(search_response.get("facets"))
    if hong_kong_facet:
        applied_facets = {"locationCountry": [hong_kong_facet]}
        first_page = _post_json(
            f"{api_base}/jobs",
            {
                "appliedFacets": applied_facets,
                "limit": 20,
                "offset": 0,
                "searchText": "",
            },
        )
        if not isinstance(first_page, dict) or not isinstance(first_page.get("jobPostings"), list):
            raise ValueError("Workday returned an unexpected job-search response shape.")
        total = first_page.get("total")
        if not isinstance(total, int) or total < 0:
            raise ValueError("Workday returned an invalid job-search total.")
        postings = list(first_page["jobPostings"])
        for offset in range(20, total, 20):
            page = _post_json(
                f"{api_base}/jobs",
                {
                    "appliedFacets": applied_facets,
                    "limit": 20,
                    "offset": offset,
                    "searchText": "",
                },
            )
            if not isinstance(page, dict) or not isinstance(page.get("jobPostings"), list):
                raise ValueError("Workday returned an unexpected job-search response shape.")
            postings.extend(page["jobPostings"])
    else:
        postings = search_response["jobPostings"]
        total = search_response.get("total")
        if isinstance(total, int) and total > len(postings):
            logger.warning(
                "Workday board %s has no Hong Kong location facet; only its first page can be checked.",
                company,
            )

    hk_postings = []
    for posting in postings:
        if not isinstance(posting, dict) or not location_matches_region(
            posting.get("locationsText")
        ):
            continue
        external_path = posting.get("externalPath")
        if not isinstance(external_path, str) or not external_path.startswith("/job/"):
            logger.warning("Skipped a Workday listing with an invalid job path for %s.", company)
            continue
        hk_postings.append((posting, external_path))

    def fetch_detail(
        posting_and_path: tuple[dict[str, Any], str],
    ) -> PublicJob | None:
        posting, external_path = posting_and_path
        try:
            detail = _fetch_json(f"{api_base}{external_path}")
        except (URLError, TimeoutError, OSError, UnicodeError, json.JSONDecodeError, ValueError):
            logger.exception(
                "Could not retrieve Workday job details for %s (%s).",
                company,
                posting.get("title"),
            )
            return None
        details = detail.get("jobPostingInfo") if isinstance(detail, dict) else None
        if not isinstance(details, dict):
            logger.warning("Skipped a Workday listing without job details for %s.", company)
            return None
        job = _normalize_record(
            external_id=details.get("jobReqId") or details.get("id"),
            company=company,
            role=details.get("title") or posting.get("title"),
            description=details.get("jobDescription"),
            url=details.get("externalUrl")
            or f"https://{tenant}.wd3.myworkdayjobs.com/{quote(site, safe='')}{external_path}",
            details=[
                ("Location", details.get("location") or posting.get("locationsText")),
                ("Employment type", details.get("timeType") or posting.get("timeType")),
                ("Posted", details.get("postedOn") or posting.get("postedOn")),
            ],
            location=details.get("location") or posting.get("locationsText"),
        )
        if job is not None:
            return job
        logger.warning("Skipped an invalid Workday detail record for %s.", company)
        return None

    with ThreadPoolExecutor(max_workers=5) as executor:
        return [
            job
            for job in executor.map(fetch_detail, hk_postings)
            if job is not None
        ]


def _fetch_arbeitnow() -> list[PublicJob]:
    return parse_arbeitnow(_fetch_json("https://www.arbeitnow.com/api/job-board-api"))


def _fetch_jobicy() -> list[PublicJob]:
    return parse_jobicy(_fetch_json("https://jobicy.com/api/jobs?count=100"))


def _fetch_remoteok() -> list[PublicJob]:
    return parse_remoteok(_fetch_json("https://remoteok.com/api"))


def _source_config(variable: str) -> list[dict[str, Any]]:
    raw_config = os.getenv(variable)
    if raw_config is None:
        config = _DEFAULT_SOURCE_CONFIGS.get(variable, [])
    else:
        try:
            config = json.loads(raw_config)
        except json.JSONDecodeError as error:
            raise ValueError(f"{variable} must contain a JSON array.") from error
    if not isinstance(config, list) or any(not isinstance(item, dict) for item in config):
        raise ValueError(f"{variable} must contain a JSON array of objects.")
    return config


def _required_config_text(item: dict[str, Any], key: str, variable: str) -> str:
    value = item.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"Each entry in {variable} must include a non-empty '{key}'.")
    return value.strip()


def _source_key(kind: str, name: str) -> str:
    normalized_name = re.sub(r"[^a-z0-9_-]+", "-", name.lower()).strip("-")
    if not normalized_name:
        raise ValueError(f"Invalid {kind} source name: {name!r}.")
    source = f"{kind}:{normalized_name}"
    if len(source) > 80:
        raise ValueError(f"{kind} source name must be at most 74 characters.")
    return source


def _configured_sources() -> list[tuple[str, Callable[[], list[PublicJob]]]]:
    sources: list[tuple[str, Callable[[], list[PublicJob]]]] = []

    for item in _source_config("RSS_FEEDS"):
        name = _required_config_text(item, "name", "RSS_FEEDS")
        url = _required_config_text(item, "url", "RSS_FEEDS")
        parsed_url = urlsplit(url)
        if parsed_url.scheme not in {"http", "https"} or not parsed_url.netloc:
            raise ValueError(f"RSS_FEEDS entry {name!r} must use an HTTP(S) URL.")
        company = item.get("company")
        if company is not None and not isinstance(company, str):
            raise ValueError(f"RSS_FEEDS entry {name!r} has an invalid company.")
        source = _source_key("rss", name)
        sources.append(
            (
                source,
                lambda url=url, company=company, name=name: parse_rss(
                    _fetch_xml(url),
                    company=company,
                    source_name=name,
                ),
            )
        )

    for item in _source_config("CAREER_PAGE_SOURCES"):
        name = _required_config_text(item, "name", "CAREER_PAGE_SOURCES")
        company = _required_config_text(item, "company", "CAREER_PAGE_SOURCES")
        url = _required_config_text(item, "url", "CAREER_PAGE_SOURCES")
        parser_name = item.get("parser", "jsonld")
        if parser_name not in {"jsonld", "government", "pageup", "hkjc"}:
            raise ValueError(f"Unsupported career page parser: {parser_name!r}.")
        parsed_url = urlsplit(url)
        if parsed_url.scheme not in {"http", "https"} or not parsed_url.netloc:
            raise ValueError(f"CAREER_PAGE_SOURCES entry {name!r} must use an HTTP(S) URL.")
        source = _source_key("career", name)
        sources.append(
            (
                source,
                lambda company=company, url=url, parser_name=parser_name: (
                    parse_government_vacancies(_fetch_html(url), url)
                    if parser_name == "government"
                    else _fetch_pageup_jobs(url, company)
                    if parser_name == "pageup"
                    else _fetch_hkjc_jobs(url, company)
                    if parser_name == "hkjc"
                    else parse_career_page(_fetch_html(url), company, url)
                ),
            )
        )

    for item in _source_config("JOB_SITE_BOARDS"):
        provider = _required_config_text(item, "provider", "JOB_SITE_BOARDS").lower()
        board_key = "board" if provider == "greenhouse" else "site"
        if provider not in {"greenhouse", "lever"}:
            raise ValueError("JOB_SITE_BOARDS provider must be 'greenhouse' or 'lever'.")
        board = _required_config_text(item, board_key, "JOB_SITE_BOARDS")
        company = _required_config_text(item, "company", "JOB_SITE_BOARDS")
        if not re.fullmatch(r"[A-Za-z0-9._-]+", board):
            raise ValueError(f"Invalid {provider} board identifier: {board!r}.")
        source = _source_key(provider, board)
        if provider == "greenhouse":
            fetch = lambda board=board, company=company: parse_greenhouse(
                _fetch_json(
                    f"https://boards-api.greenhouse.io/v1/boards/{quote(board, safe='')}/jobs?content=true"
                ),
                company,
            )
        else:
            fetch = lambda board=board, company=company: parse_lever(
                _fetch_json(
                    f"https://api.lever.co/v0/postings/{quote(board, safe='')}?mode=json"
                ),
                company,
            )
        sources.append((source, fetch))

    for item in _source_config("WORKDAY_BOARDS"):
        tenant = _required_config_text(item, "tenant", "WORKDAY_BOARDS").lower()
        site = _required_config_text(item, "site", "WORKDAY_BOARDS")
        company = _required_config_text(item, "company", "WORKDAY_BOARDS")
        if not re.fullmatch(r"[a-z0-9-]+", tenant):
            raise ValueError(f"Invalid Workday tenant: {tenant!r}.")
        if not re.fullmatch(r"[A-Za-z0-9_-]+", site):
            raise ValueError(f"Invalid Workday site identifier: {site!r}.")
        source = _source_key("workday", f"{tenant}-{site}")
        sources.append(
            (
                source,
                lambda tenant=tenant, site=site, company=company: _fetch_workday_jobs(
                    tenant,
                    site,
                    company,
                ),
            )
        )

    return sources


def _persist_jobs(source: str, jobs: list[PublicJob]) -> int:
    inserted = 0
    seen_external_ids: set[str] = set()
    seen_urls: set[str] = set()
    with SessionLocal.begin() as session:
        for public_job in jobs:
            if (
                public_job.url in seen_urls
                or (
                    public_job.external_id is not None
                    and public_job.external_id in seen_external_ids
                )
            ):
                continue
            seen_urls.add(public_job.url)
            if public_job.external_id is not None:
                seen_external_ids.add(public_job.external_id)
            identity_conditions = [Job.url == public_job.url]
            if public_job.external_id is not None:
                identity_conditions.append(Job.external_id == public_job.external_id)
            existing = session.scalar(
                select(Job.id).where(
                    Job.source == source,
                    or_(*identity_conditions),
                )
            )
            if existing is not None:
                continue
            session.add(
                Job(
                    source=source,
                    external_id=public_job.external_id,
                    company=public_job.company,
                    role=public_job.role,
                    description=public_job.description,
                    url=public_job.url,
                    location=public_job.location,
                    status="queued",
                )
            )
            inserted += 1
    return inserted


_FETCHERS: dict[str, Callable[[], list[PublicJob]]] = {
    "arbeitnow": _fetch_arbeitnow,
    "jobicy": _fetch_jobicy,
    "remoteok": _fetch_remoteok,
}


def _collect_sources(source_names: tuple[str, ...]) -> int:
    inserted = 0
    for source in source_names:
        try:
            fetched_jobs = _FETCHERS[source]()
        except (URLError, TimeoutError, OSError, UnicodeError, json.JSONDecodeError, ValueError):
            logger.exception("Could not retrieve or parse the %s public job feed.", source)
            continue
        jobs = [job for job in fetched_jobs if location_matches_region(job.location)]
        if len(jobs) < len(fetched_jobs):
            logger.info(
                "Skipped %s %s listings outside the configured region.",
                len(fetched_jobs) - len(jobs),
                source,
            )
        try:
            source_inserted = _persist_jobs(source, jobs)
        except SQLAlchemyError:
            logger.exception("Could not store jobs from the %s public feed.", source)
            continue
        inserted += source_inserted
        logger.info("Collected %s new jobs from %s.", source_inserted, source)

    if inserted and JOB_PROCESSING_ENABLED:
        try:
            process_pending_jobs()
        except (OSError, RuntimeError, ValueError):
            logger.exception(
                "Collected %s public jobs, but could not process the queued jobs yet.",
                inserted,
            )
    return inserted


def collect_configured_public_jobs() -> int:
    try:
        configured_sources = _configured_sources()
    except (ValueError, TypeError):
        logger.exception("Could not read RSS feed or job-site source configuration.")
        return 0

    inserted = 0
    for source, fetch in configured_sources:
        try:
            fetched_jobs = fetch()
        except (URLError, TimeoutError, OSError, UnicodeError, json.JSONDecodeError, ValueError):
            logger.exception("Could not retrieve or parse the configured %s source.", source)
            continue
        jobs = [job for job in fetched_jobs if location_matches_region(job.location)]
        if len(jobs) < len(fetched_jobs):
            logger.info(
                "Skipped %s %s listings outside the configured region.",
                len(fetched_jobs) - len(jobs),
                source,
            )
        try:
            source_inserted = _persist_jobs(source, jobs)
        except SQLAlchemyError:
            logger.exception("Could not store jobs from the configured %s source.", source)
            continue
        inserted += source_inserted
        logger.info("Collected %s new jobs from %s.", source_inserted, source)

    if inserted and JOB_PROCESSING_ENABLED:
        try:
            process_pending_jobs()
        except (OSError, RuntimeError, ValueError):
            logger.exception(
                "Collected %s configured jobs, but could not process the queued jobs yet.",
                inserted,
            )
    return inserted


def collect_frequent_public_jobs() -> int:
    return _collect_sources(("arbeitnow", "remoteok"))


def collect_hourly_public_jobs() -> int:
    return _collect_sources(("jobicy",))
