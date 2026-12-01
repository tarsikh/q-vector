# Q-Vector (`qcf4_lite.qvec`)

**Q-Vector** is an open-source, font-engine-independent binary vector format and Rate-Distortion Optimization (RDO) pipeline for high-fidelity mobile rendering of the 15-line **Medina Mushaf** (*al-Muṣḥaf al-Madanī*, *Ḥafṣ ʿan ʿĀṣim*), hand-calligraphed by Master Calligrapher Uthman Taha.

By decoupling pause marks (*Waqf*), quantizing *kashida* elongations into 3 tiers, and pruning scan noise via 4D RDO, Q-Vector reduces the official KFGQPC QCF V4 font suite from **37.8 MB to 9.51 MB** (**-74.8%**, and **-89.8%** vs. QCF V2's 93.3 MB) while preserving authentic 15-line page layout, line breaks, and word-level interactivity.

---

## Key Metrics

| Format / Pipeline | Footprint | Archetypes | Primitives (non-`Z`) | Page Layout |
| :--- | :---: | :---: | :---: | :--- |
| **QCF V2** (604 `.woff2`) | 93.3 MB | 84,000 | ~46M (raw) | Authentic 15-line |
| **QCF V4** (47 `.woff2`) | 37.8 MB | 84,000 | 31,091,362 | Authentic 15-line |
| **Digital Khatt V2** | 214 KB | Parametric | — | Algorithmic whitespace |
| **Q-Vector v6 (`qcf4_lite.qvec`)** | **9.51 MB** | **25,707** | **2,697,282 (-91.3%)** | **Authentic 15-line** |

* **Track A (Pure 11% RDO + VarInt, 25,707 archetypes):** Mean symmetric Chamfer distance = **15.2 UPM** (`0.29 px` @600w), `HD95 = 50.8 UPM`, `IoU (192×192) = 90.75%`, `SSIM = 0.9498`.
* **Mobile Deployment (*Tarsikh* on Nokia 6.1, Snapdragon 630, 2018):** `105.30 ms` warm page render (60 FPS steady, `CLS = 0`), `23.37 MB` JS Heap, `230.3 MiB` total Android PSS, **-28.3 MB** net APK savings.

---

## Repository Structure

```text
q-vector/
├── README.md                  # Project overview & quickstart
├── SPEC.md                    # Complete .qvec v6 binary format specification
├── LICENSE                    # Apache License 2.0
├── NOTICE                     # KFGQPC provenance & third-party attributions
├── qvec-toolchain/            # Rust compiler (build_qvec) & zero-copy reader (read_qvec)
├── pipeline/                  # Phase 1–2 extraction, 3-stage Waqf surgery, 3-tier clustering & 4D RDO
├── audits/                    # Full-corpus evaluation & ablation scripts (604 pages)
├── client-js/                 # Pure-JS WebView/browser decoder (qvec.service.js)
├── benchmarks/                # Published CSV & ablation summary outputs
└── paper/                     # Technical paper (qvector_paper.pdf)
```

---

## Quickstart

### 1. Rust Toolchain (`build_qvec` & `read_qvec`)
Requires Rust (`cargo`). From `qvec-toolchain/`:
```bash
# Compile SQLite database (qcf_tol_3levels.db) -> qcf4_lite.qvec
cargo run --release --bin build_qvec

# Extract & render any page (1..604) to SVG in < 3 ms via mmap
cargo run --release --bin read_qvec 604
```

### 2. JavaScript / Mobile Client (`client-js/qvec.service.js`)
Uses `fzstd` (~8 KB pure JS) for Zstandard decompression with zero WebAssembly or strict-CSP conflicts (`script-src 'self'`):
```bash
npm install fzstd
```
```js
await QVecService.init("assets/fonts/qcf4_lite.qvec");
const svgHtml = QVecService.getWordSvgHtml(mushafWordId);
```

### 3. Reproducibility Audits
Run the full-corpus audits in `audits/`:
```bash
python audits/audit_604_pages_ssim_iou.py
python audits/audit_geometric_ablation.py
```

---

## Paper & Citation

The full technical paper, Arabic abstract, and binary specification are available at **`https://tarsikh.com/research`** and in `paper/qvector_paper.pdf`.

```bibtex
@article{tarsikh2026qvector,
  title   = {Q-Vector (qcf4_lite.qvec): Decoupled Archetype Compression, Surgical Waqf Separation, and Rate-Distortion Optimization for High-Fidelity Mobile Rendering of the Medina Mushaf},
  author  = {Tarsikh Team},
  year    = {2026},
  url     = {https://tarsikh.com/research},
  doi = {10.5281/zenodo.24711525}
}
```

---

## Licensing & KFGQPC Provenance

* **Code & Format Specification:** Released under the **Apache License 2.0** (see `LICENSE`).
* **Compiled Vector Data (`qcf4_lite.qvec`):** Geometric outlines derive from the official **KFGQPC QCF V4** fonts published by the King Fahd Glorious Quran Printing Complex (Madinah, KSA) and remain subject to KFGQPC free-distribution, non-commercial, and sacred-text non-alteration terms (see `NOTICE`).