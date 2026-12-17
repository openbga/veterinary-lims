"""A single data series, including gaps, drawn from the values in the adjacent table."""

from decimal import Decimal

WIDTH, HEIGHT, PAD = 600, 160, 24


def line_chart(months, values, *, percent):
    known = [share for share in values if share is not None]
    if not known:
        return None
    top = max(Decimal(10 if percent else 1), max(known))
    # One month is one point, in the middle.
    step = (WIDTH - 2 * PAD) / (len(months) - 1) if len(months) > 1 else 0
    segments, current, points = [], [], []
    for index, (month, share) in enumerate(zip(months, values, strict=True)):
        if share is None:  # a month with no denominator: a gap in the line
            if current:
                segments.append(current)
            current = []
            continue
        x = PAD + index * step if len(months) > 1 else WIDTH / 2
        y = HEIGHT - PAD - float(share / top) * (HEIGHT - 2 * PAD)
        point = {"x": round(x, 1), "y": round(y, 1), "share": share, "month": month}
        current.append(point)
        points.append(point)
    if current:
        segments.append(current)
    return {
        "width": WIDTH,
        "unit": "%" if percent else "",
        "height": HEIGHT,
        "baseline": HEIGHT - PAD,
        "right": WIDTH - PAD,
        "top": top,
        "pad": PAD,
        "lines": [" ".join(f"{p['x']},{p['y']}" for p in segment) for segment in segments],
        "points": points,
    }
