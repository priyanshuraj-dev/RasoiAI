import assert from "node:assert/strict";
import test from "node:test";
import {
  formatFileSize,
  formatVideoDuration,
  getMaxVideoSizeBytes,
  getMaxVideoSizeMb,
  validateVideoFile,
  VIDEO_INPUT_ACCEPT,
} from "./videoValidation.ts";

test("accepts valid MP4, MOV, and WebM video descriptors", () => {
  const mp4 = validateVideoFile({
    name: "dal-tadka.mp4",
    size: 12 * 1024 * 1024,
    type: "video/mp4",
  });
  assert.deepEqual(mp4, { valid: true, formatLabel: "MP4", mimeType: "video/mp4" });

  const mov = validateVideoFile({
    name: "gajar-halwa.MOV",
    size: 48 * 1024 * 1024,
    type: "video/quicktime",
  });
  assert.deepEqual(mov, { valid: true, formatLabel: "MOV", mimeType: "video/quicktime" });

  const movWithoutMime = validateVideoFile({
    name: "paneer-bhurji.mov",
    size: 8 * 1024 * 1024,
    type: "",
  });
  assert.deepEqual(movWithoutMime, {
    valid: true,
    formatLabel: "MOV",
    mimeType: "video/quicktime",
  });

  const webm = validateVideoFile({
    name: "chai.webm",
    size: 4 * 1024 * 1024,
    type: "video/webm",
  });
  assert.deepEqual(webm, { valid: true, formatLabel: "WebM", mimeType: "video/webm" });
});

test("rejects unsupported MIME types, unsupported extensions, and mismatched files", () => {
  const textFile = validateVideoFile({
    name: "recipe.txt",
    size: 1024,
    type: "text/plain",
  });
  assert.equal(textFile.valid, false);

  const aviFile = validateVideoFile({
    name: "kitchen.avi",
    size: 2 * 1024 * 1024,
    type: "video/x-msvideo",
  });
  assert.equal(aviFile.valid, false);

  const spoofedExtension = validateVideoFile({
    name: "notes.txt",
    size: 2048,
    type: "video/mp4",
  });
  assert.equal(spoofedExtension.valid, false);
});

test("rejects empty files and files exceeding 500 MB", () => {
  const emptyFile = validateVideoFile({
    name: "empty.mp4",
    size: 0,
    type: "video/mp4",
  });
  assert.equal(emptyFile.valid, false);

  const maxBytes = getMaxVideoSizeBytes();
  assert.equal(getMaxVideoSizeMb(), 500);
  assert.equal(maxBytes, 500 * 1024 * 1024);

  const exactLimit = validateVideoFile({
    name: "exact-500mb.mp4",
    size: maxBytes,
    type: "video/mp4",
  });
  assert.equal(exactLimit.valid, true);

  const oversized = validateVideoFile({
    name: "huge-feast.mp4",
    size: maxBytes + 1,
    type: "video/mp4",
  });
  assert.equal(oversized.valid, false);
  if (!oversized.valid) {
    assert.match(oversized.error, /500 MB/);
  }
});

test("formats file sizes and video durations cleanly", () => {
  assert.equal(formatFileSize(512), "512 B");
  assert.equal(formatFileSize(1536), "2 KB");
  assert.equal(formatFileSize(25 * 1024 * 1024), "25.0 MB");
  assert.equal(formatFileSize(1.5 * 1024 * 1024 * 1024), "1.50 GB");

  assert.equal(formatVideoDuration(0), "00:00");
  assert.equal(formatVideoDuration(65), "01:05");
  assert.equal(formatVideoDuration(3661), "1:01:01");
  assert.equal(formatVideoDuration(Number.NaN), "00:00");
});

test("exposes expected accept attribute for MP4, MOV, and WebM", () => {
  assert.equal(
    VIDEO_INPUT_ACCEPT,
    "video/mp4,video/quicktime,video/webm,.mp4,.mov,.webm"
  );
});
