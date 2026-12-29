use ab_glyph::{Font, FontRef, Glyph, ScaleFont, point};
use std::sync::LazyLock;

pub(super) const WIDTH: i32 = 1080;
pub(super) const MAIN: Color = [245, 245, 245];
pub(super) const QUIET: Color = [154, 160, 166];
pub(super) const ACCENT: Color = [255, 107, 112];
type Color = [u8; 3];

static BOLD: LazyLock<FontRef<'static>> = LazyLock::new(|| {
    FontRef::try_from_slice(include_bytes!(
        "../../../src/whensclass/api/fonts/DejaVuSans-Bold.ttf"
    ))
    .expect("DejaVu Sans Bold")
});
static REGULAR: LazyLock<FontRef<'static>> = LazyLock::new(|| {
    FontRef::try_from_slice(include_bytes!(
        "../../../src/whensclass/api/fonts/DejaVuSans-Regular.ttf"
    ))
    .expect("DejaVu Sans")
});

#[derive(Clone, Copy)]
pub(super) struct Face(&'static LazyLock<FontRef<'static>>, i32);
pub(super) const fn bold(size: i32) -> Face {
    Face(&BOLD, size)
}
pub(super) const fn regular(size: i32) -> Face {
    Face(&REGULAR, size)
}

impl Face {
    fn layout(self, text: &str, mut glyph: impl FnMut(Glyph, usize, f32)) -> f32 {
        let font = &**self.0;
        let scale = self.1 as f32 * font.height_unscaled() / font.units_per_em().unwrap();
        let scaled = font.as_scaled(scale);
        let mut x = 0.0;
        let mut prev = None;
        for (index, c) in text.char_indices() {
            let id = scaled.glyph_id(c);
            if let Some(previous) = prev {
                x += scaled.kern(previous, id)
            }
            glyph(
                id.with_scale_and_position(scale, point(x, scaled.ascent().ceil())),
                index,
                x,
            );
            x += scaled.h_advance(id);
            prev = Some(id);
        }
        x
    }

    pub(super) fn width(self, text: &str) -> i32 {
        self.layout(text, |_, _, _| {}).ceil() as i32
    }

    pub(super) fn fit(self, text: &str, width: i32, force: bool) -> String {
        if !force && self.width(text) <= width {
            return text.into();
        }
        let text = text.trim_end_matches('…');
        let space = (width - self.width("…")) as f32;
        let mut end = 0;
        let full = self.layout(text, |_, index, x| {
            if x <= space {
                end = index
            }
        });
        let line = if full <= space { text } else { &text[..end] };
        format!("{}…", line.trim_end())
    }
}

pub(super) struct Canvas {
    rgb: Vec<u8>,
    height: i32,
}

impl Canvas {
    pub(super) fn new(height: i32) -> Self {
        Self {
            rgb: vec![0; (WIDTH * height * 3) as usize],
            height,
        }
    }

    pub(super) fn line(&mut self, left: i32, y: i32, width: i32, color: Color) {
        let start = ((y * WIDTH + left) * 3) as usize;
        for pixel in self.rgb[start..start + width as usize * 3].chunks_exact_mut(3) {
            pixel.copy_from_slice(&color);
        }
    }

    pub(super) fn card(&mut self, left: i32, top: i32, height: i32) {
        const R: i32 = 32;
        for i in 0..height {
            let dy = (R - i.min(height - 1 - i) - 1).max(0);
            let inset = R - (R * R - dy * dy).isqrt();
            let x = left + inset;
            self.line(x, top + i, WIDTH - 2 * x, [20; 3]);
        }
    }

    pub(super) fn text(&mut self, x: i32, y: i32, face: Face, color: Color, text: &str) {
        face.layout(text, |glyph, _, _| {
            let Some(outline) = face.0.outline_glyph(glyph) else {
                return;
            };
            let min = outline.px_bounds().min;
            outline.draw(|dx, dy, alpha| {
                let px = x + min.x as i32 + dx as i32;
                let py = y + min.y as i32 + dy as i32;
                if !(0..WIDTH).contains(&px) || !(0..self.height).contains(&py) {
                    return;
                }
                let at = ((py * WIDTH + px) * 3) as usize;
                for (p, value) in self.rgb[at..at + 3].iter_mut().zip(color) {
                    *p = (*p as f32 * (1.0 - alpha) + value as f32 * alpha).round() as u8;
                }
            });
        });
    }

    pub(super) fn encode(self) -> Result<Vec<u8>, png::EncodingError> {
        let mut data = Vec::new();
        let mut encoder = png::Encoder::new(&mut data, WIDTH as u32, self.height as u32);
        encoder.set_color(png::ColorType::Rgb);
        encoder.set_depth(png::BitDepth::Eight);
        encoder.set_compression(png::Compression::Fast);
        let mut writer = encoder.write_header()?;
        writer.write_image_data(&self.rgb)?;
        writer.finish()?;
        Ok(data)
    }
}
