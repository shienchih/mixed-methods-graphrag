// ==========================================
// 1. 建立唯一性約束（Schema 交易）
// ==========================================
CREATE CONSTRAINT case_id_unique IF NOT EXISTS
FOR (c:ParticipantCase) REQUIRE c.id IS UNIQUE;

CREATE CONSTRAINT trajectory_id_unique IF NOT EXISTS
FOR (tr:QuantitativeTrajectory) REQUIRE tr.id IS UNIQUE;

CREATE CONSTRAINT theme_id_unique IF NOT EXISTS
FOR (th:Theme) REQUIRE th.id IS UNIQUE;

CREATE CONSTRAINT artwork_id_unique IF NOT EXISTS
FOR (a:Artwork) REQUIRE a.id IS UNIQUE;

CREATE CONSTRAINT symbol_id_unique IF NOT EXISTS
FOR (s:ArtworkSymbol) REQUIRE s.id IS UNIQUE;

CREATE CONSTRAINT action_id_unique IF NOT EXISTS
FOR (act:ActionIntention) REQUIRE act.id IS UNIQUE;

// ==========================================
// 2. 匯入共用節點與 SYN_A / SYN_B / SYN_C（資料寫入交易）
// ==========================================
MERGE (tr1:QuantitativeTrajectory {id: 'TR_POS'})  SET tr1.name = '雙向有利'
MERGE (tr2:QuantitativeTrajectory {id: 'TR_FLAT'}) SET tr2.name = '持平'
MERGE (tr3:QuantitativeTrajectory {id: 'TR_REV'})  SET tr3.name = '雙重反向'

MERGE (th1:Theme {id: 'S2'}) SET th1.name = '身體舒緩／調節', th1.valence = 'positive'
MERGE (th2:Theme {id: 'A1'}) SET th2.name = '正向情緒／安全', th2.valence = 'positive'

// SYN_A（資料完整）
MERGE (cA:ParticipantCase {id: 'SYN_A'})
SET cA.session_id = 'S01',
    cA.t1_pa = 2.50, cA.t3_pa = 4.25, cA.delta_pa = round(4.25 - 2.50, 2),
    cA.t1_na = 2.80, cA.t3_na = 1.20, cA.delta_na = round(1.20 - 2.80, 2)
MERGE (aA:Artwork {id: 'ART_SYN_A'})
MERGE (sA:ArtworkSymbol {id: 'SYM_SYN_A'}) SET sA.field = 'T2.artwork_symbol'
MERGE (actA:ActionIntention {id: 'ACT_SYN_A'}) SET actA.field = 'T3-G4'
MERGE (cA)-[:HAS_TRAJECTORY]->(tr1)
MERGE (cA)-[:CREATED]->(aA)
MERGE (aA)-[:SYMBOLIZES]->(sA)
MERGE (cA)-[:PLANS_ACTION]->(actA)
MERGE (cA)-[:EXPRESSES_THEME {evidence_field: 'T2-B1', timepoint: 'T2'}]->(th1)

// SYN_B（缺漏象徵與行動意圖）
MERGE (cB:ParticipantCase {id: 'SYN_B'})
SET cB.session_id = 'S01',
    cB.t1_pa = 3.50, cB.t3_pa = 3.50, cB.delta_pa = 0.00,
    cB.t1_na = 1.00, cB.t3_na = 1.00, cB.delta_na = 0.00
MERGE (aB:Artwork {id: 'ART_SYN_B'})
MERGE (cB)-[:HAS_TRAJECTORY]->(tr2)
MERGE (cB)-[:CREATED]->(aB)
MERGE (cB)-[:EXPRESSES_THEME {evidence_field: 'T3-R1', timepoint: 'T3'}]->(th2)

// SYN_C（量質分歧）
MERGE (cC:ParticipantCase {id: 'SYN_C'})
SET cC.session_id = 'S02',
    cC.t1_pa = 4.00, cC.t3_pa = 2.50, cC.delta_pa = round(2.50 - 4.00, 2),
    cC.t1_na = 1.20, cC.t3_na = 2.00, cC.delta_na = round(2.00 - 1.20, 2)
MERGE (aC:Artwork {id: 'ART_SYN_C'})
MERGE (sC:ArtworkSymbol {id: 'SYM_SYN_C'}) SET sC.field = 'T2.artwork_symbol'
MERGE (cC)-[:HAS_TRAJECTORY]->(tr3)
MERGE (cC)-[:CREATED]->(aC)
MERGE (aC)-[:SYMBOLIZES]->(sC)
MERGE (cC)-[:EXPRESSES_THEME {evidence_field: 'T2-B1', timepoint: 'T2'}]->(th1);
