import os

from sqlalchemy.engine import make_url
from sqlalchemy.exc import ArgumentError


def validate_collection_settings(
    database_url: str | None,
    job_processing_enabled: bool,
) -> None:
    if job_processing_enabled:
        raise RuntimeError(
            "Set JOB_PROCESSING_ENABLED=false for public-feed collection."
        )
    if not database_url:
        raise RuntimeError("Set DATABASE_URL to the Neon connection string.")

    try:
        url = make_url(database_url)
    except (ArgumentError, ValueError):
        raise RuntimeError("DATABASE_URL is not a valid PostgreSQL URL.") from None

    if (
        url.get_backend_name() != "postgresql"
        or not (url.host or "").lower().endswith(".neon.tech")
        or not url.password
        or url.query.get("sslmode") not in {"require", "verify-ca", "verify-full"}
    ):
        raise RuntimeError(
            "DATABASE_URL must be a TLS-enabled Neon PostgreSQL URL."
        )


def run_public_job_collection(
    database_url: str | None,
    job_processing_enabled: bool,
) -> dict[str, int]:
    validate_collection_settings(database_url, job_processing_enabled)

    from jobs.public_sources import (
        collect_configured_public_jobs,
        collect_frequent_public_jobs,
        collect_hourly_public_jobs,
    )

    return {
        "frequent": collect_frequent_public_jobs(),
        "hourly": collect_hourly_public_jobs(),
        "configured": collect_configured_public_jobs(),
    }


def main() -> None:
    from config import JOB_PROCESSING_ENABLED

    counts = run_public_job_collection(
        os.getenv("DATABASE_URL"),
        JOB_PROCESSING_ENABLED,
    )
    print(
        "Public job collection finished. New listings: "
        f"frequent={counts['frequent']}, hourly={counts['hourly']}, "
        f"configured={counts['configured']}."
    )


if __name__ == "__main__":
    main()
