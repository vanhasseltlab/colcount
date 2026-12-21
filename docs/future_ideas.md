# Future ideas: for future implementation

> Status: **not planned, not scheduled, not part of any current release.** Ideas collected from discussions (21 Dec 2026) for a later version. Each has a note on what the current code should do now so the idea stays cheap later; those notes are suggestions, to be checked against the implementation.

## 1. Image first, count later; re-count a whole experiment
Image a batch now, review/count later; or re-run an experiment folder with other parameters or an ML model and compare counts side by side.
- Now: TIFF + JSON is the source of truth; `analyze()` is camera-independent; `counts` table holds several results per image keyed by algorithm version and parameter set.
- Later: batch job "re-count experiment", comparison view/export per method.

## 2. Image post-processing to improve countability
Rolling-ball background, CLAHE, mild deconvolution, fusing backlight + darkfield of the same plate, masking bubbles and condensation.
- Now: pipeline has a named preprocessing stage with a parameter set, shown live in the preview screen.
- Later: plugin steps, per-profile.

## 3. Analysis and review on another computer (web interface)
Main PC with the camera runs a server over the data root; users review and re-count from a browser on their own machine.
- Now: nothing below `ui` imports Qt; data access goes through one `Store` API.
- Later: FastAPI server, browser overlay editor, tiled/downscaled image delivery, multi-user review.

## 4. Smaller image storage format
Lossless TIFF + deflate (~8 to 12 MB per frame) is the archive format. Candidates: zstd-compressed TIFF, JPEG XL lossless (~6 to 9 MB) or near-lossless (~2 to 3 MB); 8-bit JPEG previews for browsing and the web UI. PNG gives no gain over TIFF.
- Now: writer/reader behind one interface; sidecar records the codec.
- Later: benchmark codecs on real plates, add previews.
