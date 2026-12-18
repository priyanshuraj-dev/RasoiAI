"""Visual inspection contact-sheet generator for extracted S3 video frames.

Uses backend/.venv (S3Service) to temporarily download frames_manifest.json and
all frame JPEGs from S3, and Pillow (in backend/.venv-whisper) to compose a
4-column contact sheet locally without uploading anything back to S3.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

DEFAULT_JOB_ID = "c8f8835e-3333-493b-91e1-fa51f8c28723"
BACKEND_DIR = Path(__file__).resolve().parents[1]
BACKEND_VENV_PYTHON = BACKEND_DIR / ".venv" / "Scripts" / "python.exe"
DEFAULT_OUTPUT_PATH = Path(__file__).resolve().parent / "output" / "paneer_lababdar_contact_sheet.jpg"

GRID_COLUMNS = 4
PADDING_PX = 24
HEADER_HEIGHT_PX = 76
LABEL_HEIGHT_PX = 48


def download_manifest_and_frames(
    *,
    job_id: str,
    frames_prefix: str,
    temp_dir: Path,
) -> tuple[dict[str, Any], list[tuple[dict[str, Any], Path]]]:
    """Download frames_manifest.json and all referenced frames via backend/.venv S3Service."""
    if not BACKEND_VENV_PYTHON.exists():
        raise RuntimeError(f"Expected backend Python environment at {BACKEND_VENV_PYTHON}")

    manifest_s3_key = f"{frames_prefix.rstrip('/')}/frames_manifest.json"
    local_manifest_path = temp_dir / "frames_manifest.json"

    helper_code = (
        "import json, sys\n"
        "from pathlib import Path\n"
        "from app.services.s3_service import S3Service\n"
        "manifest_key, manifest_dest, frames_dir = sys.argv[1], Path(sys.argv[2]), Path(sys.argv[3])\n"
        "s3 = S3Service()\n"
        "s3.download_file(manifest_key, manifest_dest)\n"
        "manifest = json.loads(manifest_dest.read_text(encoding='utf-8'))\n"
        "frames_dir.mkdir(parents=True, exist_ok=True)\n"
        "for entry in manifest.get('frames', []):\n"
        "    key = entry.get('s3_key') or f\"{manifest_key.rsplit('/', 1)[0]}/{entry['local_filename']}\"\n"
        "    dest = frames_dir / entry['local_filename']\n"
        "    s3.download_file(key, dest)\n"
        "print(json.dumps({'count': len(manifest.get('frames', []))}))\n"
    )

    frames_dir = temp_dir / "frames"
    proc = subprocess.run(
        [
            str(BACKEND_VENV_PYTHON),
            "-c",
            helper_code,
            manifest_s3_key,
            str(local_manifest_path),
            str(frames_dir),
        ],
        cwd=str(BACKEND_DIR),
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        err = (proc.stderr or proc.stdout or "S3 frame download failed").strip()
        raise RuntimeError(f"Failed to download frames from S3: {err}")

    manifest = json.loads(local_manifest_path.read_text(encoding="utf-8"))
    frame_pairs: list[tuple[dict[str, Any], Path]] = []
    for entry in manifest.get("frames", []):
        local_path = frames_dir / str(entry["local_filename"])
        if not local_path.exists():
            raise RuntimeError(f"Downloaded frame missing: {local_path.name}")
        frame_pairs.append((entry, local_path))

    if not frame_pairs:
        raise RuntimeError("Manifest contains zero frames.")

    return manifest, frame_pairs


def _load_font(size: int) -> Any:
    from PIL import ImageFont  # type: ignore[import-not-found]

    for candidate in (
        Path("C:/Windows/Fonts/segoeuib.ttf"),
        Path("C:/Windows/Fonts/segoeui.ttf"),
        Path("C:/Windows/Fonts/arialbd.ttf"),
        Path("C:/Windows/Fonts/arial.ttf"),
    ):
        if candidate.exists():
            return ImageFont.truetype(str(candidate), size=size)
    return ImageFont.load_default(size=size)


def _format_mm_ss(seconds: float) -> str:
    rounded = int(round(seconds))
    mins, secs = divmod(rounded, 60)
    return f"{mins:02d}:{secs:02d}"


def build_contact_sheet(
    *,
    job_id: str,
    frames_prefix: str,
    output_path: Path,
) -> tuple[tuple[int, int], int]:
    """Download frames temporarily, render a 4-column JPEG contact sheet, and save locally."""
    try:
        from PIL import Image, ImageDraw  # type: ignore[import-not-found]
    except ImportError as exc:
        raise RuntimeError(
            "Pillow is required. Run this script with backend/.venv-whisper/Scripts/python.exe."
        ) from exc

    with tempfile.TemporaryDirectory(prefix="andaaz_se_contact_sheet_") as tmp_dir:
        tmp_path = Path(tmp_dir)
        manifest, frame_pairs = download_manifest_and_frames(
            job_id=job_id,
            frames_prefix=frames_prefix,
            temp_dir=tmp_path,
        )

        with Image.open(frame_pairs[0][1]) as first_img:
            tile_w, tile_h = first_img.size

        total_frames = len(frame_pairs)
        rows = (total_frames + GRID_COLUMNS - 1) // GRID_COLUMNS

        canvas_w = GRID_COLUMNS * tile_w + (GRID_COLUMNS + 1) * PADDING_PX
        canvas_h = (
            HEADER_HEIGHT_PX
            + rows * (tile_h + LABEL_HEIGHT_PX)
            + (rows + 1) * PADDING_PX
        )

        # Warm Andaaz Se parchment background
        canvas = Image.new("RGB", (canvas_w, canvas_h), color=(250, 246, 238))
        draw = ImageDraw.Draw(canvas)

        header_font = _load_font(28)
        timestamp_font = _load_font(22)
        meta_font = _load_font(17)

        header_text = (
            f"Andaaz Se — Frame Inspection | Job {job_id} | "
            f"{total_frames} frames ({manifest.get('extraction_start_seconds', 0)}s–"
            f"{manifest.get('extraction_end_seconds', 90)}s, every {manifest.get('sampling_interval_seconds', 3)}s)"
        )
        draw.rectangle([0, 0, canvas_w, HEADER_HEIGHT_PX], fill=(42, 30, 23))
        draw.text((PADDING_PX, 22), header_text, fill=(250, 246, 238), font=header_font)

        for idx, (entry, frame_path) in enumerate(frame_pairs):
            row = idx // GRID_COLUMNS
            col = idx % GRID_COLUMNS

            x = PADDING_PX + col * (tile_w + PADDING_PX)
            y = HEADER_HEIGHT_PX + PADDING_PX + row * (tile_h + LABEL_HEIGHT_PX + PADDING_PX)

            # Card border & footer strip
            draw.rectangle(
                [x - 2, y - 2, x + tile_w + 2, y + tile_h + LABEL_HEIGHT_PX + 2],
                fill=(243, 234, 216),
                outline=(217, 138, 30),
                width=2,
            )

            with Image.open(frame_path) as frame_img:
                rgb_frame = frame_img.convert("RGB")
                if rgb_frame.size != (tile_w, tile_h):
                    rgb_frame = rgb_frame.resize((tile_w, tile_h), Image.Resampling.LANCZOS)
                canvas.paste(rgb_frame, (x, y))

            ts = float(entry["timestamp_seconds"])
            ts_label = f"{_format_mm_ss(ts)} ({ts:.0f}s)"
            file_label = str(entry["local_filename"])

            label_y = y + tile_h + 10
            draw.text((x + 12, label_y), ts_label, fill=(42, 30, 23), font=timestamp_font)
            draw.text((x + tile_w - 175, label_y + 4), file_label, fill=(92, 70, 56), font=meta_font)

        output_path.parent.mkdir(parents=True, exist_ok=True)
        canvas.save(output_path, format="JPEG", quality=92)

    return (canvas_w, canvas_h), total_frames


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Build a local 4-column JPEG contact sheet from extracted S3 frames."
    )
    parser.add_argument("--job-id", default=DEFAULT_JOB_ID)
    parser.add_argument(
        "--prefix",
        default=None,
        help="S3 prefix containing frames_manifest.json (defaults to processed/{job_id}/frames/).",
    )
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT_PATH)
    args = parser.parse_args(argv)

    job_id = args.job_id.strip()
    prefix = args.prefix or f"processed/{job_id}/frames/"

    dims, count = build_contact_sheet(
        job_id=job_id,
        frames_prefix=prefix,
        output_path=args.output,
    )
    print(f"Output path       : {args.output}")
    print(f"Image dimensions  : {dims[0]}x{dims[1]} px")
    print(f"Frames included   : {count}")
    print(f"File size (bytes) : {args.output.stat().st_size}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
