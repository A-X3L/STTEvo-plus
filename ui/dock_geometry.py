from __future__ import annotations

from dataclasses import dataclass

ALLOWED_DOCK_EDGES: tuple[str, ...] = ("top", "left", "right")


@dataclass(frozen=True)
class RectSpec:
    x: int
    y: int
    width: int
    height: int

    @property
    def left(self) -> int:
        return self.x

    @property
    def top(self) -> int:
        return self.y

    @property
    def right(self) -> int:
        return self.x + self.width - 1

    @property
    def bottom(self) -> int:
        return self.y + self.height - 1


def compute_taskbar_thickness(geom_w: int, geom_h: int, avail_w: int, avail_h: int) -> int:
    diff_h = geom_h - avail_h
    diff_w = geom_w - avail_w
    raw = diff_h if diff_h > 0 else (diff_w if diff_w > 0 else 44)
    return max(36, min(56, int(raw)))


def compute_drawer_size(
    edge: str,
    floating: bool,
    bar_length: int,
    thickness: int,
) -> tuple[int, int]:
    norm = str(edge or "top").strip().lower()
    if (not floating) and norm not in ALLOWED_DOCK_EDGES:
        raise ValueError(f"Bord d'ancrage non autorisé : {edge!r}")
    if (not floating) and norm in ("left", "right"):
        return (thickness, bar_length)
    return (bar_length, thickness)


def compute_tab_size(
    edge: str,
    tab_length: int = 62,
    tab_thickness: int = 16,
) -> tuple[int, int]:
    norm = str(edge or "top").strip().lower()
    if norm not in ALLOWED_DOCK_EDGES:
        raise ValueError(f"Bord d'ancrage non autorisé : {edge!r}")
    if norm in ("left", "right"):
        return (tab_thickness, tab_length)
    return (tab_length, tab_thickness)


def compute_drawer_and_tab_rects(
    edge: str,
    retracted: bool,
    floating: bool,
    screen_rect: RectSpec,
    bar_length: int,
    thickness: int,
    offset: float,
    float_x: int,
    float_y: int,
    tab_length: int = 62,
    tab_thickness: int = 16,
) -> tuple[RectSpec, RectSpec | None]:
    """Calcule les rectangles exacts des fenêtres Tiroir et Languette (bords top, left, right ou flottant)."""
    norm_edge = str(edge or "").strip().lower()
    if not floating and norm_edge not in ALLOWED_DOCK_EDGES:
        raise ValueError(f"Bord d'ancrage non supporté : {edge!r} (autorisés : {ALLOWED_DOCK_EDGES})")

    dw, dh = compute_drawer_size(edge=norm_edge, floating=floating, bar_length=bar_length, thickness=thickness)

    if floating:
        fx = max(screen_rect.left, min(screen_rect.right - dw + 1, int(float_x)))
        fy = max(screen_rect.top, min(screen_rect.bottom - dh + 1, int(float_y)))
        return RectSpec(fx, fy, dw, dh), None

    tw, th = compute_tab_size(edge=norm_edge, tab_length=tab_length, tab_thickness=tab_thickness)
    clamped_offset = max(0.0, min(1.0, float(offset)))

    if norm_edge == "top":
        avail_span = max(0, screen_rect.width - dw)
        dx = screen_rect.left + int(round(avail_span * clamped_offset))
        dy = screen_rect.top
        drawer_rect = RectSpec(dx, dy, dw, dh)

        tx = dx + (dw - tw) // 2
        ty = screen_rect.top if retracted else (dy + dh)
        tab_rect = RectSpec(tx, ty, tw, th)
        return drawer_rect, tab_rect

    avail_span = max(0, screen_rect.height - dh)
    dy = screen_rect.top + int(round(avail_span * clamped_offset))
    dx = screen_rect.left if norm_edge == "left" else (screen_rect.right - dw + 1)
    drawer_rect = RectSpec(dx, dy, dw, dh)

    ty = dy + (dh - th) // 2
    if retracted:
        tx = screen_rect.left if norm_edge == "left" else (screen_rect.right - tw + 1)
    else:
        tx = (dx + dw) if norm_edge == "left" else (dx - tw)
    tab_rect = RectSpec(tx, ty, tw, th)
    return drawer_rect, tab_rect


def compute_snap_result(
    frame_rect: RectSpec,
    screen_rect: RectSpec,
    snap_dist: int = 36,
) -> dict[str, object]:
    """Détecte l'aimantation sur top/left/right uniquement (un glisser vers le bas reste flottant)."""
    candidates = [
        (abs(frame_rect.left - screen_rect.left), "left"),
        (abs(frame_rect.right - screen_rect.right), "right"),
        (abs(frame_rect.top - screen_rect.top), "top"),
    ]
    min_dist, best_edge = min(candidates, key=lambda item: item[0])

    if min_dist <= snap_dist:
        if best_edge == "top":
            span = max(1, screen_rect.width - frame_rect.width)
            offset = max(0.0, min(1.0, (frame_rect.left - screen_rect.left) / span))
        else:
            span = max(1, screen_rect.height - frame_rect.height)
            offset = max(0.0, min(1.0, (frame_rect.top - screen_rect.top) / span))
        return {
            "HUD_MODE": "docked_expanded",
            "DOCK_EDGE": best_edge,
            "DOCK_OFFSET": round(offset, 3),
        }

    return {
        "HUD_MODE": "floating",
        "HUD_FLOAT_X": int(frame_rect.left),
        "HUD_FLOAT_Y": int(frame_rect.top),
    }
