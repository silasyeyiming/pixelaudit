//! Supplemental statistics for finite, comparable pairs. P99.9 uses nearest
//! rank over every scalar. Only the connected components use the tolerance.
use serde::Serialize;
use std::{cmp::Ordering, mem};

const KEEP: usize = 8;

#[derive(Debug, Clone, Serialize)]
pub struct Spatial {
    pub p999_abs: f64,
    pub row_mae: Vec<f64>,
    pub column_mae: Vec<f64>,
    pub region_count: usize,
    pub regions: Vec<Region>,
}
impl Spatial {
    pub fn zero([w, h]: [usize; 2]) -> Self {
        Self {
            p999_abs: 0.,
            row_mae: vec![0.; h],
            column_mae: vec![0.; w],
            region_count: 0,
            regions: vec![],
        }
    }
}
#[derive(Debug, Clone, Serialize)]
pub struct Region {
    /// Zero-based, half-open, in the logical image, independent of layout.
    pub bbox_xyxy: [usize; 4],
    pub different_pixels: usize,
    pub different_elements: usize,
    pub max_abs: f64,
    pub max_at_xyc: [usize; 3],
}
impl Region {
    fn order(&self, other: &Self) -> Ordering {
        other
            .max_abs
            .total_cmp(&self.max_abs)
            .then_with(|| other.different_pixels.cmp(&self.different_pixels))
            .then_with(|| self.peak_order().cmp(&other.peak_order()))
    }
    fn peak_order(&self) -> [usize; 3] {
        let [x, y, c] = self.max_at_xyc;
        [y, x, c]
    }
    fn merge(&mut self, other: Self) {
        let [a, b, c, d] = &mut self.bbox_xyxy;
        let [l, t, r, u] = other.bbox_xyxy;
        *a = (*a).min(l);
        *b = (*b).min(t);
        *c = (*c).max(r);
        *d = (*d).max(u);
        self.different_pixels += other.different_pixels;
        self.different_elements += other.different_elements;
        if other.max_abs > self.max_abs
            || (other.max_abs == self.max_abs && other.peak_order() < self.peak_order())
        {
            self.max_abs = other.max_abs;
            self.max_at_xyc = other.max_at_xyc;
        }
    }
}

// A small exact upper tail. For n observations the Kth largest is the
// ceil(999*n/1000)th smallest. Once K have been retained we can ignore any
// later value below the old cutoff, including ties. No copy of the image.
struct Tail {
    k: usize,
    cutoff: f64,
    values: Vec<f64>,
}
impl Tail {
    fn new(n: usize) -> Self {
        let k = n / 1000 + 1;
        Self {
            k,
            cutoff: 0.,
            values: Vec::with_capacity(k * 2),
        }
    }
    #[inline]
    fn push(&mut self, value: f64) {
        if value > self.cutoff {
            self.values.push(value);
            if self.values.len() == self.k * 2 {
                self.trim();
            }
        }
    }
    fn trim(&mut self) {
        if self.values.len() >= self.k {
            self.cutoff = *self
                .values
                .select_nth_unstable_by(self.k - 1, |a, b| b.total_cmp(a))
                .1;
            self.values.truncate(self.k);
        }
    }
}

struct Run {
    left: usize,
    end: usize,
    label: usize,
}
/// Scanline connected-component labeling. The union table only spans the
/// previous and current rows, even if the input has millions of islands.
#[derive(Default)]
struct Strips {
    prev: Vec<Run>,
    curr: Vec<Run>,
    labels: Vec<usize>,
    active: Vec<Option<Region>>,
    next: Vec<Option<Region>>,
    remap: Vec<usize>,
}
impl Strips {
    #[inline]
    fn pixel(&mut self, x: usize, y: usize, count: usize, peak: (usize, f64)) {
        let p = Region {
            bbox_xyxy: [x, y, x + 1, y + 1],
            different_pixels: 1,
            different_elements: count,
            max_abs: peak.1,
            max_at_xyc: [x, y, peak.0],
        };
        if let Some(run) = self.curr.last_mut()
            && run.end == x
        {
            run.end += 1;
            self.active[run.label].as_mut().unwrap().merge(p);
        } else {
            let label = self.active.len();
            self.active.push(Some(p));
            self.curr.push(Run {
                left: x,
                end: x + 1,
                label,
            });
        }
    }
    fn find(labels: &mut [usize], mut i: usize) -> usize {
        while labels[i] != i {
            labels[i] = labels[labels[i]];
            i = labels[i];
        }
        i
    }
    fn advance(&mut self, stats: &mut Spatial) {
        if self.active.is_empty() {
            return;
        }
        self.labels.clear();
        self.labels.extend(0..self.active.len());
        let mut i = 0;
        for run in &self.curr {
            // Equal endpoints touch diagonally and are connected.
            while i < self.prev.len() && self.prev[i].end < run.left {
                i += 1;
            }
            for before in &self.prev[i..] {
                if before.left > run.end {
                    break;
                }
                let a = Self::find(&mut self.labels, before.label);
                let b = Self::find(&mut self.labels, run.label);
                if a != b {
                    self.labels[b] = a;
                    let other = self.active[b].take().unwrap();
                    self.active[a].as_mut().unwrap().merge(other);
                }
            }
        }
        self.remap.clear();
        self.remap.resize(self.active.len(), usize::MAX);
        for run in &mut self.curr {
            let root = Self::find(&mut self.labels, run.label);
            if self.remap[root] == usize::MAX {
                self.remap[root] = self.next.len();
                self.next.push(self.active[root].take());
            }
            run.label = self.remap[root];
        }
        for region in self.active.drain(..).flatten() {
            stats.region_count += 1;
            let at = stats.regions.partition_point(|r| r.order(&region).is_lt());
            if at < KEEP {
                stats.regions.insert(at, region);
                stats.regions.truncate(KEEP);
            }
        }
        mem::swap(&mut self.next, &mut self.active);
        self.prev.clear();
        mem::swap(&mut self.prev, &mut self.curr);
    }
}
pub struct Accumulator {
    stats: Spatial,
    tail: Tail,
    strips: Strips,
}
impl Accumulator {
    pub fn new(wh: [usize; 2]) -> Self {
        Self {
            stats: Spatial::zero(wh),
            tail: Tail::new(wh[0] * wh[1] * 3),
            strips: Strips::default(),
        }
    }
    #[inline]
    pub fn scalar(&mut self, x: usize, y: usize, d: f64) {
        self.tail.push(d);
        self.stats.row_mae[y] += d;
        self.stats.column_mae[x] += d;
    }
    #[inline]
    pub fn pixel(&mut self, x: usize, y: usize, count: usize, peak: (usize, f64)) {
        if count != 0 {
            self.strips.pixel(x, y, count, peak);
        }
        if x + 1 == self.stats.column_mae.len() {
            self.strips.advance(&mut self.stats);
        }
    }
    pub fn finish(mut self) -> Spatial {
        self.strips.advance(&mut self.stats);
        self.tail.trim();
        let n = (self.stats.column_mae.len() * 3) as f64;
        let m = (self.stats.row_mae.len() * 3) as f64;
        for x in &mut self.stats.row_mae {
            *x /= n;
        }
        for x in &mut self.stats.column_mae {
            *x /= m;
        }
        self.stats.p999_abs = self.tail.cutoff;
        self.stats
    }
}
