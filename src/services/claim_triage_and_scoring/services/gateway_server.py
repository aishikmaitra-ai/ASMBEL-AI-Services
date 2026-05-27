import sys
import os
import grpc
from concurrent import futures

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

from config.settings import (  # noqa: E402
    GATEWAY_PORT,
    EXTRACT_ADDR,
    SUMMARIZE_ADDR,
    ANALYZE_ADDR,
    NOTIFICATION_SERVICE_ADDR,
)


def _notify_claim(
    claim_id: str,
    confidence_score: int,
    queue: str,
    matched_record_id: str,
    reason: str,
    mismatched_fields: list,
) -> None:
    """
    Fire-and-forget gRPC call to the ASMBEL notification-service.

    A failure here must NEVER fail the claim pipeline — catch and log only.

    Notification text:
      success_queue  → "AI Approved  — Claim <id> matches proven repair pattern
                        (Record <id>). Confidence: <n>%."
      review_queue   → "Needs Review — Claim <id> deviates from expected repair
                        pattern. Confidence: <n>%. Reason: <...>.
                        Deviating fields: <...>."

    TODO: Uncomment the stub block below once proto stubs are regenerated.
          Run from the ai-service root:
            python -m grpc_tools.protoc \\
              --python_out=src/services/claim_triage_and_scoring/generated \\
              --grpc_python_out=src/services/claim_triage_and_scoring/generated \\
              -I src/services/claim_triage_and_scoring/protos \\
              src/services/claim_triage_and_scoring/protos/ahw_ai.proto
    """
    try:
        if queue == "success_queue":
            message = (
                f"AI Approved — Claim {claim_id} matches proven repair pattern "
                f"(Record {matched_record_id}). Confidence: {confidence_score}%."
            )
        else:
            fields = ", ".join(mismatched_fields) if mismatched_fields else "see reason"
            message = (
                f"Needs Review — Claim {claim_id} deviates from expected repair pattern. "
                f"Confidence: {confidence_score}%. Reason: {reason}. "
                f"Deviating fields: {fields}."
            )

        # ── Activate once NotifyService stubs are regenerated ────────────────
        # with grpc.insecure_channel(NOTIFICATION_SERVICE_ADDR) as ch:
        #     stub = ahw_ai_pb2_grpc.NotifyServiceStub(ch)
        #     stub.SendClaimNotification(
        #         ahw_ai_pb2.ClaimNotificationRequest(
        #             claim_id=claim_id,
        #             confidence_score=confidence_score,
        #             queue=queue,
        #             matched_record_id=matched_record_id,
        #             reason=reason,
        #             mismatched_fields=mismatched_fields,
        #         )
        #     )
        # ─────────────────────────────────────────────────────────────────────

        print(f"[GatewayService] NOTIFY → {message}")
    except Exception as e:
        print(f"[GatewayService] Notification failed (non-fatal): {e}")


class GatewayServicer(ahw_ai_pb2_grpc.GatewayServiceServicer):
    """
    Orchestrates the three downstream services in sequence:
        ExtractService → SummarizeService → AnalyzeService → NotifyService
    Callers (e.g. the Node.js backend) only talk to this gateway.
    """

    def ProcessClaim(self, request, context):
        print(f"[GatewayService] Received claim for: {request.file_path}")

        # ── Step 1: Extract ──────────────────────────────────────────────────
        with grpc.insecure_channel(EXTRACT_ADDR) as ch:
            extract_resp = ahw_ai_pb2_grpc.ExtractServiceStub(ch).ExtractFile(
                ahw_ai_pb2.ExtractRequest(file_path=request.file_path)
            )
        if extract_resp.status == "error":
            print(f"[GatewayService] ExtractService failed: {extract_resp.error_message}")
            return ahw_ai_pb2.ProcessClaimResponse(
                pipeline_status="error",
                error_message=f"[ExtractService] {extract_resp.error_message}",
            )
        print("[GatewayService] Extraction complete")

        # ── Step 2: Summarize ────────────────────────────────────────────────
        with grpc.insecure_channel(SUMMARIZE_ADDR) as ch:
            summarize_resp = ahw_ai_pb2_grpc.SummarizeServiceStub(ch).SummarizeClaim(
                ahw_ai_pb2.SummarizeRequest(extracted_text=extract_resp.extracted_text)
            )
        if summarize_resp.status == "error":
            print(f"[GatewayService] SummarizeService failed: {summarize_resp.error_message}")
            return ahw_ai_pb2.ProcessClaimResponse(
                pipeline_status="error",
                error_message=f"[SummarizeService] {summarize_resp.error_message}",
            )
        print("[GatewayService] Summarization complete")

        # ── Step 3: Analyze ──────────────────────────────────────────────────
        with grpc.insecure_channel(ANALYZE_ADDR) as ch:
            analyze_resp = ahw_ai_pb2_grpc.AnalyzeServiceStub(ch).AnalyzeClaim(
                ahw_ai_pb2.AnalyzeRequest(
                    claim_id=summarize_resp.claim_id,
                    summarized_content=summarize_resp.summarized_content,
                    original_content=summarize_resp.original_content,
                )
            )
        if analyze_resp.status == "error":
            print(f"[GatewayService] AnalyzeService failed: {analyze_resp.error_message}")
            return ahw_ai_pb2.ProcessClaimResponse(
                pipeline_status="error",
                error_message=f"[AnalyzeService] {analyze_resp.error_message}",
            )
        print("[GatewayService] Analysis complete → pipeline_status=completed")

        # ── Step 4: Notify ───────────────────────────────────────────────────
        # Fire-and-forget — never blocks or fails the response to the caller.
        _notify_claim(
            claim_id=analyze_resp.claim_id,
            confidence_score=analyze_resp.confidence_score,
            queue=analyze_resp.queue,
            matched_record_id=analyze_resp.matched_record_id,
            reason=analyze_resp.reason,
            mismatched_fields=list(analyze_resp.mismatched_fields),
        )

        return ahw_ai_pb2.ProcessClaimResponse(
            claim_id=analyze_resp.claim_id,
            matched_record_id=analyze_resp.matched_record_id,
            confidence_score=analyze_resp.confidence_score,
            status=analyze_resp.status,
            queue=analyze_resp.queue,
            mismatched_fields=list(analyze_resp.mismatched_fields),
            reason=analyze_resp.reason,
            pipeline_status="completed",
            error_message=analyze_resp.error_message,
        )


def serve() -> None:
    server = grpc.server(futures.ThreadPoolExecutor(max_workers=10))
    ahw_ai_pb2_grpc.add_GatewayServiceServicer_to_server(GatewayServicer(), server)
    server.add_insecure_port(f"[::]:{GATEWAY_PORT}")
    server.start()
    print(f"[GatewayService] Listening on port {GATEWAY_PORT}")
    server.wait_for_termination()


if __name__ == "__main__":
    serve()
