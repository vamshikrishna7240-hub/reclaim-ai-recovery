import json
import secrets
import time
from typing import Optional

from core.gemini_client import GeminiRateLimitError, GeminiService, GeminiServiceError
from db.database import (
    get_item_by_id,
    get_match_by_id,
    get_verification_challenge,
    insert_item,
    log_agent_event,
    save_verification_challenge,
    update_match_status,
)
from agents.intake_agent import IntakeAgent
from agents.matcher_agent import DetectiveMatcherAgent
from agents.verifier_agent import InsufficientEvidenceError, VerificationAgent
from agents.recovery_agent import RecoveryAgent


class AgentTraceEvent:
    """Structured trace event record."""
    def __init__(self, agent_name: str, latency_ms: int, action: str, status: str, detail: str = ""):
        self.agent_name = agent_name
        self.latency_ms = latency_ms
        self.action = action
        self.status = status
        self.detail = detail

    def to_dict(self) -> dict:
        return {
            "agent": self.agent_name,
            "latency_ms": self.latency_ms,
            "action": self.action,
            "status": self.status,
            "detail": self.detail,
        }


class OrchestratorAgent:
    """
    Coordinates the full 5-agent pipeline:
    Orchestrator -> Intake -> Matcher -> Verifier -> Recovery
    """

    def __init__(self):
        self.gemini = GeminiService()
        self.intake = IntakeAgent(self.gemini)
        self.matcher = DetectiveMatcherAgent(self.gemini)
        self.verifier = VerificationAgent(self.gemini)
        self.recovery = RecoveryAgent(self.gemini)
        self.trace: list[dict] = []

    def _log_event(self, event: AgentTraceEvent, item_id: Optional[str] = None) -> None:
        """Append to live trace and optionally persist sanitized audit log."""
        self.trace.append(event.to_dict())
        if item_id:
            log_agent_event(item_id, event.agent_name, event.action, event.latency_ms)

    async def process_new_report(
        self,
        report_type: str,
        description: str,
        location_zone: str,
        contact_email: str,
        image_bytes: Optional[bytes] = None,
        mime_type: Optional[str] = None,
        reported_at: Optional[str] = None,
    ) -> dict:
        """
        Process a new lost/found report submission through Orchestrator -> Intake -> Matcher.
        """
        self.trace = []
        pipeline_start = time.time()
        claim_token = secrets.token_urlsafe(24)

        self._log_event(AgentTraceEvent(
            agent_name="OrchestratorAgent",
            latency_ms=0,
            action="start_report_pipeline",
            status="SUCCESS",
            detail=f"Initiated {report_type} report workflow for zone '{location_zone}'",
        ))

        start_time = time.time()
        try:
            extraction_result = await self.intake.process(
                report_type=report_type,
                description=description,
                location_zone=location_zone,
                image_bytes=image_bytes,
                mime_type=mime_type,
                reported_at=reported_at,
            )
            latency_ms = int((time.time() - start_time) * 1000)

            item_id = insert_item({
                **extraction_result,
                "contact_email": contact_email,
                "claim_token": claim_token,
            })
            extraction_result["id"] = item_id
            extraction_result["contact_email"] = contact_email

            log_agent_event(item_id, "OrchestratorAgent", "start_report_pipeline", 1)
            self._log_event(
                AgentTraceEvent(
                    agent_name="IntakeAgent",
                    latency_ms=latency_ms,
                    action="process_report",
                    status="SUCCESS",
                    detail=f"Extracted '{extraction_result['item_name']}' ({extraction_result['category']})",
                ),
                item_id=item_id,
            )
        except GeminiRateLimitError as e:
            latency_ms = int((time.time() - start_time) * 1000)
            self._log_event(AgentTraceEvent("IntakeAgent", latency_ms, "process_report", "RATE_LIMITED", str(e)))
            return {"error": str(e), "error_code": 429, "trace": self.trace}
        except GeminiServiceError as e:
            latency_ms = int((time.time() - start_time) * 1000)
            self._log_event(AgentTraceEvent("IntakeAgent", latency_ms, "process_report", "FAILED", str(e)))
            return {"error": str(e), "error_code": 502, "trace": self.trace}
        except Exception as e:
            latency_ms = int((time.time() - start_time) * 1000)
            self._log_event(AgentTraceEvent("IntakeAgent", latency_ms, "process_report", "FAILED", str(e)))
            return {"error": str(e), "error_code": 500, "trace": self.trace}

        start_time = time.time()
        try:
            matching_result = await self.matcher.find_matches(extraction_result)
            latency_ms = int((time.time() - start_time) * 1000)
            matches = matching_result.get("matches", [])

            self._log_event(
                AgentTraceEvent(
                    agent_name="DetectiveMatcherAgent",
                    latency_ms=latency_ms,
                    action="find_matches",
                    status="SUCCESS",
                    detail=f"Evaluated candidates and recorded {len(matches)} qualifying match(es)",
                ),
                item_id=item_id,
            )
        except GeminiRateLimitError as e:
            latency_ms = int((time.time() - start_time) * 1000)
            self._log_event(
                AgentTraceEvent("DetectiveMatcherAgent", latency_ms, "find_matches", "RATE_LIMITED", str(e)),
                item_id=item_id,
            )
            return {"error": str(e), "error_code": 429, "trace": self.trace}
        except GeminiServiceError as e:
            latency_ms = int((time.time() - start_time) * 1000)
            self._log_event(
                AgentTraceEvent("DetectiveMatcherAgent", latency_ms, "find_matches", "FAILED", str(e)),
                item_id=item_id,
            )
            return {"error": str(e), "error_code": 502, "trace": self.trace}
        except Exception as e:
            latency_ms = int((time.time() - start_time) * 1000)
            self._log_event(
                AgentTraceEvent("DetectiveMatcherAgent", latency_ms, "find_matches", "FAILED", str(e)),
                item_id=item_id,
            )
            return {"error": str(e), "error_code": 500, "trace": self.trace}

        total_ms = int((time.time() - pipeline_start) * 1000)
        self._log_event(
            AgentTraceEvent(
                agent_name="OrchestratorAgent",
                latency_ms=total_ms,
                action="complete_report_pipeline",
                status="SUCCESS",
                detail=f"Completed intake and matching ({len(matches)} match(es))",
            ),
            item_id=item_id,
        )

        return {
            "item": extraction_result,
            "claim_token": claim_token,
            "matches": matches,
            "trace": self.trace,
        }

    def _load_full_found_item(self, found_item_id: str) -> Optional[dict]:
        """Fetch internal found item record including hidden_verification_facts."""
        row = get_item_by_id(found_item_id)
        if not row:
            return None
        item = dict(row)
        try:
            item["hidden_verification_facts"] = json.loads(item.get("hidden_verification_facts") or "[]")
        except (TypeError, json.JSONDecodeError):
            item["hidden_verification_facts"] = []
        return item

    async def generate_verification_challenge(self, match_id: str) -> dict:
        """Generate and persist 3 ownership challenge questions strictly from private finder clues."""
        self.trace = []
        match = get_match_by_id(match_id)
        if not match:
            return {"error": "Match not found", "error_code": 404, "trace": self.trace}

        found_item = self._load_full_found_item(match.found_item_id)
        if not found_item:
            return {"error": "Found item not found", "error_code": 404, "trace": self.trace}

        start_time = time.time()
        try:
            questions = await self.verifier.generate_questions(found_item)
        except InsufficientEvidenceError as e:
            latency_ms = int((time.time() - start_time) * 1000)
            update_match_status(match_id, "MANUAL_REVIEW_REQUIRED")
            self._log_event(
                AgentTraceEvent("VerificationAgent", latency_ms, "manual_review_required", "MANUAL_REVIEW", str(e)),
                item_id=match_id,
            )
            return {"error": str(e), "error_code": 422, "manual_review_required": True, "trace": self.trace}
        except GeminiRateLimitError as e:
            latency_ms = int((time.time() - start_time) * 1000)
            self._log_event(
                AgentTraceEvent("VerificationAgent", latency_ms, "generate_questions", "RATE_LIMITED", str(e)),
                item_id=match_id,
            )
            return {"error": str(e), "error_code": 429, "trace": self.trace}
        except GeminiServiceError as e:
            latency_ms = int((time.time() - start_time) * 1000)
            self._log_event(
                AgentTraceEvent("VerificationAgent", latency_ms, "generate_questions", "FAILED", str(e)),
                item_id=match_id,
            )
            return {"error": str(e), "error_code": 502, "trace": self.trace}

        latency_ms = int((time.time() - start_time) * 1000)
        challenge_token = secrets.token_urlsafe(24)
        save_verification_challenge(match_id, questions, challenge_token)

        self._log_event(
            AgentTraceEvent(
                agent_name="VerificationAgent",
                latency_ms=latency_ms,
                action="generate_questions",
                status="SUCCESS",
                detail="Generated 3 privacy-safe ownership verification questions",
            ),
            item_id=match_id,
        )

        return {
            "match_id": match_id,
            "questions": questions,
            "challenge_token": challenge_token,
            "trace": self.trace,
        }

    async def process_verification(
        self,
        match_id: str,
        claimant_answers: list[str],
    ) -> dict:
        """
        Process an ownership verification claim using persisted challenge questions
        and genuinely private finder evidence, followed by RecoveryAgent on pass.
        """
        self.trace = []

        match = get_match_by_id(match_id)
        if not match:
            self._log_event(AgentTraceEvent(
                agent_name="OrchestratorAgent",
                latency_ms=0,
                action="process_verification",
                status="FAILED",
                detail=f"Match {match_id[:8]} not found",
            ))
            return {"error": "Match not found", "error_code": 404, "trace": self.trace}

        found_item = self._load_full_found_item(match.found_item_id)
        if not found_item:
            self._log_event(AgentTraceEvent(
                agent_name="OrchestratorAgent",
                latency_ms=0,
                action="process_verification",
                status="FAILED",
                detail="Found item not found",
            ))
            return {"error": "Found item not found", "error_code": 404, "trace": self.trace}

        self._log_event(
            AgentTraceEvent(
                agent_name="OrchestratorAgent",
                latency_ms=0,
                action="start_verification",
                status="SUCCESS",
                detail=f"Initiated ownership challenge evaluation for match {match_id[:8]}",
            ),
            item_id=match_id,
        )

        challenge = get_verification_challenge(match_id)
        if challenge and len(challenge.get("questions", [])) == 3:
            questions = challenge["questions"]
        else:
            start_time = time.time()
            try:
                questions = await self.verifier.generate_questions(found_item)
            except InsufficientEvidenceError as e:
                latency_ms = int((time.time() - start_time) * 1000)
                update_match_status(match_id, "MANUAL_REVIEW_REQUIRED")
                self._log_event(
                    AgentTraceEvent("VerificationAgent", latency_ms, "manual_review_required", "MANUAL_REVIEW", str(e)),
                    item_id=match_id,
                )
                return {"error": str(e), "error_code": 422, "manual_review_required": True, "trace": self.trace}
            except GeminiRateLimitError as e:
                latency_ms = int((time.time() - start_time) * 1000)
                self._log_event(
                    AgentTraceEvent("VerificationAgent", latency_ms, "generate_questions", "RATE_LIMITED", str(e)),
                    item_id=match_id,
                )
                return {"error": str(e), "error_code": 429, "trace": self.trace}
            except GeminiServiceError as e:
                latency_ms = int((time.time() - start_time) * 1000)
                self._log_event(
                    AgentTraceEvent("VerificationAgent", latency_ms, "generate_questions", "FAILED", str(e)),
                    item_id=match_id,
                )
                return {"error": str(e), "error_code": 502, "trace": self.trace}
            latency_ms = int((time.time() - start_time) * 1000)
            save_verification_challenge(match_id, questions, secrets.token_urlsafe(24))
            self._log_event(
                AgentTraceEvent(
                    agent_name="VerificationAgent",
                    latency_ms=latency_ms,
                    action="generate_questions",
                    status="SUCCESS",
                    detail="Generated 3 ownership verification questions",
                ),
                item_id=match_id,
            )

        start_time = time.time()
        try:
            verdict = await self.verifier.verify_answers(found_item, questions, claimant_answers)
        except InsufficientEvidenceError as e:
            latency_ms = int((time.time() - start_time) * 1000)
            update_match_status(match_id, "MANUAL_REVIEW_REQUIRED")
            self._log_event(
                AgentTraceEvent("VerificationAgent", latency_ms, "manual_review_required", "MANUAL_REVIEW", str(e)),
                item_id=match_id,
            )
            return {"error": str(e), "error_code": 422, "manual_review_required": True, "trace": self.trace}
        except GeminiRateLimitError as e:
            latency_ms = int((time.time() - start_time) * 1000)
            self._log_event(
                AgentTraceEvent("VerificationAgent", latency_ms, "verify_answers", "RATE_LIMITED", str(e)),
                item_id=match_id,
            )
            return {"error": str(e), "error_code": 429, "trace": self.trace}
        except GeminiServiceError as e:
            latency_ms = int((time.time() - start_time) * 1000)
            self._log_event(
                AgentTraceEvent("VerificationAgent", latency_ms, "verify_answers", "FAILED", str(e)),
                item_id=match_id,
            )
            return {"error": str(e), "error_code": 502, "trace": self.trace}

        latency_ms = int((time.time() - start_time) * 1000)
        self._log_event(
            AgentTraceEvent(
                agent_name="VerificationAgent",
                latency_ms=latency_ms,
                action="verify_answers",
                status="SUCCESS" if verdict.verified else "FAILED",
                detail=f"Score: {verdict.score}/100, Verified: {verdict.verified}",
            ),
            item_id=match_id,
        )

        if not verdict.verified:
            return {
                "verified": False,
                "score": verdict.score,
                "audit_reason": verdict.audit_reason,
                "questions": questions,
                "trace": self.trace,
            }

        lost_row = get_item_by_id(match.lost_item_id)
        if not lost_row:
            return {"error": "Lost item not found", "error_code": 404, "trace": self.trace}
        lost_item = dict(lost_row)

        start_time = time.time()
        handoff_receipt = self.recovery.initiate_handoff(match_id, lost_item, found_item)
        latency_ms = int((time.time() - start_time) * 1000)

        self._log_event(
            AgentTraceEvent(
                agent_name="RecoveryAgent",
                latency_ms=latency_ms,
                action="initiate_handoff",
                status="SUCCESS",
                detail="Issued expiring single-use 6-digit handoff PIN and dispatched scoped recovery notice",
            ),
            item_id=match_id,
        )

        return {
            "verified": True,
            "score": verdict.score,
            "audit_reason": verdict.audit_reason,
            "questions": questions,
            "handoff": handoff_receipt,
            "trace": self.trace,
        }
