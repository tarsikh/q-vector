use memmap2::Mmap;
use std::collections::{BTreeMap, HashMap};
use std::fs::File;
use std::io::Write;
use std::path::Path;
use std::time::Instant;

const MAGIC: &[u8; 4] = b"QVEC";
const EXPECTED_VERSION: u16 = 7;

#[repr(C, packed)]
struct QVecHeader {
    magic: [u8; 4],
    version: u16,
    total_pages: u16,
    total_archetypes: u32,
    total_layout_words: u32,
    total_waqfs: u32,
    total_ayahs: u32,
    upm: u16,
    flags: u16,
    page_index_offset: u32,
    glyph_index_offset: u32,
    waqf_glyphs_offset: u32,
    geom_data_offset: u32,
    layout_meta_offset: u32,
    layout_data_offset: u32,
    compressed_geom_size: u32,
    uncompressed_geom_size: u32,
    compressed_meta_size: u32,
    uncompressed_meta_size: u32,
    padding: [u8; 12],
}

#[repr(C, packed)]
#[derive(Clone, Copy)]
struct PageIndexEntry {
    file_offset: u32,
    word_count: u16,
    line_count: u8,
    reserved: u8,
}

#[repr(C, packed)]
#[derive(Clone, Copy)]
struct PackedWordInstance {
    archetype_id: u16,
    packed_meta: u16,
    anchor_x: i16,
    anchor_y: i16,
}

fn decode_zigzag(n: u32) -> i32 {
    ((n >> 1) as i32) ^ (-((n & 1) as i32))
}

fn read_varint(slice: &[u8], offset: &mut usize) -> u32 {
    let mut res = 0u32;
    let mut shift = 0;
    while *offset < slice.len() {
        let b = slice[*offset];
        *offset += 1;
        res |= ((b & 0x7F) as u32) << shift;
        if (b & 0x80) == 0 {
            break;
        }
        shift += 7;
    }
    res
}

fn decode_raw_stream(opcodes: &[u8], coords: &[u8]) -> String {
    let mut coords_cursor = 0;
    let mut path = String::new();
    let mut last_x = 0i32;
    let mut last_y = 0i32;

    for &byte in opcodes {
        for shift in [6, 4, 2, 0] {
            let op = (byte >> shift) & 0x03;
            match op {
                1 => {
                    let dx = decode_zigzag(read_varint(coords, &mut coords_cursor));
                    let dy = decode_zigzag(read_varint(coords, &mut coords_cursor));
                    last_x += dx;
                    last_y += dy;
                    path.push_str(&format!("M {} {} ", last_x, last_y));
                }
                2 => {
                    let dx = decode_zigzag(read_varint(coords, &mut coords_cursor));
                    let dy = decode_zigzag(read_varint(coords, &mut coords_cursor));
                    last_x += dx;
                    last_y += dy;
                    path.push_str(&format!("L {} {} ", last_x, last_y));
                }
                3 => {
                    let dcx = decode_zigzag(read_varint(coords, &mut coords_cursor));
                    let dcy = decode_zigzag(read_varint(coords, &mut coords_cursor));
                    let cx = last_x + dcx;
                    let cy = last_y + dcy;
                    let dx = decode_zigzag(read_varint(coords, &mut coords_cursor));
                    let dy = decode_zigzag(read_varint(coords, &mut coords_cursor));
                    last_x = cx + dx;
                    last_y = cy + dy;
                    path.push_str(&format!("Q {} {} {} {} ", cx, cy, last_x, last_y));
                }
                0 => {
                    path.push_str("Z ");
                }
                _ => {}
            }
        }
    }
    path
}

fn decode_glyph_slice_to_svg_d(glyph_bytes: &[u8]) -> (f64, String) {
    let adv_w = i16::from_le_bytes([glyph_bytes[0], glyph_bytes[1]]) as f64;
    let opcodes_len = u16::from_le_bytes([glyph_bytes[2], glyph_bytes[3]]) as usize;
    let opcodes = &glyph_bytes[4..4 + opcodes_len];
    let path = decode_raw_stream(opcodes, &glyph_bytes[4 + opcodes_len..]);
    (adv_w, path)
}

fn main() {
    let args: Vec<String> = std::env::args().collect();
    let page_num: u16 = if args.len() > 1 { args[1].parse().unwrap_or(2) } else { 2 };
    let qvec_arg = if args.len() > 2 { args[2].as_str() } else { "../qcf4_lite_v7.qvec" };

    let qvec_path = Path::new(qvec_arg);
    let file = File::open(qvec_path).expect("Impossible d'ouvrir le fichier .qvec");
    let mmap = unsafe { Mmap::map(&file).expect("Échec mmap") };

    let header = unsafe { &*(mmap.as_ptr() as *const QVecHeader) };
    if &header.magic != MAGIC {
        eprintln!("❌ Fichier invalide (magic != QVEC)");
        return;
    }
    let version = header.version;
    if version != EXPECTED_VERSION {
        eprintln!("❌ Version QVEC non supportée ({}, attendu : {})", version, EXPECTED_VERSION);
        return;
    }
    let total_pages = header.total_pages;
    if page_num < 1 || page_num > total_pages {
        eprintln!("❌ Numéro de page invalide ({}, plage 1..{})", page_num, total_pages);
        return;
    }

    println!("=====================================================================================");
    println!(" 📖 LECTEUR QVEC v{} AUTONOME (Page {}) — RENDU VECTORIEL QCF V4 1441H", version, page_num);
    println!("=====================================================================================");

    let t_decomp = Instant::now();
    let geom_start = header.geom_data_offset as usize;
    let geom_size = header.compressed_geom_size as usize;
    let decompressed_geom = zstd::decode_all(&mmap[geom_start..geom_start + geom_size])
        .expect("Décompression géométrie échouée");

    let meta_start = header.layout_meta_offset as usize;
    let meta_size = header.compressed_meta_size as usize;
    let decompressed_meta = zstd::decode_all(&mmap[meta_start..meta_start + meta_size])
        .expect("Décompression layout_meta échouée");
    println!("✔ Géométrie + métadonnées décompressées en RAM en {:.2?}", t_decomp.elapsed());

    // Lecture du bitmask is_centered pour la page demandée
    let total_layout_words = header.total_layout_words as usize;
    let masks_offset = total_layout_words * 2;
    let p_idx = (page_num - 1) as usize;
    let centered_mask = u16::from_le_bytes([
        decompressed_meta[masks_offset + p_idx * 2],
        decompressed_meta[masks_offset + p_idx * 2 + 1],
    ]);

    // Décodage des 5 glyphes canoniques de Waqf
    let mut waqf_paths: HashMap<u8, String> = HashMap::new();
    let mut w_cursor = header.waqf_glyphs_offset as usize;
    for code in 1..=5u8 {
        let op_len = u16::from_le_bytes([mmap[w_cursor], mmap[w_cursor + 1]]) as usize;
        w_cursor += 2;
        let opcodes = &mmap[w_cursor..w_cursor + op_len];
        w_cursor += op_len;
        let cd_len = u16::from_le_bytes([mmap[w_cursor], mmap[w_cursor + 1]]) as usize;
        w_cursor += 2;
        let coords = &mmap[w_cursor..w_cursor + cd_len];
        w_cursor += cd_len;
        waqf_paths.insert(code, decode_raw_stream(opcodes, coords));
    }

    // Extraction de la page
    let page_entries = unsafe {
        std::slice::from_raw_parts(
            mmap.as_ptr().add(header.page_index_offset as usize) as *const PageIndexEntry,
            total_pages as usize,
        )
    };
    let page_entry = page_entries[p_idx];
    let file_offset = page_entry.file_offset as usize;
    let word_count = page_entry.word_count as usize;
    let line_count = page_entry.line_count;

    let layout_start = header.layout_data_offset as usize + file_offset;
    let word_instances = unsafe {
        std::slice::from_raw_parts(
            mmap.as_ptr().add(layout_start) as *const PackedWordInstance,
            word_count,
        )
    };
    let total_archetypes = header.total_archetypes as usize;
    let glyph_offsets = unsafe {
        std::slice::from_raw_parts(
            mmap.as_ptr().add(header.glyph_index_offset as usize) as *const u32,
            total_archetypes,
        )
    };

    struct DecodedWord {
        adv_w: f64,
        path_d: String,
        waqf_code: u8,
        word_type: u8,
        anchor_x: i16,
        anchor_y: i16,
    }

    let mut lines: BTreeMap<u8, Vec<DecodedWord>> = BTreeMap::new();
    for w in word_instances {
        let arch_id = w.archetype_id as usize;
        let meta = w.packed_meta;
        let anchor_x = w.anchor_x;
        let anchor_y = w.anchor_y;

        let off = glyph_offsets[arch_id] as usize;
        let end_off = if arch_id + 1 < total_archetypes {
            glyph_offsets[arch_id + 1] as usize
        } else {
            decompressed_geom.len()
        };
        let (adv_w, path_d) = decode_glyph_slice_to_svg_d(&decompressed_geom[off..end_off]);

        let line_number = (meta & 0x0F) as u8;
        let waqf_code = ((meta >> 10) & 0x07) as u8;
        let word_type = ((meta >> 13) & 0x07) as u8;

        lines.entry(line_number).or_default().push(DecodedWord {
            adv_w,
            path_d,
            waqf_code,
            word_type,
            anchor_x,
            anchor_y,
        });
    }

    let is_unwan = page_num == 1 || page_num == 2;
    let mut max_natural_w = 0.0f64;
    for words in lines.values() {
        let is_hdr = words.iter().any(|w| w.word_type == 4 || w.word_type == 5);
        if is_hdr {
            continue;
        }
        let tot: f64 = words.iter().map(|w| w.adv_w).sum();
        let k = words.len();
        let nat = tot + (k as f64 - 1.0).max(0.0) * 450.0;
        if nat > max_natural_w {
            max_natural_w = nat;
        }
    }
    let column_width = if is_unwan { 21000.0 } else { max_natural_w.max(24000.0) };
    let page_center = column_width / 2.0;

    let mut baseline = if is_unwan { 6500.0 } else { 4500.0 };
    let mut svg_elements = String::new();

    for (line_number, words) in &lines {
        let total_w: f64 = words.iter().map(|w| w.adv_w).sum();
        let k = words.len();
        let is_hdr = words.iter().any(|w| w.word_type == 4 || w.word_type == 5);
        let should_center = ((centered_mask >> (line_number - 1)) & 1) == 1;

        let (gap, mut curr_x) = if should_center {
            let g = if k > 1 { 450.0 } else { 0.0 };
            let line_w = total_w + (k as f64 - 1.0).max(0.0) * g;
            (g, page_center + (line_w / 2.0))
        } else {
            let rem = column_width - total_w;
            let g = if rem > 0.0 && k > 1 { rem / (k as f64 - 1.0) } else { 250.0 };
            (g, column_width)
        };

        for w in words {
            curr_x -= w.adv_w;

            svg_elements.push_str(&format!(
                r##"<g transform="translate({:.1}, {:.1}) scale(1, -1)"><path d="{}" fill="#111" fill-rule="evenodd" /></g>"##,
                curr_x, baseline, w.path_d
            ));

            if w.waqf_code > 0 {
                if let Some(w_path) = waqf_paths.get(&w.waqf_code) {
                    let sign_x = curr_x + w.anchor_x as f64;
                    let sign_y = baseline - w.anchor_y as f64;
                    svg_elements.push_str(&format!(
                        r##"<g transform="translate({:.1}, {:.1}) scale(1, -1)"><path d="{}" fill="#111" fill-rule="evenodd" /></g>"##,
                        sign_x, sign_y, w_path
                    ));
                }
            }

            curr_x -= gap;
        }
        baseline += if is_hdr { 4600.0 } else { 3850.0 };
    }

    let total_height = baseline + 2500.0;
    let svg = format!(
        r##"<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32000 {:.1}" style="background:#fdfbf7;">{}</svg>"##,
        total_height, svg_elements
    );

    let out_svg = format!("../read_page_{:03}.svg", page_num);
    let mut f = File::create(&out_svg).expect("Impossible d'écrire le SVG");
    f.write_all(svg.as_bytes()).expect("Erreur d'écriture SVG");

    println!(
        "✔ Page {} extraite en {:.2?} ({} glyphes sur {} lignes) !",
        page_num,
        Instant::now() - t_decomp,
        word_count,
        line_count
    );
    println!("👉 Fichier SVG généré : {:?}", out_svg);
}