# Config

What the pipeline config accepts and what the live stream path does with it.

## Contents

- [ConfigFieldHasALiveReader](#ConfigFieldHasALiveReader) (should) — Accept a config field only while the live stream path reads it; remove or reject a field whose reader is gone

## ConfigFieldHasALiveReader — Accept a config field only while the live stream path reads it; remove or reject a field whose reader is gone (should)  {#ConfigFieldHasALiveReader}

**Applies to:** fields of `PipelineConfig` and its nested models in `src/webcam_upscale/models.py`, and the UI controls in `static/` that fill them.

### Why

A field that validates and has a control, with no reader behind it, tells the user a setting works when it does nothing; a companion field it requires can then reject the whole config. The project has one execution path (the live stream), so "some path reads it" means `streaming.py` or what it calls. Removing a path (the batch mode, 2026-06-07) is the moment fields lose their reader.

### Examples

**Correct** — `StreamConfig.target_fps` in `src/webcam_upscale/models.py`: read by `_processing_loop` in `src/webcam_upscale/streaming.py` as the processing rate cap.

**Incorrect** — `PipelineStageFlags.ai_correction` and `AICorrectionConfig` in `src/webcam_upscale/models.py`: accepted, validated (a model path is required) and shown as a checkbox, while `_processing_loop` ends after stage [7] and `ai_correct_image` has no caller.

**Provenance:** `.dev_flow/tasks/task_20261224_140702_audit-code.md` — audit plan items CF-28 and CF-32
