"""Generates realistic sample PDF/DOCX/CSV files for one-click exploration."""
from __future__ import annotations

from pathlib import Path

import fitz


def generate_sample_pdf(out_path: Path, variant: str = "report") -> Path:
    doc = fitz.open()
    if variant == "alt":
        # Modified version of report for testing Compare PDF!
        pages = [
            ("Q4 Architecture & Security Review (Rev B)", "Revised draft — updated SLA targets, retention window, and contact emails.", [
                ("Executive Summary", "This updated report outlines Q4 infrastructure metrics, latency targets, and security audits across all production clusters. Target uptime has been raised from 99.9% to 99.95%."),
                ("Contacts", "Lead Architect: maya.patel@example.org  |  Phone: +1 (415) 555-0194\nSecurity Desk: security-ops@example.org"),
            ]),
            ("Regional Performance Benchmarks", "All latency figures reported in milliseconds (p95).", None),
            ("Next Steps & Sign-Off", "Complete final key rotation before January 20, 2027. Archive signed copy in internal vault.", []),
        ]
    else:
        pages = [
            ("Q4 Architecture & Security Review", "Annual technical overview — confidential internal draft for engineering leadership.", [
                ("Executive Summary", "This report outlines Q4 infrastructure metrics, latency targets, and security audits across all production clusters. Target uptime remains 99.9% with automated regional failover."),
                ("Contacts", "Lead Architect: maya.patel@example.org  |  Phone: +1 (415) 555-0148\nBilling Ref: 4111-1111-1111-9012"),
            ]),
            ("Regional Performance Benchmarks", "All latency figures reported in milliseconds (p95).", None),
            ("Next Steps & Sign-Off", "Complete final key rotation before January 15, 2027. Archive signed copy in internal vault.", []),
        ]

    toc = []
    for idx, (title, subtitle, sections) in enumerate(pages, 1):
        pg = doc.new_page(width=595.28, height=841.89)
        toc.append([1, title, idx])
        # Clean Swiss typographic header bar
        pg.draw_rect(fitz.Rect(0, 0, 595.28, 10), color=None, fill=(0.84, 0.23, 0.15))
        pg.insert_text(fitz.Point(48, 68), f"FOLIO SAMPLE  ·  0{idx} / 0{len(pages)}", fontsize=8.5, fontname="helv", color=(0.45, 0.45, 0.5))
        pg.insert_text(fitz.Point(48, 104), title, fontsize=22, fontname="hebo", color=(0.08, 0.08, 0.1))
        pg.insert_text(fitz.Point(48, 128), subtitle, fontsize=10.5, fontname="helv", color=(0.35, 0.35, 0.4))
        pg.draw_line(fitz.Point(48, 146), fitz.Point(547, 146), color=(0.84, 0.83, 0.8), width=0.8)

        y = 180
        if sections is None:
            # Draw a clean crisp table for testing Table Extraction!
            headers = ["Region", "Uptime", "p95 Latency", "Requests/s", "Status"]
            rows = [
                ["ap-south-1 (Mumbai)", "99.98%", "41 ms" if variant == "alt" else "48 ms", "14,200", "Healthy"],
                ["eu-central-1 (Frankfurt)", "99.95%", "32 ms", "18,950", "Healthy"],
                ["us-east-1 (Virginia)", "99.97%", "27 ms", "26,410", "Healthy"],
                ["us-west-2 (Oregon)", "99.92%", "54 ms", "11,830", "Watch"],
            ]
            col_w = [165, 78, 86, 92, 78]
            x0 = 48
            # Outer border
            row_h = 28
            pg.draw_rect(fitz.Rect(x0, y, x0 + sum(col_w), y + row_h), color=(0.75, 0.74, 0.71), fill=(0.94, 0.93, 0.9), width=0.6)
            cx = x0
            for h, w in zip(headers, col_w):
                pg.insert_text(fitz.Point(cx + 8, y + 18), h, fontsize=9.2, fontname="hebo", color=(0.12, 0.12, 0.14))
                pg.draw_line(fitz.Point(cx, y), fitz.Point(cx, y + row_h * (len(rows) + 1)), color=(0.75, 0.74, 0.71), width=0.6)
                cx += w
            pg.draw_line(fitz.Point(cx, y), fitz.Point(cx, y + row_h * (len(rows) + 1)), color=(0.75, 0.74, 0.71), width=0.6)

            for r_i, row in enumerate(rows, 1):
                ry = y + row_h * r_i
                pg.draw_rect(fitz.Rect(x0, ry, x0 + sum(col_w), ry + row_h), color=(0.75, 0.74, 0.71), fill=(1, 1, 1) if r_i % 2 else (0.98, 0.98, 0.96), width=0.6)
                cx = x0
                for val, w in zip(row, col_w):
                    pg.insert_text(fitz.Point(cx + 8, ry + 18), val, fontsize=9, fontname="helv", color=(0.16, 0.16, 0.2))
                    cx += w
            y += row_h * (len(rows) + 2) + 18
            pg.insert_text(fitz.Point(48, y), "Note: Test 'Extract Tables' to export the grid above straight to Excel or CSV.", fontsize=9.5, fontname="helv", color=(0.42, 0.42, 0.48))
        else:
            for heading, body in sections:
                pg.insert_text(fitz.Point(48, y), heading, fontsize=13, fontname="hebo", color=(0.1, 0.1, 0.12))
                y += 18
                pg.insert_textbox(fitz.Rect(48, y, 547, y + 110), body, fontsize=10.5, fontname="helv", color=(0.22, 0.22, 0.26))
                y += 96

        if idx == 3:
            # Draw signature box
            pg.draw_rect(fitz.Rect(48, 340, 290, 420), color=(0.72, 0.72, 0.75), width=0.8)
            pg.insert_text(fitz.Point(56, 358), "AUTHORIZED SIGNATURE", fontsize=7.5, fontname="helv", color=(0.5, 0.5, 0.55))
            pg.insert_text(fitz.Point(56, 408), "Try 'Sign & Stamp' to place your signature here.", fontsize=8, fontname="helv", color=(0.55, 0.55, 0.6))
            # Add an interactive AcroForm field for testing Form Filler!
            w = fitz.Widget()
            w.rect = fitz.Rect(310, 360, 540, 386)
            w.field_name = "reviewer_name"
            w.field_type = fitz.PDF_WIDGET_TYPE_TEXT
            w.field_value = ""
            w.text_fontsize = 11
            w.border_color = (0.7, 0.7, 0.74)
            w.fill_color = (0.98, 0.98, 0.96)
            pg.add_widget(w)
            pg.insert_text(fitz.Point(310, 352), "REVIEWER NAME (Interactive Form Field)", fontsize=7.5, fontname="helv", color=(0.5, 0.5, 0.55))

        pg.insert_text(fitz.Point(48, 808), "Folio Self-Hosted Studio — generated sample document", fontsize=8, fontname="helv", color=(0.58, 0.58, 0.62))

    doc.set_metadata({"title": "Q4 Architecture & Security Review", "author": "Folio Demo", "subject": "Sample PDF", "keywords": "sample, architecture, tables, form"})
    doc.set_toc(toc)
    doc.save(str(out_path), garbage=4, deflate=True)
    doc.close()
    return out_path
