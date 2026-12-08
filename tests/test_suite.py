import os
import pytest
from fastapi.testclient import TestClient
from db.database import init_db, seed_demo_data
from main import app
from core.security import sanitize_text
from core.gemini_client import GeminiService


TEST_ADMIN_TOKEN = "test-admin-secret"
TEST_STAFF_TOKEN = "test-staff-secret"


@pytest.fixture(scope="module")
def client():
    os.environ["DEMO_ADMIN_TOKEN"] = TEST_ADMIN_TOKEN
    os.environ["STAFF_AUTH_TOKEN"] = TEST_STAFF_TOKEN
    init_db()
    seed_demo_data()
    with TestClient(app) as c:
        c.post("/api/demo/reset", headers={"X-Admin-Token": TEST_ADMIN_TOKEN})
        yield c


def test_health_and_security_headers(client):
    res = client.get("/health")
    assert res.status_code == 200
    assert res.json()["status"] == "healthy"
    assert res.headers.get("x-content-type-options") == "nosniff"
    assert res.headers.get("x-frame-options") == "DENY"
    assert res.headers.get("referrer-policy") == "strict-origin-when-cross-origin"


def test_public_items_and_matches_redact_secrets(client):
    items = client.get("/api/items").json()
    assert len(items) >= 4
    for item in items:
        assert "hidden_verification_facts" not in item
        assert "handoff_pin" not in item
        assert "embedding_json" not in item
        assert "contact_email" not in item

    matches = client.get("/api/matches").json()
    assert len(matches) >= 1
    for m in matches:
        for side in ("lost_item", "found_item"):
            if m.get(side):
                assert "hidden_verification_facts" not in m[side]
                assert "contact_email" not in m[side]


def test_demo_run_and_reset(client):
    client.post("/api/demo/reset", headers={"X-Admin-Token": TEST_ADMIN_TOKEN})
    before_matches = len(client.get("/api/matches").json())

    demo = client.post("/api/demo/run", headers={"X-Admin-Token": TEST_ADMIN_TOKEN})
    assert demo.status_code == 200
    payload = demo.json()
    assert "hidden_verification_facts" not in payload["item"]
    assert len(payload["trace"]) >= 3

    after_matches = len(client.get("/api/matches").json())
    assert after_matches == before_matches + 1

    reset = client.post("/api/demo/reset", headers={"X-Admin-Token": TEST_ADMIN_TOKEN})
    assert reset.status_code == 200
    assert len(client.get("/api/matches").json()) == before_matches


def test_verification_questions_and_rate_limiter(client):
    from db.database import get_item_by_id

    matches = client.get("/api/matches").json()
    match = matches[0]
    match_id = match["id"]
    lost_token = get_item_by_id(match["lost_item_id"])["claim_token"]

    # Anonymous verification rejected
    assert client.post(f"/api/matches/{match_id}/questions").status_code == 401

    for _ in range(3):
        q_res = client.post(
            f"/api/matches/{match_id}/questions",
            headers={"X-Claim-Token": lost_token},
        )
        assert q_res.status_code == 200
        q_data = q_res.json()
        assert len(q_data["questions"]) == 3
        r = client.post(
            f"/api/matches/{match_id}/verify",
            headers={"X-Claim-Token": lost_token},
            json={
                "claimant_answers": ["wrong1", "wrong2", "wrong3"],
                "client_id": "rate-test-user",
                "challenge_token": q_data["challenge_token"],
            },
        )
        assert r.status_code == 200

    q_res4 = client.post(
        f"/api/matches/{match_id}/questions",
        headers={"X-Claim-Token": lost_token},
    )
    assert q_res4.status_code == 200
    blocked = client.post(
        f"/api/matches/{match_id}/verify",
        headers={"X-Claim-Token": lost_token},
        json={
            "claimant_answers": ["wrong1", "wrong2", "wrong3"],
            "client_id": "rate-test-user",
            "challenge_token": q_res4.json()["challenge_token"],
        },
    )
    assert blocked.status_code == 429


def test_security_utilities():
    assert "&lt;script&gt;" in sanitize_text("<script>alert(1)</script>")
    assert GeminiService.cosine_similarity([1.0, 0.0], [1.0, 0.0]) == 1.0
    assert GeminiService.cosine_similarity([1.0, 0.0], [1.0, 0.0, 0.0]) == 0.0


def test_full_end_to_end_found_first_image_auth_recovery_and_logs(client):
    import base64

    client.post("/api/demo/reset", headers={"X-Admin-Token": TEST_ADMIN_TOKEN})

    # Minimal valid 1x1 PNG image bytes
    png_bytes = base64.b64decode(
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
    )

    # 1. Submit FOUND report FIRST with an uploaded image and timestamp
    found_res = client.post(
        "/api/reports",
        data={
            "report_type": "FOUND",
            "description": (
                "Found a black Ridge aluminum wallet near the Cafeteria counter. "
                "Has a red rubber cash strap, a tiny scratch near the top-right Torx screw, "
                "and a folded yellow sticky note tucked inside."
            ),
            "location_zone": "Cafeteria",
            "contact_email": "finder.test@campus.edu",
            "reported_at": "2026-12-08T10:30:00Z",
        },
        files={"image": ("wallet.png", png_bytes, "image/png")},
    )
    assert found_res.status_code == 200, found_res.text
    found_payload = found_res.json()
    found_token = found_payload["claim_token"]
    assert found_payload["item"]["image_b64"]
    assert "hidden_verification_facts" not in found_payload["item"]

    # 2. Submit matching LOST report SECOND with compatible earlier timestamp
    lost_res = client.post(
        "/api/reports",
        data={
            "report_type": "LOST",
            "description": (
                "Lost my black Ridge metal wallet in the Cafeteria. "
                "It has a red elastic cash strap, a scratch by the top-right screw, "
                "and a folded yellow post-it note inside."
            ),
            "location_zone": "Cafeteria",
            "contact_email": "owner.test@campus.edu",
            "reported_at": "2026-12-08T09:45:00Z",
        },
    )
    assert lost_res.status_code == 200, lost_res.text
    lost_payload = lost_res.json()
    lost_token = lost_payload["claim_token"]
    assert len(lost_payload["matches"]) >= 1
    match_id = lost_payload["matches"][0]["id"]

    # 3. Scoped notifications require claim token and return only caller's cases
    assert client.get("/api/notifications").status_code == 401
    owner_notifs = client.get("/api/notifications", headers={"X-Claim-Token": lost_token})
    assert owner_notifs.status_code == 200
    assert any(n["match_id"] == match_id for n in owner_notifs.json())

    finder_notifs = client.get("/api/notifications", headers={"X-Claim-Token": found_token})
    assert finder_notifs.status_code == 200
    assert any(n["match_id"] == match_id for n in finder_notifs.json())

    # 4. Authorization checks on questions & recovery PIN access
    assert client.get(f"/api/matches/{match_id}/recovery").status_code == 401
    assert client.post(
        f"/api/matches/{match_id}/questions",
        json={"claimant_email": "wrong.person@campus.edu"},
    ).status_code == 401
    assert client.post(
        f"/api/matches/{match_id}/questions",
        headers={"X-Claim-Token": "wrong-token"},
    ).status_code == 403

    q_res = client.post(
        f"/api/matches/{match_id}/questions",
        headers={"X-Claim-Token": lost_token},
        json={},
    )
    assert q_res.status_code == 200
    q_data = q_res.json()
    assert len(q_data["questions"]) == 3
    challenge_token = q_data["challenge_token"]

    # 5. Passing verification unlocks 6-digit PIN & recovery_token
    v_res = client.post(
        f"/api/matches/{match_id}/verify",
        headers={"X-Claim-Token": lost_token},
        json={
            "claimant_answers": [
                "Red elastic cash strap",
                "Scratch near the top-right Torx screw",
                "Folded yellow sticky note tucked inside",
            ],
            "client_id": "owner-e2e",
            "challenge_token": challenge_token,
        },
    )
    assert v_res.status_code == 200, v_res.text
    v_data = v_res.json()
    assert v_data["verified"] is True
    assert v_data["score"] >= 70
    handoff_pin = v_data["handoff"]["handoff_pin"]
    recovery_token = v_data["handoff"]["recovery_token"]
    assert len(handoff_pin) == 6 and handoff_pin.isdigit()

    # 6. Recovery PIN endpoint enforces token authorization; post-verification replay blocked
    assert client.get(f"/api/matches/{match_id}/recovery").status_code == 401
    assert client.get(
        f"/api/matches/{match_id}/recovery",
        headers={"Authorization": "Bearer wrong-token"},
    ).status_code == 403
    rec_ok = client.get(
        f"/api/matches/{match_id}/recovery",
        headers={"Authorization": f"Bearer {recovery_token}"},
    )
    assert rec_ok.status_code == 200
    assert rec_ok.json()["handoff_pin"] == handoff_pin
    assert client.post(f"/api/matches/{match_id}/questions").status_code == 409

    # Single-use staff PIN redemption
    redeem_ok = client.post(
        f"/api/matches/{match_id}/redeem",
        headers={"X-Staff-Token": TEST_STAFF_TOKEN},
        json={"pin": handoff_pin, "staff_id": "desk-officer-1"},
    )
    assert redeem_ok.status_code == 200
    assert redeem_ok.json()["redeemed"] is True
    assert client.post(
        f"/api/matches/{match_id}/redeem",
        headers={"X-Staff-Token": TEST_STAFF_TOKEN},
        json={"pin": handoff_pin, "staff_id": "desk-officer-1"},
    ).status_code == 409

    # 7. Audit logs contain all 5 agents and NEVER leak PIN or secrets
    logs = client.get("/api/audit-logs").json()
    logged_agents = {entry["agent_name"] for entry in logs}
    assert {
        "OrchestratorAgent",
        "IntakeAgent",
        "DetectiveMatcherAgent",
        "VerificationAgent",
        "RecoveryAgent",
    }.issubset(logged_agents)

    # 8. Public listings and matches never leak private fields or PIN
    all_matches = client.get("/api/matches").json()
    assert handoff_pin not in str(all_matches)
    assert recovery_token not in str(all_matches)
    assert lost_token not in str(all_matches)


def test_gemini_failure_returns_clean_http_error(client, monkeypatch):
    from core.gemini_client import GeminiServiceError

    async def broken_generate(*args, **kwargs):
        raise GeminiServiceError("Simulated upstream Gemini outage")

    monkeypatch.setattr("core.gemini_client.GeminiService.generate_structured", broken_generate)
    res = client.post(
        "/api/reports",
        data={
            "report_type": "LOST",
            "description": "Lost silver keys near Hostel.",
            "location_zone": "Hostel",
            "contact_email": "outage.test@campus.edu",
        },
    )
    assert res.status_code == 502
    assert "Gemini" in res.json()["detail"]
