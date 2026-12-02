from sqlalchemy.orm import Session

from database.models import Application, Approval, utc_now

class TrackerAgent:
    def create_from_approval(
        self,
        approval: Approval,
        session: Session,
    ) -> Application:
        now = utc_now()
        application = Application(
            job_id=approval.job_id,
            company=approval.job.company,
            role=approval.job.role,
            score=approval.job.match_score,
            status=(
                "awaiting_final_review"
                if approval.job.source == "workday:aia-external"
                else "approved_for_manual_submission"
            ),
            created_at=now,
            updated_at=now,
        )
        session.add(application)
        return application