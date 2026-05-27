import sys
import os
import json
import re
import grpc
from concurrent import futures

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

from config.settings import GROQ_API_KEY, SUMMARIZE_PORT  # noqa: E402

_client = Groq(api_key=GROQ_API_KEY)


class SummarizeServicer(ahw_ai_pb2_grpc.SummarizeServiceServicer):
    def SummarizeClaim(self, request, context):
        try:
            prompt = f"""
You are a Quality Assurance Analyst for American Home Warranty (AHW).

Extract and structure the technician's report into the fields below.
Keep all technical details intact — do not infer or add information not present in the notes.

Return ONLY a JSON array — no markdown fences, no extra text:
[
  {{
    "ID": "unique_id",
    "Appliance_Type": "<appliance category e.g. HVAC System, Dishwasher, Water Heater, Refrigerator, Garbage Disposal>",
    "Issue_Reported": "<what the customer reported — use plain customer-facing language>",
    "Issue_Found": "<root cause the technician diagnosed>",
    "Work_Performed": "<repair or diagnostic steps the technician performed>",
    "Parts_Used": "<parts installed or ordered — exactly as mentioned>",
    "Part_Number": "<part numbers if mentioned, otherwise N/A>",
    "Summarized_Content": "<concise one-paragraph technical summary of the entire report>",
    "Original_Content": "<verbatim full text of the technician notes>"
  }}
]

Technician Notes:
{request.extracted_text}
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
                temperature=0.3,
                max_tokens=1024,
            )

            output = response.choices[0].message.content
            match = re.search(r"\[.*\]", output, re.DOTALL)
            if not match:
                raise ValueError("Summarizer returned no valid JSON array")

            parsed = json.loads(match.group())
            item = parsed[0]

            # Store the full structured object as summarized_content (JSON string).
            # AnalyzeService parses this to do field-level QA comparison.
            structured = {
                "Appliance_Type": item.get("Appliance_Type", ""),
                "Issue_Reported": item.get("Issue_Reported", ""),
                "Issue_Found": item.get("Issue_Found", ""),
                "Work_Performed": item.get("Work_Performed", ""),
                "Parts_Used": item.get("Parts_Used", ""),
                "Part_Number": item.get("Part_Number", ""),
                "Summary": item.get("Summarized_Content", ""),
            }

            print(
                f"[SummarizeService] Claim {item.get('ID', '?')} structured successfully"
                f" | Appliance: {structured['Appliance_Type']}"
                f" | Issue: {structured['Issue_Reported'][:60]}..."
            )

            return ahw_ai_pb2.SummarizeResponse(
                claim_id=item.get("ID", ""),
                summarized_content=json.dumps(structured),
                original_content=item.get("Original_Content", request.extracted_text),
                status="success",
            )
        except Exception as e:
            print(f"[SummarizeService] ERROR: {e}")
            return ahw_ai_pb2.SummarizeResponse(
                status="error",
                error_message=str(e),
            )


def serve() -> None:
    server = grpc.server(futures.ThreadPoolExecutor(max_workers=10))
    ahw_ai_pb2_grpc.add_SummarizeServiceServicer_to_server(SummarizeServicer(), server)
    server.add_insecure_port(f"[::]:{SUMMARIZE_PORT}")
    server.start()
    print(f"[SummarizeService] Listening on port {SUMMARIZE_PORT}")
    server.wait_for_termination()


if __name__ == "__main__":
    serve()
