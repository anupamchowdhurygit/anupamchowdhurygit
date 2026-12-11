import os
import re
import subprocess
from pathlib import Path
from docxtpl import DocxTemplate
import yaml

with open("config.yaml", "r", encoding="utf-8") as f:
    CONFIG = yaml.safe_load(f)


def sanitize_filename(name: str) -> str:
    return re.sub(r"[^a-zA-Z0-9_-]+", "_", name).strip("_")[:50]


def generate_tailored_docs(company: str, title: str, tailored_data: dict) -> dict:
    """
    Injects Gemini-tailored content into Jinja2-tagged .docx templates
    (preserving embedded headshot & single-column layout) and converts to PDF via LibreOffice.
    """
    out_dir = Path(CONFIG.get("templates", {}).get("output_dir", "output"))
    out_dir.mkdir(parents=True, exist_ok=True)

    safe_tag = f"{sanitize_filename(company)}_{sanitize_filename(title)}"
    context = {
        "company": company,
        "role_title": title,
        "tailored_summary": tailored_data.get("tailored_summary", ""),
        "bullet_1": tailored_data.get("bullet_1", ""),
        "bullet_2": tailored_data.get("bullet_2", ""),
        "bullet_3": tailored_data.get("bullet_3", ""),
        "cover_letter_body": tailored_data.get("cover_letter_body", ""),
    }

    results = {}
    for doc_type, cfg_key, prefix in [
        ("resume", "resume_template", "Anupam_Chowdhury_Resume"),
        ("cover_letter", "cover_letter_template", "Anupam_Chowdhury_Cover_Letter"),
    ]:
        tpl_path = Path(CONFIG.get("templates", {}).get(cfg_key, ""))
        if not tpl_path.exists():
            results[f"{doc_type}_error"] = (
                f"Template not found at {tpl_path}. Place your Jinja2-tagged .docx there."
            )
            continue

        docx_out = out_dir / f"{prefix}_{safe_tag}.docx"
        tpl = DocxTemplate(str(tpl_path))
        tpl.render(context)
        tpl.save(str(docx_out))
        results[f"{doc_type}_docx"] = str(docx_out)

        # Convert .docx to .pdf via LibreOffice if available
        try:
            subprocess.run(
                ["soffice", "--headless", "--convert-to", "pdf", "--outdir", str(out_dir), str(docx_out)],
                check=True,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                timeout=30,
            )
            pdf_out = out_dir / f"{prefix}_{safe_tag}.pdf"
            if pdf_out.exists():
                results[f"{doc_type}_pdf"] = str(pdf_out)
        except Exception as e:
            results[f"{doc_type}_pdf_note"] = f"DOCX generated; PDF conversion skipped ({e})"

    return results
