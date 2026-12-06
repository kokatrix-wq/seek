import asyncio
from pathlib import Path
from uuid import uuid4

import pymupdf as fitz
from fastapi import HTTPException
from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import sync_playwright


def render_pdf(html: str, path: Path) -> int:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(uuid4().hex + ".tmp")
    try:
        with sync_playwright() as playwright:
            with playwright.chromium.launch() as browser:
                page = browser.new_page()
                page.route("**/*", lambda route: route.abort())
                page.emulate_media(media="print")
                page.set_content(html, wait_until="load")
                page.evaluate("document.fonts.ready")
                page.wait_for_function(
                    "document.documentElement.dataset.autofitDone === 'true'"
                )
                metrics = page.evaluate("({...document.documentElement.dataset})")
                if float(metrics["overflow"]) > 0:
                    raise HTTPException(
                        422,
                        "Le contenu dépasse une page A4 au réglage minimal. Raccourcissez les expériences ou le texte.",
                    )
                page.pdf(
                    path=temporary,
                    prefer_css_page_size=True,
                    print_background=True,
                    tagged=True,
                )
        with fitz.open(temporary) as pdf:
            if len(pdf) != 1 or not pdf[0].get_text().strip():
                raise HTTPException(
                    422,
                    "Le PDF généré n’a pas satisfait au contrôle A4 et texte sélectionnable.",
                )
        temporary.replace(path)
        return int(metrics["fillRatio"])
    except PlaywrightError:
        raise HTTPException(
            503,
            "Chromium n’a pas pu générer le PDF. Relancez start.bat pour vérifier son installation.",
        ) from None
    finally:
        temporary.unlink(missing_ok=True)


async def export_pdf(html, path):
    return await asyncio.to_thread(render_pdf, html, path)
