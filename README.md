# CRAFTS TOD Manual Mask

中文完整操作说明见 [软件操作指南](docs/USER_GUIDE_CN.md)。
定标批次的一键入口见 [启动说明](rfi_calibration_launcher/README.md)。

This tool groups calibrated CRAFTS `*_T.fits` files by scan name and four-digit
file serial, requires M01--M19, and shows two polarization waterfalls. Each
beam's science-RFI masks (OneChannel-v2 OR science-eligible SAT1380) are applied
before the 19-beam mean. The FITS files are never modified.
The third panel shows the two polarization spectra after masking, calculated by
averaging the remaining valid records at every frequency.

The expected filename pattern is:

```text
<scan>_arcdrift-M<beam>_<window>_<serial>_T.fits
```

For example, the M01, M05, and M09 files below are one list entry:

```text
Dec+2654_22_09_arcdrift-M01_W_0007_T.fits
...
Dec+2654_22_09_arcdrift-M19_W_0007_T.fits
```

## Run

Activate a Python environment with NumPy, Astropy, Pillow and Tornado.
To try the Web editor locally with synthetic observations, run:

```bash
python create_cell_demo.py --review demo
python crafts_tod_native_web.py 0001 --input-dir demo/data --mask-dir demo/masks_demo \
  --one-channel-dir demo/one_channel_rfi_v2_products \
  --sat1380-dir demo/satellite_rfi_1380_products --require-all-auto-masks
```

Open `http://127.0.0.1:8992/`. For server data, pass the server's input and
output directories to the same command and forward the port with SSH.
The campaign launcher uses a local scan manifest. Set `CRAFTS_AUTO_ROOT`
and `CRAFTS_OUTPUT_ROOT` for the automatic products and manual output.
Direct Web launches also accept `CRAFTS_INPUT_DIR` and `CRAFTS_MASK_DIR`.

The optional remote helper scripts read `CRAFTS_SSH_HOST`, `CRAFTS_REMOTE_APP`,
`CRAFTS_INPUT_DIR` and `CRAFTS_MASK_DIR`. The two Web helpers also require
`CRAFTS_RUNTIME_DIR`. Set `CRAFTS_REMOTE_PYTHON` to override `python3`.
The Matplotlib interface requires Matplotlib and can be started on the server:

```bash
MPLBACKEND=TkAgg python crafts_tod_visual_mask.py 1 \
  --input-dir /path/to/calibrated/fits --mask-dir /path/to/manual/masks
```

Print the grouped list:

```bash
python crafts_tod_visual_mask.py --list
```

Open an entry using only its one-based list number:

```bash
python crafts_tod_visual_mask.py 1
```

Custom automatic-mask directories can be supplied explicitly:

```bash
python crafts_tod_visual_mask.py 2 --input-dir /path/to/stripe \
  --one-channel-dir /path/to/one_channel_rfi_v2_products \
  --sat1380-dir /path/to/satellite_rfi_1380_products \
  --require-all-auto-masks
```

## Controls

### Native Web editor

- Press `W` and select a waterfall region. The bottom plot averages its records
  and the side plots average its channels. Drag either profile to flag only
  the overlap with that selection. Press Esc to restore full-range marking.
- Use `E` to move a mask, `G` to pan and `D` to drag over whole regions to remove.
  In Single view, moving or removing a shared region affects only that beam.
- Use `P` for both polarizations, `M` for manual overlays and `[` / `]` for files.
  Existing shortcuts take priority over new defaults.

See the [Chinese user guide](docs/USER_GUIDE_CN.md) for the full workflow.

### Desktop controls

- `Freq` or `f`: drag a frequency interval that applies to all records.
- `Time` or `t`: drag a record interval that applies to all frequencies.
- `Box` or `b`: drag a local time-frequency rectangle.
- `Delete` or `d`: remove mask items intersecting the dragged rectangle.
- `both pols`: apply the next edit to both polarizations; off by default.
- `apply auto RFI`: switch the displayed mean between raw 19-beam mean and the
  mean formed after per-beam OneChannel/SAT1380 exclusion.
- `show auto RFI`: show/hide the automatic RFI overlay. Its color represents
  how many of the 19 beams are flagged at each time-frequency-polarization cell.
- `Undo` or `u`: undo the last edit in the current entry.
- `Revert`: reload the last saved JSON mask.
- `Save` or `s`: save the JSON sidecar and mark the list entry `done`.
- `Prev`/`Next` or `p`/`n`: move between list entries after saving/reverting.
- `Pan` or `g`: enable left-drag frequency panning.
- Mouse wheel: zoom around the cursor.
- `Shift` + mouse wheel over a waterfall: zoom the record axis around the cursor;
  both polarization waterfalls remain synchronized.
- `vertical wheel` or `v`: reliable vertical-wheel mode for GUI backends that do
  not report the Shift modifier; while enabled, an ordinary wheel zooms records.
- `,`/`.`: move by half of the visible frequency window.
- `[`/`]`: move by 8 MHz.
- `0`: restore the full frequency range.
- `Contrast` or `c`: cycle through four robust display stretches.
- Right-drag: adjust both polarization color scales together. Horizontal motion
  shifts the color center; vertical motion changes the displayed dynamic range.
- `q`: close the window.

Red overlays are manual masks; the yellow/orange overlay is automatic RFI.
Seeded-RFI products are deliberately excluded because their pipeline role is
`FIT_ONLY`, not a science RFI mask. Edits in one panel affect only that
polarization unless `both pols` is checked.

## Output And Reuse

Save writes one authoritative, compact JSON edit record plus 19 compressed,
beam-specific NPZ products. Each NPZ contains only the dense manual mask
(`0=retain`, `1=manual RFI science-bad`), exact frequency/MJD axes, input beam,
nfile, review state, and JSON checksum. It deliberately does not copy or combine
OneChannel/SAT1380; downstream modules combine those independent products when
needed. A reviewed clean nfile still writes all-zero products with
`reviewed_clean=True`, which distinguishes it from a missing/unreviewed mask.

For compatibility, the Web editor expands shared regions with beam exceptions
into the applicable per-beam JSON layers. Keep matching `*.review` files with
the JSON to retain editable exceptions and quality grades. A legacy editor
can read the masks, but rewriting the JSON invalidates its review metadata.

The mask can be expanded or applied in later processing without loading the GUI:

```python
from crafts_tod_mask import apply_mask, load_mask_document

document = load_mask_document(mask_json_path, group)
masked_tod = apply_mask(tod_time_frequency_pol, frequency_mhz, document)
```

Use `build_mask(...)` for a Boolean mask. Pass `beam="M01"` (or the desired
beam) to include private layers and shared regions applicable to that beam.

## Validation

Check that all beams in every group have matching time/frequency axes:

```bash
python crafts_tod_visual_mask.py --validate
```

Run the small mask-model tests:

```bash
python -m pytest -q test_crafts_tod_mask.py test_crafts_tod_native_web.py
python -m unittest test_native_cells test_native_navigation test_native_review
node --test test_web_zoom_ui.cjs
```

## Update Log

### 2026-12-18 — Web mask review

- Inspect linked spectra and time profiles and limit profile edits to the selection.
- Move regions, exclude individual beams and preview manually filtered means.
- Preserve legacy masks, grade beams and guard saves against conflicting writes.
- Add direct file navigation, optional timers and shortcut migration.

### 2026-11-21 — Short beam tails

- Accept a shorter beam when its observed timestamps match the start of the reference MJD grid. Reject interior gaps.
- Average each record over the available, unmasked beams. Show missing single-beam rows as NaN and restrict time and box edits to observed records.
- Export each beam's manual mask, counts and MJD array at its native length.
- Report short beams in the Web UI and support short-tail preflight checks in the campaign launcher.

Adapted from [upstream short-tail support](https://github.com/Yunfan-Zhou/CRAFTS_rfi_mask_manual/commit/d0a30b8eebdc1aa40c86d7be4025e020b30a9d32).

### 2026-11-13 — Native-grid annotation and full-band profiles

- Snap waterfall selections and automatic overlays to native channel and record boundaries.
- Inspect cell temperatures and mark frequency ranges directly from the spectrum.
- Show per-record band means and valid channel counts for each polarization. Drag a profile to mask full-band time ranges.
- Link record and frequency guides across plots and resize both profiles with one divider.
- Group plot scales, marking tools, layout and shortcuts into four settings tabs. Remember themes and temperature ranges.
- Recognize validated manual-mask imports and block launches while an import is incomplete.
- Read deployment paths from local configuration and include a reproducible synthetic demo.

### 2026-10-27 — Mask controls and session safety

- Configurable shortcuts and unified automatic-mask controls.
- Guard unsaved navigation and restart idle RFI sessions safely.
- Add the campaign launcher with a local configuration template.

### 2026-09-16 — Web viewport navigation and beam comparison

- Pointer-anchored zoom on the waterfalls and spectrum: `Option/Alt + wheel`
  zooms frequency, `Shift + wheel` zooms the record axis. `Option/Alt +
  left-drag`, `Shift + left-drag`, or both modifiers together enlarge a
  dragged range; the same tools work without modifiers via
  `显示设置 → 频率放大 / 时间放大`. Zoom gestures only change the viewing
  range and never edit the mask.
- `返回视图` returns to the previous viewing range and `重置视图 0` restores
  the full frequency and record range; both are view-only and do not undo
  manual edits.
- While navigating, the page previews the cached image locally and merges
  consecutive requests into the latest viewport. Marking and deleting wait
  for the final `清晰视图` image, preventing edits against a stale view.
- In Single-beam mode the spectrum draws the current beam as a solid line and
  keeps the 19-beam Mean as a dashed reference at 48% opacity. The reference
  remains `global_manual_only`: per-beam manual regions are not merged into
  it, and the automatic-RFI switch applies to both curves. Spectrum drawing
  preserves the per-pixel extrema and NaN gaps.
- Adjustable layout: `显示设置 → 频谱高度` sets the spectrum share (default
  24%, range 18%–40%; the two waterfalls stay equal in height). The
  status/log sidebar can be resized via its divider or collapsed from the
  top bar; these preferences persist in the browser.
- The automatic-RFI overlay pooling now reduces records before channels,
  cutting single-view render time by about 23%–35% on CRAFTS-sized inputs.
