import numpy as np
from sentence_transformers import SentenceTransformer
from sklearn.metrics.pairwise import cosine_similarity


class MatchingAgent:

    def __init__(self):
        self.model = SentenceTransformer("all-MiniLM-L6-v2")
        self._cached_resume_text: str | None = None
        self._cached_resume_embedding: np.ndarray | None = None

    def match(self, resume_text: str, job_description: str) -> float:
        return self.match_many(resume_text, [job_description])[0]

    def match_many(self, resume_text: str, job_descriptions: list[str]) -> list[float]:
        if not job_descriptions:
            return []

        if (
            self._cached_resume_text == resume_text
            and self._cached_resume_embedding is not None
        ):
            resume_embedding = self._cached_resume_embedding
            job_embeddings = self.model.encode(job_descriptions)
        else:
            embeddings = self.model.encode([resume_text, *job_descriptions])
            resume_embedding = embeddings[:1]
            job_embeddings = embeddings[1:]
            self._cached_resume_text = resume_text
            self._cached_resume_embedding = resume_embedding

        scores = cosine_similarity(resume_embedding, job_embeddings)[0]
        return [float(score) for score in scores]