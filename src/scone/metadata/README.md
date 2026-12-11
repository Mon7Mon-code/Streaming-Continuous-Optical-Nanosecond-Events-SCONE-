# F2 Camera metadata extraction

Reads the camera settings and per-frame times from a Phantom `.cine` file, using
cinereader 1.4.3. It only ever reads the file header and the time block. It never loads
frames and never modifies the file. Spec: `docs/FEATURES.md`, section F2.

## What it provides

`CineMetadataExtractor` in `extractor.py` implements the `MetadataExtractor` Protocol.

| Method | Returns | On failure |
|---|---|---|
| `extract(path)` | `CameraMetadata`. A field cinereader doesn't have is `None`; empty text is `None` too. | `MetadataExtractionError`, with cinereader's error in `detail` |
| `extract_frame_timing(path)` | `FrameTiming`: one frame number and one time from the trigger (µs) per saved frame. `None` if the file has no time block. | `MetadataExtractionError` ("The frame times could not be read from this file.") |

Conversions to know about:

- `trigger_time_utc` is a timezone-aware UTC `datetime`, decoded from the raw `TriggerTime`
  value. A zero or missing value gives `None`, never 1970.
- `camera_serial` and `software_version` are text (`"30359"`, `"806"`).
- `exposure_us` is in microseconds (cinereader already divides by 1000).
- `description` is always `None`, because cinereader 1.4.3 doesn't read it.
- All values are plain Python types (no numpy), so they go straight into JSON.

## For other features

- **ImportService** calls `extract`. If it fails, the preview gets a `METADATA_ERROR`
  issue. Then it calls `extract_frame_timing`. Any failure there is only a
  `TIMESTAMPS_UNAVAILABLE` warning and never blocks the import.
- **F4:** `FrameTiming` goes in the JSON sidecar only, never the database.
- **Testing without real files:** use `FakeMetadataExtractor` in
  `scone/fakes/fake_metadata.py`. It returns the 30359.cine values.
- `import cinereader` is done inside the methods, because it pulls in numba (slow to
  import), so app start-up isn't slowed down.

## cinereader 1.4.3 problems handled here

1. **`TriggerTime_displ` shows the wrong time.** It drops leading zeros from the
   microseconds, so 16:25:36.**058** is shown as `16:25:36.57993`. We decode the raw
   `TriggerTime` instead. Don't use `TriggerTime_displ` anywhere.
2. **Frame times can be off by whole minutes.** cinereader subtracts the
   seconds-within-the-minute of the trigger from those of each frame. If they fall in
   different minutes, the result is off by an exact multiple of 60 s.
   `_correct_minute_wrap` puts each frame back to the nearest whole minute, using where
   the frame should be (`frame_number / frame_rate`). This is correct as long as the
   camera clock and frame counter agree to within 30 s; on another_test30359.cine they
   agree to within about 9 ms. Without a frame rate, the times are left unchanged.
3. **No time block raises `UnboundLocalError`.** This is caught, and
   `extract_frame_timing` returns `None`.

## Known issues and open points

- **`docs/FEATURES.md` has the wrong trigger time for another_test30359.cine.** It says
  16:25:36.58; the correct time is 16:25:36.058 (see problem 1 above). The doc needs a
  one-line fix in a shared-docs PR.
- **Real-file checks used another_test30359.cine only.** The integration test lists
  trigger time and camera model only for 30359.cine, so for this file they were checked
  by hand. Re-run `tests/integration` with both files once 30359.cine is available.
- **The minute-boundary fix is tested with made-up values only.** Neither sample file
  crosses a minute boundary.
- **Still unknown:** what `TrigFrame` means, and per-frame exposures (cinereader reads
  and then discards them). F2 doesn't use either.

## Tests

- `tests/features/test_f2_metadata.py`: unit tests that replace cinereader's functions
  with stand-ins, so no real file is needed.
- `tests/integration/test_sample_cine.py`: real files, when `SCONE_SAMPLE_CINE` is set
  (see the main README).
