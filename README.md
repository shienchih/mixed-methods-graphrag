# Mixed-Methods GraphRAG Prototype（防幻覺混合研究知識圖譜摘要管線）

本專案為結合 **Neo4j 屬性知識圖譜** 與 **LLM 結構化輸出（Structured Outputs）** 的防幻覺 GraphRAG 原型系統。專為混合研究（量化情緒軌跡＋質性編碼與作品象徵）設計，確保 AI 生成的個案摘要嚴格忠於資料庫原始紀錄，並具備可追溯性與人工覆核機制。

---

## 核心架構：四層防幻覺護欄

1. **唯讀檢索與前置熔斷（Pre-LLM Guardrail）**
   * 透過 Neo4j `routing_="r"` 唯讀模式執行 Cypher 查詢，避免資料遭意外寫入。
   * 若查無個案（`NOT_FOUND`），系統直接中止並回傳 `ABORTED_NOT_FOUND`（HTTP 404），完全不呼叫 LLM。
2. **結構化 Schema 約束（Structured Outputs）**
   * 使用 Pydantic 定義 `CaseSummaryOutput`，強制分離量化摘要、質性摘要、缺漏清單、分歧旗標與證據來源欄位。
3. **零推論提示規則（Strict Grounding Prompt）**
   * 嚴禁補完缺漏節點或腦補心理成因；遇到量質分歧時，強制標記需人工覆核。
4. **後置確定性驗證與自動重試（Post-LLM Validator & Retry Loop）**
   * 由 Python 確定性邏輯核對 `case_id`、缺漏節點清單、分歧旗標、引用欄位存在性，並以正規表達式驗證 `quantitative_summary` 中的 PA／NA 數值無竄改、無遺漏。
   * 驗證失敗時，自動將錯誤清單回饋給 LLM 進行自我修正（預設最多重試 2 次）。

---

## 內建合成驗證個案

系統啟動時會透過 `init/seed.cypher` 自動建立 Schema 唯一性約束，並匯入三筆合成個案作為基準測試：

| 個案 ID | 場次 | 量化軌跡（T1 → T3） | 質性主題與來源欄位 | 測試情境重點 |
| :--- | :---: | :--- | :--- | :--- |
| **`SYN_A`** | S01 | 雙向有利（PA 2.50→4.25, NA 2.80→1.20） | S2 身體舒緩／調節（`T2-B1`） | 資料完整、量質一致 |
| **`SYN_B`** | S01 | 持平（PA 3.50→3.50, NA 1.00→1.00） | A1 正向情緒／安全（`T3-R1`） | 刻意缺漏 `ArtworkSymbol` 與 `ActionIntention` |
| **`SYN_C`** | S02 | 雙重反向（PA 4.00→2.50, NA 1.20→2.00） | S2 身體舒緩／調節（`T2-B1`） | **量質分歧**（量化惡化但質性正向），觸發人工覆核旗標 |
| **`SYN_MISSING`** | — | 無紀錄 | 無紀錄 | 驗證前置熔斷（不呼叫 LLM） |

---

## 快速啟動（Docker Compose 一鍵部署）

### 1. 設定環境變數
複製 `.env.example` 為 `.env` 並填入實際密碼與金鑰：

```bash
cp .env.example .env
```

### 2. 啟動服務
執行以下指令，Docker 會依序啟動 `neo4j` → 執行 `neo4j-init`（建立約束與匯入合成個案）→ 啟動 `api`：

```bash
docker compose up -d --build
```

### 3. 驗證服務狀態
* **Swagger 互動文件**：`http://localhost:8000/docs`
* **Neo4j Browser**：`http://localhost:7474`
* **健康檢查**：
  ```bash
  curl http://localhost:8000/health
  ```

---

## API 端點說明

| 方法 | 路徑 | 說明 |
| :--- | :--- | :--- |
| `GET` | `/health` | 檢查 FastAPI 與 Neo4j 連線狀態（異常時回傳 `503`） |
| `GET` | `/cases/{case_id}/summary` | 查詢單一個案摘要，支援 `?max_retries=2`；查無個案回傳 `404` |
| `POST` | `/cases/batch-summary` | 平行批次查詢（上限 50 筆），回傳各狀態統計與完整結果清單 |

### 請求範例

**單一個案查詢（檢視 `SYN_C` 量質分歧警示）：**
```bash
curl -X GET "http://localhost:8000/cases/SYN_C/summary?max_retries=2"
```

**批次查詢（同時測試 4 種情境）：**
```bash
curl -X POST "http://localhost:8000/cases/batch-summary" \
  -H "Content-Type: application/json" \
  -d '{
    "case_ids": ["SYN_A", "SYN_B", "SYN_C", "SYN_MISSING"],
    "max_retries": 2
  }'
```

---

## 自動化測試與 CI

本專案包含 **18 項自動化測試**（12 項管線單元測試 ＋ 6 項 FastAPI 整合測試），全程使用 `unittest.mock` 隔離外部依賴，無須啟動 Neo4j 或消耗 API Token。

### 本機執行測試
```bash
pip install -r requirements.txt pytest httpx
pytest -v test_graphrag_pipeline.py test_api.py
```

### 持續整合（GitHub Actions）
每次推送至 `main` / `master` 或建立 Pull Request 時，`.github/workflows/ci.yml` 會自動安裝依賴並執行完整測試套件。
