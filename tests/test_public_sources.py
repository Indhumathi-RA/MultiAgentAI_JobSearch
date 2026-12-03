import unittest
from unittest.mock import patch

from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from database.models import Base, Job
from jobs.public_sources import (
    PublicJob,
    _collect_sources,
    _configured_sources,
    _career_detail_description,
    _fetch_workday_jobs,
    _persist_jobs,
    parse_arbeitnow,
    parse_career_page,
    parse_greenhouse,
    parse_government_vacancies,
    parse_hkjc,
    parse_jobicy,
    parse_lever,
    parse_pageup,
    parse_remoteok,
    parse_rss,
    parse_workday,
    collect_configured_public_jobs,
)


class PublicSourceParsingTests(unittest.TestCase):
    def test_arbeitnow_converts_html_and_adds_location(self):
        jobs = parse_arbeitnow(
            {
                "data": [
                    {
                        "slug": "role-1",
                        "company_name": "Example GmbH",
                        "title": "Engineer",
                        "description": "<p>Build APIs</p>",
                        "url": "https://arbeitnow.com/jobs/role-1",
                        "location": "Berlin",
                        "tags": ["Python"],
                    }
                ]
            }
        )

        self.assertEqual(len(jobs), 1)
        self.assertEqual(jobs[0].external_id, "role-1")
        self.assertIn("Build APIs", jobs[0].description)
        self.assertIn("Location: Berlin", jobs[0].description)
        self.assertIn("Tags: Python", jobs[0].description)
        self.assertNotIn("<p>", jobs[0].description)

    def test_jobicy_uses_public_listing_url_and_id(self):
        jobs = parse_jobicy(
            {
                "jobs": [
                    {
                        "id": 123,
                        "companyName": "Example Inc",
                        "jobTitle": "Data Analyst",
                        "jobDescription": "<p>Analyze data</p>",
                        "jobGeo": "Anywhere",
                        "url": "https://jobicy.com/jobs/123",
                    }
                ]
            }
        )

        self.assertEqual(jobs[0].external_id, "123")
        self.assertEqual(jobs[0].url, "https://jobicy.com/jobs/123")
        self.assertIn("Location: Anywhere", jobs[0].description)

    def test_remoteok_skips_metadata_and_rejects_non_web_urls(self):
        with self.assertLogs("jobs.public_sources", level="WARNING") as logs:
            jobs = parse_remoteok(
                [
                    {"legal": "Please link back to Remote OK."},
                    {
                        "id": "456",
                        "company": "Example LLC",
                        "position": "Developer",
                        "description": "<p>Write software</p>",
                        "url": "https://remoteok.com/remote-jobs/456",
                        "location": "Hong Kong",
                        "tags": ["python"],
                    },
                    {
                        "id": "457",
                        "company": "Bad URL Co",
                        "position": "Developer",
                        "description": "Untrusted URL",
                        "url": "javascript:alert(1)",
                    },
                    {
                        "id": "458",
                        "company": "Malformed URL Co",
                        "position": "Developer",
                        "description": "Malformed URL",
                        "url": "https://[",
                    },
                ]
            )

        self.assertEqual(len(jobs), 1)
        self.assertEqual(jobs[0].external_id, "456")
        self.assertEqual(jobs[0].location, "Hong Kong")
        self.assertIn("Tags: python", jobs[0].description)
        self.assertEqual(len(logs.output), 2)

    def test_rss_and_atom_entries_keep_listing_url_and_company(self):
        rss_jobs = parse_rss(
            """<?xml version="1.0"?>
            <rss xmlns:content="http://purl.org/rss/1.0/modules/content/">
              <channel>
                <title>Acme Careers</title>
                <item>
                  <guid>role-1</guid>
                  <title>Platform Engineer</title>
                  <link>https://acme.example/jobs/1</link>
                  <content:encoded>&lt;p&gt;Build systems&lt;/p&gt;</content:encoded>
                </item>
              </channel>
            </rss>"""
        )
        atom_jobs = parse_rss(
            """<feed xmlns="http://www.w3.org/2005/Atom">
              <title>Engineering jobs</title>
              <entry>
                <id>role-2</id>
                <title>Data Engineer</title>
                <link href="https://jobs.example/2" rel="alternate" />
                <summary>Build data pipelines</summary>
              </entry>
            </feed>""",
            company="Example Inc",
            source_name="example",
        )

        self.assertEqual(rss_jobs[0].external_id, "role-1")
        self.assertEqual(rss_jobs[0].company, "Acme Careers")
        self.assertEqual(rss_jobs[0].url, "https://acme.example/jobs/1")
        self.assertEqual(rss_jobs[0].description, "Build systems")
        self.assertEqual(atom_jobs[0].company, "Example Inc")
        self.assertEqual(atom_jobs[0].role, "Data Engineer")
        self.assertEqual(atom_jobs[0].url, "https://jobs.example/2")

    def test_greenhouse_and_lever_parse_public_board_listings(self):
        greenhouse_jobs = parse_greenhouse(
            {
                "jobs": [
                    {
                        "id": 12,
                        "title": "Backend Engineer",
                        "content": "<p>Build services</p>",
                        "absolute_url": "https://boards.greenhouse.io/acme/jobs/12",
                        "location": {"name": "Remote"},
                    }
                ]
            },
            "Acme",
        )
        lever_jobs = parse_lever(
            [
                {
                    "id": "role-13",
                    "text": "Product Analyst",
                    "descriptionPlain": "Analyze product data",
                    "hostedUrl": "https://jobs.lever.co/acme/role-13",
                    "categories": {"location": "Toronto", "team": "Product"},
                }
            ],
            "Acme",
        )

        self.assertEqual(greenhouse_jobs[0].external_id, "12")
        self.assertIn("Location: Remote", greenhouse_jobs[0].description)
        self.assertEqual(lever_jobs[0].url, "https://jobs.lever.co/acme/role-13")
        self.assertIn("Team: Product", lever_jobs[0].description)

    def test_workday_results_preserve_board_ids_and_urls(self):
        jobs = parse_workday(
            {
                "jobPostings": [
                    {
                        "title": "Engineer",
                        "externalPath": "/job/HK/Engineer_JR-100",
                        "locationsText": "Hong Kong, HK-AIA",
                        "bulletFields": ["JR-100"],
                        "timeType": "Full time",
                    },
                    {
                        "title": "Analyst",
                        "externalPath": "/job/Singapore/Analyst_JR-101",
                        "locationsText": "Singapore",
                    },
                ]
            },
            "AIA",
            "https://aia.wd3.myworkdayjobs.com/External",
        )

        self.assertEqual(len(jobs), 2)
        self.assertEqual(jobs[0].external_id, "JR-100")
        self.assertEqual(
            jobs[0].url,
            "https://aia.wd3.myworkdayjobs.com/job/HK/Engineer_JR-100",
        )
        self.assertEqual(jobs[0].location, "Hong Kong, HK-AIA")

    def test_public_career_page_reads_jobposting_jsonld(self):
        jobs = parse_career_page(
            """<script type="application/ld+json">
            {"@context":"https://schema.org","@graph":[{
              "@type":"JobPosting","identifier":{"value":"REQ-1"},
              "title":"Software Engineer","description":"Build services",
              "url":"https://jobs.example/REQ-1",
              "hiringOrganization":{"name":"Example"},
              "jobLocation":{"address":{"addressLocality":"Hong Kong",
                "addressCountry":"HK"}}
            }]}
            </script>""",
            "Configured Co",
            "https://jobs.example/openings",
        )

        self.assertEqual(len(jobs), 1)
        self.assertEqual(jobs[0].company, "Example")
        self.assertEqual(jobs[0].external_id, "REQ-1")
        self.assertEqual(jobs[0].location, "Hong Kong, HK")

    def test_government_vacancies_table_is_normalized(self):
        jobs = parse_government_vacancies(
            """<table><tr><th>Department</th><th>Job Title</th><th>Job Number</th>
              <th>Salary</th><th>Academic Requirement</th><th>Posting Date</th>
              <th>Closing Date</th><th>Application</th></tr>
              <tr><td>Department of Health</td>
              <td><a href="/job/123">Engineer</a></td>
              <td><a href="/job/123">12345</a></td><td>HKD 30,000</td>
              <td>Degree</td><td>30/11/2026</td><td>10/12/2026</td>
              <td>Available</td></tr></table>""",
            "https://csboa1.csb.gov.hk/csboa/jve/JVE_001_text.action",
        )

        self.assertEqual(len(jobs), 1)
        self.assertEqual(jobs[0].company, "Hong Kong Government")
        self.assertEqual(jobs[0].role, "Engineer")
        self.assertEqual(jobs[0].external_id, "12345")
        self.assertEqual(jobs[0].location, "Hong Kong")
        self.assertEqual(
            jobs[0].url,
            "https://csboa1.csb.gov.hk/job/123",
        )

    def test_pageup_job_board_rows_keep_listing_ids_and_departments(self):
        jobs = parse_pageup(
            """<table><tr><th>Position</th><th>Department</th></tr>
              <tr><td><a href="/798/cw/en/job/499810/role">Engineer</a></td>
              <td>Information Technology</td></tr></table>""",
            "Bank of China (Hong Kong)",
            "https://careers.pageuppeople.com/798/cw/en/listing/",
        )

        self.assertEqual(len(jobs), 1)
        self.assertEqual(jobs[0].external_id, "499810")
        self.assertEqual(jobs[0].role, "Engineer")
        self.assertEqual(jobs[0].location, "Hong Kong")
        self.assertIn("Information Technology", jobs[0].description)

    def test_hkjc_job_rows_require_hong_kong_location(self):
        jobs = parse_hkjc(
            """<table>
              <tr><td><a href="/job/Sha-Tin-Engineer/1359764266/">Engineer</a></td>
              <td>Information Technology</td>
              <td>Sha Tin, New Territories, HK</td></tr>
              <tr><td><a href="/job/Shenzhen-Engineer/1359764267/">Engineer</a></td>
              <td>Information Technology</td><td>Shenzhen</td></tr>
            </table>""",
            "Hong Kong Jockey Club",
            "https://careers.hkjc.com/go/Information-Technology-Jobs/9779666/",
        )

        self.assertEqual(len(jobs), 1)
        self.assertEqual(jobs[0].external_id, "1359764266")
        self.assertEqual(jobs[0].location, "Sha Tin, New Territories, HK")

    def test_career_detail_extracts_role_description(self):
        description = _career_detail_description(
            b"<h2>Responsibilities:</h2><p>Develop banking systems.</p>"
            b"<button>Apply Now!</button><footer>Navigation</footer>"
        )

        self.assertEqual(description, "Develop banking systems.")

    def test_workday_fetch_requests_details_only_for_hong_kong_jobs(self):
        with (
            patch(
                "jobs.public_sources._post_json",
                side_effect=[
                    {
                        "jobPostings": [],
                        "total": 2,
                        "facets": [
                            {
                                "facetParameter": "locationMainGroup",
                                "values": [
                                    {
                                        "facetParameter": "locationCountry",
                                        "values": [
                                            {"id": "hk-id", "descriptor": "Hong Kong"}
                                        ],
                                    }
                                ],
                            }
                        ],
                    },
                    {
                        "jobPostings": [
                            {
                                "title": "Engineer",
                                "externalPath": "/job/HK/Engineer",
                                "locationsText": "Hong Kong",
                            },
                            {
                                "title": "Analyst",
                                "externalPath": "/job/Singapore/Analyst",
                                "locationsText": "Singapore",
                            },
                        ],
                        "total": 21,
                    },
                    {
                        "jobPostings": [
                            {
                                "title": "Senior Engineer",
                                "externalPath": "/job/HK/Senior-Engineer",
                                "locationsText": "Hong Kong",
                            }
                        ],
                        "total": 21,
                    },
                ],
            ) as search_page,
            patch(
                "jobs.public_sources._fetch_json",
                return_value={
                    "jobPostingInfo": {
                        "jobReqId": "JR-100",
                        "title": "Engineer",
                        "jobDescription": "<p>Build services</p>",
                        "location": "Hong Kong",
                        "externalUrl": "https://jobs.example/JR-100",
                    }
                },
            ) as fetch_detail,
        ):
            jobs = _fetch_workday_jobs("aia", "External", "AIA")

        self.assertEqual(len(jobs), 2)
        self.assertEqual(jobs[0].external_id, "JR-100")
        self.assertEqual(jobs[0].description, "Build services\n\nLocation: Hong Kong")
        self.assertEqual(fetch_detail.call_count, 2)
        self.assertCountEqual(
            [call.args[0] for call in fetch_detail.call_args_list],
            [
                "https://aia.wd3.myworkdayjobs.com/wday/cxs/aia/External/job/HK/Engineer",
                "https://aia.wd3.myworkdayjobs.com/wday/cxs/aia/External/job/HK/Senior-Engineer",
            ],
        )
        self.assertEqual(search_page.call_count, 3)
        self.assertEqual(
            search_page.call_args_list[1].args[1],
            {
                "appliedFacets": {"locationCountry": ["hk-id"]},
                "limit": 20,
                "offset": 0,
                "searchText": "",
            },
        )
        self.assertEqual(search_page.call_args_list[2].args[1]["offset"], 20)

    def test_default_career_sources_cover_all_requested_employers(self):
        with patch.dict("os.environ", {}, clear=True):
            source_names = {
                name
                for name, _ in _configured_sources()
            }

        self.assertEqual(
            source_names,
            {
                "workday:aia-external",
                "workday:hkex-hkexcareerpage",
                "career:hsbc",
                "career:hang-seng-bank",
                "career:bank-of-china-hong-kong",
                "career:pccw",
                "career:hong-kong-jockey-club-it",
                "career:hong-kong-jockey-club-charities",
                "career:hong-kong-jockey-club-racing",
                "career:mtr",
                "career:cathay-pacific",
                "career:hong-kong-government",
            },
        )


class PublicSourcePersistenceTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(self.engine)
        self.session_factory = sessionmaker(
            bind=self.engine,
            autoflush=False,
            expire_on_commit=False,
        )
        self.session_factory_patch = patch(
            "jobs.public_sources.SessionLocal",
            self.session_factory,
        )
        self.session_factory_patch.start()

    def tearDown(self):
        self.session_factory_patch.stop()
        self.engine.dispose()

    def test_persistence_deduplicates_by_source_and_external_id(self):
        job = parse_jobicy(
            {
                "jobs": [
                    {
                        "id": 789,
                        "companyName": "Example",
                        "jobTitle": "Engineer",
                        "jobDescription": "Build software",
                        "url": "https://jobicy.com/jobs/789",
                    }
                ]
            }
        )[0]

        self.assertEqual(_persist_jobs("jobicy", [job, job]), 1)
        self.assertEqual(_persist_jobs("jobicy", [job]), 0)
        with self.session_factory() as session:
            stored_jobs = session.scalars(select(Job)).all()
        self.assertEqual(len(stored_jobs), 1)
        self.assertEqual(stored_jobs[0].status, "queued")

    def test_collection_processes_newly_persisted_jobs(self):
        public_job = PublicJob(
            external_id="101",
            company="Example",
            role="Engineer",
            description="Build software",
            url="https://jobicy.com/jobs/101",
            location="Hong Kong",
        )
        outside_region_job = PublicJob(
            external_id="102",
            company="Example",
            role="Engineer",
            description="Build software",
            url="https://jobicy.com/jobs/102",
            location="Latin America",
        )
        with (
            patch.dict(
                "jobs.public_sources._FETCHERS",
                {"jobicy": lambda: [public_job, outside_region_job]},
            ),
            patch("jobs.public_sources.process_pending_jobs") as process_jobs,
        ):
            collected = _collect_sources(("jobicy",))

        self.assertEqual(collected, 1)
        process_jobs.assert_called_once_with()
        with self.session_factory() as session:
            stored_jobs = session.scalars(select(Job)).all()
        self.assertEqual(len(stored_jobs), 1)
        self.assertEqual(stored_jobs[0].status, "queued")

    def test_collection_skips_job_processing_when_disabled(self):
        public_job = PublicJob(
            external_id="103",
            company="Example",
            role="Engineer",
            description="Build software",
            url="https://jobicy.com/jobs/103",
            location="Hong Kong",
        )
        with (
            patch("jobs.public_sources.JOB_PROCESSING_ENABLED", False),
            patch.dict("jobs.public_sources._FETCHERS", {"jobicy": lambda: [public_job]}),
            patch("jobs.public_sources.process_pending_jobs") as process_jobs,
        ):
            collected = _collect_sources(("jobicy",))

        self.assertEqual(collected, 1)
        process_jobs.assert_not_called()

    def test_configured_rss_and_job_boards_enter_the_same_pipeline(self):
        with (
            patch.dict(
                "os.environ",
                {
                    "RSS_FEEDS": (
                        '[{"name":"acme-careers","url":"https://acme.example/feed.xml",'
                        '"company":"Acme"}]'
                    ),
                    "JOB_SITE_BOARDS": (
                        '[{"provider":"greenhouse","board":"acme","company":"Acme"},'
                        '{"provider":"lever","site":"acme","company":"Acme"}]'
                    ),
                    "WORKDAY_BOARDS": "[]",
                    "CAREER_PAGE_SOURCES": "[]",
                },
            ),
            patch(
                "jobs.public_sources._fetch_xml",
                return_value=(
                    b"<rss><channel><item><guid>rss-1</guid><title>RSS Engineer</title>"
                    b"<link>https://acme.example/jobs/rss-1</link><location>Hong Kong</location>"
                    b"<description>Build from feeds</description></item></channel></rss>"
                ),
            ),
            patch(
                "jobs.public_sources._fetch_json",
                side_effect=[
                    {
                        "jobs": [
                            {
                                "id": "gh-1",
                                "title": "Greenhouse Engineer",
                                "content": "Build from Greenhouse",
                                "absolute_url": "https://boards.greenhouse.io/acme/jobs/1",
                                "location": {"name": "Hong Kong"},
                            }
                        ]
                    },
                    [
                        {
                            "id": "lever-1",
                            "text": "Lever Engineer",
                            "descriptionPlain": "Build from Lever",
                            "hostedUrl": "https://jobs.lever.co/acme/1",
                            "categories": {"location": "Hong Kong"},
                        }
                    ],
                ],
            ),
            patch("jobs.public_sources.process_pending_jobs") as process_jobs,
        ):
            collected = collect_configured_public_jobs()

        self.assertEqual(collected, 3)
        process_jobs.assert_called_once_with()
        with self.session_factory() as session:
            stored_jobs = session.scalars(select(Job).order_by(Job.source)).all()
        self.assertEqual(
            [job.source for job in stored_jobs],
            ["greenhouse:acme", "lever:acme", "rss:acme-careers"],
        )
        self.assertTrue(all(job.status == "queued" for job in stored_jobs))


if __name__ == "__main__":
    unittest.main()
