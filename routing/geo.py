"""Vectorised geometry helpers (numpy only). Coordinates are (lat, lng) in degrees."""
import numpy as np

EARTH_RADIUS_MILES = 3958.7613


def haversine_miles(lat1, lng1, lat2, lng2):
    """Great-circle distance in miles; accepts scalars or numpy arrays (broadcasting)."""
    lat1, lng1, lat2, lng2 = map(np.radians, (lat1, lng1, lat2, lng2))
    a = np.sin((lat2 - lat1) / 2) ** 2 + np.cos(lat1) * np.cos(lat2) * np.sin((lng2 - lng1) / 2) ** 2
    return 2 * EARTH_RADIUS_MILES * np.arcsin(np.sqrt(np.clip(a, 0.0, 1.0)))


def resample(coords: np.ndarray, step_miles: float = 0.5) -> tuple[np.ndarray, np.ndarray]:
    """Points every `step_miles` along a polyline (plus its last vertex).

    Returns (points Nx2, cumulative_miles N). OSRM geometries are very uneven: dense in
    cities, a vertex every few miles on straight interstates. Uniform spacing bounds the
    error of "nearest route point" to step/2 and keeps the point count proportional to
    the route length (~2 points per mile).
    """
    coords = np.asarray(coords, dtype=float)
    if len(coords) < 2:
        return coords, np.zeros(len(coords))
    seg = haversine_miles(coords[:-1, 0], coords[:-1, 1], coords[1:, 0], coords[1:, 1])
    cum = np.concatenate(([0.0], np.cumsum(seg)))
    targets = np.append(np.arange(0.0, cum[-1], step_miles), cum[-1])
    lat = np.interp(targets, cum, coords[:, 0])
    lng = np.interp(targets, cum, coords[:, 1])
    return np.column_stack((lat, lng)), targets


def project_onto_route(
    route_pts: np.ndarray, route_cum: np.ndarray, pt_lat, pt_lng, max_offset_miles: float
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """For each point, find the nearest route point within `max_offset_miles`.

    Spatial hash instead of all-pairs distances: route points are bucketed into grid
    cells at least `max_offset_miles` wide, so a station's nearest route point within the
    corridor can only be in its own cell or the 8 around it. Cells are found with
    `searchsorted` on the sorted cell keys, and only those (station, route point) pairs
    get a haversine distance: a few hundred thousand pairs for a cross-country trip.

    Returns (mask_within, mile_marker, offset_miles) arrays aligned with the input points.
    """
    pt_lat = np.asarray(pt_lat, dtype=float)
    pt_lng = np.asarray(pt_lng, dtype=float)
    n = len(pt_lat)
    within = np.zeros(n, dtype=bool)
    mile = np.full(n, np.nan)
    offset = np.full(n, np.nan)
    if n == 0 or len(route_pts) == 0:
        return within, mile, offset

    max_abs_lat = min(float(np.abs(route_pts[:, 0]).max()) + 1.0, 85.0)
    cell_lat = max_offset_miles / 68.7  # a degree of latitude is >= 68.7 miles
    cell_lng = max_offset_miles / (69.17 * np.cos(np.radians(max_abs_lat)))

    def key(i, j):
        return i * 4_000_003 + j

    r_key = key(np.floor(route_pts[:, 0] / cell_lat), np.floor(route_pts[:, 1] / cell_lng)).astype(np.int64)
    order = np.argsort(r_key, kind="stable")
    sorted_keys = r_key[order]

    s_i = np.floor(pt_lat / cell_lat)
    s_j = np.floor(pt_lng / cell_lng)
    st_parts, lo_parts, cnt_parts = [], [], []
    for di in (-1, 0, 1):
        for dj in (-1, 0, 1):
            k = key(s_i + di, s_j + dj).astype(np.int64)
            lo = np.searchsorted(sorted_keys, k, side="left")
            hi = np.searchsorted(sorted_keys, k, side="right")
            hit = hi > lo
            st_parts.append(np.flatnonzero(hit))
            lo_parts.append(lo[hit])
            cnt_parts.append((hi - lo)[hit])
    st, lo, cnt = np.concatenate(st_parts), np.concatenate(lo_parts), np.concatenate(cnt_parts)
    if len(st) == 0:
        return within, mile, offset

    total = int(cnt.sum())
    starts = np.repeat(np.cumsum(cnt) - cnt, cnt)
    pair_station = np.repeat(st, cnt)
    pair_route = order[np.repeat(lo, cnt) + (np.arange(total) - starts)]
    d = haversine_miles(pt_lat[pair_station], pt_lng[pair_station], route_pts[pair_route, 0], route_pts[pair_route, 1])

    keep = d <= max_offset_miles
    pair_station, pair_route, d = pair_station[keep], pair_route[keep], d[keep]
    if len(d) == 0:
        return within, mile, offset
    srt = np.lexsort((d, pair_station))  # by station, then distance
    stations, first = np.unique(pair_station[srt], return_index=True)
    best = srt[first]
    within[stations] = True
    mile[stations] = route_cum[pair_route[best]]
    offset[stations] = d[best]
    return within, mile, offset


def simplify(coords: np.ndarray, tolerance_deg: float = 0.0005) -> np.ndarray:
    """Ramer-Douglas-Peucker in lat/lng space, iterative (no recursion limits)."""
    coords = np.asarray(coords, dtype=float)
    n = len(coords)
    if n < 3:
        return coords
    keep = np.zeros(n, dtype=bool)
    keep[0] = keep[-1] = True
    stack = [(0, n - 1)]
    while stack:
        start, end = stack.pop()
        if end <= start + 1:
            continue
        seg = coords[start + 1 : end]
        a, b = coords[start], coords[end]
        ab = b - a
        norm = np.hypot(*ab)
        if norm == 0:
            d = np.hypot(*(seg - a).T)
        else:
            d = np.abs(ab[0] * (seg[:, 1] - a[1]) - ab[1] * (seg[:, 0] - a[0])) / norm
        i = int(np.argmax(d))
        if d[i] > tolerance_deg:
            mid = start + 1 + i
            keep[mid] = True
            stack.append((start, mid))
            stack.append((mid, end))
    return coords[keep]
