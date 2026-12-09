import json
import os
import re
from typing import List, Optional

from google import genai
from google.genai import types
from neo4j import GraphDatabase
from pydantic import BaseModel, Field

# ==========================================
# 1. 連線設定
# ==========================================
NEO4J_URI = os.environ.get("NEO4J_URI", "bolt://localhost:7687")
NEO4J_USER = os.environ.get("NEO4J_USER", "neo4j")
NEO4J_PASSWORD = os.environ.get("NEO4J_PASSWORD", "你的Neo4j密碼")
NEO4J_AUTH = (NEO4J_USER, NEO4J_PASSWORD)
GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "你的Gemini_API_Key")

READ_ONLY_CYPHER = """
MATCH (c:ParticipantCase {id: $case_id})
OPTIONAL MATCH (c)-[:HAS_TRAJECTORY]->(tr:QuantitativeTrajectory)
OPTIONAL MATCH (c)-[:CREATED]->(a:Artwork)
OPTIONAL MATCH (a)-[:SYMBOLIZES]->(s:ArtworkSymbol)
OPTIONAL MATCH (c)-[:PLANS_ACTION]->(act:ActionIntention)
OPTIONAL MATCH (c)-[r:EXPRESSES_THEME]->(th:Theme)
WITH c, tr, a, s, act,
     [x IN collect(DISTINCT {
       theme_id: th.id,
       theme_name: th.name,
       theme_valence: th.valence,
       timepoint: r.timepoint,
       evidence_field: r.evidence_field
     }) WHERE x.theme_id IS NOT NULL] AS candidate_themes
RETURN c.id AS case_id,
       c.session_id AS session_id,
       c.t1_pa AS T1_PA, c.t3_pa AS T3_PA, c.delta_pa AS delta_PA,
       c.t1_na AS T1_NA, c.t3_na AS T3_NA, c.delta_na AS delta_NA,
       tr.id AS trajectory_id,
       tr.name AS trajectory,
       a.id AS artwork_id,
       s.field AS symbol_source_field,
       act.field AS action_source_field,
       candidate_themes
"""


# ==========================================
# 2. 定義嚴格輸出 Schema（防自由發揮）
# ==========================================
class CaseSummaryOutput(BaseModel):
    case_id: str = Field(description="個案 ID，必須與輸入完全一致")
    quantitative_summary: str = Field(
        description="僅陳述 T1/T3 的 PA、NA 數值、變化量與軌跡名稱，不得推論原因"
    )
    qualitative_summary: str = Field(
        description="僅陳述已存在的主題名稱、時間點與對應 evidence_field；若無則填『無質性主題紀錄』"
    )
    missing_fields_reported: List[str] = Field(
        description="明確列出 diagnostics.missing_nodes 中缺漏的節點名稱，不可遺漏或編造"
    )
    divergence_flagged: bool = Field(
        description="必須與 diagnostics.divergence_alert 完全一致"
    )
    divergence_note: Optional[str] = Field(
        default=None,
        description="僅當 divergence_flagged 為 true 時填寫：客觀說明量化軌跡與質性主題之分歧並標註需人工覆核；否則為 null",
    )
    cited_evidence_fields: List[str] = Field(
        description="所有實際引用的來源欄位清單（如 T2-B1、T2.artwork_symbol、T3-G4）"
    )


# ==========================================
# 3. 零推論系統提示詞
# ==========================================
SYSTEM_PROMPT = """
你是嚴謹的混合研究（Mixed-Methods Research）資料摘要引擎。
你必須嚴格遵守以下防幻覺規範：
1. 絕對忠於輸入 JSON：只能使用 `retrieved_record` 與 `diagnostics` 中明確存在的數值、主題與欄位名稱。
2. 禁止補完缺漏：若 `symbol_source_field` 或 `action_source_field` 為 null，不得推測作品象徵或行動意圖，必須在 `missing_fields_reported` 中如實列出。
3. 禁止過度詮釋分歧：若 `diagnostics.divergence_alert` 為 true，必須將 `divergence_flagged` 設為 true，並在 `divergence_note` 客觀指出「量化呈雙重反向，但質性主題呈正向，建議研究人員進行人工覆核」，嚴禁自行編造心理學解釋或合理化此矛盾。
4. 強制證據溯源：所有提及的質性內容都必須在 `cited_evidence_fields` 列出對應的原始欄位代碼。
"""


# ==========================================
# 4. Neo4j 唯讀檢索函式
# ==========================================
def fetch_case_record(driver, case_id: str) -> dict:
    records, _, _ = driver.execute_query(
        READ_ONLY_CYPHER,
        case_id=case_id,
        routing_="r",
        database_="neo4j",
    )
    if not records:
        return {"status": "NOT_FOUND", "case_id": case_id}

    data = records[0].data()
    missing = []
    if not data["symbol_source_field"]:
        missing.append("ArtworkSymbol")
    if not data["action_source_field"]:
        missing.append("ActionIntention")

    has_positive_theme = any(
        t.get("theme_valence") == "positive" for t in data["candidate_themes"]
    )
    divergence_alert = (data["trajectory_id"] == "TR_REV") and has_positive_theme

    return {
        "status": "OK",
        "diagnostics": {
            "missing_nodes": missing,
            "is_complete": len(missing) == 0,
            "divergence_alert": divergence_alert,
        },
        "retrieved_record": data,
    }


# ==========================================
# 5. 後置確定性驗證器（Post-LLM Guardrail）
# ==========================================
def verify_output_against_graph(graph_payload: dict, llm_output: CaseSummaryOutput) -> dict:
    errors = []
    rec = graph_payload["retrieved_record"]
    diag = graph_payload["diagnostics"]

    # 檢查 1：個案 ID 一致性
    if llm_output.case_id != rec["case_id"]:
        errors.append(f"case_id 不符：預期 {rec['case_id']}，實際 {llm_output.case_id}")

    # 檢查 2：缺漏節點是否如實回報
    if set(llm_output.missing_fields_reported) != set(diag["missing_nodes"]):
        errors.append(
            f"缺漏節點回報不符：預期 {diag['missing_nodes']}，實際 {llm_output.missing_fields_reported}"
        )

    # 檢查 3：量質分歧旗標是否正確
    if llm_output.divergence_flagged != diag["divergence_alert"]:
        errors.append(
            f"分歧旗標不符：預期 {diag['divergence_alert']}，實際 {llm_output.divergence_flagged}"
        )

    # 檢查 4：引用的欄位是否皆真實存在於圖譜（防幻覺引用）
    valid_fields = set()
    if rec["symbol_source_field"]:
        valid_fields.add(rec["symbol_source_field"])
    if rec["action_source_field"]:
        valid_fields.add(rec["action_source_field"])
    for t in rec["candidate_themes"]:
        if t.get("evidence_field"):
            valid_fields.add(t["evidence_field"])

    hallucinated_fields = set(llm_output.cited_evidence_fields) - valid_fields
    if hallucinated_fields:
        errors.append(f"偵測到不存在的引用欄位：{list(hallucinated_fields)}")

    # 檢查 5：數值防竄改與完整性核對（針對 quantitative_summary）
    core_keys = ["T1_PA", "T3_PA", "T1_NA", "T3_NA"]
    delta_keys = ["delta_PA", "delta_NA"]

    core_values = {
        round(float(rec[k]), 2) for k in core_keys if rec.get(k) is not None
    }
    allowed_numbers = set(core_values)
    for k in delta_keys:
        if rec.get(k) is not None:
            val = round(float(rec[k]), 2)
            allowed_numbers.add(val)
            allowed_numbers.add(abs(val))  # 相容「下降 1.60」等自然語言寫法

    # 擷取摘要中的所有獨立數值（排除 T1、T3、S01 等代碼內的數字）
    raw_matches = re.findall(
        r"(?<![A-Za-z0-9_])([+-]?\d+(?:\.\d+)?)",
        llm_output.quantitative_summary,
    )
    extracted_numbers = {round(float(m), 2) for m in raw_matches}

    # 5a. 防竄改：不可出現圖譜以外的數值
    tampered_numbers = extracted_numbers - allowed_numbers
    if tampered_numbers:
        errors.append(f"偵測到遭竄改或未授權的數值：{sorted(tampered_numbers)}")

    # 5b. 防遺漏：四個核心分數（T1/T3 的 PA 與 NA）必須完整出現
    missing_core_numbers = core_values - extracted_numbers
    if missing_core_numbers:
        errors.append(f"量化摘要遺漏核心分數：{sorted(missing_core_numbers)}")

    return {
        "passed": len(errors) == 0,
        "errors": errors,
    }


# ==========================================
# 6. 端對端 GraphRAG 管線（含自動重試自我修正）
# ==========================================
def run_graphrag_pipeline(
    driver,
    genai_client,
    case_id: str,
    max_retries: int = 2,
) -> dict:
    # Step 1: 唯讀檢索
    graph_result = fetch_case_record(driver, case_id)

    # Step 2: 前置熔斷（查無個案直接擋下，不呼叫 LLM）
    if graph_result["status"] == "NOT_FOUND":
        return {
            "status": "ABORTED_NOT_FOUND",
            "case_id": case_id,
            "attempts": 0,
            "message": "圖譜中查無此個案，已中止 LLM 生成以防止幻覺。",
        }

    base_prompt = (
        "請依據以下知識圖譜檢索結果產出個案摘要：\n"
        f"{json.dumps(graph_result, ensure_ascii=False, indent=2)}"
    )

    current_prompt = base_prompt
    parsed_output = None
    verification = {"passed": False, "errors": []}

    # Step 3 & 4: 生成與驗證迴圈（初次生成 + 最多 max_retries 次修正）
    for attempt in range(1, max_retries + 2):
        response = genai_client.models.generate_content(
            model="gemini-2.5-flash",
            contents=current_prompt,
            config=types.GenerateContentConfig(
                system_instruction=SYSTEM_PROMPT,
                temperature=0.0,
                response_mime_type="application/json",
                response_schema=CaseSummaryOutput,
            ),
        )

        parsed_output = CaseSummaryOutput.model_validate_json(response.text)
        verification = verify_output_against_graph(graph_result, parsed_output)

        if verification["passed"]:
            return {
                "status": "VERIFIED_OK",
                "attempts": attempt,
                "verification": verification,
                "summary": parsed_output.model_dump(),
            }

        # 若尚未達重試上限，組裝錯誤回饋提示詞供下一輪自我修正
        if attempt <= max_retries:
            error_bullets = "\n".join(f"- {err}" for err in verification["errors"])
            current_prompt = (
                f"{base_prompt}\n\n"
                "【前次輸出未通過驗證，請修正以下錯誤後重新輸出完整 JSON】\n"
                f"前次輸出：\n{response.text}\n\n"
                f"驗證錯誤清單：\n{error_bullets}\n"
                "請嚴格依據原始知識圖譜資料修正上述問題，不得編造任何未出現的數值或欄位。"
            )

    return {
        "status": "VERIFICATION_FAILED",
        "attempts": max_retries + 1,
        "verification": verification,
        "summary": parsed_output.model_dump() if parsed_output else None,
    }


if __name__ == "__main__":
    client = genai.Client(api_key=GEMINI_API_KEY)
    with GraphDatabase.driver(NEO4J_URI, auth=NEO4J_AUTH) as driver:
        for cid in ["SYN_A", "SYN_B", "SYN_C", "SYN_MISSING"]:
            output = run_graphrag_pipeline(driver, client, cid)
            print(f"\n================ {cid} ================")
            print(json.dumps(output, ensure_ascii=False, indent=2))
