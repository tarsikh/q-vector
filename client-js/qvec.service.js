/**
 * QVecService - Décodeur binaire autonome QVEC v6 pour Tarsikh
 * Remplace les 47 polices QCF V4 (37,8 Mo) par un unique fichier binaire de 9,51 Mo.
 */
const QVecService = {
    isReady: false,
    initPromise: null,
    upm: 2048,
    totalArchetypes: 0,
    maxMushafWordId: 0,
    glyphOffsets: null,
    geomData: null,
    geomDv: null,
    lkArchIds: null,
    lkAx: null,
    lkAy: null,
    lkWaqf: null,
    waqfPaths: {},
    glyphCache: new Map(),

    async init(qvecUrl = "assets/fonts/qcf4_lite.qvec") {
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

            // 1. Vérification Magic "QVEC" & Version 6
            const magic = String.fromCharCode(rawBytes[0], rawBytes[1], rawBytes[2], rawBytes[3]);
            if (magic !== "QVEC") {
                throw new Error(`Format QVEC invalide (Magic: ${magic})`);
            }
            const version = dv.getUint16(4, true);
            if (version !== 6) {
                throw new Error(`Version QVEC non supportée (${version}, attendu: 6)`);
            }

            // 2. Lecture de l'en-tête 80 octets
            this.totalArchetypes = dv.getUint32(8, true);
            this.maxMushafWordId = dv.getUint32(20, true);
            this.upm = dv.getUint16(24, true) || 2048;

            const glyphIndexOffset = dv.getUint32(32, true);
            const waqfGlyphsOffset = dv.getUint32(36, true);
            const geomDataOffset = dv.getUint32(40, true);
            const wordLookupOffset = dv.getUint32(44, true);
            const compressedGeomSize = dv.getUint32(52, true);
            const uncompressedGeomSize = dv.getUint32(56, true);
            const compressedLookupSize = dv.getUint32(60, true);
            const uncompressedLookupSize = dv.getUint32(64, true);

            // 3. Copie de la table des offsets (102 Ko) pour pouvoir libérer rawBuffer
            const offsetsByteLen = this.totalArchetypes * 4;
            this.glyphOffsets = new Uint32Array(rawBuffer.slice(glyphIndexOffset, glyphIndexOffset + offsetsByteLen));

            // 4. Décodage des 5 glyphes de Waqf canoniques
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

            // 5. Décompression Zstd de la table directe mushaf_word_id (~159 Ko -> ~584 Ko)
            const compLookup = rawBytes.subarray(wordLookupOffset, wordLookupOffset + compressedLookupSize);
            const uncompLookup = new Uint8Array(uncompressedLookupSize);
            window.fzstd.decompress(compLookup, uncompLookup);

            const nLookup = this.maxMushafWordId + 1;
            this.lkArchIds = new Uint16Array(uncompLookup.buffer, 0, nLookup);
            this.lkAx = new Int16Array(uncompLookup.buffer, nLookup * 2, nLookup);
            this.lkAy = new Int16Array(uncompLookup.buffer, nLookup * 4, nLookup);
            this.lkWaqf = new Uint8Array(uncompLookup.buffer, nLookup * 6, nLookup);

            // 6. Décompression Zstd de la géométrie vectorielle (8,61 Mo -> 16,14 Mo)
            const compGeom = rawBytes.subarray(geomDataOffset, geomDataOffset + compressedGeomSize);
            this.geomData = new Uint8Array(uncompressedGeomSize);
            window.fzstd.decompress(compGeom, this.geomData);
            this.geomDv = new DataView(this.geomData.buffer, this.geomData.byteOffset, this.geomData.byteLength);

            this.isReady = true;
            console.log(`[QVecService] Initialisé en ${Math.round(performance.now() - t0)} ms (${this.totalArchetypes} archétypes).`);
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

    getWordSvgHtml(mushafWordId) {
        if (!this.isReady || !mushafWordId || mushafWordId <= 0 || mushafWordId > this.maxMushafWordId) {
            return "";
        }
        const archId = this.lkArchIds[mushafWordId];
        if (archId === 0xFFFF) return "";

        const glyph = this.decodeArchetype(archId);
        if (!glyph || !glyph.d) return "";

        const wCode = this.lkWaqf[mushafWordId];
        let waqfHtml = "";
        if (wCode > 0 && this.waqfPaths[wCode]) {
            const ax = this.lkAx[mushafWordId];
            const ay = this.lkAy[mushafWordId];
            const waqfObj = this.waqfPaths[wCode];
            const waqfD = (typeof waqfObj === "string") ? waqfObj : waqfObj.d;
            waqfHtml = `<g transform="translate(${ax},${ay})"><path d="${waqfD}" fill="currentColor" fill-rule="evenodd"/></g>`;
        }

        const wEm = (glyph.inkW / this.upm).toFixed(4);
        const hEm = (2900 / this.upm).toFixed(4);
        return `<svg class="qvec-glyph" viewBox="${glyph.minX} -1950 ${glyph.inkW} 2900" style="width:${wEm}em;height:${hEm}em;" aria-hidden="true"><g transform="scale(1,-1)"><path d="${glyph.d}" fill="currentColor" fill-rule="evenodd"/>${waqfHtml}</g></svg>`;
    }
};
window.QVecService = QVecService;