"""Post-processing for detected manga panels: cleaning, bubble padding, and reading order."""

from __future__ import annotations

from collections.abc import Sequence

BoxXYXY = tuple[float, float, float, float]
NormalizedXYWH = list[float]

_MIN_PANEL_AREA_RATIO = 0.015
_DUPLICATE_IOU_THRESHOLD = 0.75
_CONTAINMENT_THRESHOLD = 0.90
_BUBBLE_NEAR_MARGIN = 0.018
_BUBBLE_MAX_EXPAND = 0.12
_SPREAD_ASPECT_THRESHOLD = 1.15


def _clamp(value: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, value))


def _area(box: BoxXYXY) -> float:
    return max(0.0, box[2] - box[0]) * max(0.0, box[3] - box[1])


def _intersection_area(a: BoxXYXY, b: BoxXYXY) -> float:
    x1 = max(a[0], b[0])
    y1 = max(a[1], b[1])
    x2 = min(a[2], b[2])
    y2 = min(a[3], b[3])
    return max(0.0, x2 - x1) * max(0.0, y2 - y1)


def _iou(a: BoxXYXY, b: BoxXYXY) -> float:
    inter = _intersection_area(a, b)
    if inter <= 0:
        return 0.0
    union = _area(a) + _area(b) - inter
    return inter / union if union > 0 else 0.0


def _sanitize_boxes(
    boxes: Sequence[Sequence[float]], width: int, height: int
) -> list[BoxXYXY]:
    cleaned: list[BoxXYXY] = []
    for raw in boxes:
        if len(raw) < 4:
            continue
        x1 = _clamp(float(raw[0]), 0.0, float(width))
        y1 = _clamp(float(raw[1]), 0.0, float(height))
        x2 = _clamp(float(raw[2]), 0.0, float(width))
        y2 = _clamp(float(raw[3]), 0.0, float(height))
        if x2 - x1 >= 4.0 and y2 - y1 >= 4.0:
            cleaned.append((x1, y1, x2, y2))
    return cleaned


def filter_and_dedupe_panels(
    panels: list[BoxXYXY], width: int, height: int
) -> list[BoxXYXY]:
    """Drop tiny noise detections and near-duplicate overlapping panels."""
    page_area = float(width * height)
    if page_area <= 0:
        return []

    kept = [p for p in panels if _area(p) / page_area >= _MIN_PANEL_AREA_RATIO]
    # Keep larger panels when deduplicating near-identical overlapping predictions.
    order = sorted(range(len(kept)), key=lambda i: _area(kept[i]), reverse=True)
    selected_indices: list[int] = []
    for idx in order:
        cand = kept[idx]
        cand_area = _area(cand)
        is_dup = False
        for prev_idx in selected_indices:
            prev = kept[prev_idx]
            if _iou(cand, prev) >= _DUPLICATE_IOU_THRESHOLD:
                is_dup = True
                break
            # Almost completely contained duplicate (not a genuine smaller inset panel)
            inter = _intersection_area(cand, prev)
            if cand_area > 0 and (inter / cand_area) >= _CONTAINMENT_THRESHOLD:
                if cand_area / _area(prev) >= 0.72:
                    is_dup = True
                    break
        if not is_dup:
            selected_indices.append(idx)

    # Restore original relative order among kept boxes (preserves model order when desired).
    selected_indices.sort()
    return [kept[i] for i in selected_indices]


def expand_panels_for_speech_bubbles(
    panels: list[BoxXYXY],
    texts: list[BoxXYXY],
    width: int,
    height: int,
) -> list[BoxXYXY]:
    """Gently pad a panel box when an associated speech bubble spills over its border."""
    if not panels or not texts:
        return list(panels)

    margin_x = width * _BUBBLE_NEAR_MARGIN
    margin_y = height * _BUBBLE_NEAR_MARGIN
    max_dx = width * _BUBBLE_MAX_EXPAND
    max_dy = height * _BUBBLE_MAX_EXPAND

    expanded = [list(p) for p in panels]
    for bubble in texts:
        b_area = _area(bubble)
        if b_area <= 0:
            continue
        best_idx = -1
        best_score = 0.0
        for idx, p in enumerate(panels):
            padded = (p[0] - margin_x, p[1] - margin_y, p[2] + margin_x, p[3] + margin_y)
            inter = _intersection_area(bubble, padded)
            overlap_ratio = inter / b_area
            if overlap_ratio > best_score and overlap_ratio >= 0.25:
                best_score = overlap_ratio
                best_idx = idx
        if best_idx < 0:
            continue

        orig = panels[best_idx]
        cur = expanded[best_idx]
        # Only expand up to max_dx/max_dy beyond the panel's original edge so a stray
        # gutter narration or huge SFX doesn't swallow neighboring panels.
        new_x1 = max(0.0, orig[0] - max_dx, min(cur[0], bubble[0] - 4.0))
        new_y1 = max(0.0, orig[1] - max_dy, min(cur[1], bubble[1] - 4.0))
        new_x2 = min(float(width), orig[2] + max_dx, max(cur[2], bubble[2] + 4.0))
        new_y2 = min(float(height), orig[3] + max_dy, max(cur[3], bubble[3] + 4.0))
        cur[0], cur[1], cur[2], cur[3] = new_x1, new_y1, new_x2, new_y2

    return [(b[0], b[1], b[2], b[3]) for b in expanded]


def _find_cuts(
    indices: list[int],
    boxes: list[BoxXYXY],
    *,
    axis: int,
    overlap_tolerance: float,
) -> list[list[int]]:
    """Partition ``indices`` along ``axis`` (0=X, 1=Y) wherever boxes separate cleanly."""
    if len(indices) <= 1:
        return [indices]

    lo_idx = 0 if axis == 0 else 1
    hi_idx = 2 if axis == 0 else 3
    ordered = sorted(indices, key=lambda i: (boxes[i][lo_idx], boxes[i][hi_idx]))

    groups: list[list[int]] = []
    cur_group = [ordered[0]]
    cur_max = boxes[ordered[0]][hi_idx]
    for idx in ordered[1:]:
        b_lo = boxes[idx][lo_idx]
        b_hi = boxes[idx][hi_idx]
        if b_lo >= cur_max - overlap_tolerance:
            groups.append(cur_group)
            cur_group = [idx]
            cur_max = b_hi
        else:
            cur_group.append(idx)
            if b_hi > cur_max:
                cur_max = b_hi
    groups.append(cur_group)
    return groups


def _xy_cut_order(
    indices: list[int],
    boxes: list[BoxXYXY],
    *,
    rtl: bool,
    width: int,
    height: int,
) -> list[int]:
    """Recursive XY-cut reading order for manga (top->bottom, right->left when ``rtl``)."""
    if len(indices) <= 1:
        return list(indices)

    # Try progressively more permissive overlap tolerances: clean gutter -> slight bleed.
    for tol_frac in (0.0, 0.015, 0.04, 0.08):
        y_groups = _find_cuts(indices, boxes, axis=1, overlap_tolerance=height * tol_frac)
        if len(y_groups) > 1:
            result: list[int] = []
            for group in y_groups:
                result.extend(_xy_cut_order(group, boxes, rtl=rtl, width=width, height=height))
            return result

        x_groups = _find_cuts(indices, boxes, axis=0, overlap_tolerance=width * tol_frac)
        if len(x_groups) > 1:
            if rtl:
                x_groups.reverse()
            result = []
            for group in x_groups:
                result.extend(_xy_cut_order(group, boxes, rtl=rtl, width=width, height=height))
            return result

    # Fallback when panels heavily overlap (e.g. inset dialogue over a splash):
    # group into approximate horizontal bands by center-Y, then sort right-to-left (or LTR).
    band = max(height * 0.14, 1.0)
    return sorted(
        indices,
        key=lambda i: (
            round(((boxes[i][1] + boxes[i][3]) * 0.5) / band),
            -((boxes[i][0] + boxes[i][2]) * 0.5) if rtl else ((boxes[i][0] + boxes[i][2]) * 0.5),
            boxes[i][1],
        ),
    )


def sort_panels_reading_order(
    panels: list[BoxXYXY],
    width: int,
    height: int,
    *,
    direction: str = "rtl",
) -> list[BoxXYXY]:
    """Order panels in natural manga/comic reading order, handling double-page spreads."""
    if len(panels) <= 1:
        return list(panels)

    rtl = direction != "ltr"
    is_spread = width > height * _SPREAD_ASPECT_THRESHOLD
    if is_spread:
        mid = width * 0.5
        margin = width * 0.04
        left_idx: list[int] = []
        right_idx: list[int] = []
        cross_idx: list[int] = []
        for idx, box in enumerate(panels):
            if box[2] <= mid + margin:
                left_idx.append(idx)
            elif box[0] >= mid - margin:
                right_idx.append(idx)
            else:
                cross_idx.append(idx)

        # Only split by spread half if both halves have panels and there are no wide
        # cross-gutter panels breaking the clean two-page boundary.
        if left_idx and right_idx and not cross_idx:
            first_half = right_idx if rtl else left_idx
            second_half = left_idx if rtl else right_idx
            ordered_idx = _xy_cut_order(
                first_half, panels, rtl=rtl, width=width, height=height
            ) + _xy_cut_order(second_half, panels, rtl=rtl, width=width, height=height)
            return [panels[i] for i in ordered_idx]

    ordered = _xy_cut_order(list(range(len(panels))), panels, rtl=rtl, width=width, height=height)
    return [panels[i] for i in ordered]


def process_page_detections(
    raw_panels: Sequence[Sequence[float]],
    raw_texts: Sequence[Sequence[float]],
    width: int,
    height: int,
    *,
    direction: str = "rtl",
    sort_mode: str = "xycut",
) -> list[NormalizedXYWH]:
    """Clean, bubble-pad, order, and normalize panel boxes to ``[x, y, w, h]`` in ``0..1``."""
    if width <= 0 or height <= 0:
        return [[0.0, 0.0, 1.0, 1.0]]

    panels = _sanitize_boxes(raw_panels, width, height)
    texts = _sanitize_boxes(raw_texts, width, height)
    panels = filter_and_dedupe_panels(panels, width, height)

    if not panels:
        if width > height * _SPREAD_ASPECT_THRESHOLD:
            if direction == "ltr":
                return [[0.0, 0.0, 0.5, 1.0], [0.5, 0.0, 0.5, 1.0]]
            return [[0.5, 0.0, 0.5, 1.0], [0.0, 0.0, 0.5, 1.0]]
        return [[0.0, 0.0, 1.0, 1.0]]

    panels = expand_panels_for_speech_bubbles(panels, texts, width, height)

    if sort_mode == "xycut":
        panels = sort_panels_reading_order(panels, width, height, direction=direction)

    normalized: list[NormalizedXYWH] = []
    inv_w = 1.0 / width
    inv_h = 1.0 / height
    for x1, y1, x2, y2 in panels:
        nx = round(_clamp(x1 * inv_w, 0.0, 1.0), 4)
        ny = round(_clamp(y1 * inv_h, 0.0, 1.0), 4)
        nw = round(_clamp((x2 - x1) * inv_w, 0.0001, 1.0 - nx), 4)
        nh = round(_clamp((y2 - y1) * inv_h, 0.0001, 1.0 - ny), 4)
        normalized.append([nx, ny, nw, nh])
    return normalized
