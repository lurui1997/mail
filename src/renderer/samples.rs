use super::*;
use blitz_dom::util::Color;
use std::cell::RefCell;

thread_local! {
    static WHERE: RefCell<String> = const { RefCell::new(String::new()) };
}

fn watch() {
    std::panic::set_hook(Box::new(|info| {
        let place = info.location().map(ToString::to_string).unwrap_or_default();
        let what = info
            .payload()
            .downcast_ref::<String>()
            .cloned()
            .or_else(|| {
                info.payload()
                    .downcast_ref::<&str>()
                    .map(|s| (*s).to_owned())
            })
            .unwrap_or_default();
        WHERE.with(|w| {
            if w.borrow().is_empty() {
                *w.borrow_mut() = format!("{place}: {what}");
            }
        });
    }));
}

fn dark() -> EmailAppearance {
    EmailAppearance {
        original: false,
        dark: true,
        background: Color::from_rgb8(24, 25, 26),
        foreground: Color::from_rgb8(243, 243, 242),
        link: Color::from_rgb8(92, 163, 255),
    }
}

/// The reader's own way: laid out at its size, fitted, painted.
fn show(html: &str, width: u32, scale: f32, look: Option<EmailAppearance>, name: &str) -> String {
    WHERE.with(|w| w.borrow_mut().clear());
    let runtime = tokio::runtime::Runtime::new().unwrap();
    let mut r = GpuEmailRenderer::default();
    r.configure_resources(runtime.handle().clone(), false)
        .unwrap();
    r.set_appearance(look.unwrap_or_default());
    r.set_auto_fit(true);
    r.prepare_for(width as _, 900 as _, scale);
    let email = match r.prepare_email_html(html, false) {
        Ok(email) => email,
        Err(error) => return format!("NOT LAID OUT {error} at {}", place()),
    };
    let text = email.plain_text.trim().chars().count();
    let done = std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| {
        r.set_email(email);
        for _ in 0..200 {
            runtime.block_on(async { tokio::time::sleep(Duration::from_millis(5)).await });
            r.poll_resources();
        }
        r.render_cpu_if_needed(width, 900, scale)
    }));
    let loaded = r.email.as_ref().map_or(0, |email| {
        let images = email.document.query_selector_all("img").unwrap();
        images
            .iter()
            .filter_map(|id| {
                email
                    .document
                    .get_node(*id)?
                    .element_data()?
                    .raster_image_data()
            })
            .count()
    });
    let Ok(Ok(Some(shown))) = done else {
        return format!("NOT PAINTED at {}", place());
    };
    let picture = shown.picture();
    let first = picture.as_bytes()[..4].to_vec();
    let other = picture
        .as_bytes()
        .as_chunks::<4>()
        .0
        .iter()
        .filter(|p| p[..] != first[..])
        .count();
    if !name.is_empty() {
        let image = image::RgbaImage::from_raw(
            picture.width(),
            picture.height(),
            picture.as_bytes().to_vec(),
        )
        .unwrap();
        let mut png = std::io::Cursor::new(Vec::new());
        image::DynamicImage::ImageRgba8(image)
            .to_rgb8()
            .write_to(&mut png, image::ImageFormat::Png)
            .unwrap();
        let text =
            base64::Engine::encode(&base64::engine::general_purpose::STANDARD, png.into_inner());
        for line in text.as_bytes().chunks(3000) {
            println!("PNG-{name} {}", std::str::from_utf8(line).unwrap());
        }
    }
    format!(
        "zoom {:.2}, {}x{} px, {other} painted, {loaded} pictures, {text} characters, notice {:?}",
        r.zoom, shown.width, shown.height, r.notice
    )
}

fn place() -> String {
    WHERE.with(|w| w.borrow().clone())
}

const SAMPLES: [(&str, &str, &str); 2] = [
    (
        "one",
        include_str!("samples/one.html"),
        include_str!("samples/one-list.txt"),
    ),
    (
        "two",
        include_str!("samples/two.html"),
        include_str!("samples/two-list.txt"),
    ),
];

#[test]
fn with_pictures() {
    watch();
    for (name, html, list) in SAMPLES {
        let mut clean = flectar_mail_core::mime::sanitize_html(html);
        for line in list.lines() {
            let (web, data) = line.split_once(' ').unwrap();
            assert!(clean.contains(web), "{name} has lost {web}");
            clean = clean.replace(web, data);
        }
        for width in [360, 520, 599, 601, 760] {
            for scale in [1.0, 1.25] {
                for (look, colors) in [("light", None), ("dark", Some(dark()))] {
                    let file = if [520, 760].contains(&width) && scale == 1.0 {
                        format!("{name}-{width}-{look}")
                    } else {
                        String::new()
                    };
                    println!(
                        "RESULT {name} {width} {scale} {look} pictures: {}",
                        show(&clean, width, scale, colors, &file)
                    );
                }
            }
        }
    }
}

/// The pictures of `NAMES`, or a number that stands for the picture of each.
#[test]
fn set() {
    use std::hash::{Hash, Hasher};
    let folder = concat!(env!("CARGO_MANIFEST_DIR"), "/src/renderer/samples/set");
    let wanted = include_str!("samples/wanted.txt");
    let mut names: Vec<_> = std::fs::read_dir(folder)
        .unwrap()
        .map(|entry| entry.unwrap().path())
        .collect();
    names.sort();
    std::thread::scope(|scope| {
        for part in names.chunks(names.len().div_ceil(4)) {
            scope.spawn(move || {
                for path in part {
                    let name = path.file_stem().unwrap().to_str().unwrap();
                    if !wanted.is_empty() && !wanted.lines().any(|line| line == name) {
                        continue;
                    }
                    let html = std::fs::read_to_string(path).unwrap();
                    let html = flectar_mail_core::mime::sanitize_html(&html);
                    for width in [360, 520, 760] {
                        let mut r = GpuEmailRenderer::default();
                        r.set_auto_fit(true);
                        r.prepare_for(width as _, 900 as _, 1.0);
                        let Ok(email) = r.prepare_email_html(&html, false) else {
                            println!("SET {name} {width} not laid out");
                            continue;
                        };
                        r.set_email(email);
                        let Ok(Some(shown)) = r.render_cpu_if_needed(width, 900, 1.0) else {
                            println!("SET {name} {width} not painted");
                            continue;
                        };
                        let picture = shown.picture();
                        let mut hash = std::collections::hash_map::DefaultHasher::new();
                        picture.as_bytes().hash(&mut hash);
                        println!(
                            "SET {name} {width} {}x{} {:x}",
                            shown.width,
                            shown.height,
                            hash.finish()
                        );
                        if wanted.is_empty() {
                            continue;
                        }
                        let image = image::RgbaImage::from_raw(
                            picture.width(),
                            picture.height(),
                            picture.as_bytes().to_vec(),
                        )
                        .unwrap();
                        let mut png = std::io::Cursor::new(Vec::new());
                        image::DynamicImage::ImageRgba8(image)
                            .to_rgb8()
                            .write_to(&mut png, image::ImageFormat::Png)
                            .unwrap();
                        let text = base64::Engine::encode(
                            &base64::engine::general_purpose::STANDARD,
                            png.into_inner(),
                        );
                        for line in text.as_bytes().chunks(3000) {
                            println!("PNG-{name}-{width} {}", std::str::from_utf8(line).unwrap());
                        }
                    }
                }
            });
        }
    });
}
