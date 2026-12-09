import os
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from typing import List

from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from google import genai
from neo4j import GraphDatabase
from pydantic import BaseModel, Field

from graphrag_pipeline import run_graphrag_pipeline

# ==========================================
# 1. 生命週期管理（啟動建立連線、關閉釋放資源）
# ==========================================
state = {}


@asynccontextmanager
async def lifespan(app: FastAPI):
    neo4j_uri = os.environ.get("NEO4J_URI", "bolt://localhost:7687")
    neo4j_user = os.environ.get("NEO4J_USER", "neo4j")
    neo4j_password = os.environ.get("NEO4J_PASSWORD", "")
    gemini_api_key = os.environ.get("GEMINI_API_KEY", "")

    state["driver"] = GraphDatabase.driver(neo4j_uri, auth=(neo4j_user, neo4j_password))
    state["genai_client"] = genai.Client(api_key=gemini_api_key)
    yield
    state["driver"].close()


app = FastAPI(
    title="Mixed-Methods GraphRAG API",
    description="基於 Neo4j 唯讀檢索與後置確定性驗證的防幻覺個案摘要服務",
    version="1.0.0",
    lifespan=lifespan,
)

# 允許前端跨網域存取（上線時建議將 "*" 改為指定前端網域）
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


# ==========================================
# 2. Request Schema 定義
# ==========================================
class BatchSummaryRequest(BaseModel):
    case_ids: List[str] = Field(
        ...,
        min_length=1,
        max_length=50,
        description="欲查詢的個案 ID 清單（單次最多 50 筆）",
        examples=[["SYN_A", "SYN_B", "SYN_C", "SYN_MISSING"]],
    )
    max_retries: int = Field(
        default=2,
        ge=0,
        le=5,
        description="驗證失敗時的最大自我修正重試次數",
    )


# ==========================================
# 3. API 端點
# ==========================================
@app.get("/health", tags=["System"])
def health_check():
    """檢查 API 與 Neo4j 連線狀態"""
    try:
        state["driver"].verify_connectivity()
        return {"status": "healthy", "neo4j": "connected"}
    except Exception as exc:
        raise HTTPException(status_code=503, detail=f"Neo4j 連線失敗：{exc}")


@app.get("/cases/{case_id}/summary", tags=["GraphRAG"])
def get_single_case_summary(
    case_id: str,
    max_retries: int = Query(default=2, ge=0, le=5, description="最大重試次數"),
):
    """單一個案防幻覺摘要查詢"""
    result = run_graphrag_pipeline(
        driver=state["driver"],
        genai_client=state["genai_client"],
        case_id=case_id,
        max_retries=max_retries,
    )
    if result["status"] == "ABORTED_NOT_FOUND":
        raise HTTPException(status_code=404, detail=result)
    return result


@app.post("/cases/batch-summary", tags=["GraphRAG"])
def get_batch_case_summaries(payload: BatchSummaryRequest):
    """批次個案摘要查詢（以執行緒池平行處理，不因單筆缺漏中斷）"""

    def _process(cid: str) -> dict:
        return run_graphrag_pipeline(
            driver=state["driver"],
            genai_client=state["genai_client"],
            case_id=cid,
            max_retries=payload.max_retries,
        )

    # 限制並發數為 4，避免觸發 LLM API 速率限制
    with ThreadPoolExecutor(max_workers=4) as executor:
        results = list(executor.map(_process, payload.case_ids))

    summary_stats = {
        "total": len(results),
        "verified_ok": sum(1 for r in results if r["status"] == "VERIFIED_OK"),
        "verification_failed": sum(
            1 for r in results if r["status"] == "VERIFICATION_FAILED"
        ),
        "not_found": sum(1 for r in results if r["status"] == "ABORTED_NOT_FOUND"),
    }

    return {
        "stats": summary_stats,
        "results": results,
    }
