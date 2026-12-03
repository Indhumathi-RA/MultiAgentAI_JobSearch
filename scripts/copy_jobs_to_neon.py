import argparse
import os
from collections.abc import Mapping, Sequence

from sqlalchemy import create_engine, inspect, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.engine import make_url

LISTING_FIELDS = (
    "source",
    "external_id",
    "company",
    "role",
    "location",
    "description",
    "url",
    "created_at",
    "updated_at",
)

INSERT_JOB = text(
    "INSERT INTO jobs "
    "(source, external_id, company, role, location, description, url, status, "
    "match_score, attempt_count, created_at, updated_at) "
    "VALUES (:source, :external_id, :company, :role, :location, :description, "
    ":url, :status, :match_score, :attempt_count, :created_at, :updated_at) "
    "ON CONFLICT DO NOTHING"
)


def listing_records(rows: Sequence[Mapping[str, object]]) -> list[dict[str, object]]:
    return [
        {
            **{field: row[field] for field in LISTING_FIELDS},
            "status": "queued",
            "match_score": None,
            "attempt_count": 0,
        }
        for row in rows
    ]


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Copy local job listings to Neon without application data."
    )
    parser.add_argument(
        "--execute",
        action="store_true",
        help="write the listings to Neon; without this flag, only preview the local count",
    )
    args = parser.parse_args()

    from database.connection import engine as source_engine

    source_host = (source_engine.url.host or "").lower()
    if source_engine.dialect.name != "postgresql" or source_host not in {
        "localhost",
        "127.0.0.1",
        "::1",
    }:
        raise RuntimeError(
            "The source must be local PostgreSQL. No data was copied."
        )

    with source_engine.connect() as source:
        rows = [
            dict(row)
            for row in source.execute(
                text(
                    "SELECT source, external_id, company, role, location, "
                    "description, url, created_at, updated_at "
                    "FROM jobs ORDER BY id"
                )
            ).mappings()
        ]
    records = listing_records(rows)
    print(f"Local job listings found: {len(records)}")
    if not args.execute:
        print("Preview only; Neon was not contacted or changed.")
        return

    neon_url_text = os.getenv("NEON_DATABASE_URL", "postgresql://neondb_owner:npg_Bk1IA5gnOqVa@ep-tiny-brook-bdnfmd30-pooler.c-8.us-east-2.aws.neon.tech/neondb?sslmode=require&channel_binding=require").strip()
    if not neon_url_text:
        raise RuntimeError(
            "Set NEON_DATABASE_URL in your local, git-ignored .env file. "
            "Do not paste the connection string into chat."
        )

    neon_url = make_url(neon_url_text)
    if neon_url.get_backend_name() != "postgresql" or not (
        neon_url.host or ""
    ).lower().endswith(".neon.tech"):
        raise RuntimeError(
            "NEON_DATABASE_URL must point to a Neon PostgreSQL database. "
            "No data was copied."
        )
    if not neon_url.password:
        raise RuntimeError("NEON_DATABASE_URL must include a password.")
    query = dict(neon_url.query)
    if query.get("sslmode") not in {"require", "verify-ca", "verify-full"}:
        query["sslmode"] = "require"
    neon_url = neon_url.set(
        drivername="postgresql+psycopg",
        query=query,
    )

    target_engine = create_engine(
        neon_url,
        pool_pre_ping=True,
        hide_parameters=True,
    )
    try:
        with target_engine.connect() as target:
            if "jobs" not in inspect(target).get_table_names():
                raise RuntimeError(
                    "Neon has no jobs table yet. No data was copied."
                )
            existing_count = target.execute(
                text("SELECT COUNT(*) FROM jobs")
            ).scalar_one()
        print(f"Current Neon job rows: {existing_count}")
        try:
            with target_engine.begin() as target:
                result = target.execute(INSERT_JOB, records) if records else None
        except DBAPIError as error:
            sqlstate = getattr(error.orig, "sqlstate", None)
            code = f" SQLSTATE {sqlstate}." if sqlstate else ""
            raise RuntimeError(
                f"Neon rejected the copy; the transaction was rolled back.{code}"
            ) from None
        inserted = result.rowcount if result is not None else 0
        with target_engine.connect() as target:
            final_count = target.execute(
                text("SELECT COUNT(*) FROM jobs")
            ).scalar_one()
        print(
            f"Copy complete. Rows inserted: {inserted}. "
            f"Neon job rows now: {final_count}."
        )
        print(
            "Only listing fields were copied. Match scores were removed; "
            "status was reset to queued."
        )
    finally:
        target_engine.dispose()


if __name__ == "__main__":
    main()
