use rusqlite::Connection;
use serde_json::Value;
use std::collections::HashMap;
use std::error::Error;
use std::fs::File;
use std::io::{BufWriter, Write};
use std::path::Path;
use std::time::Instant;

const MAGIC: &[u8; 4] = b"QVEC";
const VERSION: u16 = 6;

// En-tête v6 : 80 octets stricts (alignement 4 octets garanti pour TypedArrays JS)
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
    println!(" 🚀 COMPILATEUR QVEC v6 (INDEX DIRECT MUSHAF_WORD_ID POUR TARSIKH)");
    println!("=====================================================================================");

    let db_path = Path::new("../qcf_tol_3levels.db");
    let conn = Connection::open(db_path)?;

    // 1. EXTRACTION & MAPPING DENSE DES ARCHÉTYPES
    println!("-> [1/5] Extraction des archétypes de texte...");
    let mut stmt = conn.prepare("SELECT archetype_id, advance_width, optimized_path_commands FROM archetype_glyphs ORDER BY archetype_id ASC;")?;
    let mut glyph_offsets: Vec<u32> = Vec::new();
    let mut uncompressed_geom = Vec::new();
    let mut id_to_dense: HashMap<u32, u16> = HashMap::new();

    let mut rows = stmt.query([])?;
    let mut dense_counter = 0u16;

    while let Some(row) = rows.next()? {
        let db_id: u32 = row.get(0)?;
        let adv_w: f64 = row.get(1).unwrap_or(1200.0);
        let path_json: String = row.get(2)?;

        id_to_dense.insert(db_id, dense_counter);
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

    // 3. EXTRACTION DE LA TABLE DIRECTE MUSHAF_WORD_ID -> (ARCHETYPE + WAQF) POUR TARSIKH
    println!("-> [3/5] Construction de l'index direct mushaf_word_id (O(1) pour Tarsikh)...");
    let max_mw_id: u32 = conn.query_row(
        "SELECT COALESCE(MAX(mushaf_word_id), 0) FROM mushaf_layout_optimized;",
        [],
        |r| r.get(0)
    )?;
    let n_lookup = (max_mw_id as usize) + 1;

    // Colonnes séparées (16-bits en premier pour alignement parfait en JavaScript Int16Array/Uint16Array)
    let mut lk_arch_ids = vec![0xFFFFu16; n_lookup];
    let mut lk_ax = vec![0i16; n_lookup];
    let mut lk_ay = vec![0i16; n_lookup];
    let mut lk_waqf = vec![0u8; n_lookup];

    let mut stmt_lk = conn.prepare(
        "SELECT m.mushaf_word_id, m.archetype_id,
                COALESCE(w.waqf_code, 0), COALESCE(w.anchor_x, 0.0), COALESCE(w.anchor_y, 0.0)
         FROM mushaf_layout_optimized m
         LEFT JOIN layout_waqfs w ON m.word_id = w.word_id
         WHERE m.mushaf_word_id IS NOT NULL AND m.mushaf_word_id > 0;"
    )?;
    let mut rows_lk = stmt_lk.query([])?;
    let mut mapped_mw_count = 0;
    while let Some(row) = rows_lk.next()? {
        let mw_id: u32 = row.get(0)?;
        let db_arch_id: u32 = row.get(1)?;
        let wc: u8 = row.get(2)?;
        let ax: f64 = row.get(3)?;
        let ay: f64 = row.get(4)?;

        if let Some(&dense_id) = id_to_dense.get(&db_arch_id) {
            let idx = mw_id as usize;
            if idx < n_lookup {
                lk_arch_ids[idx] = dense_id;
                lk_ax[idx] = ax.round() as i16;
                lk_ay[idx] = ay.round() as i16;
                lk_waqf[idx] = wc;
                mapped_mw_count += 1;
            }
        }
    }

    let mut uncompressed_lookup = Vec::with_capacity(n_lookup * 7);
    for &v in &lk_arch_ids { uncompressed_lookup.extend_from_slice(&v.to_le_bytes()); }
    for &v in &lk_ax { uncompressed_lookup.extend_from_slice(&v.to_le_bytes()); }
    for &v in &lk_ay { uncompressed_lookup.extend_from_slice(&v.to_le_bytes()); }
    uncompressed_lookup.extend_from_slice(&lk_waqf);

    let compressed_lookup = zstd::encode_all(&uncompressed_lookup[..], 19).expect("Erreur Zstd lookup");
    println!("   ✔ {} mushaf_words indexés ({:.1} Ko compressés).", mapped_mw_count, compressed_lookup.len() as f64 / 1024.0);

    // 4. EXTRACTION DU LAYOUT COMPLET (POUR READ_QVEC / USAGE AUTONOME)
    println!("-> [4/5] Extraction du layout des 604 pages...");
    let mut page_index_table: Vec<PageIndexEntry> = Vec::new();
    let mut layout_bytes = Vec::new();
    let mut total_words = 0;
    let mut total_waqfs_found = 0;

    for page in 1..=604 {
        let mut stmt_layout = conn.prepare(
            "SELECT m.archetype_id, m.line_number, m.word_position,
                    COALESCE(w.waqf_code, 0), COALESCE(w.anchor_x, 0.0), COALESCE(w.anchor_y, 0.0)
             FROM mushaf_layout_optimized m
             LEFT JOIN layout_waqfs w ON m.word_id = w.word_id
             WHERE m.page_number = ?
             ORDER BY m.line_number ASC, m.word_position ASC;"
        )?;
        let mut rows_l = stmt_layout.query([page])?;
        let page_offset = layout_bytes.len() as u32;
        let mut page_word_count = 0;
        let mut max_line = 0u8;

        while let Some(row) = rows_l.next()? {
            let db_id: u32 = row.get(0)?;
            let line: u8 = row.get(1)?;
            let pos: u8 = row.get(2)?;
            let waqf_code: u8 = row.get(3)?;
            let ax: f64 = row.get(4)?;
            let ay: f64 = row.get(5)?;

            let dense_id = *id_to_dense.get(&db_id).expect("Archetype ID introuvable");
            if waqf_code > 0 { total_waqfs_found += 1; }

            let meta: u16 = (line as u16 & 0x0F) | ((pos as u16 & 0x3F) << 4) | ((waqf_code as u16 & 0x07) << 10);
            let packed = PackedWordInstance {
                archetype_id: dense_id,
                packed_meta: meta,
                anchor_x: ax.round() as i16,
                anchor_y: ay.round() as i16,
            };
            unsafe {
                let slice = std::slice::from_raw_parts(&packed as *const PackedWordInstance as *const u8, std::mem::size_of::<PackedWordInstance>());
                layout_bytes.extend_from_slice(slice);
            }
            page_word_count += 1;
            total_words += 1;
            if line > max_line { max_line = line; }
        }
        page_index_table.push(PageIndexEntry { file_offset: page_offset, word_count: page_word_count, line_count: max_line, reserved: 0 });
    }

    // 5. ASSEMBLAGE FINAL
    println!("-> [5/5] Assemblage de qcf4_lite.qvec (v6)...");
    let out_path = Path::new("../qcf4_lite.qvec");
    let out_file = File::create(out_path)?;
    let mut writer = BufWriter::new(out_file);

    let header_size = std::mem::size_of::<QVecHeader>() as u32;
    let page_index_offset = header_size;
    let glyph_index_offset = page_index_offset + (page_index_table.len() * std::mem::size_of::<PageIndexEntry>()) as u32;
    let waqf_glyphs_offset = glyph_index_offset + (glyph_offsets.len() * 4) as u32;
    let geom_data_offset = waqf_glyphs_offset + waqf_glyphs_bytes.len() as u32;
    let word_lookup_offset = geom_data_offset + compressed_geom.len() as u32;
    let layout_data_offset = word_lookup_offset + compressed_lookup.len() as u32;

    let header = QVecHeader {
        magic: *MAGIC,
        version: VERSION,
        total_pages: 604,
        total_archetypes: dense_counter as u32,
        total_layout_words: total_words,
        total_waqfs: total_waqfs_found,
        max_mushaf_word_id: max_mw_id,
        upm: 2048,
        flags: 0x01,
        page_index_offset,
        glyph_index_offset,
        waqf_glyphs_offset,
        geom_data_offset,
        word_lookup_offset,
        layout_data_offset,
        compressed_geom_size: compressed_geom.len() as u32,
        uncompressed_geom_size: uncompressed_geom.len() as u32,
        compressed_lookup_size: compressed_lookup.len() as u32,
        uncompressed_lookup_size: uncompressed_lookup.len() as u32,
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
    writer.write_all(&compressed_lookup)?;
    writer.write_all(&layout_bytes)?;
    writer.flush()?;

    let final_size = std::fs::metadata(out_path)?.len();
    println!("-------------------------------------------------------------------------------------");
    println!("🎉 BINAIRE QVEC v6 COMPILÉ EN {:.2?} ! TAILLE : {:.2} Mo", t0.elapsed(), final_size as f64 / 1_048_576.0);
    println!("=====================================================================================");
    Ok(())
}