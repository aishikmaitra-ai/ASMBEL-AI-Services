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

from config.settings import EXTRACT_PORT  # noqa: E402
from langchain_community.document_loaders import Docx2txtLoader  # noqa: E402


class ExtractServicer(ahw_ai_pb2_grpc.ExtractServiceServicer):
    def ExtractFile(self, request, context):
        try:
            loader = Docx2txtLoader(request.file_path)
            docs = loader.load()
            text = "\n".join(d.page_content for d in docs)
            print(f"[ExtractService] Extracted {len(text)} chars from {request.file_path}")
            return ahw_ai_pb2.ExtractResponse(
                extracted_text=text,
                status="success",
            )
        except Exception as e:
            print(f"[ExtractService] ERROR: {e}")
            return ahw_ai_pb2.ExtractResponse(
                extracted_text="",
                status="error",
                error_message=str(e),
            )


def serve() -> None:
    server = grpc.server(futures.ThreadPoolExecutor(max_workers=10))
    ahw_ai_pb2_grpc.add_ExtractServiceServicer_to_server(ExtractServicer(), server)
    server.add_insecure_port(f"[::]:{EXTRACT_PORT}")
    server.start()
    print(f"[ExtractService] Listening on port {EXTRACT_PORT}")
    server.wait_for_termination()


if __name__ == "__main__":
    serve()
