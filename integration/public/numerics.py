import numpy as np


def first(mask):
    if not mask.any():
        return None
    y, x, c = np.unravel_index(mask.argmax(), mask.shape)
    return [int(x), int(y), int(c)]


def delta_stats(delta):
    peak = float(delta.max(initial=0))
    return dict(max_abs=peak, max_at_xyc=first(delta == peak) if peak else None)


def cpu_half(a):
    return a.astype("<f2").astype("<f4")


def half_oracle(a, b, atol=0, rtol=0):
    # HWC order breaks ties by row, column, then channel for all physical layouts.
    rounded = cpu_half(a)
    threshold = atol + rtol * np.abs(a.astype("f8"))
    source = np.abs(a.astype("f8") - b.astype("f8"))
    delta = np.abs(rounded.astype("f8") - b.astype("f8"))
    different = delta > threshold
    return dict(
        status="RESIDUAL" if different.any() else "WITHIN_TOLERANCE" if delta.any() else "EXACT",
        reason=None,
        informative=bool(source.any() and (rounded != a).any()),
        total_elements=a.size,
        original_different_elements=int((source > threshold).sum()),
        converted_elements=int((rounded != a).sum()),
        unequal_elements=int((delta != 0).sum()),
        different_elements=int(different.sum()),
        first_unequal_at_xyc=first(delta != 0),
        first_at_xyc=first(different),
        **delta_stats(delta),
    )


def constant(colors):
    if len(colors) and np.all(colors == colors[0]):
        return colors[0].tolist()
    return None


def padding_oracle(a, b, pads):
    h, w = a.shape[:2]
    left, t, r, bt = pads
    y, x = np.indices((h, w))
    band = (t <= y) & (y < h - bt)
    regions = dict(
        content=band & (left <= x) & (x < w - r),
        top=y < t,
        bottom=y >= h - bt,
        left=band & (x < left),
        right=band & (x >= w - r),
    )
    assert np.all(np.stack(list(regions.values())).sum(axis=0) == 1)
    delta = np.abs(a.astype("f8") - b.astype("f8"))
    results = {}
    for key, mask in regions.items():
        err = delta * mask[:, :, None]
        data = dict(
            area_pixels=int(mask.sum()),
            different_pixels=int(err.any(axis=2).sum()),
            different_elements=int((err != 0).sum()),
            first_at_xyc=first(err != 0),
            **delta_stats(err),
        )
        if key != "content":
            data.update(ref_fill_bgr=constant(a[mask]), cand_fill_bgr=constant(b[mask]))
        results[key] = data
    border = ~regions["content"]
    return results, constant(a[border]), constant(b[border])
