/**
 * Projet Q-Vector — Phase 1 : Extraction Brute (Node.js)
 * Version ultra-légère en mémoire (LRU cache + Cursor streaming)
 */

const fs = require('fs');
const path = require('path');
const opentype = require('opentype.js');
const Database = require('better-sqlite3');
const mysql = require('mysql2/promise');

const BASE_DIR = path.resolve(__dirname);
const ROOT_DIR = path.resolve(__dirname, '..', '..');
const SQLITE_FILE = path.join(ROOT_DIR, 'qcf_raw_extracted.db');

// Configuration MariaDB / MySQL (phpMyAdmin)
const MYSQL_CONFIG = {
  host: '127.0.0.1',
  user: 'root',
  password: '',
  database: 'quran_static',
  waitForConnections: true,
  connectionLimit: 10
};

// --- DÉTECTION DES DOSSIERS ---
function resolvePath(type, candidateSubdirs) {
  for (const base of [ROOT_DIR, BASE_DIR]) {
    for (const sub of candidateSubdirs) {
      const candidate = path.join(base, sub);
      if (fs.existsSync(candidate)) {
        const files = fs.readdirSync(candidate);
        if (type === 'fonts' && files.some(f => f.toLowerCase().endsWith('.ttf'))) {
          return candidate;
        }
        if (type === 'pages' && files.some(f => f.endsWith('.json'))) {
          return candidate;
        }
      }
    }
  }
  return null;
}

const FONTS_DIR = resolvePath('fonts', [
  path.join('quran-qcf4-main', 'quran-qcf4-main', 'fonts'),
  path.join('quran-qcf4-main', 'fonts'),
  'fonts',
  path.join('..', 'fonts')
]);

const PAGES_DIR = resolvePath('pages', [
  path.join('quran-qcf4-main', 'quran-qcf4-main', 'pages'),
  path.join('quran-qcf4-main', 'pages'),
  'pages',
  path.join('..', 'pages')
]);

console.log('=== Projet Q-Vector : Lancement Phase 1 (Extraction Brute) ===');
console.log(`[✓] Dossier Polices TTF : ${FONTS_DIR}`);
console.log(`[✓] Dossier Pages JSON  : ${PAGES_DIR}`);

// Indexation des polices TTF disponibles
const fontFilesMap = new Map();
for (const file of fs.readdirSync(FONTS_DIR)) {
  if (file.toLowerCase().endsWith('.ttf')) {
    const baseName = path.basename(file, path.extname(file)).toLowerCase();
    fontFilesMap.set(baseName, path.join(FONTS_DIR, file));
  }
}

// CACHE LRU (3 polices maximum conservées en RAM)
const loadedFonts = new Map();
const MAX_CACHED_FONTS = 3;

function getFont(fontName) {
  if (loadedFonts.has(fontName)) {
    return loadedFonts.get(fontName);
  }

  // Libère les anciennes polices de la RAM (sauf QCF4_QBSML réutilisée pour les en-têtes)
  if (loadedFonts.size >= MAX_CACHED_FONTS) {
    for (const [cachedName] of loadedFonts) {
      if (cachedName !== 'QCF4_QBSML') {
        loadedFonts.delete(cachedName);
        break;
      }
    }
  }

  const cleanName = fontName.toLowerCase();
  let fontPath = fontFilesMap.get(cleanName) 
              || fontFilesMap.get(`${cleanName}_w`)
              || fontFilesMap.get(cleanName.replace('_w', ''));

  if (!fontPath) {
    throw new Error(`Police introuvable : "${fontName}" dans ${FONTS_DIR}`);
  }

  const fileBuffer = fs.readFileSync(fontPath);
  const arrayBuffer = fileBuffer.buffer.slice(
    fileBuffer.byteOffset,
    fileBuffer.byteOffset + fileBuffer.byteLength
  );

  const font = opentype.parse(arrayBuffer);
  loadedFonts.set(fontName, font);
  return font;
}

function parsePathCommands(commands) {
  const normCommands = [];
  let numPoints = 0;
  let numContours = 0;

  for (const cmd of commands) {
    if (cmd.type === 'M') {
      normCommands.push({ type: 'M', pts: [[cmd.x, cmd.y]] });
      numPoints += 1;
      numContours += 1;
    } else if (cmd.type === 'L') {
      normCommands.push({ type: 'L', pts: [[cmd.x, cmd.y]] });
      numPoints += 1;
    } else if (cmd.type === 'Q') {
      normCommands.push({ type: 'Q', pts: [[cmd.x1, cmd.y1], [cmd.x, cmd.y]] });
      numPoints += 2;
    } else if (cmd.type === 'C') {
      normCommands.push({ type: 'C', pts: [[cmd.x1, cmd.y1], [cmd.x2, cmd.y2], [cmd.x, cmd.y]] });
      numPoints += 3;
    } else if (cmd.type === 'Z') {
      normCommands.push({ type: 'Z' });
    }
  }

  return { normCommands, numPoints, numContours };
}

async function run() {
  if (fs.existsSync(SQLITE_FILE)) fs.unlinkSync(SQLITE_FILE);
  const db = new Database(SQLITE_FILE);
  db.pragma('journal_mode = WAL');
  db.pragma('synchronous = OFF');

  db.exec(`
    CREATE TABLE raw_glyphs (
      glyph_uid TEXT PRIMARY KEY,
      font_name TEXT NOT NULL,
      char_code INTEGER NOT NULL,
      glyph_name TEXT,
      glyph_index INTEGER NOT NULL,
      bbox_x_min REAL NOT NULL,
      bbox_y_min REAL NOT NULL,
      bbox_x_max REAL NOT NULL,
      bbox_y_max REAL NOT NULL,
      advance_width REAL NOT NULL,
      num_contours INTEGER NOT NULL,
      num_points INTEGER NOT NULL,
      path_commands TEXT NOT NULL
    );

    CREATE TABLE mushaf_layout (
      word_id INTEGER PRIMARY KEY AUTOINCREMENT,
      mushaf_word_id INTEGER,
      page_number INTEGER NOT NULL,
      line_number INTEGER NOT NULL,
      word_position INTEGER NOT NULL,
      word_type TEXT NOT NULL,
      surah_number INTEGER,
      verse_number INTEGER,
      arabic_text TEXT,
      glyph_uid TEXT NOT NULL,
      FOREIGN KEY(glyph_uid) REFERENCES raw_glyphs(glyph_uid)
    );

    CREATE INDEX idx_page_line ON mushaf_layout(page_number, line_number);
    CREATE INDEX idx_mushaf_word ON mushaf_layout(mushaf_word_id);
  `);

  const insertGlyph = db.prepare(`
    INSERT OR IGNORE INTO raw_glyphs 
    (glyph_uid, font_name, char_code, glyph_name, glyph_index, bbox_x_min, bbox_y_min, bbox_x_max, bbox_y_max, advance_width, num_contours, num_points, path_commands)
    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
  `);

  const insertLayout = db.prepare(`
    INSERT INTO mushaf_layout 
    (mushaf_word_id, page_number, line_number, word_position, word_type, surah_number, verse_number, arabic_text, glyph_uid)
    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
  `);

  const savePageTransaction = db.transaction((glyphs, layouts) => {
    for (const g of glyphs) insertGlyph.run(...g);
    for (const l of layouts) insertLayout.run(...l);
  });

  const processedGlyphs = new Set();
  let totalOccurrences = 0;
  let currentMushafWordId = 1;

  console.log('-> Extraction géométrique et partition des 604 pages...');

  for (let pageNum = 1; pageNum <= 604; pageNum++) {
    const pageFileName = String(pageNum).padStart(3, '0') + '.json';
    const pageFilePath = path.join(PAGES_DIR, pageFileName);

    if (!fs.existsSync(pageFilePath)) continue;

    const pageData = JSON.parse(fs.readFileSync(pageFilePath, 'utf8'));
    const defaultFontName = pageData.font;

    const pageGlyphs = [];
    const pageLayout = [];

    for (const lineObj of pageData.lines) {
      const lineNum = lineObj.line;
      let wordPos = 1;

      for (const word of lineObj.words) {
        totalOccurrences++;
        const fontName = word.font || defaultFontName;
        const charCode = word.code;
        const hexCode = charCode.toString(16).toUpperCase();
        const glyphUid = `${fontName}_${hexCode}`;

        if (!processedGlyphs.has(glyphUid)) {
          const font = getFont(fontName);
          const glyph = font.charToGlyph(String.fromCodePoint(charCode));

          const advanceWidth = glyph.advanceWidth || 0;
          let bbox = { x1: 0, y1: 0, x2: 0, y2: 0 };
          try {
            if (glyph.getBoundingBox) {
              const b = glyph.getBoundingBox();
              if (b && typeof b.x1 === 'number') bbox = b;
            }
          } catch (e) {}

          const rawCommands = (glyph.path && glyph.path.commands) ? glyph.path.commands : [];
          const { normCommands, numPoints, numContours } = parsePathCommands(rawCommands);

          pageGlyphs.push([
            glyphUid,
            fontName,
            charCode,
            glyph.name || `uni${hexCode}`,
            glyph.index || 0,
            bbox.x1,
            bbox.y1,
            bbox.x2,
            bbox.y2,
            advanceWidth,
            numContours,
            numPoints,
            JSON.stringify(normCommands)
          ]);

          processedGlyphs.add(glyphUid);
        }

        let mushafWordId = null;
        if (word.type === 'word' || word.type === 'end') {
          mushafWordId = currentMushafWordId++;
        }

        let surahNum = word.sura || null;
        let verseNum = null;
        if (word.verse_key) {
          const parts = word.verse_key.split(':');
          surahNum = parseInt(parts[0], 10);
          verseNum = parseInt(parts[1], 10);
        }

        pageLayout.push([
          mushafWordId,
          pageNum,
          lineNum,
          wordPos++,
          word.type || 'word',
          surahNum,
          verseNum,
          word.text || null,
          glyphUid
        ]);
      }
    }

    // Écriture immédiate par page pour libérer la mémoire vive
    savePageTransaction(pageGlyphs, pageLayout);

    if (pageNum % 25 === 0 || pageNum === 604) {
      const memUsageMB = (process.memoryUsage().heapUsed / 1024 / 1024).toFixed(0);
      process.stdout.write(`  Progression : Page ${pageNum}/604 | Glyphes : ${processedGlyphs.size} | RAM : ${memUsageMB} Mo\r`);
    }
  }

  console.log(`\n\n=== Extraction locale réussie ===`);
  console.log(`- Glyphes uniques extraits : ${processedGlyphs.size}`);
  console.log(`- Total éléments Mushaf    : ${totalOccurrences}`);
 console.log(`- Mots/rosaces indexés     : ${currentMushafWordId - 1} / 83684`);
  console.log(`- Base SQLite générée      : ${SQLITE_FILE} (${(fs.statSync(SQLITE_FILE).size / (1024 * 1024)).toFixed(2)} Mo)`);

  db.close();

  if (process.argv.includes('--mysql')) {
    await syncToMySQL();
  }
}

async function syncToMySQL() {
  console.log('\n-> Synchronisation vers MariaDB (phpMyAdmin) en flux continu...');
  const pool = mysql.createPool(MYSQL_CONFIG);
  const db = new Database(SQLITE_FILE, { readonly: true });

  await pool.query(`
    CREATE TABLE IF NOT EXISTS raw_glyphs (
      glyph_uid VARCHAR(64) PRIMARY KEY,
      font_name VARCHAR(32) NOT NULL,
      char_code INT NOT NULL,
      glyph_name VARCHAR(64),
      glyph_index INT NOT NULL,
      bbox_x_min DOUBLE NOT NULL,
      bbox_y_min DOUBLE NOT NULL,
      bbox_x_max DOUBLE NOT NULL,
      bbox_y_max DOUBLE NOT NULL,
      advance_width DOUBLE NOT NULL,
      num_contours INT NOT NULL,
      num_points INT NOT NULL,
      path_commands LONGTEXT NOT NULL
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
  `);

  await pool.query(`
    CREATE TABLE IF NOT EXISTS mushaf_layout (
      word_id INT AUTO_INCREMENT PRIMARY KEY,
      mushaf_word_id INT DEFAULT NULL,
      page_number INT NOT NULL,
      line_number INT NOT NULL,
      word_position INT NOT NULL,
      word_type VARCHAR(20) NOT NULL,
      surah_number INT,
      verse_number INT,
      arabic_text VARCHAR(255),
      glyph_uid VARCHAR(64) NOT NULL,
      KEY idx_page_line (page_number, line_number),
      KEY idx_glyph (glyph_uid),
      KEY idx_mushaf_word (mushaf_word_id)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
  `);

  const BATCH_SIZE = 500;

  console.log('-> Insertion continue des raw_glyphs dans MySQL...');
  const glyphStmt = db.prepare('SELECT * FROM raw_glyphs');
  let glyphBatch = [];
  let count = 0;

  for (const g of glyphStmt.iterate()) {
    glyphBatch.push([
      g.glyph_uid, g.font_name, g.char_code, g.glyph_name, g.glyph_index,
      g.bbox_x_min, g.bbox_y_min, g.bbox_x_max, g.bbox_y_max,
      g.advance_width, g.num_contours, g.num_points, g.path_commands
    ]);
    if (glyphBatch.length >= BATCH_SIZE) {
      await pool.query(`
        INSERT INTO raw_glyphs 
        (glyph_uid, font_name, char_code, glyph_name, glyph_index, bbox_x_min, bbox_y_min, bbox_x_max, bbox_y_max, advance_width, num_contours, num_points, path_commands)
        VALUES ?
        ON DUPLICATE KEY UPDATE advance_width = VALUES(advance_width)
      `, [glyphBatch]);
      count += glyphBatch.length;
      glyphBatch = [];
      process.stdout.write(`  Glyphes transférés : ${count}...\r`);
    }
  }
  if (glyphBatch.length > 0) {
    await pool.query(`
      INSERT INTO raw_glyphs 
      (glyph_uid, font_name, char_code, glyph_name, glyph_index, bbox_x_min, bbox_y_min, bbox_x_max, bbox_y_max, advance_width, num_contours, num_points, path_commands)
      VALUES ?
      ON DUPLICATE KEY UPDATE advance_width = VALUES(advance_width)
    `, [glyphBatch]);
  }

  console.log('\n-> Insertion continue de mushaf_layout dans MySQL...');
  await pool.query('TRUNCATE TABLE mushaf_layout');
  const layoutStmt = db.prepare('SELECT * FROM mushaf_layout');
  let layoutBatch = [];
  let lCount = 0;

  for (const l of layoutStmt.iterate()) {
    layoutBatch.push([
      l.mushaf_word_id, l.page_number, l.line_number, l.word_position, l.word_type,
      l.surah_number, l.verse_number, l.arabic_text, l.glyph_uid
    ]);
    if (layoutBatch.length >= 1000) {
      await pool.query(`
        INSERT INTO mushaf_layout 
        (mushaf_word_id, page_number, line_number, word_position, word_type, surah_number, verse_number, arabic_text, glyph_uid)
        VALUES ?
      `, [layoutBatch]);
      lCount += layoutBatch.length;
      layoutBatch = [];
      process.stdout.write(`  Mots transférés : ${lCount}...\r`);
    }
  }
  if (layoutBatch.length > 0) {
    await pool.query(`
      INSERT INTO mushaf_layout 
      (mushaf_word_id, page_number, line_number, word_position, word_type, surah_number, verse_number, arabic_text, glyph_uid)
      VALUES ?
    `, [layoutBatch]);
  }

  await pool.end();
  db.close();
  console.log('\n✔ Phase 1 terminée avec succès ! Données enregistrées dans SQLite et MySQL.');
}

run().catch((err) => {
  console.error('\n❌ Erreur :', err);
});