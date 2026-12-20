# `.qvec` Binary Format Specification (Version 7)

**Status:** Production (`qcf4_lite_v7.qvec`, 9.37 MB)  
**Byte Order:** Little-Endian (`LE`)  
**Coordinate Grid:** 2048 Units Per Em (`UPM`), Cartesian (`+Y` up, baseline `Y = 0`)  
**Compression:** Zstandard Level 19 (`RFC 8878`) on Geometry and Autonomous Layout Metadata payloads; uncompressed `mmap`-aligned index and layout streams.

---

## 1. File Layout Overview

```text
┌─────────────────────────────────────────────────────────────────────────┐
│ 1. QVecHeader (80 bytes, #[repr(C, packed)])                            │
├─────────────────────────────────────────────────────────────────────────┤
│ 2. PageIndexEntry Table (604 × 8 bytes = 4,832 B)        [Uncompressed] │
├─────────────────────────────────────────────────────────────────────────┤
│ 3. Glyph Offset Table (25,707 × 4 bytes = 102,828 B)     [Uncompressed] │
├─────────────────────────────────────────────────────────────────────────┤
│ 4. 5 Canonical Waqf Glyphs (< 1 KB)                      [Uncompressed] │
├─────────────────────────────────────────────────────────────────────────┤
│ 5. Geometry Data Block (25,707 Archetypes)      [Zstd L19: 8.61 MB]     │
├─────────────────────────────────────────────────────────────────────────┤
│ 6. Autonomous Layout Metadata (layout_meta)     [Zstd L19: 19.6 KB]     │
├─────────────────────────────────────────────────────────────────────────┤
│ 7. Page Layout Stream (84,109 × 8 B = 672,872 B)         [Uncompressed] │
└─────────────────────────────────────────────────────────────────────────┘
```

### Changes from Version 6 → Version 7
* **Header:** `version` bumped from `6` to `7`; field at offset `20` changed from `max_mushaf_word_id` (`83,684`) to `total_ayahs` (`6,236`); Section 6 changed from external `word_lookup` (`159.5 KB`) to autonomous `layout_meta` (`19.6 KB`).
* **`PackedWordInstance`:** Reserved bits `13..15` of `packed_meta` now encode `word_type` (`0..5`), cleanly isolating the 15 Sajdah ornaments (`#1969`) and 199 quarter markers (`۞`).
* **Zero External Database Dependency:** Client renderers read full 1441H pages, centering masks, and Surah/Ayah/word indices directly from `.qvec`.

---

## 2. `QVecHeader` (80 Bytes)

| Offset | Size | Field | Type | Value (v7) / Description |
| :--- | :---: | :--- | :--- | :--- |
| `0..4` | 4 | `magic` | `[u8; 4]` | `"QVEC"` (`0x51, 0x56, 0x45, 0x43`) |
| `4..6` | 2 | `version` | `u16` | `7` |
| `6..8` | 2 | `total_pages` | `u16` | `604` |
| `8..12` | 4 | `total_archetypes` | `u32` | `25,707` |
| `12..16` | 4 | `total_layout_words` | `u32` | `84,109` |
| `16..20` | 4 | `total_waqfs` | `u32` | `4,272` |
| `20..24` | 4 | `total_ayahs` | `u32` | `6,236` |
| `24..26` | 2 | `upm` | `u16` | `2048` |
| `26..28` | 2 | `flags` | `u16` | `0x0001` (Zstd-compressed geometry & metadata) |
| `28..32` | 4 | `page_index_offset` | `u32` | `80` |
| `32..36` | 4 | `glyph_index_offset` | `u32` | `4,912` (`80 + 604 × 8`, 4-byte aligned) |
| `36..40` | 4 | `waqf_glyphs_offset` | `u32` | `107,740` (`4,912 + 25,707 × 4`) |
| `40..44` | 4 | `geom_data_offset` | `u32` | Start of Zstd geometry block |
| `44..48` | 4 | `layout_meta_offset` | `u32` | Start of Zstd `layout_meta` block |
| `48..52` | 4 | `layout_data_offset` | `u32` | Start of uncompressed 604-page layout stream |
| `52..56` | 4 | `compressed_geom_size` | `u32` | Compressed geometry size (`8.61 MB`) |
| `56..60` | 4 | `uncompressed_geom_size` | `u32` | Decompressed geometry size (`16.14 MB`) |
| `60..64` | 4 | `compressed_meta_size` | `u32` | Compressed `layout_meta` size (`~19.6 KB`) |
| `64..68` | 4 | `uncompressed_meta_size` | `u32` | `272,246 B` (`265.9 KB`) |
| `68..80` | 12 | `padding` | `[u8; 12]` | Zero alignment padding (`0x00`) |

---

## 3. Page Directory (`PageIndexEntry` — 8 Bytes × 604)

Located at `page_index_offset`. Entry `p - 1` corresponds to page `p` (`1..604`):
* `file_offset` (`u32`): Byte offset relative to `layout_data_offset` (`file_offset / 8` gives the starting instance index `baseInstIdx` in `layout_meta` arrays).
* `word_count` (`u16`): Number of `PackedWordInstance` entries on this page.
* `line_count` (`u8`): Maximum line number on this page.
* `reserved` (`u8`): `0x00`.

---

## 4. Glyph Offset Table & Canonical Waqf Glyphs

* **Glyph Offset Table (`glyph_index_offset`):** Array of `total_archetypes` (`25,707`) `u32` offsets pointing into the **decompressed** Geometry Data Block. The byte length of archetype `i` is `offsets[i + 1] - offsets[i]` (or `uncompressed_geom_size - offsets[i]` for the last entry).
* **5 Canonical Waqf Glyphs (`waqf_glyphs_offset`):** Stored sequentially for codes `1..5` (`1=ۚ Jīm`, `2=ۗ Qalē`, `3=ۖ Ṣalē`, `4=ۘ Mīm`, `5=ۛ Muʿānaqah`). Each entry consists of:
  1. `opcodes_len` (`u16`)
  2. `opcodes` (`[u8; opcodes_len]`)
  3. `coords_len` (`u16`)
  4. `coords` (`[u8; coords_len]`)

---

## 5. Geometry Data Block (Zstd Level 19)

Once decompressed to `uncompressed_geom_size` (`16.14 MB`), each archetype at `offsets[i]` contains:
1. `adv_w` (`i16`): Typographic advance width in UPM.
2. `opcodes_len` (`u16`): Byte length of the packed 2-bit opcode stream.
3. `opcodes` (`[u8; opcodes_len]`): 4 opcodes per byte, MSB-first (`shifts [6, 4, 2, 0]`):
   * `00` (`0`): `Z` (`closePath`, 0 coordinates; trailing padding bits are `00`)
   * `01` (`1`): `M` (`moveTo`, 2 VarInts: `Δx, Δy`)
   * `10` (`2`): `L` (`lineTo`, 2 VarInts: `Δx, Δy`)
   * `11` (`3`): `Q` (`quadTo`, 4 VarInts: `Δcx, Δcy, Δx_from_c, Δy_from_c`)
4. `coords`: Stream of unsigned LEB128 VarInts encoding ZigZag-mapped signed 32-bit deltas:
   * Encode: `((n << 1) ^ (n >> 31))`
   * Decode: `(u >>> 1) ^ -(u & 1)`

---

## 6. Autonomous `layout_meta` Block (Zstd Level 19)

Provides complete Quranic coordinate and layout metadata for all `W = total_layout_words` (`84,109`) instances, `P = total_pages` (`604`), and `A = total_ayahs + 1` (`6,237`). After Zstd decompression (`272,246` bytes), all 16-bit arrays precede 8-bit arrays to guarantee even-byte alignment for JavaScript `TypedArray` views:

1. `inst_ayah_or_surah` (`[u16; W]`, offset `0..168,218`):
   * For `word_type ∈ {0, 1, 2, 3}`: canonical `ayah_id` (`1..6,236`).
   * For `word_type ∈ {4, 5}` (`SURAH_HEADER`, `BISMILLAH`): `surah_number` (`1..114`).
2. `page_centered_masks` (`[u16; P]`, offset `168,218..169,426`):
   * 15-bit line centering mask for page `p` (`1..604`). Bit `(line_number - 1)` is `1` if the line is centered (Pages 1–2, headers, Basmalas, and short end-of-Surah lines), `0` if justified.
3. `ayah_verse_numbers` (`[u16; A]`, offset `169,426..181,900`):
   * Lookup from `ayah_id` (`1..6,236`) to `verse_number` (`1..286`). Index `0` is unused (`0`).
4. `ayah_surah_ids` (`[u8; A]`, offset `181,900..188,137`):
   * Lookup from `ayah_id` (`1..6,236`) to `surah_id` (`1..114`). Index `0` is unused (`0`).
5. `inst_word_idx` (`[u8; W]`, offset `188,137..272,246`):
   * For `word_type == 0` (`WORD`): 0-based word index within its verse (`0..127`).
   * For non-word instances (`word_type ∈ {1..5}`): `255` (`0xFF`).

---

## 7. Page Layout Stream (`PackedWordInstance` — 8 Bytes × 84,109)

Located at `layout_data_offset` (uncompressed), ordered by `(page_number, line_number, word_position)`:
* `archetype_id` (`u16`): Dense archetype index (`0..25,706`).
* `packed_meta` (`u16`):
  * Bits `0..3`: `line_number` (`1..15`)
  * Bits `4..9`: `word_position` (`1..63`)
  * Bits `10..12`: `waqf_code` (`0..5`)
  * Bits `13..15`: `word_type`:
    * `0`: `WORD` (Quranic word token)
    * `1`: `END` (Verse-end rosette medallion)
    * `2`: `QUARTER` (Hizb quarter ornament `۞`)
    * `3`: `SAJDAH` (Prostration ornament `۩`)
    * `4`: `SURAH_HEADER` (Surah banner title)
    * `5`: `BISMILLAH` (Opening Basmala)
* `anchor_x` (`i16`): Signed UPM horizontal offset for attached Waqf.
* `anchor_y` (`i16`): Signed UPM vertical offset above baseline (`0` if `waqf_code == 0`).