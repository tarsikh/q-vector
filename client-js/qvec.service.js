/**
 * QVecService - Décodeur binaire autonome QVEC v7 pour Tarsikh
 * Rendu 100 % autonome QCF V4 (1441H) sans aucune dépendance à pages / mushaf_words.
 */
const QVecService = {
    isReady: false,
    initPromise: null,
    upm: 2048,
    totalPages: 604,
    totalArchetypes: 0,
    totalLayoutWords: 0,
    totalAyahs: 0,
    glyphOffsets: null,
    geomData: null,
    geomDv: null,
    pageIndexDv: null,
    layoutDv: null,
    instAyahOrSurah: null,
    pageCenteredMasks: null,
    ayahVerseNumbers: null,
    ayahSurahIds: null,
    instWordIdx: null,
    waqfPaths: {},
    glyphCache: new Map(),

    async init(qvecUrl = "assets/fonts/qcf4_lite_v7.qvec") {
        if (this.isReady) return true;
        if (this.initPromise) return this.initPromise;
        this.initPromise = (async () => {
            if (typeof window.fzstd === "undefined" || typeof window.fzstd.decompress !== "function") {
                throw new Error("La bibliothèque fzstd n'est pas chargée.");
            }
            const t0 = performance.now();
            const response = await fetch(qvecUrl);
            if (!response.ok) {
                throw new Error(`Impossible de charger ${qvecUrl} (HTTP ${response.status})`);
            }
            const rawBuffer = await response.arrayBuffer();
            const rawBytes = new Uint8Array(rawBuffer);
            const dv = new DataView(rawBuffer);

            const magic = String.fromCharCode(rawBytes[0], rawBytes[1], rawBytes[2], rawBytes[3]);
            if (magic !== "QVEC") {
                throw new Error(`Format QVEC invalide (Magic: ${magic})`);
            }
            const version = dv.getUint16(4, true);
            if (version !== 7) {
                throw new Error(`Version QVEC non supportée (${version}, attendu: 7)`);
            }

            this.totalPages = dv.getUint16(6, true) || 604;
            this.totalArchetypes = dv.getUint32(8, true);
            this.totalLayoutWords = dv.getUint32(12, true);
            this.totalAyahs = dv.getUint32(20, true) || 6236;
            this.upm = dv.getUint16(24, true) || 2048;

            const pageIndexOffset = dv.getUint32(28, true);
            const glyphIndexOffset = dv.getUint32(32, true);
            const waqfGlyphsOffset = dv.getUint32(36, true);
            const geomDataOffset = dv.getUint32(40, true);
            const layoutMetaOffset = dv.getUint32(44, true);
            const layoutDataOffset = dv.getUint32(48, true);
            const compressedGeomSize = dv.getUint32(52, true);
            const uncompressedGeomSize = dv.getUint32(56, true);
            const compressedMetaSize = dv.getUint32(60, true);
            const uncompressedMetaSize = dv.getUint32(64, true);

            // Copies compactes pour pouvoir libérer rawBuffer (~9.4 Mo) après init()
            const pageIndexSlice = rawBuffer.slice(pageIndexOffset, pageIndexOffset + this.totalPages * 8);
            this.pageIndexDv = new DataView(pageIndexSlice);

            const layoutSlice = rawBuffer.slice(layoutDataOffset, layoutDataOffset + this.totalLayoutWords * 8);
            this.layoutDv = new DataView(layoutSlice);

            const offsetsByteLen = this.totalArchetypes * 4;
            this.glyphOffsets = new Uint32Array(rawBuffer.slice(glyphIndexOffset, glyphIndexOffset + offsetsByteLen));

            // 5 glyphes canoniques de Waqf
            this.waqfPaths = {};
            let wCursor = waqfGlyphsOffset;
            for (let code = 1; code <= 5; code++) {
                const opLen = dv.getUint16(wCursor, true);
                wCursor += 2;
                const opcodes = rawBytes.subarray(wCursor, wCursor + opLen);
                wCursor += opLen;
                const cdLen = dv.getUint16(wCursor, true);
                wCursor += 2;
                const coords = rawBytes.subarray(wCursor, wCursor + cdLen);
                wCursor += cdLen;
                this.waqfPaths[code] = this.decodeRawStream(opcodes, coords);
            }

            // Décompression Zstd de layout_meta (~40 Ko -> ~266 Ko)
            const compMeta = rawBytes.subarray(layoutMetaOffset, layoutMetaOffset + compressedMetaSize);
            const uncompMeta = new Uint8Array(uncompressedMetaSize);
            window.fzstd.decompress(compMeta, uncompMeta);

            const W = this.totalLayoutWords;
            const P = this.totalPages;
            const A = this.totalAyahs + 1;
            let mOff = 0;
            this.instAyahOrSurah = new Uint16Array(uncompMeta.buffer, mOff, W);
            mOff += W * 2;
            this.pageCenteredMasks = new Uint16Array(uncompMeta.buffer, mOff, P);
            mOff += P * 2;
            this.ayahVerseNumbers = new Uint16Array(uncompMeta.buffer, mOff, A);
            mOff += A * 2;
            this.ayahSurahIds = new Uint8Array(uncompMeta.buffer, mOff, A);
            mOff += A;
            this.instWordIdx = new Uint8Array(uncompMeta.buffer, mOff, W);

            // Décompression Zstd de la géométrie vectorielle
            const compGeom = rawBytes.subarray(geomDataOffset, geomDataOffset + compressedGeomSize);
            this.geomData = new Uint8Array(uncompressedGeomSize);
            window.fzstd.decompress(compGeom, this.geomData);
            this.geomDv = new DataView(this.geomData.buffer, this.geomData.byteOffset, this.geomData.byteLength);

            this.isReady = true;
            console.log(`[QVecService v7] Initialisé en ${Math.round(performance.now() - t0)} ms (${this.totalArchetypes} archétypes, ${this.totalLayoutWords} mots).`);
            return true;
        })();
        try {
            return await this.initPromise;
        } catch (err) {
            this.initPromise = null;
            throw err;
        }
    },

    async ensureReady() {
        if (this.isReady) return true;
        return await this.init();
    },

    decodeRawStream(opcodes, coords) {
        let coordsCursor = 0;
        const parts = [];
        let lastX = 0;
        let lastY = 0;
        let lastOp = -1;
        let minX = Infinity;
        let maxX = -Infinity;
        const trackX = (x) => {
            if (x < minX) minX = x;
            if (x > maxX) maxX = x;
        };
        const readZigZagVarInt = () => {
            let res = 0;
            let shift = 0;
            while (coordsCursor < coords.length) {
                const b = coords[coordsCursor++];
                res |= (b & 0x7F) << shift;
                if ((b & 0x80) === 0) break;
                shift += 7;
            }
            const u = res >>> 0;
            return (u >>> 1) ^ -(u & 1);
        };
        for (let i = 0; i < opcodes.length; i++) {
            const byte = opcodes[i];
            for (let shift = 6; shift >= 0; shift -= 2) {
                const op = (byte >> shift) & 0x03;
                if (op === 1) {
                    lastX += readZigZagVarInt();
                    lastY += readZigZagVarInt();
                    trackX(lastX);
                    parts.push(`M ${lastX} ${lastY}`);
                    lastOp = 1;
                } else if (op === 2) {
                    lastX += readZigZagVarInt();
                    lastY += readZigZagVarInt();
                    trackX(lastX);
                    parts.push(`L ${lastX} ${lastY}`);
                    lastOp = 2;
                } else if (op === 3) {
                    const cx = lastX + readZigZagVarInt();
                    const cy = lastY + readZigZagVarInt();
                    lastX = cx + readZigZagVarInt();
                    lastY = cy + readZigZagVarInt();
                    trackX(cx);
                    trackX(lastX);
                    parts.push(`Q ${cx} ${cy} ${lastX} ${lastY}`);
                    lastOp = 3;
                } else if (op === 0) {
                    if (lastOp === 1 || lastOp === 2 || lastOp === 3) {
                        parts.push("Z");
                        lastOp = 0;
                    }
                }
            }
        }
        return {
            d: parts.join(" "),
            minX: isFinite(minX) ? minX : 0,
            maxX: isFinite(maxX) ? maxX : 0
        };
    },

    decodeArchetype(archId) {
        if (archId >= this.totalArchetypes) return null;
        if (this.glyphCache.has(archId)) {
            const val = this.glyphCache.get(archId);
            this.glyphCache.delete(archId);
            this.glyphCache.set(archId, val);
            return val;
        }
        let cursor = this.glyphOffsets[archId];
        const advW = this.geomDv.getInt16(cursor, true);
        cursor += 2;
        const opLen = this.geomDv.getUint16(cursor, true);
        cursor += 2;
        const opcodes = this.geomData.subarray(cursor, cursor + opLen);
        cursor += opLen;
        const endOffset = (archId + 1 < this.totalArchetypes)
            ? this.glyphOffsets[archId + 1]
            : this.geomData.length;
        const coords = this.geomData.subarray(cursor, endOffset);
        const parsed = this.decodeRawStream(opcodes, coords);
        const inkW = (parsed.maxX > parsed.minX) ? (parsed.maxX - parsed.minX) : (advW > 0 ? advW : 1200);
        const entry = {
            advW: advW > 0 ? advW : 1200,
            minX: parsed.minX,
            inkW: Math.max(inkW, 80),
            d: parsed.d
        };
        if (this.glyphCache.size >= 1500) {
            const oldestKey = this.glyphCache.keys().next().value;
            this.glyphCache.delete(oldestKey);
        }
        this.glyphCache.set(archId, entry);
        return entry;
    },

    buildGlyphSvgHtml(archId, waqfCode = 0, ax = 0, ay = 0) {
        if (archId === 0xFFFF) return "";
        const glyph = this.decodeArchetype(archId);
        if (!glyph || !glyph.d) return "";
        let waqfHtml = "";
        if (waqfCode > 0 && this.waqfPaths[waqfCode]) {
            const waqfObj = this.waqfPaths[waqfCode];
            const waqfD = (typeof waqfObj === "string") ? waqfObj : waqfObj.d;
            waqfHtml = `<g transform="translate(${ax},${ay})"><path d="${waqfD}" fill="currentColor" fill-rule="evenodd"/></g>`;
        }
        const wEm = (glyph.inkW / this.upm).toFixed(4);
        const hEm = (2900 / this.upm).toFixed(4);
        return `<svg class="qvec-glyph" viewBox="${glyph.minX} -1950 ${glyph.inkW} 2900" style="width:${wEm}em;height:${hEm}em;" aria-hidden="true"><g transform="scale(1,-1)"><path d="${glyph.d}" fill="currentColor" fill-rule="evenodd"/>${waqfHtml}</g></svg>`;
    },

    /**
     * Retourne les lignes structurées (100% QCF V4) d'une page 1..604
     */
    getPageLines(pageNumber) {
        if (!this.isReady) return [];
        const p = parseInt(pageNumber, 10);
        if (!p || p < 1 || p > this.totalPages) return [];

        const pOff = (p - 1) * 8;
        const fileOffset = this.pageIndexDv.getUint32(pOff, true);
        const wordCount = this.pageIndexDv.getUint16(pOff + 4, true);
        const baseInstIdx = fileOffset >>> 3;
        const centeredMask = this.pageCenteredMasks[p - 1];

        const linesMap = new Map();
        for (let i = 0; i < wordCount; i++) {
            const instIdx = baseInstIdx + i;
            const byteOff = fileOffset + i * 8;
            const archId = this.layoutDv.getUint16(byteOff, true);
            const meta = this.layoutDv.getUint16(byteOff + 2, true);
            const ax = this.layoutDv.getInt16(byteOff + 4, true);
            const ay = this.layoutDv.getInt16(byteOff + 6, true);

            const lineNumber = meta & 0x0F;
            const waqfCode = (meta >>> 10) & 0x07;
            const wordType = (meta >>> 13) & 0x07;

            if (!linesMap.has(lineNumber)) {
                linesMap.set(lineNumber, {
                    lineNumber,
                    lineType: "ayah",
                    isCentered: ((centeredMask >>> (lineNumber - 1)) & 1) === 1,
                    surahNumber: 0,
                    items: []
                });
            }
            const lineObj = linesMap.get(lineNumber);

            if (wordType === 4) {
                lineObj.lineType = "surah_name";
                lineObj.surahNumber = this.instAyahOrSurah[instIdx];
                continue;
            }
            if (wordType === 5) {
                lineObj.lineType = "basmallah";
                lineObj.surahNumber = this.instAyahOrSurah[instIdx];
                continue;
            }

            const ayahId = this.instAyahOrSurah[instIdx];
            const surahId = this.ayahSurahIds[ayahId] || 0;
            const verseNumber = this.ayahVerseNumbers[ayahId] || 0;
            const wordIdx = this.instWordIdx[instIdx];
            const svgHtml = this.buildGlyphSvgHtml(archId, waqfCode, ax, ay);

            lineObj.items.push({
                layoutIndex: instIdx,
                archId,
                wordType,
                ayahId,
                surahId,
                verseNumber,
                wordIdx,
                svgHtml
            });
        }

        return Array.from(linesMap.values()).sort((a, b) => a.lineNumber - b.lineNumber);
    }
};
window.QVecService = QVecService;