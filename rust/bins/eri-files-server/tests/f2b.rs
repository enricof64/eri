// SPDX-License-Identifier: MPL-2.0
//! F2b over real HTTP: thumbnails of GIF/TIFF/BMP, the Office viewer, and the bounds on both, with the isolation
//! between spaces. The harness is the one of `f2.rs` (kept apart so the two files never conflict).

use eri_files_core::httpc;
use eri_files_core::{Actor, Base, Put, Store, StoreConfig};
use eri_files_server::config::Config;
use eri_files_server::{App, router};
use std::path::PathBuf;
use std::sync::Arc;
use std::time::Duration;

struct Srv {
    base: String,
    app: Arc<App>,
    store: Arc<Store>,
    dir: PathBuf,
    alice: String,
    bob: String,
    _rt: tokio::runtime::Runtime,
}

fn put(store: &Store, space: &str, path: &str, data: &[u8]) -> [u8; 16] {
    let sp = store.space(space).unwrap();
    let st = store.stage_path(&sp);
    std::fs::write(&st, data).unwrap();
    let a = Actor::new("test");
    let rel: Vec<String> = path.split('/').map(str::to_owned).collect();
    store
        .commit_put(&sp, &rel, &st, &Put::new(&Base::Any, &a))
        .unwrap()
        .uid
}

fn uid_str(u: &[u8; 16]) -> String {
    uuid_like(u)
}
fn uuid_like(u: &[u8; 16]) -> String {
    let h = eri_files_core::model::hex(u);
    format!(
        "{}-{}-{}-{}-{}",
        &h[..8],
        &h[8..12],
        &h[12..16],
        &h[16..20],
        &h[20..]
    )
}

fn start(workers: &str, trusted: bool) -> Srv {
    let dir = std::env::var_os("ERI_FILES_TEST_TMP")
        .map(PathBuf::from)
        .unwrap_or_else(std::env::temp_dir)
        .join(format!(
            "erif-f2-{}-{}",
            std::process::id(),
            std::time::SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH)
                .unwrap()
                .as_nanos()
        ));
    std::fs::create_dir_all(&dir).unwrap();
    let map = dir.join("identity.json");
    std::fs::write(
        &map,
        r#"{"alice@example.com":"alice","bob@example.com":"bob"}"#,
    )
    .unwrap();
    let vol = format!("main={}", dir.join("vol").display());
    let mapp = map.display().to_string();
    let cfg = Config::from_source(
        &[
            ("ERI_FILES_VOLUMES", vol.as_str()),
            ("ERI_FILES_RESERVE_MB", "0"),
            ("ERI_FILES_THUMB_WORKERS", workers),
            ("ERI_FILES_IDENTITY_MAP_FILE", mapp.as_str()),
            ("ERI_FILES_IDENTITY_SHARED_SCOPES", "family"),
        ][..],
    )
    .unwrap();
    std::fs::create_dir_all(dir.join("vol")).unwrap();
    let store = Arc::new(Store::open(cfg.volumes.clone(), StoreConfig::default()).unwrap());
    for (n, scope) in [
        ("personal-alice", "alice"),
        ("personal-bob", "bob"),
        ("family-home", "family"),
    ] {
        store.add_space(n, "personal", scope, "main", None).unwrap();
    }
    let (alice, bob) = (
        eri_files_server::auth::new_token().unwrap(),
        eri_files_server::auth::new_token().unwrap(),
    );
    store.add_device("alice-phone", "alice", &alice).unwrap();
    store.add_device("bob-phone", "bob", &bob).unwrap();
    let app = Arc::new(App::new(store.clone(), cfg, Default::default()));
    let rt = tokio::runtime::Builder::new_multi_thread()
        .worker_threads(2)
        .enable_all()
        .build()
        .unwrap();
    let l = rt
        .block_on(tokio::net::TcpListener::bind("127.0.0.1:0"))
        .unwrap();
    let addr = l.local_addr().unwrap();
    let a2 = app.clone();
    rt.spawn(async move {
        let _ = axum::serve(l, router(a2, trusted)).await;
    });
    Srv {
        base: format!("http://{addr}"),
        app,
        store,
        dir,
        alice,
        bob,
        _rt: rt,
    }
}

fn get(s: &Srv, token: &str, path: &str) -> httpc::Resp {
    get_h(s, &[("Authorization", &format!("Bearer {token}"))], path)
}
fn get_h(s: &Srv, h: &[(&str, &str)], path: &str) -> httpc::Resp {
    httpc::request(
        "GET",
        &format!("{}{path}", s.base),
        h,
        b"",
        Duration::from_secs(30),
        32 * 1024 * 1024,
    )
    .unwrap()
}
fn json(r: &httpc::Resp) -> serde_json::Value {
    serde_json::from_slice(&r.body).unwrap_or_default()
}

impl Drop for Srv {
    fn drop(&mut self) {
        let _ = std::fs::remove_dir_all(&self.dir);
    }
}

// ---- fixtures -------------------------------------------------------------------------------------------

fn pkg(files: &[(&str, &[u8])]) -> Vec<u8> {
    use std::io::Write;
    let mut z = zip::ZipWriter::new(std::io::Cursor::new(Vec::new()));
    let o = zip::write::SimpleFileOptions::default()
        .compression_method(zip::CompressionMethod::Deflated);
    for (n, b) in files {
        z.start_file(*n, o).unwrap();
        z.write_all(b).unwrap();
    }
    z.finish().unwrap().into_inner()
}

fn preview_of(s: &Srv, who: &str, space: &str, u: &[u8; 16]) -> httpc::Resp {
    get(
        s,
        who,
        &format!("/v1/files/{space}/items/{}/preview", uid_str(u)),
    )
}
fn alice_preview(s: &Srv, u: &[u8; 16]) -> httpc::Resp {
    preview_of(s, &s.alice, "personal-alice", u)
}
fn thumb_of(s: &Srv, u: &[u8; 16]) -> httpc::Resp {
    get(
        s,
        &s.alice,
        &format!(
            "/v1/files/personal-alice/items/{}/thumb?size=128",
            uid_str(u)
        ),
    )
}

const W: &str = "xmlns:w=\"http://schemas.openxmlformats.org/wordprocessingml/2006/main\"";

fn docx_bytes() -> Vec<u8> {
    let doc = format!(
        "<?xml version=\"1.0\"?><w:document {W}><w:body>\
         <w:p><w:pPr><w:pStyle w:val=\"Heading1\"/></w:pPr><w:r><w:t>Quarterly &amp; plan</w:t></w:r></w:p>\
         <w:p><w:r><w:t>Hello </w:t></w:r><w:r><w:t>&lt;script&gt;alert(1)&lt;/script&gt;</w:t></w:r></w:p>\
         <w:p><w:pPr><w:numPr><w:ilvl w:val=\"0\"/><w:numId w:val=\"3\"/></w:numPr></w:pPr><w:r><w:t>first point</w:t></w:r></w:p>\
         <w:p><w:r><w:drawing/></w:r></w:p>\
         <w:p><w:r><w:delText>deleted</w:delText></w:r><w:r><w:instrText> HYPERLINK \"http://example.com\" </w:instrText></w:r></w:p>\
         <w:tbl><w:tr><w:tc><w:p><w:r><w:t>A1</w:t></w:r></w:p></w:tc><w:tc><w:p><w:r><w:t>B1</w:t></w:r></w:p></w:tc></w:tr>\
         <w:tr><w:tc><w:p><w:r><w:t>A2</w:t></w:r></w:p></w:tc><w:tc><w:p/></w:tc></w:tr></w:tbl>\
         </w:body></w:document>"
    );
    pkg(&[
        ("[Content_Types].xml", b"<Types/>"),
        ("word/document.xml", doc.as_bytes()),
        // a macro project: never opened, whatever it holds
        ("word/vbaProject.bin", b"AutoOpen: shell evil"),
    ])
}

fn xlsx_bytes(rows: usize, cols: usize) -> Vec<u8> {
    let ns = "xmlns=\"http://schemas.openxmlformats.org/spreadsheetml/2006/main\" xmlns:r=\"http://schemas.openxmlformats.org/officeDocument/2006/relationships\"";
    let wb = format!(
        "<workbook {ns}><sheets><sheet name=\"Data &amp; more\" sheetId=\"1\" r:id=\"rId1\"/>\
         <sheet name=\"Secret\" sheetId=\"2\" state=\"hidden\" r:id=\"rId2\"/></sheets></workbook>"
    );
    let rel = "<Relationships xmlns=\"x\"><Relationship Id=\"rId1\" Target=\"worksheets/sheet1.xml\"/>\
               <Relationship Id=\"rId2\" Target=\"/xl/worksheets/sheet2.xml\"/></Relationships>";
    let ss =
        format!("<sst {ns}><si><t>Name</t></si><si><r><t>Sc</t></r><r><t>ore</t></r></si></sst>");
    let mut sheet = format!("<worksheet {ns}><sheetData>");
    sheet.push_str("<row r=\"1\"><c r=\"A1\" t=\"s\"><v>0</v></c><c r=\"B1\" t=\"s\"><v>1</v></c><c r=\"D1\" t=\"b\"><v>1</v></c></row>");
    for r in 2..=rows {
        sheet.push_str(&format!("<row r=\"{r}\">"));
        for c in 0..cols {
            let col = if c < 26 {
                ((b'A' + c as u8) as char).to_string()
            } else {
                format!("A{}", (b'A' + (c - 26) as u8) as char)
            };
            sheet.push_str(&format!("<c r=\"{col}{r}\"><v>{}</v></c>", r * 10 + c));
        }
        sheet.push_str("</row>");
    }
    sheet.push_str("</sheetData></worksheet>");
    pkg(&[
        ("xl/workbook.xml", wb.as_bytes()),
        ("xl/_rels/workbook.xml.rels", rel.as_bytes()),
        ("xl/sharedStrings.xml", ss.as_bytes()),
        ("xl/worksheets/sheet1.xml", sheet.as_bytes()),
        ("xl/worksheets/sheet2.xml", b"<worksheet><sheetData><row r=\"1\"><c r=\"A1\" t=\"inlineStr\"><is><t>hidden words</t></is></c></row></sheetData></worksheet>"),
    ])
}

fn gif_two_frames() -> Vec<u8> {
    use image::codecs::gif::GifEncoder;
    let mut out = Vec::new();
    {
        let mut enc = GifEncoder::new(&mut out);
        for c in [[255u8, 0, 0, 255], [0, 0, 255, 255]] {
            let img = image::RgbaImage::from_pixel(32, 32, image::Rgba(c));
            enc.encode_frame(image::Frame::new(img)).unwrap();
        }
    }
    out
}

fn encoded(fmt: image::ImageFormat) -> Vec<u8> {
    let mut out = std::io::Cursor::new(Vec::new());
    image::DynamicImage::ImageRgb8(image::RgbImage::from_pixel(
        300,
        200,
        image::Rgb([200, 30, 30]),
    ))
    .write_to(&mut out, fmt)
    .unwrap();
    out.into_inner()
}

#[test]
fn gif_tiff_and_bmp_have_jpeg_thumbnails_and_a_gif_shows_its_first_frame() {
    let s = start("2", false);
    let gif = put(&s.store, "personal-alice", "anim.gif", &gif_two_frames());
    let tif = put(
        &s.store,
        "personal-alice",
        "scan.TIF",
        &encoded(image::ImageFormat::Tiff),
    );
    let bmp = put(
        &s.store,
        "personal-alice",
        "old.bmp",
        &encoded(image::ImageFormat::Bmp),
    );
    for u in [&gif, &tif, &bmp] {
        let r = thumb_of(&s, u);
        assert_eq!(r.status, 200);
        assert_eq!(r.header("content-type"), Some("image/jpeg"));
        assert!(
            r.header("content-security-policy")
                .unwrap()
                .contains("sandbox")
        );
        assert_eq!(r.header("x-content-type-options"), Some("nosniff"));
        assert!(image::load_from_memory_with_format(&r.body, image::ImageFormat::Jpeg).is_ok());
    }
    // the first frame is red, the second blue
    let t = image::load_from_memory(&thumb_of(&s, &gif).body)
        .unwrap()
        .to_rgb8();
    let p = t.get_pixel(t.width() / 2, t.height() / 2);
    assert!(p[0] > 200 && p[2] < 60, "first frame expected, got {p:?}");
    // the preview of a TIFF is a JPEG too
    let r = alice_preview(&s, &tif);
    assert_eq!((r.status, r.header("x-preview-kind")), (200, Some("image")));
}

#[test]
fn a_bmp_or_gif_that_declares_a_huge_picture_is_refused_before_decoding() {
    let s = start("2", false);
    // BMP header: 30,000 x 30,000, 24 bit, with no pixel data at all
    let mut bmp = Vec::new();
    bmp.extend_from_slice(b"BM");
    bmp.extend_from_slice(&[0; 8]);
    bmp.extend_from_slice(&54u32.to_le_bytes());
    bmp.extend_from_slice(&40u32.to_le_bytes());
    bmp.extend_from_slice(&30_000i32.to_le_bytes());
    bmp.extend_from_slice(&30_000i32.to_le_bytes());
    bmp.extend_from_slice(&1u16.to_le_bytes());
    bmp.extend_from_slice(&24u16.to_le_bytes());
    bmp.extend_from_slice(&[0; 24]);
    let mut gif = b"GIF89a".to_vec();
    gif.extend_from_slice(&30_000u16.to_le_bytes());
    gif.extend_from_slice(&30_000u16.to_le_bytes());
    // no colour table, one 1x1 frame, trailer: a well-formed file whose screen is 30,000 x 30,000
    gif.extend_from_slice(&[
        0x00, 0, 0, 0x2c, 0, 0, 0, 0, 1, 0, 1, 0, 0, 2, 2, 0x4c, 0x01, 0, 0x3b,
    ]);
    let b = put(&s.store, "personal-alice", "bomb.bmp", &bmp);
    let g = put(&s.store, "personal-alice", "bomb.gif", &gif);
    let t = put(&s.store, "personal-alice", "fake.tiff", b"II*\0\x08\0\0\0");
    // the BMP is refused either from its header (422) or because the crafted header is not a valid one (415)
    assert!([415, 422].contains(&thumb_of(&s, &b).status));
    assert_eq!(thumb_of(&s, &g).status, 422);
    assert_ne!(thumb_of(&s, &t).status, 200);
    assert_eq!(
        s.app
            .media
            .decoded
            .load(std::sync::atomic::Ordering::SeqCst),
        0
    );
}

#[test]
fn heic_avif_and_old_binary_office_have_no_preview() {
    let s = start("2", false);
    for n in [
        "a.heic", "a.heif", "a.avif", "old.doc", "old.xls", "old.ppt",
    ] {
        let u = put(&s.store, "personal-alice", n, b"\0\0\0\x18ftypheic");
        assert_eq!(thumb_of(&s, &u).status, 415, "{n}");
        assert_eq!(alice_preview(&s, &u).status, 415, "{n}");
    }
}

#[test]
fn a_docx_is_read_as_text_structure_with_no_markup_macros_or_pictures() {
    let s = start("2", false);
    let u = put(&s.store, "personal-alice", "plan.docx", &docx_bytes());
    let r = alice_preview(&s, &u);
    assert_eq!(r.status, 200);
    assert_eq!(r.header("x-preview-kind"), Some("office"));
    assert_eq!(r.header("content-type"), Some("application/json"));
    assert!(
        r.header("content-security-policy")
            .unwrap()
            .contains("sandbox")
    );
    assert_eq!(r.header("x-content-type-options"), Some("nosniff"));
    let j = json(&r);
    assert_eq!(j["format"], "docx");
    assert_eq!(j["truncated"], false);
    let b = j["blocks"].as_array().unwrap();
    assert_eq!(
        (
            b[0]["t"].as_str(),
            b[0]["level"].as_u64(),
            b[0]["text"].as_str()
        ),
        (Some("heading"), Some(1), Some("Quarterly & plan"))
    );
    // markup in a text node stays text: the page escapes it, nothing here interprets it
    assert_eq!(b[1]["text"], "Hello <script>alert(1)</script>");
    assert_eq!(
        (b[2]["t"].as_str(), b[2]["text"].as_str()),
        (Some("item"), Some("first point"))
    );
    assert_eq!(b[3]["t"], "image");
    // deleted text and field codes are not shown; the macro part is not even read
    assert_eq!(b[4]["t"], "table");
    assert_eq!(b[4]["rows"], serde_json::json!([["A1", "B1"], ["A2", ""]]));
    assert_eq!(b.len(), 5);
    let all = r.text();
    assert!(!all.contains("deleted") && !all.contains("HYPERLINK") && !all.contains("evil"));
}

#[test]
fn an_xlsx_is_a_bounded_table_with_shared_strings_booleans_and_no_hidden_sheet() {
    let s = start("2", false);
    let u = put(
        &s.store,
        "personal-alice",
        "data.xlsx",
        &xlsx_bytes(500, 60),
    );
    let j = json(&alice_preview(&s, &u));
    let b = j["blocks"].as_array().unwrap();
    assert_eq!(b.len(), 1, "the hidden sheet is not listed");
    let t = &b[0];
    assert_eq!(t["name"], "Data & more");
    let rows = t["rows"].as_array().unwrap();
    assert_eq!(rows.len(), 200, "at most 200 rows");
    assert_eq!(t["more_rows"], true);
    assert_eq!(t["more_cols"], true);
    assert_eq!(
        rows[0].as_array().unwrap()[..4],
        [
            serde_json::json!("Name"),
            "Score".into(),
            "".into(),
            "TRUE".into()
        ]
    );
    assert!(rows[1].as_array().unwrap().len() <= 40);
    assert!(!j.to_string().contains("hidden words"));
    // a small one is complete and says so
    let u = put(&s.store, "personal-alice", "small.xlsx", &xlsx_bytes(3, 2));
    let t = &json(&alice_preview(&s, &u))["blocks"][0];
    assert_eq!(
        (t["more_rows"].as_bool(), t["more_cols"].as_bool()),
        (Some(false), Some(false))
    );
    assert_eq!(t["rows"][1], serde_json::json!(["20", "21"]));
}

#[test]
fn a_pptx_follows_the_slide_order_not_the_file_numbers() {
    let s = start("2", false);
    let a = "xmlns:a=\"http://schemas.openxmlformats.org/drawingml/2006/main\" xmlns:p=\"http://schemas.openxmlformats.org/presentationml/2006/main\" xmlns:r=\"r\"";
    let slide = |title: &str, body: &str| {
        format!(
            "<p:sld {a}><p:cSld><p:spTree><p:sp><p:nvSpPr><p:nvPr><p:ph type=\"title\"/></p:nvPr></p:nvSpPr><p:txBody><a:p><a:r><a:t>{title}</a:t></a:r></a:p></p:txBody></p:sp>\
         <p:sp><p:txBody><a:p><a:r><a:t>{body}</a:t></a:r></a:p></p:txBody></p:sp><p:pic/></p:spTree></p:cSld></p:sld>"
        )
    };
    let pres = format!(
        "<p:presentation {a}><p:sldIdLst><p:sldId id=\"1\" r:id=\"rId2\"/><p:sldId id=\"2\" r:id=\"rId1\"/></p:sldIdLst></p:presentation>"
    );
    let rel = "<Relationships><Relationship Id=\"rId1\" Target=\"slides/slide1.xml\"/><Relationship Id=\"rId2\" Target=\"slides/slide2.xml\"/></Relationships>";
    let (s1, s2) = (slide("File one", "body one"), slide("File two", "body two"));
    let bytes = pkg(&[
        ("ppt/presentation.xml", pres.as_bytes()),
        ("ppt/_rels/presentation.xml.rels", rel.as_bytes()),
        ("ppt/slides/slide1.xml", s1.as_bytes()),
        ("ppt/slides/slide2.xml", s2.as_bytes()),
    ]);
    let u = put(&s.store, "personal-alice", "deck.pptx", &bytes);
    let j = json(&alice_preview(&s, &u));
    let texts: Vec<String> = j["blocks"]
        .as_array()
        .unwrap()
        .iter()
        .map(|b| {
            let rest = b["text"]
                .as_str()
                .map(str::to_owned)
                .or_else(|| b["n"].as_u64().map(|n| n.to_string()));
            format!("{}:{}", b["t"].as_str().unwrap(), rest.unwrap_or_default())
        })
        .collect();
    assert_eq!(
        texts,
        [
            "slide:1",
            "heading:File two",
            "para:body two",
            "image:",
            "slide:2",
            "heading:File one",
            "para:body one",
            "image:"
        ]
    );
}

fn odf(main: &str, content: &str) -> Vec<u8> {
    pkg(&[
        ("mimetype", main.as_bytes()),
        ("content.xml", content.as_bytes()),
    ])
}
const OO: &str = "xmlns:office=\"o\" xmlns:text=\"t\" xmlns:table=\"tb\" xmlns:draw=\"d\"";

#[test]
fn odt_ods_and_odp_are_read_and_a_million_repeated_empty_rows_cost_nothing() {
    let s = start("2", false);
    let odt = odf(
        "application/vnd.oasis.opendocument.text",
        &format!(
            "<office:document-content {OO}><office:body><office:text>\
         <text:h text:outline-level=\"2\">Intro</text:h><text:p>one<text:s text:c=\"2\"/>two<text:line-break/>three</text:p>\
         <text:list><text:list-item><text:p>bullet</text:p></text:list-item></text:list>\
         <text:p>x<office:annotation><text:p>private comment</text:p></office:annotation></text:p>\
         <draw:frame><draw:image/></draw:frame></office:text></office:body></office:document-content>"
        ),
    );
    let ods = odf(
        "application/vnd.oasis.opendocument.spreadsheet",
        &format!(
            "<office:document-content {OO}><office:body><office:spreadsheet><table:table table:name=\"S1\">\
         <table:table-row><table:table-cell><text:p>a</text:p></table:table-cell><table:table-cell table:number-columns-repeated=\"1000\"/></table:table-row>\
         <table:table-row table:number-rows-repeated=\"1048576\"><table:table-cell table:number-columns-repeated=\"16384\"/></table:table-row>\
         </table:table></office:spreadsheet></office:body></office:document-content>"
        ),
    );
    let odp = odf(
        "application/vnd.oasis.opendocument.presentation",
        &format!(
            "<office:document-content {OO}><office:body><office:presentation><draw:page><draw:frame><text:p>slide text</text:p></draw:frame>\
         <office:notes><text:p>speaker secret</text:p></office:notes></draw:page></office:presentation></office:body></office:document-content>"
        ),
    );
    let t0 = std::time::Instant::now();
    let a = put(&s.store, "personal-alice", "a.odt", &odt);
    let b = put(&s.store, "personal-alice", "b.ods", &ods);
    let c = put(&s.store, "personal-alice", "c.odp", &odp);
    let ja = json(&alice_preview(&s, &a));
    let ba = ja["blocks"].as_array().unwrap();
    assert_eq!(
        (ba[0]["t"].as_str(), ba[0]["level"].as_u64()),
        (Some("heading"), Some(2))
    );
    assert_eq!(ba[1]["text"], "one two three");
    assert_eq!(ba[2]["t"], "item");
    assert_eq!(ba[3]["text"], "x");
    assert_eq!(ba[4]["t"], "image");
    assert!(!ja.to_string().contains("private comment"));
    let jb = json(&alice_preview(&s, &b));
    assert_eq!(jb["blocks"][0]["name"], "S1");
    assert_eq!(
        jb["blocks"][0]["rows"],
        serde_json::json!([["a"]]),
        "trailing empty cells and rows are not built"
    );
    let jc = json(&alice_preview(&s, &c));
    assert_eq!(jc["blocks"][0], serde_json::json!({"t": "slide", "n": 1}));
    assert_eq!(jc["blocks"][1]["text"], "slide text");
    assert!(!jc.to_string().contains("speaker secret"));
    assert!(t0.elapsed() < Duration::from_secs(10));
}

#[test]
fn hostile_packages_are_refused_or_cut_never_expanded() {
    let s = start("2", false);
    // 1. a DOCTYPE (billion laughs): refused, nothing expanded
    let laughs = format!(
        "<?xml version=\"1.0\"?><!DOCTYPE x [<!ENTITY a \"aaaaaaaaaa\"><!ENTITY b \"&a;&a;&a;&a;&a;&a;&a;&a;&a;&a;\">]><w:document {W}><w:body><w:p><w:r><w:t>&b;</w:t></w:r></w:p></w:body></w:document>"
    );
    let u = put(
        &s.store,
        "personal-alice",
        "laughs.docx",
        &pkg(&[("word/document.xml", laughs.as_bytes())]),
    );
    assert_eq!(alice_preview(&s, &u).status, 415);
    // 2. a zip bomb: 200 MB of zeros in one part (a few hundred KB packed)
    let zeros = vec![b' '; 200 * 1024 * 1024];
    let bomb = pkg(&[("word/document.xml", &zeros)]);
    assert!(
        bomb.len() < 1024 * 1024,
        "the fixture really is a bomb ({} bytes)",
        bomb.len()
    );
    let u = put(&s.store, "personal-alice", "bomb.docx", &bomb);
    assert_eq!(alice_preview(&s, &u).status, 422);
    // 3. a package whose main part is missing, a file that is not a zip, a legacy name with a zip inside
    let u = put(
        &s.store,
        "personal-alice",
        "empty.docx",
        &pkg(&[("other.xml", b"<a/>")]),
    );
    assert_eq!(alice_preview(&s, &u).status, 415);
    let u = put(
        &s.store,
        "personal-alice",
        "text.docx",
        b"plain text, not a package",
    );
    assert_eq!(alice_preview(&s, &u).status, 415);
    // 4. millions of paragraphs: cut, bounded answer, quickly
    let mut big = format!("<w:document {W}><w:body>");
    big.push_str(&"<w:p><w:r><w:t>lorem ipsum dolor sit amet</w:t></w:r></w:p>".repeat(200_000));
    big.push_str("</w:body></w:document>");
    let u = put(
        &s.store,
        "personal-alice",
        "big.docx",
        &pkg(&[("word/document.xml", big.as_bytes())]),
    );
    let t0 = std::time::Instant::now();
    let r = alice_preview(&s, &u);
    assert_eq!(r.status, 200);
    let j = json(&r);
    assert_eq!(j["truncated"], true);
    assert!(j["blocks"].as_array().unwrap().len() <= 4000);
    assert!(r.body.len() < 1_000_000);
    assert!(t0.elapsed() < Duration::from_secs(10));
}

#[test]
fn office_previews_never_cross_spaces_and_share_the_decode_workers() {
    let s = start("1", false);
    let bob = put(&s.store, "personal-bob", "secret.docx", &docx_bytes());
    for (space, who) in [("personal-alice", &s.alice), ("personal-bob", &s.alice)] {
        let r = preview_of(&s, who, space, &bob);
        assert_eq!(r.status, 404, "{space}");
        assert!(!r.text().contains("Quarterly"));
    }
    assert_eq!(preview_of(&s, &s.bob, "personal-bob", &bob).status, 200);
    // an unauthenticated caller gets nothing
    let r = get_h(
        &s,
        &[],
        &format!("/v1/files/personal-bob/items/{}/preview", uid_str(&bob)),
    );
    assert!(r.status == 401 || r.status == 403 || r.status == 404);
    assert!(s.app.media.peak.load(std::sync::atomic::Ordering::SeqCst) <= 1);
    // a revalidation costs no parse
    let r = preview_of(&s, &s.bob, "personal-bob", &bob);
    let etag = r.header("etag").unwrap().to_owned();
    let started = s
        .app
        .media
        .started
        .load(std::sync::atomic::Ordering::SeqCst);
    let r = get_h(
        &s,
        &[
            ("Authorization", &format!("Bearer {}", s.bob)),
            ("If-None-Match", &etag),
        ],
        &format!("/v1/files/personal-bob/items/{}/preview", uid_str(&bob)),
    );
    assert_eq!(r.status, 304);
    assert_eq!(
        s.app
            .media
            .started
            .load(std::sync::atomic::Ordering::SeqCst),
        started
    );
}

#[test]
fn a_pdf_is_left_to_the_browser() {
    let s = start("2", false);
    let u = put(&s.store, "personal-alice", "doc.pdf", b"%PDF-1.4\n");
    let r = alice_preview(&s, &u);
    assert_eq!(r.status, 415);
    assert!(r.text().contains("client_render"));
    // and the bytes the browser fetches are an attachment that is never sniffed
    let c = get(
        &s,
        &s.alice,
        &format!("/v1/files/personal-alice/items/{}/content", uid_str(&u)),
    );
    assert_eq!(c.status, 200);
    assert_eq!(c.header("x-content-type-options"), Some("nosniff"));
    assert!(
        c.header("content-disposition")
            .unwrap()
            .starts_with("attachment")
    );
    assert_eq!(c.header("content-type"), Some("application/octet-stream"));
}
