from unittest.mock import MagicMock, patch

import pytest
from fastapi.testclient import TestClient

import api


# ==========================================
# 1. 共用 Fixture：隔離外部連線並觸發 lifespan
# ==========================================
@pytest.fixture
def test_client():
    mock_driver = MagicMock()
    mock_genai = MagicMock()

    with (
        patch("api.GraphDatabase.driver", return_value=mock_driver),
        patch("api.genai.Client", return_value=mock_genai),
    ):
        with TestClient(api.app) as client:
            yield client, mock_driver, mock_genai


# ==========================================
# 2. /health 端點測試
# ==========================================
def test_health_check_connected(test_client):
    """Neo4j 連線正常時回傳 HTTP 200"""
    client, mock_driver, _ = test_client
    mock_driver.verify_connectivity.return_value = None

    resp = client.get("/health")

    assert resp.status_code == 200
    assert resp.json() == {"status": "healthy", "neo4j": "connected"}
    mock_driver.verify_connectivity.assert_called_once()


def test_health_check_neo4j_failure_returns_503(test_client):
    """Neo4j 連線異常時回傳 HTTP 503"""
    client, mock_driver, _ = test_client
    mock_driver.verify_connectivity.side_effect = RuntimeError("Connection refused")

    resp = client.get("/health")

    assert resp.status_code == 503
    assert "Neo4j 連線失敗" in resp.json()["detail"]


# ==========================================
# 3. 單一個案查詢端點測試（/cases/{case_id}/summary）
# ==========================================
def test_single_case_summary_verified_ok(test_client):
    """單一個案查詢成功回傳 HTTP 200，並正確傳遞 max_retries"""
    client, _, _ = test_client
    mock_result = {
        "status": "VERIFIED_OK",
        "attempts": 1,
        "verification": {"passed": True, "errors": []},
        "summary": {
            "case_id": "SYN_C",
            "divergence_flagged": True,
        },
    }

    with patch("api.run_graphrag_pipeline", return_value=mock_result) as mock_pipeline:
        resp = client.get("/cases/SYN_C/summary?max_retries=3")

    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "VERIFIED_OK"
    assert body["summary"]["case_id"] == "SYN_C"
    assert body["summary"]["divergence_flagged"] is True
    assert mock_pipeline.call_args.kwargs["case_id"] == "SYN_C"
    assert mock_pipeline.call_args.kwargs["max_retries"] == 3


def test_single_case_summary_not_found_returns_404(test_client):
    """查無個案時觸發前置熔斷，回傳 HTTP 404 與 ABORTED_NOT_FOUND"""
    client, _, _ = test_client
    mock_result = {
        "status": "ABORTED_NOT_FOUND",
        "case_id": "SYN_MISSING",
        "attempts": 0,
        "message": "圖譜中查無此個案，已中止 LLM 生成以防止幻覺。",
    }

    with patch("api.run_graphrag_pipeline", return_value=mock_result):
        resp = client.get("/cases/SYN_MISSING/summary")

    assert resp.status_code == 404
    assert resp.json()["detail"]["status"] == "ABORTED_NOT_FOUND"
    assert resp.json()["detail"]["attempts"] == 0


# ==========================================
# 4. 批次查詢端點測試（/cases/batch-summary）
# ==========================================
def test_batch_summary_aggregates_mixed_statuses(test_client):
    """批次查詢混合 4 種情境時，不因單筆缺漏中斷，且統計數字正確"""
    client, _, _ = test_client

    fake_responses = {
        "SYN_A": {"status": "VERIFIED_OK", "attempts": 1, "summary": {"case_id": "SYN_A"}},
        "SYN_B": {"status": "VERIFIED_OK", "attempts": 1, "summary": {"case_id": "SYN_B"}},
        "SYN_C": {"status": "VERIFICATION_FAILED", "attempts": 3, "summary": {"case_id": "SYN_C"}},
        "SYN_MISSING": {"status": "ABORTED_NOT_FOUND", "attempts": 0, "case_id": "SYN_MISSING"},
    }

    def fake_pipeline(driver, genai_client, case_id, max_retries):
        return fake_responses[case_id]

    with patch("api.run_graphrag_pipeline", side_effect=fake_pipeline):
        resp = client.post(
            "/cases/batch-summary",
            json={
                "case_ids": ["SYN_A", "SYN_B", "SYN_C", "SYN_MISSING"],
                "max_retries": 2,
            },
        )

    assert resp.status_code == 200
    body = resp.json()
    assert body["stats"] == {
        "total": 4,
        "verified_ok": 2,
        "verification_failed": 1,
        "not_found": 1,
    }
    assert len(body["results"]) == 4


def test_batch_summary_rejects_invalid_payload(test_client):
    """空清單或超出重試上限時，Pydantic 驗證應回傳 HTTP 422"""
    client, _, _ = test_client

    resp_empty = client.post("/cases/batch-summary", json={"case_ids": []})
    resp_retries = client.post(
        "/cases/batch-summary",
        json={"case_ids": ["SYN_A"], "max_retries": 10},
    )

    assert resp_empty.status_code == 422
    assert resp_retries.status_code == 422
