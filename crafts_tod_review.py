"""Region editing and guarded publication for the native web reviewer."""
import copy
import fcntl
import hashlib
import os
from pathlib import Path
import tempfile

import numpy as np

from crafts_tod_mask import (
    REGION_FIELDS, SharedRegion, beam_mask_path, extension_path, load_mask_document,
    mask_path, normalize_document, save_mask_document,
)


def disk_signature(folder, group):
    path = mask_path(folder, group)
    products = []
    for item in group.files:
        p = beam_mask_path(folder, item)
        if p.exists():
            st = p.stat()
            products.append((p.name, st.st_ino, st.st_size, st.st_mtime_ns))
    if not path.exists():
        if products:
            raise ValueError("已有逐 beam NPZ，但找不到人工 JSON，已禁止覆盖。")
        return None
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    extra = extension_path(path, digest)
    return digest, hashlib.sha256(extra.read_bytes()).hexdigest() if extra.exists() else None, products


def read_review(folder, group):
    before = disk_signature(folder, group)
    document = load_mask_document(mask_path(folder, group), group)
    if before != disk_signature(folder, group):
        raise ValueError("读取时磁盘标注发生变化，请重试。")
    return document, before


def publish(folder, group, document, expected, export):
    """Stage all products, check again under lock, publish the JSON last."""
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    target = mask_path(folder, group)

    def verify():
        if disk_signature(folder, group) != expected:
            raise ValueError("磁盘标注已变化，未覆盖。请先核对并重新载入。")

    verify()
    with tempfile.TemporaryDirectory(dir=folder, prefix=".stage-") as tmp:
        stage = Path(tmp)
        draft = stage / target.name
        save_mask_document(draft, document)
        products = export(stage, draft)
        if len(products) != len(group.files):
            raise ValueError("逐 beam 产品不完整，未写入。")
        extras = list(stage.glob("*.review"))
        with (folder / ".review.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            verify()
            installed = []
            try:
                for source in [*extras, *products, draft]:
                    dest = folder / source.relative_to(stage)
                    dest.parent.mkdir(exist_ok=True)
                    backup = None
                    if dest.exists():
                        backup = stage / ("old-" + dest.name)
                        os.link(dest, backup)
                    source.replace(dest)
                    installed.append((dest, backup))
                signature = disk_signature(folder, group)
            except Exception:
                for dest, backup in reversed(installed):
                    if backup is None:
                        dest.unlink()
                    else:
                        backup.replace(dest)
                raise
    return [folder / p.name for p in products], signature


def shift_geometry(kind, geometry, freq, records, dx, dy):
    result = copy.deepcopy(geometry)
    if dx:
        if kind == "time_ranges_records":
            raise ValueError("时间区域只能上下移动")
        span = result if isinstance(result, list) else result["frequency_mhz"]
        lo = int(np.searchsorted(freq, span[0]))
        hi = int(np.searchsorted(freq, span[1], side="right")) - 1
        if hi < lo or lo + dx < 0 or hi + dx >= len(freq):
            raise ValueError("超出频率范围或区域内没有 channel")
        span[:] = [float(freq[lo + dx]), float(freq[hi + dx])]
    if kind != "frequency_ranges_mhz":
        span = result if isinstance(result, list) else result["records"]
        span[1] = min(span[1], records)
        if span[0] >= span[1] or span[0] + dy < 0 or span[1] + dy > records:
            raise ValueError("超出有效 Record 范围")
        span[:] = [v + dy for v in span]
    elif dy:
        raise ValueError("频率区域只能左右移动")
    return result


def _visible_regions(doc, beam):
    """Yield stable identities in the same order as the canvas picker."""
    layers = doc.beam_polarizations.get(beam) if beam else None
    if layers:
        for pol, layer in enumerate(layers):
            for kind in REGION_FIELDS:
                for index, geom in enumerate(getattr(layer, kind)):
                    yield beam, pol, kind, index, geom
    for index, region in enumerate(doc.shared_regions):
        if beam not in region.excluded_beams:
            yield "shared", region.pol, region.kind, index, region.geometry
    for pol, layer in enumerate(doc.polarizations):
        for kind in REGION_FIELDS:
            for index, geom in enumerate(getattr(layer, kind)):
                yield "global", pol, kind, index, geom


def _remove_regions(doc, beam, hits):
    # Reverse traversal keeps indices valid even when both polarizations share
    # the same list. Never subtract another beam's independent contribution.
    for scope, pol, kind, index, geom in reversed(hits):
        if scope == "shared":
            region = doc.shared_regions[index]
            if beam:
                region.excluded_beams.append(beam)
            if not beam or set(region.excluded_beams) == set(doc.beam_files):
                doc.shared_regions.pop(index)
        elif scope == "global":
            getattr(doc.polarizations[pol], kind).pop(index)
            if beam:
                doc.shared_regions.append(SharedRegion(pol, kind, geom, [beam]))
        else:
            getattr(doc.beam_polarizations[beam][pol], kind).pop(index)


def _bounds(kind, geom, freq):
    span = geom if kind == "frequency_ranges_mhz" else None
    rows = geom if kind == "time_ranges_records" else None
    if kind == "boxes":
        span, rows = geom["frequency_mhz"], geom["records"]
    channels = (int(freq.searchsorted(span[0])), int(freq.searchsorted(span[1], "right"))) if span else None
    return channels, tuple(rows) if rows else None


def delete_intersections(doc, beam, pols, frequency, lo, hi, start, stop):
    """D removes each whole region intersecting the selection on the native grid."""
    first, end = frequency.searchsorted(lo), frequency.searchsorted(hi, "right")
    hits = []
    for item in _visible_regions(doc, beam):
        scope, pol, kind, _, geom = item
        if pol not in pols:
            continue
        channels, rows = _bounds(kind, geom, frequency)
        if channels and max(first, channels[0]) >= min(end, channels[1]):
            continue
        if rows and max(start, rows[0]) >= min(stop, rows[1]):
            continue
        hits.append(item)
    _remove_regions(doc, beam, hits)
    return len(hits)


def edit_region(doc, request, freq, records, beam):
    """The caller owns a draft and checks its revision before using indices."""
    pol, kind, scope, index = (request[k] for k in ("pol", "kind", "scope", "index"))
    if pol not in (0, 1) or kind not in REGION_FIELDS or type(index) is not int or index < 0:
        raise ValueError("无效区域")
    if scope == "shared":
        items = doc.shared_regions
        region = items[index]
        if (region.kind, region.pol) != (kind, pol) or beam in region.excluded_beams:
            raise ValueError("公共区域已变化")
        geom = region.geometry
    else:
        if scope != "global" and (not beam or scope != beam):
            raise ValueError("beam 已变化")
        layers = doc.polarizations if scope == "global" else doc.beam_polarizations[beam]
        items = getattr(layers[pol], kind)
        geom = items[index]
    if geom != request["geometry"]:
        raise ValueError("选区已变化")
    move = request["operation"] == "move"
    if move:
        dx, dy = request["dx"], request["dy"]
        if (type(dx) is not int or type(dy) is not int or not (dx or dy)
                or abs(dx) >= len(freq) or abs(dy) >= records):
            raise ValueError("移动距离必须是有效的整格偏移")
        new = shift_geometry(kind, geom, freq, records, dx, dy)
    elif request["operation"] != "delete":
        raise ValueError("无效操作")
    selected = (scope, pol, kind, index, geom)
    if not move:
        _remove_regions(doc, beam, [selected])
    elif beam and scope in ("global", "shared"):
        _remove_regions(doc, beam, [selected])
        getattr(doc.beam_polarizations[beam][pol], kind).append(new)
        scope = beam
    elif scope == "shared":
        region.geometry = new
    else:
        items[index] = new
    normalize_document(doc)
    if move:
        return {"scope": scope, "pol": pol, "kind": kind, "geometry": new}
