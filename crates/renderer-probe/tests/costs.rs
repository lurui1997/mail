//! What tables made by a rule cost next to the same content as plain tables.
use blitz_dom::DocumentConfig;
use blitz_html::HtmlDocument;
use blitz_traits::shell::{ColorScheme, Viewport};
use std::time::Instant;

fn cost(html: &str) -> (f64, usize) {
    let mut best = f64::MAX;
    let mut nodes = 0;
    for _ in 0..3 {
        let start = Instant::now();
        let mut doc = HtmlDocument::from_html(
            html,
            DocumentConfig {
                viewport: Some(Viewport::new(520, 900, 1.0, ColorScheme::Light)),
                ..Default::default()
            },
        );
        doc.resolve(0.0);
        best = best.min(start.elapsed().as_secs_f64() * 1000.0);
        nodes = doc.root_element().final_layout().size.height as usize;
    }
    (best, nodes)
}

#[test]
fn costs() {
    std::thread::Builder::new()
        .stack_size(256 << 20)
        .spawn(all_costs)
        .unwrap()
        .join()
        .unwrap();
}

fn say(name: &str, html: &str) {
    if std::env::var("ONLY").is_ok_and(|only| !only.split(',').any(|part| part == name)) {
        return;
    }
    let (ms, height) = cost(html);
    println!("COST {name}: {ms:.1} ms, {height} px");
}

fn all_costs() {
    let cells = "<td>Name of the thing</td><td>19.80</td>";
    let rows = |count: usize| format!("<tr>{cells}</tr>").repeat(count);
    let tables =
        |count: usize| format!("<table width='100%'><tr>{cells}</tr></table>").repeat(count);
    for count in [5000] {
        for (name, html) in [
            (
                "plain rows",
                format!("<table width='100%'>{}</table>", rows(count)),
            ),
            (
                "rows as tables",
                format!(
                    "<style>.t tr{{display:table;width:100%}}</style><table class=t width='100%'>{}</table>",
                    rows(count)
                ),
            ),
            (
                "rows as blocks",
                format!(
                    "<style>.t tr{{display:block}}</style><table class=t width='100%'>{}</table>",
                    rows(count)
                ),
            ),
            (
                "plain nested tables",
                format!(
                    "<table width='100%'><tr><td>{}</td></tr></table>",
                    tables(count)
                ),
            ),
        ] {
            say(&format!("{count} {name}"), &html);
        }
    }
    for depth in [50] {
        let nest =
            |open: &str, close: &str| format!("{}text{}", open.repeat(depth), close.repeat(depth));
        for (name, html) in [
            (
                "rows as tables",
                format!(
                    "<style>tr{{display:table;width:100%}}</style>{}",
                    nest("<table width='100%'><tr><td>", "</td></tr></table>")
                ),
            ),
            (
                "rows as blocks",
                format!(
                    "<style>tr{{display:block}}</style>{}",
                    nest("<table width='100%'><tr><td>", "</td></tr></table>")
                ),
            ),
            (
                "plain tables",
                nest(
                    "<table width='100%'><tr><td><table width='100%'><tr><td>",
                    "</td></tr></table></td></tr></table>",
                ),
            ),
            (
                "rows as tables without widths",
                format!(
                    "<style>tr{{display:table}}</style>{}",
                    nest("<table><tr><td>", "</td></tr></table>")
                ),
            ),
            (
                "plain tables without widths",
                nest(
                    "<table><tr><td><table><tr><td>",
                    "</td></tr></table></td></tr></table>",
                ),
            ),
        ] {
            say(&format!("{depth} deep {name}"), &html);
        }
    }
}

fn nested(kind: &str) -> String {
    let nest = |open: &str, close: &str, depth: usize| {
        format!("{}text{}", open.repeat(depth), close.repeat(depth))
    };
    let row = ("<table><tbody><tr><td>", "</td></tr></tbody></table>");
    match kind {
        "24 plain tables" => nest(row.0, row.1, 24),
        "24 with rows as tables" => {
            format!(
                "<style>tr{{display:table}}</style>{}",
                nest(row.0, row.1, 24)
            )
        }
        "24 with all parts as tables" => format!(
            "<style>tbody,tr,td{{display:table}}</style>{}",
            nest(row.0, row.1, 24)
        ),
        "96 cells" => nest("<div style='display:table-cell'>", "</div>", 96),
        "96 tables" => nest("<div style='display:table'>", "</div>", 96),
        "96 rows" => nest("<div style='display:table-row'>", "</div>", 96),
        _ => nest("<div>", "</div>", 96),
    }
}

/// The least stack each needs, by trying in processes of their own.
#[test]
fn stack() {
    if let Ok(kind) = std::env::var("KIND") {
        let size: usize = std::env::var("STACK").unwrap().parse().unwrap();
        std::thread::Builder::new()
            .stack_size(size << 10)
            .spawn(move || cost(&nested(&kind)))
            .unwrap()
            .join()
            .unwrap();
        return;
    }
    for kind in [
        "96 blocks",
        "24 plain tables",
        "24 with rows as tables",
        "24 with all parts as tables",
        "96 cells",
        "96 tables",
        "96 rows",
    ] {
        let fits = |size: usize| {
            std::process::Command::new(std::env::current_exe().unwrap())
                .args(["stack", "--exact"])
                .env("KIND", kind)
                .env("STACK", size.to_string())
                .output()
                .unwrap()
                .status
                .success()
        };
        let (mut low, mut high) = (128, 65536);
        while high - low > 64 {
            let middle = (low + high) / 2;
            if fits(middle) {
                high = middle;
            } else {
                low = middle;
            }
        }
        println!("STACK {kind}: {high} KB");
    }
}
