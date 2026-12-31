//! The RGB decoder can recover a short stream by synthesizing zero bits.
//! Count the actual Huffman symbols and their payload bits independently,
//! so even a truncated scan followed by a replacement EOI fails closed.
//! This check never reconstructs coefficients or color values.
use super::{JpegCoding, Result, be, invalid};

struct Bits<'a> {
    data: &'a [u8],
    word: u32,
    count: u8,
}

impl Bits<'_> {
    fn fill(&mut self, n: u8) -> bool {
        while self.count < n {
            let Some((&byte, rest)) = self.data.split_first() else {
                return false;
            };
            self.data = if byte == 0xff {
                // Never borrow bits across a restart marker.
                let Some(tail) = rest.strip_prefix(&[0]) else {
                    return false;
                };
                tail
            } else {
                rest
            };
            self.word = (self.word << 8) | u32::from(byte);
            self.count += 8;
        }
        true
    }

    fn take(&mut self, n: u8) -> Result<u32> {
        if !self.fill(n) {
            return Err(invalid());
        }
        self.count -= n;
        Ok((self.word >> self.count) & ((1 << n) - 1))
    }

    fn align(&mut self) -> Result<()> {
        let n = self.count;
        if n > 7 || self.take(n)? != (1 << n) - 1 {
            return Err(invalid());
        }
        Ok(())
    }

    fn restart(&mut self, number: usize) -> Result<()> {
        self.align()?;
        self.data = self.data.strip_prefix(&[0xff]).ok_or_else(invalid)?;
        while self.data.first() == Some(&0xff) {
            self.data = &self.data[1..];
        }
        self.data = self
            .data
            .strip_prefix(&[0xd0 + (number % 8) as u8])
            .ok_or_else(invalid)?;
        Ok(())
    }
}

// JPEG canonical code lengths, with a short-prefix table for common symbols.
struct Tree {
    fast: [u16; 256],
    ends: [usize; 16],
    offsets: [usize; 16],
    values: Vec<u8>,
}

impl Tree {
    fn build(counts: &[u8], symbols: &[u8]) -> Result<Self> {
        if symbols.is_empty() || symbols.len() > 256 {
            return Err(invalid());
        }
        let mut tree = Self {
            fast: [0; 256],
            ends: [0; 16],
            offsets: [0; 16],
            values: symbols.to_vec(),
        };
        let mut first = 0;
        let mut pos = 0;
        for (i, &count) in counts.iter().enumerate() {
            let len = i + 1;
            let end = first + usize::from(count);
            // All-ones is reserved for the last byte's padding.
            if end >= 1 << len {
                return Err(invalid());
            }
            if len <= 8 {
                for code in first..end {
                    let start = code << (8 - len);
                    let symbol = symbols[pos + code - first];
                    tree.fast[start..start + (1 << (8 - len))]
                        .fill(((len as u16) << 8) | u16::from(symbol));
                }
            }
            pos += usize::from(count);
            tree.ends[i] = end;
            tree.offsets[i] = pos;
            first = end * 2;
        }
        Ok(tree)
    }

    fn read(&self, bits: &mut Bits<'_>) -> Result<u8> {
        if bits.fill(8) {
            let index = (bits.word >> (bits.count - 8)) as u8;
            let entry = self.fast[usize::from(index)];
            if entry != 0 {
                bits.count -= (entry >> 8) as u8;
                return Ok(entry as u8);
            }
        }
        let mut code = 0;
        for i in 0..16 {
            code = code * 2 + bits.take(1)? as usize;
            if code < self.ends[i] {
                return Ok(self.values[self.offsets[i] - (self.ends[i] - code)]);
            }
        }
        Err(invalid())
    }
}

#[derive(Default)]
pub(super) struct Entropy {
    tables: [Option<Tree>; 8],
    interval: usize,
    factors: [[usize; 2]; 3],
    // Progressive AC refinement consumes one bit for each coefficient
    // that was already nonzero. One bit mask per unpadded 8x8 block.
    nonzero: [Vec<u64>; 3],
}

#[derive(Clone, Copy)]
struct Band {
    start: u8,
    end: u8,
    refine: bool,
    progressive: bool,
}

impl Band {
    fn ac(self, bits: &mut Bits<'_>, tree: &Tree, mask: &mut u64, eob: &mut u32) -> Result<()> {
        let mut pos = self.start.max(1);
        while pos <= self.end {
            if *eob > 0 {
                *eob -= 1;
                if self.refine {
                    for k in pos..=self.end {
                        if *mask & (1 << k) != 0 {
                            bits.take(1)?;
                        }
                    }
                }
                return Ok(());
            }
            let token = tree.read(bits)?;
            let mut zeros = token >> 4;
            let size = token & 15;
            if size == 0 && zeros < 15 {
                if !self.progressive && zeros != 0 {
                    return Err(invalid());
                }
                // End of band for this block and possibly several more.
                *eob = (1 << zeros) + bits.take(zeros)?;
                continue;
            }
            if size > 10 || (self.refine && size > 1) {
                return Err(invalid());
            }
            // In an initial pass these are the coefficient magnitude bits.
            // On refinement the sign of a new coefficient comes first.
            bits.take(size)?;
            if !self.refine {
                pos += zeros;
                if pos > self.end {
                    return Err(invalid());
                }
            } else {
                // Only zeros count towards the run. Correct existing
                // coefficients in spectral order until the final zero.
                loop {
                    if pos > self.end {
                        return Err(invalid());
                    }
                    if *mask & (1 << pos) != 0 {
                        bits.take(1)?;
                    } else if zeros == 0 {
                        break;
                    } else {
                        zeros -= 1;
                    }
                    pos += 1;
                }
            }
            if size > 0 {
                *mask |= 1 << pos;
            }
            pos += 1;
        }
        Ok(())
    }
}

impl Entropy {
    pub(super) fn sampling(&mut self, frame: &[u8]) -> Result<()> {
        for (i, pair) in self.factors.iter_mut().enumerate() {
            let flags = frame[7 + 3 * i];
            *pair = [usize::from(flags >> 4), usize::from(flags & 15)];
            if !pair.iter().all(|v| (1..=4).contains(v)) {
                return Err(invalid());
            }
        }
        Ok(())
    }

    pub(super) fn update(&mut self, marker: u8, mut segment: &[u8]) -> Result<()> {
        if marker == 0xdd {
            if segment.len() != 2 {
                return Err(invalid());
            }
            self.interval = be(segment);
            return Ok(());
        }
        while !segment.is_empty() {
            let header = segment.get(..17).ok_or_else(invalid)?;
            let class = header[0] >> 4;
            let id = header[0] & 15;
            if class > 1 || id > 3 {
                return Err(invalid());
            }
            let len: usize = header[1..].iter().copied().map(usize::from).sum();
            let symbols = segment.get(17..17 + len).ok_or_else(invalid)?;
            self.tables[usize::from(4 * class + id)] = Some(Tree::build(&header[1..], symbols)?);
            segment = &segment[17 + len..];
        }
        Ok(())
    }

    pub(super) fn scan(
        &mut self,
        (coding, wh): (JpegCoding, [usize; 2]),
        selected: &[usize],
        header: &[u8],
        body: &[u8],
    ) -> Result<()> {
        let suffix = &header[1 + 2 * selected.len()..];
        let band = Band {
            start: suffix[0],
            end: suffix[1],
            refine: suffix[2] >> 4 != 0,
            progressive: coding == JpegCoding::Progressive,
        };
        let single = selected.len() == 1;
        if band.progressive && ((band.start == 0 && band.end != 0) || (band.start > 0 && !single)) {
            return Err(invalid());
        }
        let [columns, rows] = [0, 1].map(|axis| {
            let max = self.factors.iter().map(|f| f[axis]).max().unwrap();
            let samples = if single {
                self.factors[selected[0]][axis]
            } else {
                1
            };
            (wh[axis] * samples).div_ceil(8 * max)
        });
        let count = rows * columns;
        let mut bits = Bits {
            data: body,
            word: 0,
            count: 0,
        };
        let mut eob = 0;
        let mut specs = Vec::with_capacity(selected.len());
        for (i, &c) in selected.iter().enumerate() {
            let selector = header[2 + 2 * i];
            let dc = usize::from(selector >> 4);
            let ac = usize::from(selector & 15);
            if dc > 3 || ac > 3 {
                return Err(invalid());
            }
            let repeat = if single {
                1
            } else {
                self.factors[c][0] * self.factors[c][1]
            };
            specs.push((
                c,
                repeat,
                self.tables[dc].as_ref(),
                self.tables[4 + ac].as_ref(),
            ));
            if band.progressive && band.start != 0 {
                self.nonzero[c].resize(count, 0);
            }
        }
        for index in 0..count {
            if self.interval != 0 && index != 0 && index.is_multiple_of(self.interval) {
                if eob != 0 {
                    return Err(invalid());
                }
                bits.restart(index / self.interval - 1)?;
            }
            for &(c, repeat, dc, ac) in &specs {
                for _ in 0..repeat {
                    if band.start == 0 {
                        let n = if band.refine {
                            1
                        } else {
                            dc.ok_or_else(invalid)?.read(&mut bits)?
                        };
                        if n > 11 {
                            return Err(invalid());
                        }
                        bits.take(n)?;
                    }
                    if band.end != 0 {
                        let mut scratch = 0;
                        let mask = if band.progressive {
                            &mut self.nonzero[c][index]
                        } else {
                            &mut scratch
                        };
                        band.ac(&mut bits, ac.ok_or_else(invalid)?, mask, &mut eob)?;
                    }
                }
            }
        }
        bits.align()?;
        if eob != 0 || !bits.data.is_empty() {
            return Err(invalid());
        }
        Ok(())
    }
}
