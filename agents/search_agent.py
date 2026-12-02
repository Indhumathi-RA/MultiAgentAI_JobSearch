class SearchAgent:

    def get_jobs(self):

        return [

            {
                "company":"HSBC",

                "role":"AI Engineer",

                "description":
                """
                Python
                Machine Learning
                Computer Vision
                ADAS
                """
            },

            {
                "company":"HKEX",

                "role":"Data Engineer",

                "description":
                """
                Python
                Spark
                Databricks
                SQL
                Azure
                """
            },

            {
                "company":"AIA",

                "role":"Data Scientist",

                "description":
                """
                Machine Learning
                NLP
                Python
                AWS
                """
            }
        ]

    def search(self, profile_text, matcher=None):
        matcher = matcher or MatchingAgent()
        jobs = [
            self.match_job(profile_text, job, matcher)
            for job in self.get_jobs()
        ]
        return sorted(jobs, key=lambda job: job["score"], reverse=True)

    def match_job(self, profile_text, job, matcher=None):
        if matcher is None:
            from agents.matching_agent import MatchingAgent

            matcher = MatchingAgent()
        matched_job = dict(job)
        matched_job["score"] = matcher.match(profile_text, job["description"])
        return matched_job