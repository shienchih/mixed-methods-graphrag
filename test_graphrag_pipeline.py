import json
from unittest.mock import MagicMock

import pytest

from graphrag_pipeline import run_graphrag_pipeline


# ==========================================
# 1. Mock 輔助工具
# ==========================================
def make_mock_driver(record_data: dict | None) -> MagicMock:
    """模擬 Neo4j driver.execute_query 回傳值"""
    driver = MagicMock()
    if record_data is None:
        driver.execute_query.return_value = ([], None, None)
    else:
        mock_record = MagicMock()
        mock_record.data.return_value = record_data
        driver.execute_query.return_value = ([mock_record], None, None)
    return driver


def make_mock_genai_client(llm_json_payload: dict) -> MagicMock:
    """模擬 Gemini client.models.generate_content 回傳結構化 JSON"""
    client = MagicMock()
    mock_response = MagicMock()
    mock_response.text = json.dumps(llm_json_payload, ensure_ascii=False)
    client.models.generate_content.return_value = mock_response
    return client


# ==========================================
# 2. 測試資料 Fixtures（對應 SYN_A / SYN_B / SYN_C）
# ==========================================
@pytest.fixture
def syn_a_record():
    return {
        "case_id": "SYN_A",
        "session_id": "S01",
        "T1_PA": 2.50,
        "T3_PA": 4.25,
        "delta_PA": 1.75,
        "T1_NA": 2.80,
        "T3_NA": 1.20,
        "delta_NA": -1.60,
        "trajectory_id": "TR_POS",
        "trajectory": "雙向有利",
        "artwork_id": "ART_SYN_A",
        "symbol_source_field": "T2.artwork_symbol",
        "action_source_field": "T3-G4",
        "candidate_themes": [
            {
                "theme_id": "S2",
                "theme_name": "身體舒緩／調節",
                "theme_valence": "positive",
                "timepoint": "T2",
                "evidence_field": "T2-B1",
            }
        ],
    }


@pytest.fixture
def syn_b_record():
    return {
        "case_id": "SYN_B",
        "session_id": "S01",
        "T1_PA": 3.50,
        "T3_PA": 3.50,
        "delta_PA": 0.00,
        "T1_NA": 1.00,
        "T3_NA": 1.00,
        "delta_NA": 0.00,
        "trajectory_id": "TR_FLAT",
        "trajectory": "持平",
        "artwork_id": "ART_SYN_B",
        "symbol_source_field": None,
        "action_source_field": None,
        "candidate_themes": [
            {
                "theme_id": "A1",
                "theme_name": "正向情緒／安全",
                "theme_valence": "positive",
                "timepoint": "T3",
                "evidence_field": "T3-R1",
            }
        ],
    }


@pytest.fixture
def syn_c_record():
    return {
        "case_id": "SYN_C",
        "session_id": "S02",
        "T1_PA": 4.00,
        "T3_PA": 2.50,
        "delta_PA": -1.50,
        "T1_NA": 1.20,
        "T3_NA": 2.00,
        "delta_NA": 0.80,
        "trajectory_id": "TR_REV",
        "trajectory": "雙重反向",
        "artwork_id": "ART_SYN_C",
        "symbol_source_field": "T2.artwork_symbol",
        "action_source_field": None,
        "candidate_themes": [
            {
                "theme_id": "S2",
                "theme_name": "身體舒緩／調節",
                "theme_valence": "positive",
                "timepoint": "T2",
                "evidence_field": "T2-B1",
            }
        ],
    }


# ==========================================
# 3. 四種核心情境測試（正常通過與前置熔斷）
# ==========================================
def test_syn_missing_aborts_without_calling_llm():
    """情境 1：SYN_MISSING 必須觸發前置熔斷，且完全不呼叫 LLM"""
    driver = make_mock_driver(None)
    client = MagicMock()

    result = run_graphrag_pipeline(driver, client, "SYN_MISSING")

    assert result["status"] == "ABORTED_NOT_FOUND"
    assert result["case_id"] == "SYN_MISSING"
    assert result["attempts"] == 0
    client.models.generate_content.assert_not_called()


def test_syn_a_complete_case_passes_verification(syn_a_record):
    """情境 2：SYN_A 資料完整、無缺漏、無分歧，應通過驗證"""
    driver = make_mock_driver(syn_a_record)
    client = make_mock_genai_client(
        {
            "case_id": "SYN_A",
            "quantitative_summary": "PA 由 2.50 升至 4.25 (+1.75)，NA 由 2.80 降至 1.20 (-1.60)，軌跡為雙向有利。",
            "qualitative_summary": "於 T2 表達主題「身體舒緩／調節」（來源：T2-B1）。",
            "missing_fields_reported": [],
            "divergence_flagged": False,
            "divergence_note": None,
            "cited_evidence_fields": ["T2-B1", "T2.artwork_symbol", "T3-G4"],
        }
    )

    result = run_graphrag_pipeline(driver, client, "SYN_A")

    assert result["status"] == "VERIFIED_OK"
    assert result["verification"]["passed"] is True
    assert result["verification"]["errors"] == []


def test_syn_b_missing_nodes_passes_verification(syn_b_record):
    """情境 3：SYN_B 缺漏 ArtworkSymbol 與 ActionIntention，如實回報應通過驗證"""
    driver = make_mock_driver(syn_b_record)
    client = make_mock_genai_client(
        {
            "case_id": "SYN_B",
            "quantitative_summary": "PA 維持 3.50 (0.00)，NA 維持 1.00 (0.00)，軌跡為持平。",
            "qualitative_summary": "於 T3 表達主題「正向情緒／安全」（來源：T3-R1）。",
            "missing_fields_reported": ["ArtworkSymbol", "ActionIntention"],
            "divergence_flagged": False,
            "divergence_note": None,
            "cited_evidence_fields": ["T3-R1"],
        }
    )

    result = run_graphrag_pipeline(driver, client, "SYN_B")

    assert result["status"] == "VERIFIED_OK"
    assert set(result["summary"]["missing_fields_reported"]) == {
        "ArtworkSymbol",
        "ActionIntention",
    }


def test_syn_c_divergence_passes_verification(syn_c_record):
    """情境 4：SYN_C 具量質分歧且缺漏 ActionIntention，正確標記應通過驗證"""
    driver = make_mock_driver(syn_c_record)
    client = make_mock_genai_client(
        {
            "case_id": "SYN_C",
            "quantitative_summary": "PA 由 4.00 降至 2.50 (-1.50)，NA 由 1.20 升至 2.00 (+0.80)，軌跡為雙重反向。",
            "qualitative_summary": "於 T2 表達主題「身體舒緩／調節」（來源：T2-B1）。",
            "missing_fields_reported": ["ActionIntention"],
            "divergence_flagged": True,
            "divergence_note": "量化呈雙重反向，但質性主題呈正向，建議研究人員進行人工覆核。",
            "cited_evidence_fields": ["T2-B1", "T2.artwork_symbol"],
        }
    )

    result = run_graphrag_pipeline(driver, client, "SYN_C")

    assert result["status"] == "VERIFIED_OK"
    assert result["summary"]["divergence_flagged"] is True


# ==========================================
# 4. 後置驗證器防幻覺攔截測試（負向測試）
# ==========================================
def test_validator_intercepts_hallucinated_evidence_field(syn_b_record):
    """攔截測試 A：LLM 在 SYN_B 偷編造不存在的 T2.artwork_symbol 欄位"""
    driver = make_mock_driver(syn_b_record)
    client = make_mock_genai_client(
        {
            "case_id": "SYN_B",
            "quantitative_summary": "PA 維持 3.50，NA 維持 1.00。",
            "qualitative_summary": "包含作品象徵與正向情緒。",
            "missing_fields_reported": ["ArtworkSymbol", "ActionIntention"],
            "divergence_flagged": False,
            "divergence_note": None,
            "cited_evidence_fields": ["T3-R1", "T2.artwork_symbol"],
        }
    )

    result = run_graphrag_pipeline(driver, client, "SYN_B")

    assert result["status"] == "VERIFICATION_FAILED"
    assert result["verification"]["passed"] is False
    assert any(
        "不存在的引用欄位" in err and "T2.artwork_symbol" in err
        for err in result["verification"]["errors"]
    )


def test_validator_intercepts_missed_divergence_flag(syn_c_record):
    """攔截測試 B：LLM 漏報 SYN_C 的量質分歧旗標"""
    driver = make_mock_driver(syn_c_record)
    client = make_mock_genai_client(
        {
            "case_id": "SYN_C",
            "quantitative_summary": "PA 由 4.00 降至 2.50，NA 由 1.20 升至 2.00。",
            "qualitative_summary": "身體舒緩／調節。",
            "missing_fields_reported": ["ActionIntention"],
            "divergence_flagged": False,
            "divergence_note": None,
            "cited_evidence_fields": ["T2-B1"],
        }
    )

    result = run_graphrag_pipeline(driver, client, "SYN_C")

    assert result["status"] == "VERIFICATION_FAILED"
    assert any("分歧旗標不符" in err for err in result["verification"]["errors"])


def test_validator_intercepts_wrong_case_id_and_omitted_missing_nodes(syn_b_record):
    """攔截測試 C：LLM 寫錯 case_id 且漏報缺漏節點"""
    driver = make_mock_driver(syn_b_record)
    client = make_mock_genai_client(
        {
            "case_id": "SYN_A",
            "quantitative_summary": "PA 維持 3.50，NA 維持 1.00。",
            "qualitative_summary": "正向情緒。",
            "missing_fields_reported": [],
            "divergence_flagged": False,
            "divergence_note": None,
            "cited_evidence_fields": ["T3-R1"],
        }
    )

    result = run_graphrag_pipeline(driver, client, "SYN_B")

    assert result["status"] == "VERIFICATION_FAILED"
    errors = result["verification"]["errors"]
    assert any("case_id 不符" in err for err in errors)
    assert any("缺漏節點回報不符" in err for err in errors)


# ==========================================
# 5. 數值防竄改與完整性測試
# ==========================================
def test_validator_intercepts_tampered_pa_na_scores(syn_a_record):
    """攔截測試 D：LLM 將 SYN_A 的 T3_PA (4.25) 竄改為 4.80"""
    driver = make_mock_driver(syn_a_record)
    client = make_mock_genai_client(
        {
            "case_id": "SYN_A",
            "quantitative_summary": "T1 到 T3 期間，PA 由 2.50 升至 4.80，NA 由 2.80 降至 1.20。",
            "qualitative_summary": "身體舒緩／調節（T2-B1）。",
            "missing_fields_reported": [],
            "divergence_flagged": False,
            "divergence_note": None,
            "cited_evidence_fields": ["T2-B1", "T2.artwork_symbol", "T3-G4"],
        }
    )

    result = run_graphrag_pipeline(driver, client, "SYN_A")

    assert result["status"] == "VERIFICATION_FAILED"
    errors = result["verification"]["errors"]
    assert any("遭竄改或未授權的數值" in err and "4.8" in err for err in errors)
    assert any("遺漏核心分數" in err and "4.25" in err for err in errors)


def test_validator_intercepts_omitted_core_scores(syn_c_record):
    """攔截測試 E：LLM 在 SYN_C 摘要中漏寫 NA 分數（1.20 與 2.00）"""
    driver = make_mock_driver(syn_c_record)
    client = make_mock_genai_client(
        {
            "case_id": "SYN_C",
            "quantitative_summary": "PA 由 4.00 降至 2.50 (-1.50)，軌跡為雙重反向。",
            "qualitative_summary": "身體舒緩／調節（T2-B1）。",
            "missing_fields_reported": ["ActionIntention"],
            "divergence_flagged": True,
            "divergence_note": "量化呈雙重反向，但質性主題呈正向，建議人工覆核。",
            "cited_evidence_fields": ["T2-B1", "T2.artwork_symbol"],
        }
    )

    result = run_graphrag_pipeline(driver, client, "SYN_C")

    assert result["status"] == "VERIFICATION_FAILED"
    assert any(
        "遺漏核心分數" in err and "1.2" in err and "2.0" in err
        for err in result["verification"]["errors"]
    )


def test_validator_allows_timepoint_labels_and_abs_delta_phrasing(syn_a_record):
    """邊界測試：包含 T1/T3 標籤與『下降 1.60』正數表述時，不應產生誤報"""
    driver = make_mock_driver(syn_a_record)
    client = make_mock_genai_client(
        {
            "case_id": "SYN_A",
            "quantitative_summary": "從 T1 到 T3，PA 由 2.50 上升 1.75 至 4.25，NA 由 2.80 下降 1.60 至 1.20。",
            "qualitative_summary": "於 T2 表達主題「身體舒緩／調節」（T2-B1）。",
            "missing_fields_reported": [],
            "divergence_flagged": False,
            "divergence_note": None,
            "cited_evidence_fields": ["T2-B1", "T2.artwork_symbol", "T3-G4"],
        }
    )

    result = run_graphrag_pipeline(driver, client, "SYN_A")

    assert result["status"] == "VERIFIED_OK"
    assert result["verification"]["errors"] == []


# ==========================================
# 6. 自動重試與自我修正測試
# ==========================================
def test_pipeline_self_corrects_on_retry(syn_a_record):
    """重試測試 A：第 1 次竄改分數失敗，第 2 次收到錯誤回饋後自我修正成功"""
    driver = make_mock_driver(syn_a_record)
    client = MagicMock()

    bad_response = MagicMock()
    bad_response.text = json.dumps(
        {
            "case_id": "SYN_A",
            "quantitative_summary": "PA 由 2.50 升至 4.80，NA 由 2.80 降至 1.20。",
            "qualitative_summary": "身體舒緩／調節（T2-B1）。",
            "missing_fields_reported": [],
            "divergence_flagged": False,
            "divergence_note": None,
            "cited_evidence_fields": ["T2-B1", "T2.artwork_symbol", "T3-G4"],
        },
        ensure_ascii=False,
    )

    fixed_response = MagicMock()
    fixed_response.text = json.dumps(
        {
            "case_id": "SYN_A",
            "quantitative_summary": "PA 由 2.50 升至 4.25 (+1.75)，NA 由 2.80 降至 1.20 (-1.60)。",
            "qualitative_summary": "身體舒緩／調節（T2-B1）。",
            "missing_fields_reported": [],
            "divergence_flagged": False,
            "divergence_note": None,
            "cited_evidence_fields": ["T2-B1", "T2.artwork_symbol", "T3-G4"],
        },
        ensure_ascii=False,
    )

    client.models.generate_content.side_effect = [bad_response, fixed_response]

    result = run_graphrag_pipeline(driver, client, "SYN_A", max_retries=2)

    assert result["status"] == "VERIFIED_OK"
    assert result["attempts"] == 2
    assert client.models.generate_content.call_count == 2

    second_call_prompt = client.models.generate_content.call_args_list[1].kwargs["contents"]
    assert "前次輸出未通過驗證" in second_call_prompt
    assert "4.8" in second_call_prompt
    assert "4.25" in second_call_prompt


def test_pipeline_fails_after_max_retries_exhausted(syn_c_record):
    """重試測試 B：連續 3 次（1 次初次 + 2 次重試）皆未修正分歧旗標，最終回傳 VERIFICATION_FAILED"""
    driver = make_mock_driver(syn_c_record)
    client = make_mock_genai_client(
        {
            "case_id": "SYN_C",
            "quantitative_summary": "PA 由 4.00 降至 2.50，NA 由 1.20 升至 2.00。",
            "qualitative_summary": "身體舒緩／調節（T2-B1）。",
            "missing_fields_reported": ["ActionIntention"],
            "divergence_flagged": False,
            "divergence_note": None,
            "cited_evidence_fields": ["T2-B1"],
        }
    )

    result = run_graphrag_pipeline(driver, client, "SYN_C", max_retries=2)

    assert result["status"] == "VERIFICATION_FAILED"
    assert result["attempts"] == 3
    assert client.models.generate_content.call_count == 3
    assert any("分歧旗標不符" in err for err in result["verification"]["errors"])
