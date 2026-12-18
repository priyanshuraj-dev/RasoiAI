import argparse
import json
import sys

from app.schemas.jobs import JobResponse
from app.services.preprocessing_service import get_preprocessing_service


def main(argv: list[str] | None = None) -> int:
    """Run local video preprocessing (S3 download + FFprobe/FFmpeg + S3 upload + DynamoDB update)."""
    parser = argparse.ArgumentParser(
        description="Preprocess an uploaded Andaaz Se video job (development CLI)."
    )
    parser.add_argument("job_id", help="DynamoDB job_id to preprocess.")
    args = parser.parse_args(argv)

    service = get_preprocessing_service()
    try:
        updated_job = service.preprocess_job(args.job_id.strip())
    except Exception as exc:
        print(json.dumps({"status": "error", "detail": str(exc)}), file=sys.stderr)
        return 1

    print(JobResponse(**updated_job).model_dump_json(indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
