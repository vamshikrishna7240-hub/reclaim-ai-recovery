import time
from typing import Optional

from pydantic import BaseModel

from core.gemini_client import GeminiService


class ChallengeQuestions(BaseModel):
    """Schema for generated verification questions."""
    questions: list[str]


class VerificationVerdict(BaseModel):
    """Schema for verification result."""
    verified: bool
    score: int  # 0-100
    audit_reason: str


class VerificationAgent:
    """
    Agent that generates ownership verification questions
    and evaluates claimant responses without exposing private clues.
    """

    def __init__(self, gemini_service: Optional[GeminiService] = None):
        self.gemini = gemini_service or GeminiService()

    async def generate_questions(self, found_item: dict) -> list[str]:
        """
        Generate 3 sharp verification questions from hidden facts
        without revealing the expected answers.
        """
        hidden_facts = found_item.get("hidden_verification_facts", [])
        if not hidden_facts or len(hidden_facts) < 3:
            return [
                "Describe a specific mark, sticker, or wear pattern on the item.",
                "What accessory, cable, or personal item is stored inside or attached to it?",
                "Are there any custom markings, engravings, or unique identifiers on the item?",
            ]

        prompt = f"""
        Generate exactly 3 sharp ownership verification questions based on these hidden
        verification facts that only the true owner would know.

        PRIVACY RULES (CRITICAL):
        - NEVER include, hint at, or reveal the expected answers or specific details from the hidden facts inside the questions.
        - Ask open-ended, targeted questions (e.g., "What sticker or design is inside the case lid?" rather than "Is there an astronaut sticker inside the lid?").

        Hidden Facts:
        1. {hidden_facts[0]}
        2. {hidden_facts[1]}
        3. {hidden_facts[2]}

        Return ONLY a JSON object with a "questions" field containing exactly 3 question strings.
        """

        result: ChallengeQuestions = await self.gemini.generate_structured(
            prompt=prompt,
            response_schema=ChallengeQuestions,
        )

        questions = [q.strip() for q in (result.questions or []) if q and q.strip()][:3]
        while len(questions) < 3:
            questions.append("Describe any unique physical detail or accessory belonging to this item.")
        return questions

    async def verify_answers(
        self,
        found_item: dict,
        questions: list[str],
        claimant_answers: list[str],
    ) -> VerificationVerdict:
        """
        Grade claimant answers against hidden verification facts
        without exposing expected answers in audit_reason.
        """
        hidden_facts = found_item.get("hidden_verification_facts", [])

        prompt = f"""
        Evaluate this ownership verification attempt. Grade each of the 3 answers
        against the hidden facts using semantic equivalence.
        Be strict against vague or generic guesses, and fair to owners using synonyms.

        Hidden Facts:
        1. {hidden_facts[0] if len(hidden_facts) > 0 else "N/A"}
        2. {hidden_facts[1] if len(hidden_facts) > 1 else "N/A"}
        3. {hidden_facts[2] if len(hidden_facts) > 2 else "N/A"}

        Questions Asked:
        1. {questions[0] if len(questions) > 0 else "N/A"}
        2. {questions[1] if len(questions) > 1 else "N/A"}
        3. {questions[2] if len(questions) > 2 else "N/A"}

        Claimant Answers:
        1. {claimant_answers[0] if len(claimant_answers) > 0 else "N/A"}
        2. {claimant_answers[1] if len(claimant_answers) > 1 else "N/A"}
        3. {claimant_answers[2] if len(claimant_answers) > 2 else "N/A"}

        Scoring:
        - Each correct/semantically matching answer is ~33-34 points (0/3=0, 1/3=33, 2/3=67-75, 3/3=100).
        - Set verified=true ONLY if score >= 70 (at least 2 of 3 specific details confirmed).

        PRIVACY RULE (CRITICAL):
        In "audit_reason", state only which question numbers matched or did not match (e.g., "Matched 2 of 3 verification checks (Q1 and Q2 confirmed; Q3 did not align).").
        NEVER reveal, quote, or hint at the expected answers or hidden verification facts in audit_reason.
        """

        result: VerificationVerdict = await self.gemini.generate_structured(
            prompt=prompt,
            response_schema=VerificationVerdict,
        )

        clamped_score = max(0, min(100, int(result.score)))
        is_verified = clamped_score >= 70
        return result.model_copy(update={"score": clamped_score, "verified": is_verified})
