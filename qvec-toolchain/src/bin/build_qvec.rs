use rusqlite::Connection;
use serde_json::Value;
use std::collections::HashMap;
use std::error::Error;
use std::fs::File;
use std::io::{BufWriter, Write};
use std::path::Path;
use std::time::Instant;

const MAGIC: &[u8; 4] = b"QVEC";
const VERSION: u16 = 7;

const WTYPE_WORD: u8 = 0;
const WTYPE_END: u8 = 1;
const WTYPE_QUARTER: u8 = 2;
const WTYPE_SAJDAH: u8 = 3;
const WTYPE_SURAH_HEADER: u8 = 4;
const WTYPE_BISMILLAH: u8 = 5;

// En-tête v7 : 80 octets stricts (alignement 4 octets garanti pour TypedArrays JS)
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
    packed_meta: u16, // bits 0..3: line (1..15) | 4..9: pos | 10..12: waqf (0..5) | 13..15: word_type (0..5)
    anchor_x: i16,
    anchor_y: i16,
}

struct TempItem {
    dense_id: u16,
    line: u8,
    pos: u8,
    wtype: u8,
    waqf_code: u8,
    ax: i16,
    ay: i16,
    surah_num: u16,
    verse_num: u16,
    ayah_or_surah: u16,
    word_idx: u8,
    adv_w: f64,
}

fn encode_zigzag(n: i32) -> u32 {
    ((n << 1) ^ (n >> 31)) as u32
}

fn write_varint(buf: &mut Vec<u8>, mut val: u32) {
    while val >= 0x80 {
        buf.push((val as u8 & 0x7F) | 0x80);
        val >>= 7;
    }
    buf.push(val as u8);
}

fn encode_path_json(path_json: &str) -> (Vec<u8>, Vec<u8>) {
    let parsed: Value = serde_json::from_str(path_json).unwrap_or(Value::Array(vec![]));
    let mut opcodes: Vec<u8> = Vec::new();
    let mut coords: Vec<u8> = Vec::new();

    let mut current_byte = 0u8;
    let mut bit_pos = 0;
    let mut last_x = 0i32;
    let mut last_y = 0i32;

    let mut push_op = |op: u8| {
        current_byte |= (op & 0x03) << (6 - bit_pos);
        bit_pos += 2;
        if bit_pos == 8 {
            opcodes.push(current_byte);
            current_byte = 0;
            bit_pos = 0;
        }
    };

    if let Value::Array(cmds) = parsed {
        for cmd in cmds {
            if let Value::Array(parts) = cmd {
                if parts.is_empty() { continue; }
                let op = parts[0].as_str().unwrap_or("");
                match op {
                    "M" => {
                        push_op(1);
                        let x = parts[1].as_f64().unwrap_or(0.0) as i32;
                        let y = parts[2].as_f64().unwrap_or(0.0) as i32;
                        write_varint(&mut coords, encode_zigzag(x - last_x));
                        write_varint(&mut coords, encode_zigzag(y - last_y));
                        last_x = x; last_y = y;
                    }
                    "L" => {
                        push_op(2);
                        let x = parts[1].as_f64().unwrap_or(0.0) as i32;
                        let y = parts[2].as_f64().unwrap_or(0.0) as i32;
                        write_varint(&mut coords, encode_zigzag(x - last_x));
                        write_varint(&mut coords, encode_zigzag(y - last_y));
                        last_x = x; last_y = y;
                    }
                    "Q" => {
                        push_op(3);
                        let cx = parts[1].as_f64().unwrap_or(0.0) as i32;
                        let cy = parts[2].as_f64().unwrap_or(0.0) as i32;
                        let x = parts[3].as_f64().unwrap_or(0.0) as i32;
                        let y = parts[4].as_f64().unwrap_or(0.0) as i32;
                        write_varint(&mut coords, encode_zigzag(cx - last_x));
                        write_varint(&mut coords, encode_zigzag(cy - last_y));
                        write_varint(&mut coords, encode_zigzag(x - cx));
                        write_varint(&mut coords, encode_zigzag(y - cy));
                        last_x = x; last_y = y;
                    }
                    "Z" => {
                        push_op(0);
                    }
                    _ => {}
                }
            }
        }
    }
    if bit_pos > 0 {
        opcodes.push(current_byte);
    }
    (opcodes, coords)
}

fn main() -> Result<(), Box<dyn Error>> {
    let t0 = Instant::now();
    println!("=====================================================================================");
    println!(" 🚀 COMPILATEUR QVEC v7 AUTONOME (100% QCF V4 1441H — SANS MUSHAF_WORDS / PAGES)");
    println!("=====================================================================================");

    let db_path = Path::new("../qcf_tol_3levels.db");
    let conn = Connection::open(db_path)?;

    // 1. EXTRACTION & MAPPING DENSE DES ARCHÉTYPES
    println!("-> [1/5] Extraction des archétypes de texte...");
    let mut stmt = conn.prepare(
        "SELECT archetype_id, advance_width, optimized_path_commands FROM archetype_glyphs ORDER BY archetype_id ASC;"
    )?;
    let mut glyph_offsets: Vec<u32> = Vec::new();
    let mut uncompressed_geom = Vec::new();
    let mut id_to_dense: HashMap<u32, u16> = HashMap::new();
    let mut dense_to_adv: HashMap<u16, f64> = HashMap::new();

    let mut rows = stmt.query([])?;
    let mut dense_counter = 0u16;

    while let Some(row) = rows.next()? {
        let db_id: u32 = row.get(0)?;
        let adv_w: f64 = row.get(1).unwrap_or(1200.0);
        let path_json: String = row.get(2)?;

        id_to_dense.insert(db_id, dense_counter);
        dense_to_adv.insert(dense_counter, adv_w);
        glyph_offsets.push(uncompressed_geom.len() as u32);
        dense_counter += 1;

        uncompressed_geom.extend_from_slice(&(adv_w as i16).to_le_bytes());
        let (opcodes, coords) = encode_path_json(&path_json);
        uncompressed_geom.extend_from_slice(&(opcodes.len() as u16).to_le_bytes());
        uncompressed_geom.extend_from_slice(&opcodes);
        uncompressed_geom.extend_from_slice(&coords);
    }
    println!("   ✔ {} archétypes ({:.2} Mo décompressés).", dense_counter, uncompressed_geom.len() as f64 / 1_048_576.0);

    let compressed_geom = zstd::encode_all(&uncompressed_geom[..], 19).expect("Erreur Zstd geom");
    println!("   ✔ Géométrie compressée : {:.2} Mo.", compressed_geom.len() as f64 / 1_048_576.0);

    // 2. EXTRACTION DES 5 GLYPHES DE WAQF
    println!("-> [2/5] Extraction des 5 glyphes canoniques de Waqf...");
    let mut waqf_glyphs_bytes = Vec::new();
    for code in 1..=5 {
        let mut stmt_wg = conn.prepare("SELECT path_commands FROM waqf_glyphs WHERE waqf_code = ?;")?;
        let path_json: String = stmt_wg.query_row([code], |r| r.get(0)).unwrap_or_else(|_| "[]".to_string());
        let (opcodes, coords) = encode_path_json(&path_json);
        waqf_glyphs_bytes.extend_from_slice(&(opcodes.len() as u16).to_le_bytes());
        waqf_glyphs_bytes.extend_from_slice(&opcodes);
        waqf_glyphs_bytes.extend_from_slice(&(coords.len() as u16).to_le_bytes());
        waqf_glyphs_bytes.extend_from_slice(&coords);
    }

    // 3. CALCUL DU NOMBRE MAX DE VERSETS PAR SOURATE (POUR DÉTECTER LES LIGNES DE FIN DE SOURATE)
    println!("-> [3/5] Construction du layout QCF V4 et des métadonnées sémantiques...");
    let mut surah_max_verse: HashMap<u16, u16> = HashMap::new();
    {
        let mut stmt_sv = conn.prepare(
            "SELECT surah_number, MAX(verse_number) FROM mushaf_layout_optimized WHERE word_type = 'end' GROUP BY surah_number;"
        )?;
        let mut rows_sv = stmt_sv.query([])?;
        while let Some(r) = rows_sv.next()? {
            let s: u16 = r.get(0)?;
            let mv: u16 = r.get(1)?;
            surah_max_verse.insert(s, mv);
        }
    }

    let mut page_index_table: Vec<PageIndexEntry> = Vec::with_capacity(604);
    let mut layout_bytes = Vec::new();
    let mut inst_ayah_or_surah: Vec<u16> = Vec::new();
    let mut inst_word_idx: Vec<u8> = Vec::new();
    let mut page_centered_masks: Vec<u16> = vec![0u16; 604];

    let mut sv_to_ayah_id: HashMap<(u16, u16), u16> = HashMap::new();
    let mut ayah_surah_ids: Vec<u8> = vec![0u8];       // index 0 inutilisé
    let mut ayah_verse_numbers: Vec<u16> = vec![0u16]; // index 0 inutilisé
    let mut next_ayah_id: u16 = 1;
    let mut last_ayah_id: u16 = 1;
    let mut verse_word_counter: HashMap<u16, u8> = HashMap::new();

    let mut total_words: u32 = 0;
    let mut total_waqfs_found: u32 = 0;
    let mut sajdah_count: u32 = 0;
    let mut quarter_count: u32 = 0;

    let mut stmt_layout = conn.prepare(
        "SELECT m.archetype_id, m.line_number, m.word_position, m.word_type,
                m.surah_number, m.verse_number, m.arabic_text,
                COALESCE(w.waqf_code, 0), COALESCE(w.anchor_x, 0.0), COALESCE(w.anchor_y, 0.0)
         FROM mushaf_layout_optimized m
         LEFT JOIN layout_waqfs w ON m.word_id = w.word_id
         WHERE m.page_number = ?
         ORDER BY m.line_number ASC, m.word_position ASC;"
    )?;

    for page in 1..=604u16 {
        let mut rows_l = stmt_layout.query([page])?;
        let mut page_items: Vec<TempItem> = Vec::new();
        let mut max_line = 0u8;

        while let Some(row) = rows_l.next()? {
            let db_id: u32 = row.get(0)?;
            let line: u8 = row.get(1)?;
            let pos: u8 = row.get(2)?;
            let wtype_str: String = row.get(3)?;
            let surah_opt: Option<u16> = row.get(4)?;
            let verse_opt: Option<u16> = row.get(5)?;
            let arabic_opt: Option<String> = row.get(6)?;
            let waqf_code: u8 = row.get(7)?;
            let ax: f64 = row.get(8)?;
            let ay: f64 = row.get(9)?;

            let dense_id = *id_to_dense.get(&db_id).expect("Archetype ID introuvable");
            let adv_w = *dense_to_adv.get(&dense_id).unwrap_or(&1200.0);

            let arabic_txt = arabic_opt.unwrap_or_default();
            let wtype = match wtype_str.as_str() {
                "word" => {
                    if arabic_txt.trim_start().starts_with('#') {
                        sajdah_count += 1;
                        WTYPE_SAJDAH
                    } else {
                        WTYPE_WORD
                    }
                }
                "end" => WTYPE_END,
                "quarter" => {
                    quarter_count += 1;
                    WTYPE_QUARTER
                }
                "surah_header" => WTYPE_SURAH_HEADER,
                "bismillah" => WTYPE_BISMILLAH,
                other => panic!("word_type inconnu: {}", other),
            };

            if waqf_code > 0 { total_waqfs_found += 1; }

            let surah_num = surah_opt.unwrap_or(0);
            let verse_num = verse_opt.unwrap_or(0);

            let (ayah_or_surah, word_idx) = if wtype == WTYPE_SURAH_HEADER || wtype == WTYPE_BISMILLAH {
                (surah_num, 255u8)
            } else {
                let ayah_id = if surah_num > 0 && verse_num > 0 {
                    if let Some(&aid) = sv_to_ayah_id.get(&(surah_num, verse_num)) {
                        aid
                    } else {
                        let aid = next_ayah_id;
                        next_ayah_id += 1;
                        sv_to_ayah_id.insert((surah_num, verse_num), aid);
                        ayah_surah_ids.push(surah_num as u8);
                        ayah_verse_numbers.push(verse_num);
                        aid
                    }
                } else {
                    last_ayah_id
                };
                last_ayah_id = ayah_id;

                let widx = if wtype == WTYPE_WORD {
                    let entry = verse_word_counter.entry(ayah_id).or_insert(0);
                    let cur = *entry;
                    *entry = cur.saturating_add(1);
                    cur
                } else {
                    255u8
                };
                (ayah_id, widx)
            };

            if line > max_line { max_line = line; }
            page_items.push(TempItem {
                dense_id,
                line,
                pos,
                wtype,
                waqf_code,
                ax: ax.round() as i16,
                ay: ay.round() as i16,
                surah_num,
                verse_num,
                ayah_or_surah,
                word_idx,
                adv_w,
            });
        }

        // Calcul du masque is_centered 100% basé sur la géométrie QCF V4 (1441H)
        let mut line_advs = [0.0f64; 16];
        let mut line_is_hdr = [false; 16];
        let mut line_ends_surah = [false; 16];
        let mut line_present = [false; 16];

        for it in &page_items {
            let l = it.line as usize;
            if l >= 1 && l <= 15 {
                line_present[l] = true;
                line_advs[l] += it.adv_w;
                if it.wtype == WTYPE_SURAH_HEADER || it.wtype == WTYPE_BISMILLAH {
                    line_is_hdr[l] = true;
                }
                if it.wtype == WTYPE_END && it.verse_num > 0 {
                    if surah_max_verse.get(&it.surah_num) == Some(&it.verse_num) {
                        line_ends_surah[l] = true;
                    }
                }
            }
        }

        let mut page_max_adv = 0.0f64;
        for l in 1..=15 {
            if line_present[l] && !line_is_hdr[l] && line_advs[l] > page_max_adv {
                page_max_adv = line_advs[l];
            }
        }

        let mut c_mask = 0u16;
        for l in 1..=15 {
            if !line_present[l] { continue; }
            let ratio = if page_max_adv > 0.0 { line_advs[l] / page_max_adv } else { 1.0 };
            let centered = page <= 2
                || line_is_hdr[l]
                || ratio < 0.82
                || (line_ends_surah[l] && ratio < 0.87);
            if centered {
                c_mask |= 1u16 << (l - 1);
            }
        }
        page_centered_masks[(page - 1) as usize] = c_mask;

        let page_offset = layout_bytes.len() as u32;
        let page_word_count = page_items.len() as u16;
        for it in &page_items {
            let meta: u16 = (it.line as u16 & 0x0F)
                | ((it.pos as u16 & 0x3F) << 4)
                | ((it.waqf_code as u16 & 0x07) << 10)
                | ((it.wtype as u16 & 0x07) << 13);
            let packed = PackedWordInstance {
                archetype_id: it.dense_id,
                packed_meta: meta,
                anchor_x: it.ax,
                anchor_y: it.ay,
            };
            unsafe {
                let slice = std::slice::from_raw_parts(
                    &packed as *const PackedWordInstance as *const u8,
                    std::mem::size_of::<PackedWordInstance>(),
                );
                layout_bytes.extend_from_slice(slice);
            }
            inst_ayah_or_surah.push(it.ayah_or_surah);
            inst_word_idx.push(it.word_idx);
            total_words += 1;
        }

        page_index_table.push(PageIndexEntry {
            file_offset: page_offset,
            word_count: page_word_count,
            line_count: max_line,
            reserved: 0,
        });
    }

    let total_ayahs = (next_ayah_id - 1) as u32;
    println!("   ✔ {} versets indexés | {} Sajdahs | {} Quarters.", total_ayahs, sajdah_count, quarter_count);

    // 4. SÉRIALISATION & COMPRESSION DE LAYOUT_META (Alignement 16-bits d'abord pour TypedArrays JS)
    println!("-> [4/5] Compression Zstd de layout_meta...");
    let mut uncompressed_meta = Vec::with_capacity(
        inst_ayah_or_surah.len() * 2
            + page_centered_masks.len() * 2
            + ayah_verse_numbers.len() * 2
            + ayah_surah_ids.len()
            + inst_word_idx.len(),
    );
    for &v in &inst_ayah_or_surah { uncompressed_meta.extend_from_slice(&v.to_le_bytes()); }
    for &v in &page_centered_masks { uncompressed_meta.extend_from_slice(&v.to_le_bytes()); }
    for &v in &ayah_verse_numbers { uncompressed_meta.extend_from_slice(&v.to_le_bytes()); }
    uncompressed_meta.extend_from_slice(&ayah_surah_ids);
    uncompressed_meta.extend_from_slice(&inst_word_idx);

    let compressed_meta = zstd::encode_all(&uncompressed_meta[..], 19).expect("Erreur Zstd meta");
    println!(
        "   ✔ layout_meta : {:.1} Ko -> {:.1} Ko compressés.",
        uncompressed_meta.len() as f64 / 1024.0,
        compressed_meta.len() as f64 / 1024.0
    );

    // 5. ASSEMBLAGE FINAL
    println!("-> [5/5] Assemblage de qcf4_lite_v7.qvec (v7)...");
    let out_path = Path::new("../qcf4_lite_v7.qvec");
    let out_file = File::create(out_path)?;
    let mut writer = BufWriter::new(out_file);

    let header_size = std::mem::size_of::<QVecHeader>() as u32;
    let page_index_offset = header_size;
    let glyph_index_offset = page_index_offset + (page_index_table.len() * std::mem::size_of::<PageIndexEntry>()) as u32;
    let waqf_glyphs_offset = glyph_index_offset + (glyph_offsets.len() * 4) as u32;
    let geom_data_offset = waqf_glyphs_offset + waqf_glyphs_bytes.len() as u32;
    let layout_meta_offset = geom_data_offset + compressed_geom.len() as u32;
    let layout_data_offset = layout_meta_offset + compressed_meta.len() as u32;

    let header = QVecHeader {
        magic: *MAGIC,
        version: VERSION,
        total_pages: 604,
        total_archetypes: dense_counter as u32,
        total_layout_words: total_words,
        total_waqfs: total_waqfs_found,
        total_ayahs,
        upm: 2048,
        flags: 0x01,
        page_index_offset,
        glyph_index_offset,
        waqf_glyphs_offset,
        geom_data_offset,
        layout_meta_offset,
        layout_data_offset,
        compressed_geom_size: compressed_geom.len() as u32,
        uncompressed_geom_size: uncompressed_geom.len() as u32,
        compressed_meta_size: compressed_meta.len() as u32,
        uncompressed_meta_size: uncompressed_meta.len() as u32,
        padding: [0; 12],
    };

    unsafe {
        let slice = std::slice::from_raw_parts(&header as *const QVecHeader as *const u8, std::mem::size_of::<QVecHeader>());
        writer.write_all(slice)?;
    }
    for entry in &page_index_table {
        unsafe {
            let slice = std::slice::from_raw_parts(entry as *const PageIndexEntry as *const u8, std::mem::size_of::<PageIndexEntry>());
            writer.write_all(slice)?;
        }
    }
    for off in &glyph_offsets { writer.write_all(&off.to_le_bytes())?; }
    writer.write_all(&waqf_glyphs_bytes)?;
    writer.write_all(&compressed_geom)?;
    writer.write_all(&compressed_meta)?;
    writer.write_all(&layout_bytes)?;
    writer.flush()?;

    let final_size = std::fs::metadata(out_path)?.len();
    println!("-------------------------------------------------------------------------------------");
    println!("🎉 BINAIRE QVEC v7 COMPILÉ EN {:.2?} ! TAILLE : {:.2} Mo", t0.elapsed(), final_size as f64 / 1_048_576.0);
    println!("=====================================================================================");
    Ok(())
}