// SPDX-License-Identifier: MPL-2.0
//! Blank office documents for the "New document" button of the apps (`POST /v1/files/{space}/office/new`).
//!
//! The three files are generated here from the public package formats (ECMA-376 parts written out by hand, the smallest set
//! that word processors, spreadsheets and presentation editors open); no third-party template file is copied. Everything is
//! plain strings and one `zip` writer, so the output is deterministic and small (about 1 KB each).

use std::io::{Cursor, Write};
use zip::CompressionMethod;
use zip::write::{SimpleFileOptions, ZipWriter};

const XML: &str = "<?xml version=\"1.0\" encoding=\"UTF-8\" standalone=\"yes\"?>\n";
const NS_REL: &str = "http://schemas.openxmlformats.org/package/2006/relationships";
const NS_CT: &str = "http://schemas.openxmlformats.org/package/2006/content-types";
const NS_R: &str = "http://schemas.openxmlformats.org/officeDocument/2006/relationships";
const NS_A: &str = "http://schemas.openxmlformats.org/drawingml/2006/main";
const NS_P: &str = "http://schemas.openxmlformats.org/presentationml/2006/main";
const NS_W: &str = "http://schemas.openxmlformats.org/wordprocessingml/2006/main";
const NS_S: &str = "http://schemas.openxmlformats.org/spreadsheetml/2006/main";
const REL_DOC: &str = "http://schemas.openxmlformats.org/officeDocument/2006/relationships";

/// The extensions this module can create.
pub const KINDS: &[&str] = &["docx", "xlsx", "pptx"];

fn rels(items: &[(&str, &str, &str)]) -> String {
    let mut s = format!("{XML}<Relationships xmlns=\"{NS_REL}\">");
    for (id, kind, target) in items {
        s.push_str(&format!(
            "<Relationship Id=\"{id}\" Type=\"{REL_DOC}/{kind}\" Target=\"{target}\"/>"
        ));
    }
    s.push_str("</Relationships>");
    s
}

fn content_types(overrides: &[(&str, &str)]) -> String {
    let mut s = format!(
        "{XML}<Types xmlns=\"{NS_CT}\"><Default Extension=\"rels\" ContentType=\"application/vnd.openxmlformats-package.relationships+xml\"/><Default Extension=\"xml\" ContentType=\"application/xml\"/>"
    );
    for (part, ct) in overrides {
        s.push_str(&format!(
            "<Override PartName=\"{part}\" ContentType=\"{ct}\"/>"
        ));
    }
    s.push_str("</Types>");
    s
}

fn zip_of(parts: &[(&str, String)]) -> Vec<u8> {
    let mut z = ZipWriter::new(Cursor::new(Vec::new()));
    let opt = SimpleFileOptions::default().compression_method(CompressionMethod::Deflated);
    for (name, body) in parts {
        // writing to memory cannot fail
        let _ = z.start_file(*name, opt);
        let _ = z.write_all(body.as_bytes());
    }
    z.finish().map(Cursor::into_inner).unwrap_or_default()
}

/// A blank document of the kind (`docx`, `xlsx`, `pptx`), or `None` for any other extension.
pub fn blank(ext: &str) -> Option<Vec<u8>> {
    match ext {
        "docx" => Some(docx()),
        "xlsx" => Some(xlsx()),
        "pptx" => Some(pptx()),
        _ => None,
    }
}

fn docx() -> Vec<u8> {
    let doc = format!(
        "{XML}<w:document xmlns:w=\"{NS_W}\"><w:body><w:p/><w:sectPr><w:pgSz w:w=\"11906\" w:h=\"16838\"/><w:pgMar w:top=\"1440\" w:right=\"1440\" w:bottom=\"1440\" w:left=\"1440\" w:header=\"708\" w:footer=\"708\" w:gutter=\"0\"/></w:sectPr></w:body></w:document>"
    );
    zip_of(&[
        (
            "[Content_Types].xml",
            content_types(&[(
                "/word/document.xml",
                "application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml",
            )]),
        ),
        (
            "_rels/.rels",
            rels(&[("rId1", "officeDocument", "word/document.xml")]),
        ),
        ("word/document.xml", doc),
    ])
}

fn xlsx() -> Vec<u8> {
    let book = format!(
        "{XML}<workbook xmlns=\"{NS_S}\" xmlns:r=\"{NS_R}\"><sheets><sheet name=\"Sheet1\" sheetId=\"1\" r:id=\"rId1\"/></sheets></workbook>"
    );
    let sheet = format!("{XML}<worksheet xmlns=\"{NS_S}\"><sheetData/></worksheet>");
    zip_of(&[
        (
            "[Content_Types].xml",
            content_types(&[
                (
                    "/xl/workbook.xml",
                    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml",
                ),
                (
                    "/xl/worksheets/sheet1.xml",
                    "application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml",
                ),
            ]),
        ),
        (
            "_rels/.rels",
            rels(&[("rId1", "officeDocument", "xl/workbook.xml")]),
        ),
        ("xl/workbook.xml", book),
        (
            "xl/_rels/workbook.xml.rels",
            rels(&[("rId1", "worksheet", "worksheets/sheet1.xml")]),
        ),
        ("xl/worksheets/sheet1.xml", sheet),
    ])
}

fn pptx() -> Vec<u8> {
    let empty_tree = "<p:cSld><p:spTree><p:nvGrpSpPr><p:cNvPr id=\"1\" name=\"\"/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr><p:grpSpPr/></p:spTree></p:cSld>";
    let ns = format!("xmlns:a=\"{NS_A}\" xmlns:r=\"{NS_R}\" xmlns:p=\"{NS_P}\"");
    let pres = format!(
        "{XML}<p:presentation {ns}><p:sldMasterIdLst><p:sldMasterId id=\"2147483648\" r:id=\"rId1\"/></p:sldMasterIdLst><p:sldIdLst><p:sldId id=\"256\" r:id=\"rId2\"/></p:sldIdLst><p:sldSz cx=\"12192000\" cy=\"6858000\"/><p:notesSz cx=\"6858000\" cy=\"9144000\"/></p:presentation>"
    );
    let master = format!(
        "{XML}<p:sldMaster {ns}>{empty_tree}<p:clrMap bg1=\"lt1\" tx1=\"dk1\" bg2=\"lt2\" tx2=\"dk2\" accent1=\"accent1\" accent2=\"accent2\" accent3=\"accent3\" accent4=\"accent4\" accent5=\"accent5\" accent6=\"accent6\" hlink=\"hlink\" folHlink=\"folHlink\"/><p:sldLayoutIdLst><p:sldLayoutId id=\"2147483649\" r:id=\"rId1\"/></p:sldLayoutIdLst></p:sldMaster>"
    );
    let layout = format!(
        "{XML}<p:sldLayout {ns} type=\"blank\" preserve=\"1\"><p:cSld name=\"Blank\"><p:spTree><p:nvGrpSpPr><p:cNvPr id=\"1\" name=\"\"/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr><p:grpSpPr/></p:spTree></p:cSld></p:sldLayout>"
    );
    let slide = format!("{XML}<p:sld {ns}>{empty_tree}</p:sld>");
    let fill = "<a:solidFill><a:schemeClr val=\"phClr\"/></a:solidFill>";
    let line = format!("<a:ln w=\"6350\">{fill}</a:ln>");
    let eff = "<a:effectStyle><a:effectLst/></a:effectStyle>";
    let font = |tag: &str| {
        format!(
            "<a:{tag}><a:latin typeface=\"Arial\"/><a:ea typeface=\"\"/><a:cs typeface=\"\"/></a:{tag}>"
        )
    };
    let theme = format!(
        "{XML}<a:theme xmlns:a=\"{NS_A}\" name=\"Plain\"><a:themeElements><a:clrScheme name=\"Plain\"><a:dk1><a:sysClr val=\"windowText\" lastClr=\"000000\"/></a:dk1><a:lt1><a:sysClr val=\"window\" lastClr=\"FFFFFF\"/></a:lt1><a:dk2><a:srgbClr val=\"1F2937\"/></a:dk2><a:lt2><a:srgbClr val=\"F3F4F6\"/></a:lt2><a:accent1><a:srgbClr val=\"2563EB\"/></a:accent1><a:accent2><a:srgbClr val=\"DC2626\"/></a:accent2><a:accent3><a:srgbClr val=\"16A34A\"/></a:accent3><a:accent4><a:srgbClr val=\"CA8A04\"/></a:accent4><a:accent5><a:srgbClr val=\"7C3AED\"/></a:accent5><a:accent6><a:srgbClr val=\"0891B2\"/></a:accent6><a:hlink><a:srgbClr val=\"2563EB\"/></a:hlink><a:folHlink><a:srgbClr val=\"7C3AED\"/></a:folHlink></a:clrScheme><a:fontScheme name=\"Plain\">{}{}</a:fontScheme><a:fmtScheme name=\"Plain\"><a:fillStyleLst>{fill}{fill}{fill}</a:fillStyleLst><a:lnStyleLst>{line}{line}{line}</a:lnStyleLst><a:effectStyleLst>{eff}{eff}{eff}</a:effectStyleLst><a:bgFillStyleLst>{fill}{fill}{fill}</a:bgFillStyleLst></a:fmtScheme></a:themeElements></a:theme>",
        font("majorFont"),
        font("minorFont")
    );
    let pml = "application/vnd.openxmlformats-officedocument.presentationml";
    zip_of(&[
        (
            "[Content_Types].xml",
            content_types(&[
                (
                    "/ppt/presentation.xml",
                    &format!("{pml}.presentation.main+xml"),
                ),
                (
                    "/ppt/slideMasters/slideMaster1.xml",
                    &format!("{pml}.slideMaster+xml"),
                ),
                (
                    "/ppt/slideLayouts/slideLayout1.xml",
                    &format!("{pml}.slideLayout+xml"),
                ),
                ("/ppt/slides/slide1.xml", &format!("{pml}.slide+xml")),
                (
                    "/ppt/theme/theme1.xml",
                    "application/vnd.openxmlformats-officedocument.theme+xml",
                ),
            ]),
        ),
        (
            "_rels/.rels",
            rels(&[("rId1", "officeDocument", "ppt/presentation.xml")]),
        ),
        ("ppt/presentation.xml", pres),
        (
            "ppt/_rels/presentation.xml.rels",
            rels(&[
                ("rId1", "slideMaster", "slideMasters/slideMaster1.xml"),
                ("rId2", "slide", "slides/slide1.xml"),
                ("rId3", "theme", "theme/theme1.xml"),
            ]),
        ),
        ("ppt/slideMasters/slideMaster1.xml", master),
        (
            "ppt/slideMasters/_rels/slideMaster1.xml.rels",
            rels(&[
                ("rId1", "slideLayout", "../slideLayouts/slideLayout1.xml"),
                ("rId2", "theme", "../theme/theme1.xml"),
            ]),
        ),
        ("ppt/slideLayouts/slideLayout1.xml", layout),
        (
            "ppt/slideLayouts/_rels/slideLayout1.xml.rels",
            rels(&[("rId1", "slideMaster", "../slideMasters/slideMaster1.xml")]),
        ),
        ("ppt/slides/slide1.xml", slide),
        (
            "ppt/slides/_rels/slide1.xml.rels",
            rels(&[("rId1", "slideLayout", "../slideLayouts/slideLayout1.xml")]),
        ),
        ("ppt/theme/theme1.xml", theme),
    ])
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::io::Read;

    #[test]
    fn every_kind_is_a_well_formed_package_whose_parts_all_exist() {
        for ext in KINDS {
            let bytes = blank(ext).unwrap();
            assert!(bytes.starts_with(b"PK\x03\x04"), "{ext}");
            assert!(bytes.len() < 8 * 1024, "{ext}: {} bytes", bytes.len());
            let mut z = zip::ZipArchive::new(Cursor::new(bytes)).unwrap();
            let names: Vec<String> = (0..z.len())
                .map(|i| z.by_index(i).unwrap().name().unwrap().into_owned())
                .collect();
            assert_eq!(
                names[0], "[Content_Types].xml",
                "the types part comes first"
            );
            for n in &names {
                let mut s = String::new();
                z.by_name(n).unwrap().read_to_string(&mut s).unwrap();
                xmltree::Element::parse(s.as_bytes())
                    .unwrap_or_else(|e| panic!("{ext}:{n} is not well-formed: {e}"));
            }
            // every Override names a part of the package, and every relationship target exists
            let mut ct = String::new();
            z.by_name("[Content_Types].xml")
                .unwrap()
                .read_to_string(&mut ct)
                .unwrap();
            let root = xmltree::Element::parse(ct.as_bytes()).unwrap();
            for c in root.children.iter().filter_map(|c| c.as_element()) {
                if c.name == "Override" {
                    let part = c.attributes["PartName"].trim_start_matches('/').to_owned();
                    assert!(
                        names.contains(&part),
                        "{ext}: {part} is declared and missing"
                    );
                }
            }
            for n in names.iter().filter(|n| n.ends_with(".rels")) {
                let mut s = String::new();
                z.by_name(n).unwrap().read_to_string(&mut s).unwrap();
                let base = n.replace("_rels/", "").trim_end_matches(".rels").to_owned();
                let dir = base.rsplit_once('/').map_or("", |(d, _)| d).to_owned();
                for r in xmltree::Element::parse(s.as_bytes())
                    .unwrap()
                    .children
                    .iter()
                    .filter_map(|c| c.as_element())
                {
                    let mut parts: Vec<&str> = dir.split('/').filter(|p| !p.is_empty()).collect();
                    for seg in r.attributes["Target"].split('/') {
                        if seg == ".." {
                            parts.pop();
                        } else {
                            parts.push(seg);
                        }
                    }
                    let target = parts.join("/");
                    assert!(
                        names.contains(&target),
                        "{ext}: {n} points at missing {target}"
                    );
                }
            }
        }
        assert!(blank("exe").is_none());
    }
}
