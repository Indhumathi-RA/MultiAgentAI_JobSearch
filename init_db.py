from sqlalchemy import text

from database.connection import engine
from database.models import Application, Approval, Base, Job
from jobs.locations import extract_location

SCHEMA_INIT_LOCK_ID = 4702111567924253268


def initialize_database() -> None:
    with engine.begin() as connection:
        connection.execute(
            text("SELECT pg_advisory_xact_lock(:lock_id)"),
            {"lock_id": SCHEMA_INIT_LOCK_ID},
        )
        Base.metadata.create_all(connection)
        connection.execute(
            text("ALTER TABLE jobs ADD COLUMN IF NOT EXISTS resume_draft TEXT")
        )
        connection.execute(
            text("ALTER TABLE jobs ADD COLUMN IF NOT EXISTS location VARCHAR(200)")
        )
        connection.execute(
            text("ALTER TABLE jobs ADD COLUMN IF NOT EXISTS cover_letter TEXT")
        )
        connection.execute(
            text(
                "ALTER TABLE applications ADD COLUMN IF NOT EXISTS "
                "job_id INTEGER REFERENCES jobs(id)"
            )
        )
        connection.execute(
            text("ALTER TABLE applications ADD COLUMN IF NOT EXISTS notes TEXT")
        )
        connection.execute(
            text(
                "ALTER TABLE applications ADD COLUMN IF NOT EXISTS "
                "submission_message TEXT"
            )
        )
        connection.execute(
            text("ALTER TABLE applications ADD COLUMN IF NOT EXISTS applied_at TIMESTAMP")
        )
        connection.execute(
            text("ALTER TABLE applications ADD COLUMN IF NOT EXISTS updated_at TIMESTAMP")
        )
        connection.execute(
            text(
                "CREATE UNIQUE INDEX IF NOT EXISTS uq_applications_job_id "
                "ON applications(job_id)"
            )
        )
        rows = connection.execute(
            text(
                "SELECT id, description FROM jobs "
                "WHERE location IS NULL AND LOWER(description) LIKE '%location:%'"
            )
        ).all()
        location_updates = [
            {"job_id": job_id, "location": location}
            for job_id, description in rows
            if (location := extract_location(description))
        ]
        if location_updates:
            connection.execute(
                text("UPDATE jobs SET location = :location WHERE id = :job_id"),
                location_updates,
            )


if __name__ == "__main__":
    initialize_database()
    print("PostgreSQL schema is ready.")