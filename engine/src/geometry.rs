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

    #[test]
    fn dpi_scaling_maps_logical_to_physical() {
        let logical = Rect::new(10.0, 20.0, 100.0, 50.0);
        let physical = logical.scale(1.5);
        assert_eq!(physical, Rect::new(15.0, 30.0, 150.0, 75.0));
    }
}
