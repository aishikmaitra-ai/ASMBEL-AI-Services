import sys
import os
import json
import re
import grpc
from concurrent import futures

import psycopg2
from psycopg2 import sql
from psycopg2.extras import RealDictCursor
from groq import Groq

# Ensure src/ is on sys.path so config.settings is importable when this module
# is imported by main.py and also when run standalone for local testing.
_SRC = os.path.normpath(
    os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "..")
)
if _SRC not in sys.path:
    sys.path.insert(0, _SRC)

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "generated"))
import ahw_ai_pb2  # noqa: E402
import ahw_ai_pb2_grpc  # noqa: E402

from config.settings import GROQ_API_KEY, ANALYZE_PORT, DATABASE_URL, TENANT_SCHEMA  # noqa: E402

_client = Groq(api_key=GROQ_API_KEY)

# ─── Historical records query ─────────────────────────────────────────────────
# Pulls proven/approved diagnosis cases that serve as the QA benchmark.
#
# TODO: Replace every placeholder column name below with the real column once
#       the DB schema is confirmed. Search for "TODO: col" to find them all.
#
# Table roles:
#   hws_technician_assigned_jobs          → top-level job / claim record
#   hws_diagnosis_information             → technician diagnosis per job
#   hws_diagnosis_parts                   → parts used in the diagnosis
#   hws_diagnosis_replacement_requirements→ replacement criteria checklist
#   hws_technician_diagnosis_payout       → filters to approved (proven) cases only
_HISTORICAL_QUERY = """
SELECT
    taj.id                      AS "Record_ID",
    di.appliance_type           AS "Appliance_Type",
    di.issue_reported           AS "Issue_Reported",
    di.issue_found              AS "Issue_Found",
    di.work_performed           AS "Work_Performed",
    dp.part_name                AS "Parts_Used",
    dp.part_number              AS "Part_Number",
    drr.criteria                AS "Key_Validation_Criteria"
FROM hws_technician_assigned_jobs taj
         JOIN hws_diagnosis_information di
              ON di.job_id = taj.id                     -- TODO: col — FK from diagnosis → job
         LEFT JOIN hws_diagnosis_parts dp
              ON dp.diagnosis_id = di.id                -- TODO: col — FK from parts → diagnosis
         LEFT JOIN hws_diagnosis_replacement_requirements drr
              ON drr.diagnosis_id = di.id               -- TODO: col — FK from requirements → diagnosis
         JOIN hws_technician_diagnosis_payout tdp
              ON tdp.diagnosis_id = di.id               -- TODO: col — FK from payout → diagnosis
WHERE tdp.status = 'approved'                           -- TODO: col/value — approved payout status
ORDER BY taj.id
"""


def _fetch_historical_records() -> str:
    """
    Query proven cases from the tenant schema and return a plain-text table
    formatted for insertion into the LLM prompt.

    Connects fresh per request (no pool) — acceptable for the current gRPC
    ThreadPoolExecutor concurrency model. Add pgBouncer or a connection pool
    (e.g. psycopg2.pool.ThreadedConnectionPool) before going to production load.

    TODO: When tenant_id is threaded through the gRPC proto, accept it as a
          parameter here instead of reading the static TENANT_SCHEMA env var.
    """
    with psycopg2.connect(DATABASE_URL) as conn:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            # Set search_path to the correct tenant schema.
            # sql.Identifier safely quotes the schema name to prevent injection.
            cur.execute(
                sql.SQL("SET search_path TO {}, public").format(
                    sql.Identifier(TENANT_SCHEMA)
                )
            )
            cur.execute(_HISTORICAL_QUERY)
            rows = cur.fetchall()

    if not rows:
        return "(no approved historical records found in tenant schema)"

    return _format_table(rows)


def _format_table(rows: list[dict]) -> str:
    """
    Format a list of row dicts as a fixed-width plain-text table so the LLM
    can parse columns clearly — same shape as the old xlsx .to_string() output.
    """
    headers = list(rows[0].keys())
    col_widths = {
        h: max(len(h), max(len(str(row.get(h) or "")) for row in rows))
        for h in headers
    }
    sep = "  ".join("-" * col_widths[h] for h in headers)
    lines = [
        "  ".join(h.ljust(col_widths[h]) for h in headers),
        sep,
    ]
    for row in rows:
        lines.append(
            "  ".join(str(row.get(h) or "").ljust(col_widths[h]) for h in headers)
        )
    return "\n".join(lines)


def _parse_structured_summary(summarized_content: str) -> dict:
    """
    Parse the structured JSON produced by SummarizeService.
    Falls back to a plain-text wrapper if the content is not valid JSON.
    """
    try:
        parsed = json.loads(summarized_content)
        if isinstance(parsed, list):
            parsed = parsed[0]
        return parsed
    except (json.JSONDecodeError, IndexError, TypeError):
        return {"Summary": summarized_content}


class AnalyzeServicer(ahw_ai_pb2_grpc.AnalyzeServiceServicer):
    def AnalyzeClaim(self, request, context):
        try:
            tx_facts = _fetch_historical_records()
            summary = _parse_structured_summary(request.summarized_content)

            report_block = json.dumps(
                {
                    "ID": request.claim_id,
                    "Appliance_Type": summary.get("Appliance_Type", "Unknown"),
                    "Issue_Reported": summary.get("Issue_Reported", ""),
                    "Issue_Found": summary.get("Issue_Found", ""),
                    "Work_Performed": summary.get("Work_Performed", ""),
                    "Parts_Used": summary.get("Parts_Used", ""),
                    "Part_Number": summary.get("Part_Number", ""),
                    "Summary": summary.get("Summary", request.summarized_content),
                },
                indent=2,
            )

            prompt = f"""
You are a Quality Assurance Analyst for American Home Warranty (AHW).

Your task is to validate whether this technician's diagnosis and repair approach is
CONSISTENT with how similar appliance issues have been solved historically.

════════════════════════════════════════
CURRENT TECHNICIAN REPORT
════════════════════════════════════════
{report_block}

════════════════════════════════════════
HISTORICAL RECORDS  (proven solutions)
════════════════════════════════════════
{tx_facts}

════════════════════════════════════════
INSTRUCTIONS
════════════════════════════════════════

STEP 1 — FIND THE BENCHMARK RECORD
  Use Appliance_Type AND Issue_Reported as the lookup key.
  Select the single historical record whose appliance type and customer-reported
  issue most closely matches the current report.

STEP 2 — VALIDATE THE TECHNICIAN'S WORK
  Compare ONLY these fields against the matched historical record:
    • Issue_Found    — Did the technician identify the same root cause?
    • Work_Performed — Did the technician perform the correct repair steps?
    • Parts_Used / Part_Number — Were the correct parts used or ordered?
  Use Key_Validation_Criteria from the matched record as the checklist.

  IMPORTANT: Do NOT penalise for Appliance_Brand or Appliance_Model differences.
  Brand and model are NOT validation criteria — the technical approach is.

STEP 3 — ASSIGN A CONFIDENCE SCORE (1–100)
  Score how well the technician's approach aligns with the proven historical solution:
    90–100 → Diagnosis and work fully align with the proven solution
    70–89  → Minor deviation (equivalent parts, extra precautionary steps)
    50–69  → Partial match — a key diagnostic step or part differs
    < 50   → Significant deviation — root cause or repair approach is inconsistent

  Routing rule:
    score >= 90  →  status: "success",   queue: "success_queue"
    score <  90  →  status: "mismatch",  queue: "review_queue"

Return ONLY this JSON object — no markdown, no extra text:
{{
  "ID": "<claim_id>",
  "matched_record_id": "<Record_ID from historical table>",
  "confidence_score": <1-100>,
  "status": "<success|mismatch>",
  "queue": "<success_queue|review_queue>",
  "mismatched_fields": ["<only from: Issue_Found, Work_Performed, Parts_Used, Part_Number>"],
  "reason": "<one sentence explaining specifically what aligned or what deviated>"
}}
"""
            response = _client.chat.completions.create(
                model="llama-3.3-70b-versatile",
                messages=[
                    {
                        "role": "system",
                        "content": "You are a Quality Assurance Analyst specializing in American Home Warranty technician work validation.",
                    },
                    {"role": "user", "content": prompt},
                ],
                temperature=0.2,
                max_tokens=1024,
            )

            output = response.choices[0].message.content
            match = re.search(r"\{.*\}", output, re.DOTALL)
            if not match:
                raise ValueError("Analyzer returned no valid JSON object")

            result = json.loads(match.group())
            score = int(result.get("confidence_score", 0))

            print(
                f"[AnalyzeService] Claim {result.get('ID', '?')} → "
                f"matched={result.get('matched_record_id', '?')}, "
                f"score={score}, queue={result.get('queue', '?')}"
            )

            return ahw_ai_pb2.AnalyzeResponse(
                claim_id=result.get("ID", request.claim_id),
                matched_record_id=result.get("matched_record_id", ""),
                confidence_score=score,
                status=result.get("status", "mismatch"),
                queue=result.get("queue", "review_queue"),
                mismatched_fields=result.get("mismatched_fields", []),
                reason=result.get("reason", ""),
                error_message="",
            )
        except Exception as e:
            print(f"[AnalyzeService] ERROR: {e}")
            return ahw_ai_pb2.AnalyzeResponse(
                status="error",
                queue="review_queue",
                error_message=str(e),
            )


def serve() -> None:
    server = grpc.server(futures.ThreadPoolExecutor(max_workers=10))
    ahw_ai_pb2_grpc.add_AnalyzeServiceServicer_to_server(AnalyzeServicer(), server)
    server.add_insecure_port(f"[::]:{ANALYZE_PORT}")
    server.start()
    print(f"[AnalyzeService] Listening on port {ANALYZE_PORT}")
    server.wait_for_termination()


if __name__ == "__main__":
    serve()
