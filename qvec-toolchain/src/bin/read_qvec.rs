use memmap2::Mmap;
use std::collections::HashMap;
use std::fs::File;
use std::io::Write;
use std::path::Path;
use std::time::Instant;

const MAGIC: &[u8; 4] = b"QVEC";

#[repr(C, packed)]
struct QVecHeader {
    magic: [u8; 4],
    version: u16,
    total_pages: u16,
    total_archetypes: u32,
    total_layout_words: u32,
    total_waqfs: u32,
    max_mushaf_word_id: u32,
    upm: u16,
    flags: u16,
    page_index_offset: u32,
    glyph_index_offset: u32,
    waqf_glyphs_offset: u32,
    geom_data_offset: u32,
    word_lookup_offset: u32,
    layout_data_offset: u32,
    compressed_geom_size: u32,
    uncompressed_geom_size: u32,
    compressed_lookup_size: u32,
    uncompressed_lookup_size: u32,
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
        if (b & 0x80) == 0 { break; }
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
                    last_x += dx; last_y += dy;
                    path.push_str(&format!("M {} {} ", last_x, last_y));
                }
                2 => {
                    let dx = decode_zigzag(read_varint(coords, &mut coords_cursor));
                    let dy = decode_zigzag(read_varint(coords, &mut coords_cursor));
                    last_x += dx; last_y += dy;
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

fn decode_glyph_to_svg_d(geom: &[u8], offset: usize) -> (f64, String) {
    let mut cursor = offset;
    let adv_w = i16::from_le_bytes([geom[cursor], geom[cursor + 1]]) as f64;
    cursor += 2;
    let opcodes_len = u16::from_le_bytes([geom[cursor], geom[cursor + 1]]) as usize;
    cursor += 2;
    let opcodes = &geom[cursor..cursor + opcodes_len];
    cursor += opcodes_len;
    let path = decode_raw_stream(opcodes, &geom[cursor..]);
    (adv_w, path)
}

fn main() {
    let args: Vec<String> = std::env::args().collect();
    let page_num: u16 = if args.len() > 1 { args[1].parse().unwrap_or(2) } else { 2 };

    let qvec_path = Path::new("../qcf4_lite.qvec");
    let file = File::open(qvec_path).unwrap();
    let mmap = unsafe { Mmap::map(&file).unwrap() };

    let header = unsafe { &*(mmap.as_ptr() as *const QVecHeader) };
    let version = header.version;
    if &header.magic != MAGIC || version != 6 {
        eprintln!("❌ Fichier .qvec invalide ou version non supportée (version={})", version);
        return;
    }

    println!("=====================================================================================");
    println!(" 📖 LECTEUR QVEC v6 (Page {}) — RENDU COMPLET (WAQF AUTHENTIQUE EN NOIR)", page_num);
    println!("=====================================================================================");

    let t_decomp = Instant::now();
    let geom_data_start = header.geom_data_offset as usize;
    let geom_compressed = &mmap[geom_data_start..geom_data_start + header.compressed_geom_size as usize];
    let decompressed_geom = zstd::decode_all(geom_compressed).expect("Décompression échouée");
    println!("✔ Géométrie décompressée en RAM en {:.2?}", t_decomp.elapsed());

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
        let p = decode_raw_stream(opcodes, coords);
        waqf_paths.insert(code, p);
    }

    // Extraction de la page
    let page_entries = unsafe {
        std::slice::from_raw_parts(mmap.as_ptr().add(header.page_index_offset as usize) as *const PageIndexEntry, header.total_pages as usize)
    };
    let page_entry = page_entries[(page_num - 1) as usize];
    let layout_start = header.layout_data_offset as usize + page_entry.file_offset as usize;
    let word_instances = unsafe {
        std::slice::from_raw_parts(mmap.as_ptr().add(layout_start) as *const PackedWordInstance, page_entry.word_count as usize)
    };
    let glyph_offsets = unsafe {
        std::slice::from_raw_parts(mmap.as_ptr().add(header.glyph_index_offset as usize) as *const u32, header.total_archetypes as usize)
    };

    // Décompression des mots de la page
    struct DecodedWord {
        adv_w: f64,
        path_d: String,
        waqf_code: u8,
        anchor_x: i16,
        anchor_y: i16,
    }

    let mut lines: std::collections::BTreeMap<u8, Vec<DecodedWord>> = std::collections::BTreeMap::new();
    for w in word_instances {
        let off = glyph_offsets[w.archetype_id as usize] as usize;
        let (adv_w, path_d) = decode_glyph_to_svg_d(&decompressed_geom, off);

        let line_number = (w.packed_meta & 0x0F) as u8;
        let waqf_code = ((w.packed_meta >> 10) & 0x07) as u8;

        lines.entry(line_number).or_default().push(DecodedWord {
            adv_w,
            path_d,
            waqf_code,
            anchor_x: w.anchor_x,
            anchor_y: w.anchor_y,
        });
    }

    let is_unwan = page_num == 1 || page_num == 2;
    let mut max_natural_w = 0.0f64;
    for words in lines.values() {
        let tot: f64 = words.iter().map(|w| w.adv_w).sum();
        let k = words.len();
        let nat = tot + (k as f64 - 1.0).max(0.0) * 450.0;
        if nat > max_natural_w { max_natural_w = nat; }
    }
    let column_width = if is_unwan { 21000.0 } else { max_natural_w.max(24000.0) };
    let page_center = column_width / 2.0;

    let mut baseline = if is_unwan { 6500.0 } else { 4500.0 };
    let mut svg_elements = String::new();

    for words in lines.values() {
        let total_w: f64 = words.iter().map(|w| w.adv_w).sum();
        let k = words.len();
        let natural_w = total_w + (k as f64 - 1.0).max(0.0) * 450.0;
        let should_center = is_unwan || k <= 3 || natural_w < 0.88 * column_width;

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
            
            // Tracé du mot (encre noire d'Uthman Taha)
            svg_elements.push_str(&format!(
                r##"<g transform="translate({:.1}, {:.1}) scale(1, -1)"><path d="{}" fill="#111" /></g>"##,
                curr_x, baseline, w.path_d
            ));

            // Tracé du signe de Waqf au-dessus du mot (encre noire authentique)
            if w.waqf_code > 0 {
                if let Some(w_path) = waqf_paths.get(&w.waqf_code) {
                    let sign_x = curr_x + w.anchor_x as f64;
                    let sign_y = baseline - w.anchor_y as f64; // Signe négatif : monte AU-DESSUS de la ligne
                    svg_elements.push_str(&format!(
                        r##"<g transform="translate({:.1}, {:.1}) scale(1, -1)"><path d="{}" fill="#111" fill-rule="evenodd" /></g>"##,
                        sign_x, sign_y, w_path
                    ));
                }
            }

            curr_x -= gap;
        }
        baseline += if should_center && k <= 3 { 4600.0 } else { 3850.0 };
    }

    // Hauteur dynamique du cadre SVG (zéro rognage)
    let total_height = baseline + 2500.0;
    let svg = format!(
        r##"<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {:.1} {:.1}" style="background:#fdfbf7;">{}</svg>"##,
        column_width, total_height, svg_elements
    );

    let out_svg = format!("../read_page_{:03}.svg", page_num);
    let mut f = File::create(&out_svg).unwrap();
    f.write_all(svg.as_bytes()).unwrap();

    // Copie locale des champs pour éviter les références non alignées (E0793)
    let total_words_count = page_entry.word_count;
    let total_lines_count = page_entry.line_count;

    println!("✔ Page {} extraite en {:.2?} ({} mots sur {} lignes) !", page_num, Instant::now() - t_decomp, total_words_count, total_lines_count);
    println!("👉 Fichier SVG généré : {:?}", out_svg);
}