// Complete tool registry, categories, quick strip, and pipeline presets

export const TOOL_CATEGORIES = [
  { id: "all", label: "All" },
  { id: "organize", label: "Organize" },
  { id: "optimize", label: "Optimize" },
  { id: "edit", label: "Edit & Markup" },
  { id: "security", label: "Security" },
  { id: "extract", label: "Extract & OCR" },
  { id: "convert", label: "Convert" },
];

export const TOOLS = [
  // Organize
  {
    id: "organize", name: "Organize Pages", category: "organize", icon: "grid",
    desc: "Drag-reorder, rotate, duplicate, delete, or insert blank pages.",
    quick: true, keywords: "reorder arrange sort rotate delete duplicate blank pages",
    canvas: "page_grid", multi: false, accepts: ["pdf"],
  },
  {
    id: "merge", name: "Merge to PDF", category: "organize", icon: "merge",
    desc: "Combine PDFs, Office docs, images, and text into one PDF with bookmarks.",
    quick: true, keywords: "combine join append pdf docx images",
    canvas: "merge_list", multi: true, accepts: ["pdf", "image", "document", "spreadsheet", "presentation", "text"],
  },
  {
    id: "split", name: "Split PDF", category: "organize", icon: "split",
    desc: "Split visually, by range, every N pages, or by outline bookmarks.",
    quick: false, keywords: "divide extract range bookmarks zip cut",
    canvas: "page_grid", multi: false, accepts: ["pdf"],
  },
  {
    id: "interleave", name: "Interleave Duplex", category: "organize", icon: "interleave",
    desc: "Alternate pages from front & back scans (auto-reverse back stack).",
    quick: false, keywords: "alternate duplex scan odd even mix",
    canvas: "dual_files", multi: true, accepts: ["pdf"],
  },
  {
    id: "nup", name: "N-Up & Booklet", category: "organize", icon: "nup",
    desc: "Place 2, 4, 6, 9, or 16 pages per sheet, or saddle-stitch booklet layout.",
    quick: false, keywords: "imposition grid booklet print 2up 4up handout",
    canvas: "single_preview", multi: false, accepts: ["pdf"],
  },
  {
    id: "resize", name: "Resize / Normalize", category: "organize", icon: "resize",
    desc: "Standardize mixed page sizes to A4, Letter, Legal, A3, or custom mm.",
    quick: false, keywords: "scale paper size a4 letter legal normalize",
    canvas: "single_preview", multi: false, accepts: ["pdf"],
  },

  // Optimize
  {
    id: "compress", name: "Compress PDF", category: "optimize", icon: "compress",
    desc: "Shrink with smart presets or hit an exact target KB / MB limit.",
    quick: true, keywords: "reduce size shrink target kb mb optimize ghostscript",
    canvas: "single_preview", multi: false, accepts: ["pdf"],
  },
  {
    id: "repair", name: "Repair & Linearize", category: "optimize", icon: "repair",
    desc: "Rebuild corrupted xref tables and enable Fast Web View streaming.",
    quick: false, keywords: "fix corrupt broken xref linearize fast web view qpdf",
    canvas: "single_preview", multi: false, accepts: ["pdf"],
  },
  {
    id: "color", name: "Grayscale / B&W", category: "optimize", icon: "color",
    desc: "Convert color PDFs to crisp print grayscale or 1-bit scan threshold.",
    quick: false, keywords: "monochrome black white scan threshold ink save",
    canvas: "single_preview", multi: false, accepts: ["pdf"],
  },

  // Edit & Markup
  {
    id: "sign", name: "Sign & Stamp", category: "edit", icon: "sign",
    desc: "Draw, type, or upload signatures, stamps, text notes, and highlights.",
    quick: true, keywords: "signature annotate stamp approve draft text highlight draw",
    canvas: "sign_canvas", multi: false, accepts: ["pdf"],
  },
  {
    id: "watermark", name: "Watermark", category: "edit", icon: "watermark",
    desc: "Live preview single or tiled diagonal text and logo watermarks.",
    quick: false, keywords: "confidential draft stamp logo overlay tiled opacity",
    canvas: "watermark_preview", multi: false, accepts: ["pdf"],
  },
  {
    id: "crop", name: "Crop & Auto-Trim", category: "edit", icon: "crop",
    desc: "Drag-to-crop visually or auto-trim excess whitespace margins.",
    quick: false, keywords: "trim margin whitespace borders cut box",
    canvas: "crop_canvas", multi: false, accepts: ["pdf"],
  },
  {
    id: "page_numbers", name: "Page Numbers & Bates", category: "edit", icon: "number",
    desc: "Add custom numbering, skip cover page, or legal Bates stamps.",
    quick: false, keywords: "bates numbering pagination legal footer index",
    canvas: "single_preview", multi: false, accepts: ["pdf"],
  },
  {
    id: "header_footer", name: "Header & Footer", category: "edit", icon: "header",
    desc: "Dynamic left/center/right tokens: {title}, {date}, {n}, {total}.",
    quick: false, keywords: "running header footer tokens date title filename",
    canvas: "single_preview", multi: false, accepts: ["pdf"],
  },
  {
    id: "metadata", name: "Metadata & Bookmarks", category: "edit", icon: "info",
    desc: "Edit Title, Author, Keywords, and add/modify outline TOC bookmarks.",
    quick: false, keywords: "properties author title toc outline bookmarks",
    canvas: "metadata_view", multi: false, accepts: ["pdf"],
  },
  {
    id: "forms", name: "Fill Form Fields", category: "edit", icon: "form",
    desc: "Fill interactive AcroForm fields cleanly and optionally flatten.",
    quick: false, keywords: "acroform fill input checkbox flatten",
    canvas: "form_view", multi: false, accepts: ["pdf"],
  },

  // Security
  {
    id: "redact", name: "True Redact", category: "security", icon: "redact",
    desc: "Permanently scrub drawn areas, keywords, emails, SSNs, or regex.",
    quick: true, keywords: "blackout censor privacy email ssn phone card regex permanent",
    canvas: "redact_canvas", multi: false, accepts: ["pdf"],
  },
  {
    id: "protect", name: "Protect (AES-256)", category: "security", icon: "lock",
    desc: "Encrypt with open/owner passwords and granular print/copy permissions.",
    quick: false, keywords: "encrypt password lock permissions aes256",
    canvas: "single_preview", multi: false, accepts: ["pdf"],
  },
  {
    id: "unlock", name: "Unlock PDF", category: "security", icon: "unlock",
    desc: "Remove password encryption and editing restrictions.",
    quick: false, keywords: "decrypt remove password restrictions",
    canvas: "single_preview", multi: false, accepts: ["pdf"],
  },
  {
    id: "sanitize", name: "Sanitize & Scrub", category: "security", icon: "shield",
    desc: "Strip hidden metadata, XMP, embedded files, comments, and scripts.",
    quick: false, keywords: "clean metadata xmp strip scripts privacy scrub",
    canvas: "inspect_view", multi: false, accepts: ["pdf"],
  },
  {
    id: "flatten", name: "Flatten PDF", category: "security", icon: "layers",
    desc: "Bake forms and annotations permanently (or full rasterize).",
    quick: false, keywords: "bake static rasterize forms annotations lock",
    canvas: "single_preview", multi: false, accepts: ["pdf"],
  },

  // Extract & OCR
  {
    id: "ocr", name: "OCR Searchable PDF", category: "extract", icon: "ocr",
    desc: "Add an invisible selectable text layer or extract plain text via Tesseract.",
    quick: true, keywords: "scan recognize text searchable tesseract",
    canvas: "single_preview", multi: false, accepts: ["pdf", "image"],
  },
  {
    id: "extract_tables", name: "Extract Tables", category: "extract", icon: "table",
    desc: "Detect structured tables and export straight to Excel, CSV, or JSON.",
    quick: false, keywords: "excel csv json spreadsheet scrape table",
    canvas: "single_preview", multi: false, accepts: ["pdf"],
  },
  {
    id: "pdf_to_markdown", name: "PDF to Markdown", category: "extract", icon: "text",
    desc: "Extract clean reading-order Markdown preserving headings and structure.",
    quick: false, keywords: "text markdown export extract headings",
    canvas: "single_preview", multi: false, accepts: ["pdf"],
  },
  {
    id: "extract_images", name: "Extract Images", category: "extract", icon: "image",
    desc: "Pull every embedded photo and graphic at native resolution as a ZIP.",
    quick: false, keywords: "rip embedded images photos assets zip",
    canvas: "single_preview", multi: false, accepts: ["pdf"],
  },
  {
    id: "inspect", name: "Deep Inspect", category: "extract", icon: "info",
    desc: "Audit fonts, dimensions, encryption, attachments, forms & page stats.",
    quick: false, keywords: "audit properties fonts dpi mediabox debug",
    canvas: "inspect_view", multi: false, accepts: ["pdf"],
  },
  {
    id: "compare", name: "Compare PDFs", category: "extract", icon: "compare",
    desc: "Generate pixel-level visual diff highlights + unified text diff.",
    quick: true, keywords: "diff compare revisions versions changes",
    canvas: "compare_view", multi: true, accepts: ["pdf"],
  },

  // Convert
  {
    id: "convert", name: "Universal Convert", category: "convert", icon: "convert",
    desc: "Convert virtually any filetype: Office, images, audio, video, data, archives.",
    quick: true, keywords: "docx xlsx pptx heic avif webp mp4 mp3 gif csv json yaml 7z zip",
    canvas: "convert_inline", multi: true, accepts: ["*"],
  },
  {
    id: "pdf_to_images", name: "PDF to Images", category: "convert", icon: "image",
    desc: "Render pages to PNG, JPG, WEBP, SVG, or multi-page TIFF (up to 600 DPI).",
    quick: false, keywords: "png jpg webp svg tiff rasterize export",
    canvas: "single_preview", multi: false, accepts: ["pdf"],
  },
  {
    id: "images_to_pdf", name: "Images to PDF", category: "convert", icon: "image",
    desc: "Pack PNG, JPG, HEIC, AVIF, WEBP, or SVG images into a sized PDF.",
    quick: false, keywords: "photos pictures heic jpg png combine pdf",
    canvas: "merge_list", multi: true, accepts: ["image"],
  },
  {
    id: "markup_to_pdf", name: "Markdown / HTML → PDF", category: "convert", icon: "code",
    desc: "Paste Markdown or HTML and typeset a crisp styled PDF document.",
    quick: false, keywords: "markdown html editor typeset generate pdf",
    canvas: "markup_editor", multi: false, accepts: ["*"],
  },
];

export const TOOL_MAP = Object.fromEntries(TOOLS.map((t) => [t.id, t]));

export const PIPELINE_OPS = [
  { op: "convert_to_pdf", label: "Convert to PDF", params: {} },
  { op: "ocr", label: "OCR (Make Searchable)", params: { lang: "eng", dpi: 200 } },
  { op: "auto_crop", label: "Auto-Trim Whitespace", params: { margin_mm: 4 } },
  { op: "resize", label: "Normalize Page Size", params: { size: "a4" } },
  { op: "grayscale", label: "Convert to Grayscale", params: { mode: "grayscale" } },
  { op: "redact_patterns", label: "Auto-Redact PII", params: { patterns: ["email", "phone"], keywords: "" } },
  { op: "sanitize", label: "Sanitize & Scrub Metadata", params: {} },
  { op: "flatten", label: "Flatten Annotations", params: { mode: "annotations" } },
  { op: "watermark", label: "Add Watermark", params: { text: "CONFIDENTIAL", color: "#D63B25", opacity: 0.2, rotation: 45, tiled: false } },
  { op: "page_numbers", label: "Add Page Numbers / Bates", params: { fmt: "{n} / {total}", position: "bottom-center", skip_first: false, bates_prefix: "" } },
  { op: "header_footer", label: "Add Header & Footer", params: { header_left: "{title}", header_right: "{date}", footer_left: "", footer_right: "{n} / {total}" } },
  { op: "compress", label: "Compress PDF", params: { level: "balanced", target_kb: "", grayscale: false, strip_metadata: true } },
  { op: "nup", label: "N-Up / Booklet", params: { n: 2, booklet: false } },
  { op: "repair", label: "Repair & Linearize", params: {} },
  { op: "protect", label: "Password Protect (AES-256)", params: { password: "", allow_print: true, allow_copy: false } },
];

export const DEFAULT_PIPELINE_PRESETS = [
  {
    id: "preset-legal",
    name: "Legal Filing Prep",
    desc: "Auto-OCR → Bates stamp → Scrub metadata → Flatten → Linearize",
    steps: [
      { op: "ocr", params: { lang: "eng", dpi: 200 } },
      { op: "page_numbers", params: { fmt: "{n} / {total}", position: "bottom-right", skip_first: false, bates_prefix: "DOC-" } },
      { op: "sanitize", params: {} },
      { op: "flatten", params: { mode: "annotations" } },
      { op: "repair", params: {} },
    ],
  },
  {
    id: "preset-email",
    name: "Email-Ready Shrink",
    desc: "Convert to PDF → Compress under 500 KB (strips metadata)",
    steps: [
      { op: "convert_to_pdf", params: {} },
      { op: "compress", params: { level: "balanced", target_kb: "500", grayscale: false, strip_metadata: true } },
    ],
  },
  {
    id: "preset-share",
    name: "Safe External Share",
    desc: "Auto-redact emails/phones → Scrub metadata → Confidential watermark",
    steps: [
      { op: "redact_patterns", params: { patterns: ["email", "phone"], keywords: "" } },
      { op: "sanitize", params: {} },
      { op: "watermark", params: { text: "CONFIDENTIAL", color: "#D63B25", opacity: 0.18, rotation: 45, tiled: true } },
      { op: "compress", params: { level: "balanced", target_kb: "", grayscale: false, strip_metadata: true } },
    ],
  },
  {
    id: "preset-print",
    name: "Print-Ready Booklet",
    desc: "Normalize to A4 → Grayscale → Saddle-stitch booklet imposition",
    steps: [
      { op: "resize", params: { size: "a4" } },
      { op: "grayscale", params: { mode: "grayscale" } },
      { op: "nup", params: { n: 2, booklet: true } },
    ],
  },
];
