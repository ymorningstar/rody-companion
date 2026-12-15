//! Physical-pixel geometry shared by the overlay window, the spotlight
//! highlighter and the Set-of-Mark annotator.

use serde::{Deserialize, Serialize};

/// A point in physical screen pixels (origin = top-left of the virtual desktop).
#[derive(Debug, Clone, Copy, PartialEq, Serialize, Deserialize)]
pub struct Point {
    pub x: f64,
    pub y: f64,
}

impl Point {
    pub const fn new(x: f64, y: f64) -> Self {
        Self { x, y }
    }
}

/// An axis-aligned rectangle in physical pixels.
#[derive(Debug, Clone, Copy, PartialEq, Serialize, Deserialize)]
pub struct Rect {
    pub x: f64,
    pub y: f64,
    pub w: f64,
    pub h: f64,
}

impl Rect {
    pub const fn new(x: f64, y: f64, w: f64, h: f64) -> Self {
        Self { x, y, w, h }
    }

    pub fn from_center(cx: f64, cy: f64, diameter: f64) -> Self {
        Self {
            x: cx - diameter / 2.0,
            y: cy - diameter / 2.0,
            w: diameter,
            h: diameter,
        }
    }

    pub fn left(&self) -> f64 {
        self.x
    }
    pub fn top(&self) -> f64 {
        self.y
    }
    pub fn right(&self) -> f64 {
        self.x + self.w
    }
    pub fn bottom(&self) -> f64 {
        self.y + self.h
    }

    pub fn area(&self) -> f64 {
        if self.w <= 0.0 || self.h <= 0.0 {
            0.0
        } else {
            self.w * self.h
        }
    }

    pub fn center(&self) -> Point {
        Point::new(self.x + self.w / 2.0, self.y + self.h / 2.0)
    }

    pub fn contains(&self, p: Point) -> bool {
        p.x >= self.left() && p.x < self.right() && p.y >= self.top() && p.y < self.bottom()
    }

    pub fn intersect(&self, other: &Rect) -> Option<Rect> {
        let x = self.left().max(other.left());
        let y = self.top().max(other.top());
        let r = self.right().min(other.right());
        let b = self.bottom().min(other.bottom());
        if r <= x || b <= y {
            None
        } else {
            Some(Rect::new(x, y, r - x, b - y))
        }
    }

    /// Intersection-over-union, the dedupe metric for Set-of-Mark badges.
    pub fn iou(&self, other: &Rect) -> f64 {
        let inter = self.intersect(other).map(|r| r.area()).unwrap_or(0.0);
        let union = self.area() + other.area() - inter;
        if union <= 0.0 {
            0.0
        } else {
            inter / union
        }
    }

    /// Shrink nothing, grow to include `other`.
    pub fn union(&self, other: &Rect) -> Rect {
        let x = self.left().min(other.left());
        let y = self.top().min(other.top());
        let r = self.right().max(other.right());
        let b = self.bottom().max(other.bottom());
        Rect::new(x, y, r - x, b - y)
    }

    /// Inflate each side by `pad` physical pixels.
    pub fn padded(&self, pad: f64) -> Rect {
        Rect::new(self.x - pad, self.y - pad, self.w + 2.0 * pad, self.h + 2.0 * pad)
    }

    pub fn clamp_to(&self, bounds: &Rect) -> Rect {
        match self.intersect(bounds) {
            Some(r) => r,
            None => Rect::new(bounds.x, bounds.y, 0.0, 0.0),
        }
    }

    /// Convert a logical (DIP) rect from React into physical pixels.
    pub fn scale(&self, factor: f64) -> Rect {
        Rect::new(self.x * factor, self.y * factor, self.w * factor, self.h * factor)
    }
}

/// Hit-testing contract for the click-through overlay.
///
/// Empty space passes clicks to whatever is underneath; only the orb and open
/// HUD cards capture input. Windows without a hit region are `HTTRANSPARENT`.
#[derive(Debug, Clone, Default)]
pub struct HitRegions {
    regions: Vec<Rect>,
}

/// Overlay input modes derived from hit-testing.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum HitResult {
    /// The window should receive the click (`HTCLIENT`).
    Capture,
    /// The click must fall through (`HTTRANSPARENT`).
    PassThrough,
}

impl HitRegions {
    pub fn new() -> Self {
        Self::default()
    }

    pub fn push(&mut self, r: Rect) {
        if r.area() > 0.0 {
            self.regions.push(r);
        }
    }

    /// Replace the full set (called whenever the orb moves or a card opens).
    pub fn set(&mut self, regions: impl IntoIterator<Item = Rect>) {
        self.regions.clear();
        for r in regions {
            self.push(r);
        }
    }

    pub fn len(&self) -> usize {
        self.regions.len()
    }

    pub fn is_empty(&self) -> bool {
        self.regions.is_empty()
    }

    pub fn hit_test(&self, p: Point) -> HitResult {
        if self.regions.iter().any(|r| r.contains(p)) {
            HitResult::Capture
        } else {
            HitResult::PassThrough
        }
    }

    /// `WM_NCHITTEST` return code for a Win32 message handler.
    pub fn nchittest_code(&self, p: Point) -> isize {
        match self.hit_test(p) {
            HitResult::Capture => HTCLIENT,
            HitResult::PassThrough => HTTRANSPARENT,
        }
    }
}

/// `HTCLIENT` from `winuser.h`.
pub const HTCLIENT: isize = 1;
/// `HTTRANSPARENT` from `winuser.h`.
pub const HTTRANSPARENT: isize = -1;

/// Place a card of `size` near `anchor` without leaving the work area.
///
/// Cards sprout radially: they prefer the side with the most room, fall back to
/// the opposite side, and finally clamp inside the monitor. `gap` keeps the
/// card from covering the orb itself.
pub fn place_card(anchor: Rect, size: (f64, f64), work_area: Rect, gap: f64) -> Rect {
    let (w, h) = size;
    let room_right = work_area.right() - anchor.right();
    let room_left = anchor.left() - work_area.left();

    let x = if room_right >= w + gap {
        anchor.right() + gap
    } else if room_left >= w + gap {
        anchor.left() - gap - w
    } else if room_right >= room_left {
        work_area.right() - w
    } else {
        work_area.left()
    };

    // Vertically centre on the orb, then clamp.
    let mut y = anchor.center().y - h / 2.0;
    if y + h > work_area.bottom() {
        y = work_area.bottom() - h;
    }
    if y < work_area.top() {
        y = work_area.top();
    }

    Rect::new(x, y, w, h).clamp_to(&work_area)
}

/// Downscale a capture so its long edge fits `max_edge`, preserving aspect.
/// Returns `(width, height)`; never upscales.
pub fn fit_long_edge(width: u32, height: u32, max_edge: u32) -> (u32, u32) {
    let long = width.max(height);
    if long <= max_edge || long == 0 {
        return (width, height);
    }
    let scale = max_edge as f64 / long as f64;
    let w = ((width as f64) * scale).round().max(1.0) as u32;
    let h = ((height as f64) * scale).round().max(1.0) as u32;
    (w, h)
}

/// One monitor in Windows 11's virtual desktop, in physical pixels.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct MonitorInfo {
    /// Physical-pixel rect; may have negative x/y for monitors left of or above
    /// the primary display.
    pub rect: Rect,
    /// Per-monitor DPI scale: 1.0 = 100 %, 1.25 = 125 %, 1.5 = 150 %.
    pub scale: f64,
    pub primary: bool,
    pub name: String,
}

/// A point inside the virtual desktop, in physical pixels.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct VirtualPoint {
    pub x: f64,
    pub y: f64,
}

/// A CSS (logical) point inside one monitor, with that monitor's origin at 0,0.
#[derive(Debug, Clone, PartialEq)]
pub struct LogicalPoint {
    pub monitor: usize,
    pub x: f64,
    pub y: f64,
}

/// The full virtual desktop: every monitor, including negative coordinates.
#[derive(Debug, Clone, Default)]
pub struct VirtualDesktop {
    monitors: Vec<MonitorInfo>,
}

impl VirtualDesktop {
    pub fn new(mut monitors: Vec<MonitorInfo>) -> Self {
        // Deterministic order: primary first, then left→right, top→bottom.
        monitors.sort_by(|a, b| {
            b.primary
                .cmp(&a.primary)
                .then(a.rect.x.partial_cmp(&b.rect.x).unwrap_or(std::cmp::Ordering::Equal))
                .then(a.rect.y.partial_cmp(&b.rect.y).unwrap_or(std::cmp::Ordering::Equal))
        });
        Self { monitors }
    }

    pub fn monitors(&self) -> &[MonitorInfo] {
        &self.monitors
    }

    /// Union of all monitor rects — the coordinate space SendInput maps onto.
    pub fn bounds(&self) -> Rect {
        let mut iter = self.monitors.iter();
        let Some(first) = iter.next() else {
            return Rect::new(0.0, 0.0, 0.0, 0.0);
        };
        iter.fold(first.rect, |acc, m| acc.union(&m.rect))
    }

    /// The monitor under a physical point, if any.
    pub fn monitor_at(&self, p: VirtualPoint) -> Option<usize> {
        self.monitors.iter().position(|m| {
            let r = m.rect;
            p.x >= r.left() && p.x < r.right() && p.y >= r.top() && p.y < r.bottom()
        })
    }

    /// Physical → per-monitor CSS logical pixels.
    pub fn physical_to_logical(&self, p: VirtualPoint) -> Option<LogicalPoint> {
        let idx = self.monitor_at(p)?;
        let m = &self.monitors[idx];
        Some(LogicalPoint {
            monitor: idx,
            x: (p.x - m.rect.x) / m.scale,
            y: (p.y - m.rect.y) / m.scale,
        })
    }

    /// Per-monitor CSS logical → physical pixels (clamped into the monitor).
    pub fn logical_to_physical(&self, lp: &LogicalPoint) -> Option<VirtualPoint> {
        let m = self.monitors.get(lp.monitor)?;
        let max_x = (m.rect.w - 1.0).max(0.0) / m.scale;
        let max_y = (m.rect.h - 1.0).max(0.0) / m.scale;
        let lx = lp.x.clamp(0.0, max_x);
        let ly = lp.y.clamp(0.0, max_y);
        Some(VirtualPoint {
            x: m.rect.x + lx * m.scale,
            y: m.rect.y + ly * m.scale,
        })
    }

    /// A logical rect (CSS pixels) on a monitor → physical pixels.
    pub fn logical_rect_to_physical(&self, monitor: usize, rect: Rect) -> Option<Rect> {
        let m = self.monitors.get(monitor)?;
        Some(Rect::new(
            m.rect.x + rect.x * m.scale,
            m.rect.y + rect.y * m.scale,
            rect.w * m.scale,
            rect.h * m.scale,
        ))
    }
}

/// Map virtual-desktop physical pixels onto Win32 `SendInput` absolute space.
///
/// `MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_VIRTUALDESK` expects `0..65535` across
/// the union of all monitors. The inverse is provided for tests and debugging.
pub fn to_sendinput_absolute(p: VirtualPoint, bounds: Rect) -> (u16, u16) {
    let span_x = (bounds.w - 1.0).max(1.0);
    let span_y = (bounds.h - 1.0).max(1.0);
    let ax = ((p.x - bounds.x) / span_x * 65535.0).round().clamp(0.0, 65535.0);
    let ay = ((p.y - bounds.y) / span_y * 65535.0).round().clamp(0.0, 65535.0);
    (ax as u16, ay as u16)
}

pub fn from_sendinput_absolute(ax: u16, ay: u16, bounds: Rect) -> VirtualPoint {
    let span_x = (bounds.w - 1.0).max(1.0);
    let span_y = (bounds.h - 1.0).max(1.0);
    VirtualPoint {
        x: bounds.x + (ax as f64 / 65535.0) * span_x,
        y: bounds.y + (ay as f64 / 65535.0) * span_y,
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn close(a: f64, b: f64) -> bool {
        (a - b).abs() < 1e-9
    }

    #[test]
    fn containment_is_half_open() {
        let r = Rect::new(10.0, 10.0, 100.0, 50.0);
        assert!(r.contains(Point::new(10.0, 10.0)));
        assert!(r.contains(Point::new(109.9, 59.9)));
        assert!(!r.contains(Point::new(110.0, 30.0)), "right edge excluded");
        assert!(!r.contains(Point::new(30.0, 60.0)), "bottom edge excluded");
    }

    #[test]
    fn iou_basics() {
        let a = Rect::new(0.0, 0.0, 10.0, 10.0);
        assert!(close(a.iou(&a), 1.0));
        let disjoint = Rect::new(20.0, 20.0, 5.0, 5.0);
        assert!(close(a.iou(&disjoint), 0.0));
        let half = Rect::new(5.0, 0.0, 10.0, 10.0);
        // intersection 50, union 150
        assert!(close(a.iou(&half), 50.0 / 150.0));
    }

    #[test]
    fn degenerate_rects_are_safe() {
        let zero = Rect::new(0.0, 0.0, 0.0, 0.0);
        assert_eq!(zero.area(), 0.0);
        assert!(close(zero.iou(&zero), 0.0));
        assert!(zero.intersect(&Rect::new(0.0, 0.0, 5.0, 5.0)).is_none());
    }

    #[test]
    fn overlay_passes_clicks_through_empty_space() {
        let mut regions = HitRegions::new();
        regions.push(Rect::from_center(500.0, 500.0, 60.0));
        regions.push(Rect::new(600.0, 400.0, 360.0, 240.0)); // a HUD card

        assert_eq!(regions.hit_test(Point::new(500.0, 500.0)), HitResult::Capture);
        assert_eq!(regions.hit_test(Point::new(700.0, 450.0)), HitResult::Capture);
        assert_eq!(regions.hit_test(Point::new(100.0, 100.0)), HitResult::PassThrough);
        assert_eq!(regions.nchittest_code(Point::new(100.0, 100.0)), HTTRANSPARENT);
        assert_eq!(regions.nchittest_code(Point::new(500.0, 500.0)), HTCLIENT);
    }

    #[test]
    fn empty_regions_never_capture() {
        let regions = HitRegions::new();
        assert!(regions.is_empty());
        assert_eq!(regions.hit_test(Point::new(0.0, 0.0)), HitResult::PassThrough);
    }

    #[test]
    fn zero_area_regions_are_dropped() {
        let mut regions = HitRegions::new();
        regions.push(Rect::new(0.0, 0.0, 0.0, 30.0));
        assert_eq!(regions.len(), 0);
    }

    #[test]
    fn cards_sprout_to_the_right_when_room_exists() {
        let work = Rect::new(0.0, 0.0, 1920.0, 1080.0);
        let orb = Rect::from_center(960.0, 540.0, 60.0);
        let card = place_card(orb, (420.0, 300.0), work, 16.0);
        assert!(card.x > orb.right());
        assert!(close(card.y + card.h / 2.0, orb.center().y));
    }

    #[test]
    fn cards_flip_left_at_right_edge() {
        let work = Rect::new(0.0, 0.0, 1920.0, 1080.0);
        let orb = Rect::from_center(1880.0, 540.0, 60.0);
        let card = place_card(orb, (420.0, 300.0), work, 16.0);
        assert!(card.right() <= orb.left() + 1.0);
    }

    #[test]
    fn cards_stay_inside_work_area_vertically() {
        let work = Rect::new(0.0, 0.0, 1920.0, 1080.0);
        let orb = Rect::from_center(500.0, 1075.0, 60.0);
        let card = place_card(orb, (400.0, 400.0), work, 16.0);
        assert!(card.top() >= 0.0);
        assert!(card.bottom() <= 1080.0 + 1e-9);
    }

    #[test]
    fn capture_downscale_preserves_aspect_and_never_upscales() {
        assert_eq!(fit_long_edge(3840, 2160, 1568), (1568, 882));
        assert_eq!(fit_long_edge(1280, 720, 1568), (1280, 720));
        assert_eq!(fit_long_edge(0, 0, 1568), (0, 0));
        let (w, h) = fit_long_edge(1000, 4000, 1000);
        assert_eq!((w, h), (250, 1000));
    }

    fn desktop() -> VirtualDesktop {
        VirtualDesktop::new(vec![
            MonitorInfo {
                rect: Rect::new(0.0, 0.0, 1920.0, 1080.0),
                scale: 1.25,
                primary: true,
                name: "primary".into(),
            },
            MonitorInfo {
                rect: Rect::new(-1280.0, -200.0, 1280.0, 800.0),
                scale: 1.5,
                primary: false,
                name: "left".into(),
            },
        ])
    }

    #[test]
    fn virtual_bounds_include_negative_monitors() {
        let d = desktop();
        let b = d.bounds();
        assert_eq!(b.x, -1280.0);
        assert_eq!(b.y, -200.0);
        assert_eq!(b.right(), 1920.0);
        assert_eq!(b.bottom(), 1080.0);
    }

    #[test]
    fn negative_coordinates_map_to_logical_zero() {
        let d = desktop();
        let lp = d.physical_to_logical(VirtualPoint { x: -1280.0, y: -200.0 }).unwrap();
        assert_eq!(lp.monitor, 1);
        assert!(close(lp.x, 0.0));
        assert!(close(lp.y, 0.0));
    }

    #[test]
    fn physical_logical_round_trip_on_150_percent() {
        let d = desktop();
        let p = VirtualPoint { x: -500.0, y: 100.0 };
        let lp = d.physical_to_logical(p).unwrap();
        // -500 - (-1280) = 780 physical → /1.5 = 520 logical
        assert!(close(lp.x, 520.0));
        assert!(close(lp.y, 200.0));
        let back = d.logical_to_physical(&lp).unwrap();
        assert!(close(back.x, p.x));
        assert!(close(back.y, p.y));
    }

    #[test]
    fn logical_to_physical_clamps_inside_monitor() {
        let d = desktop();
        let lp = LogicalPoint { monitor: 0, x: 99999.0, y: -50.0 };
        let p = d.logical_to_physical(&lp).unwrap();
        assert!(p.x <= 1919.0 && p.x >= 0.0);
        assert!(close(p.y, 0.0));
    }

    #[test]
    fn monitor_lookup_handles_gaps() {
        let d = desktop();
        assert_eq!(d.monitor_at(VirtualPoint { x: 500.0, y: 500.0 }), Some(0));
        assert_eq!(d.monitor_at(VirtualPoint { x: -100.0, y: -100.0 }), Some(1));
        // A point outside every monitor: the gap left of the primary above 880px.
        assert_eq!(d.monitor_at(VirtualPoint { x: 100.0, y: -100.0 }), None);
    }

    #[test]
    fn logical_rect_to_physical_offsets_by_monitor() {
        let d = desktop();
        let r = d
            .logical_rect_to_physical(1, Rect::new(10.0, 20.0, 100.0, 50.0))
            .unwrap();
        assert_eq!(r, Rect::new(-1280.0 + 15.0, -200.0 + 30.0, 150.0, 75.0));
    }

    #[test]
    fn absolute_input_maps_corners_to_full_range() {
        let d = desktop();
        let b = d.bounds();
        assert_eq!(b.w, 3200.0);
        assert_eq!(b.h, 1280.0);
        assert_eq!(to_sendinput_absolute(VirtualPoint { x: b.x, y: b.y }, b), (0, 0));
        assert_eq!(
            to_sendinput_absolute(VirtualPoint { x: b.right() - 1.0, y: b.bottom() - 1.0 }, b),
            (65535, 65535)
        );
        let (cx, cy) = to_sendinput_absolute(VirtualPoint { x: b.x + b.w / 2.0, y: b.y + b.h / 2.0 }, b);
        assert!((32770..=32800).contains(&cx));
        assert!((32770..=32800).contains(&cy));
    }

    #[test]
    fn absolute_round_trip_tolerance_under_one_pixel() {
        let d = desktop();
        let b = d.bounds();
        for (x, y) in [(-1280.0, -200.0), (-1.0, 0.0), (0.0, 0.0), (960.0, 540.0), (1919.0, 1079.0)] {
            let p = VirtualPoint { x, y };
            let (ax, ay) = to_sendinput_absolute(p, b);
            let back = from_sendinput_absolute(ax, ay, b);
            assert!((back.x - x).abs() <= 0.5, "x {x} -> {ax} -> {}", back.x);
            assert!((back.y - y).abs() <= 0.5, "y {y} -> {ay} -> {}", back.y);
        }
    }

    #[test]
    fn negative_and_zero_inputs_are_safe() {
        let zero = Rect::new(0.0, 0.0, 0.0, 0.0);
        assert_eq!(zero.padded(5.0), Rect::new(-5.0, -5.0, 10.0, 10.0));
        let bounds = Rect::new(0.0, 0.0, 1.0, 1.0);
        assert_eq!(to_sendinput_absolute(VirtualPoint { x: -50.0, y: 500.0 }, bounds), (0, 65535));
        let empty = VirtualDesktop::new(vec![]);
        assert!(empty.monitor_at(VirtualPoint { x: 0.0, y: 0.0 }).is_none());
        assert_eq!(empty.bounds(), Rect::new(0.0, 0.0, 0.0, 0.0));
        assert!(empty.logical_to_physical(&LogicalPoint { monitor: 9, x: 0.0, y: 0.0 }).is_none());
    }

    #[test]
    fn hit_regions_reject_negative_and_empty_rects() {
        let mut regions = HitRegions::new();
        regions.push(Rect::new(10.0, 10.0, -20.0, -20.0));
        regions.push(Rect::new(0.0, 0.0, 0.0, 10.0));
        assert!(regions.is_empty());
        assert_eq!(regions.nchittest_code(Point::new(0.0, 0.0)), HTTRANSPARENT);
    }

    #[test]
    fn fit_long_edge_handles_degenerate_edges() {
        assert_eq!(fit_long_edge(0, 100, 50), (1, 50));
        assert_eq!(fit_long_edge(1, 1, 0), (1, 1));
        assert_eq!(fit_long_edge(10_000, 1, 100), (100, 1));
    }

    #[test]
    fn dpi_scaling_maps_logical_to_physical() {
        let logical = Rect::new(10.0, 20.0, 100.0, 50.0);
        let physical = logical.scale(1.5);
        assert_eq!(physical, Rect::new(15.0, 30.0, 150.0, 75.0));
    }
}
