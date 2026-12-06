import pymupdf as fitz
import pytest
from bs4 import BeautifulSoup
from fastapi import HTTPException

from backend.services.cover_letter_engine import render_letter
from backend.services.cv_engine import CVEditorialPayload, render_cv
from backend.services.pdf_exporter import render_pdf


def editorial():
    roles = [
        (
            "Responsable d’exploitation",
            "Coopérative des Rives",
            "2021 – 2025",
            [
                "Organiser la réception, le stockage et la préparation des expéditions sur deux sites régionaux.",
                "Établir les plannings avec les responsables de quai et contrôler les horaires des tournées.",
                "Suivre les écarts de livraison avec les transporteurs et documenter les actions correctives.",
            ],
        ),
        (
            "Coordinatrice transport",
            "Transports du Canal",
            "2017 – 2021",
            [
                "Construire le plan de transport hebdomadaire en tenant compte des créneaux de réception.",
                "Superviser la circulation des documents de fret et les échanges avec les clients industriels.",
                "Animer les points de coordination entre chauffeurs, affrètement et exploitation.",
            ],
        ),
        (
            "Technicienne logistique",
            "Ateliers du Nord",
            "2014 – 2017",
            [
                "Préparer les besoins d’approvisionnement à partir des commandes et des mouvements de stock.",
                "Analyser les anomalies d’inventaire et mettre à jour les procédures de contrôle.",
            ],
        ),
        (
            "Gestionnaire de stocks",
            "Entrepôt de Lille",
            "2011 – 2014",
            [
                "Enregistrer les entrées de marchandises et contrôler les références lors des inventaires.",
                "Former les nouveaux opérateurs aux procédures de saisie et au suivi des écarts.",
            ],
        ),
        (
            "Assistante d’exploitation",
            "Fret régional",
            "2008 – 2011",
            [
                "Assurer le suivi des expéditions et centraliser les retours des agences de distribution."
            ],
        ),
        (
            "Agente de transit",
            "Plateforme régionale",
            "2006 – 2008",
            [
                "Rassembler les pièces nécessaires à la préparation des expéditions internationales."
            ],
        ),
    ]
    return CVEditorialPayload(
        name="Camille MARTIN",
        title="Responsable logistique",
        contact="Lille · camille@example.fr",
        specialties=["Transport régional", "Gestion des flux"],
        summary="Responsable logistique issue de l’exploitation et du transport régional. Coordination des équipes de quai, pilotage des approvisionnements et suivi des livraisons. Expérience des flux industriels et de la distribution en entrepôt, avec une pratique des inventaires et de la formation des opérateurs.",
        experience=[
            dict(title=t, organization=o, dates=d, bullets=b) for t, o, d, b in roles
        ],
        skill_groups=[
            dict(
                label="Flux",
                skills=["Approvisionnement", "Ordonnancement", "Inventaires"],
            ),
            dict(
                label="Transport",
                skills=["Affrètement", "Tournées", "Suivi des livraisons"],
            ),
        ],
        education=[
            "Licence professionnelle logistique · Université de Lille · 2006",
            "BTS transport · Lille · 2005",
        ],
        tools=["Tableur", "Logiciel de gestion de stocks"],
        languages=["Français", "Anglais professionnel"],
        licenses=["Permis B"],
    )


@pytest.mark.parametrize("architecture", ["A", "B"])
def test_cv_a4_vectoriel(architecture, tmp_path):
    cv = editorial()
    design = dict(
        architecture=architecture, accent="#1B4332", key="logistique", motif_count=2
    )
    html = render_cv(cv, design)
    soup = BeautifulSoup(html, "html.parser")
    assert [element.name for element in soup.select("header, main, aside")] == [
        "header",
        "main",
        "aside",
    ]
    assert len(soup.select("svg")) == 2
    assert all(
        svg.get("aria-hidden") == "true"
        and svg.get("focusable") == "false"
        and svg.get("role") == "presentation"
        for svg in soup.select("svg")
    )
    assert not soup.select("svg text")
    css = soup.style.get_text().replace(" ", "")
    assert "display:grid" not in css and "display:flex" not in css
    path = tmp_path / "cv.pdf"
    assert 90 <= render_pdf(html, path) <= 100
    with fitz.open(path) as doc:
        assert len(doc) == 1
        text = doc[0].get_text()
        assert (
            "Camille MARTIN" in text and "BTS transport" in text and "Permis B" in text
        )
        assert abs(doc[0].rect.width - 595) < 2 and abs(doc[0].rect.height - 842) < 2


def test_lettre_a4(tmp_path):
    design = dict(architecture="B", accent="#1B4332", key="logistique", motif_count=1)
    html = render_letter(
        dict(
            header=dict(name="Camille MARTIN", title="Logistique", contact="Lille"),
            design=design,
            subject="Candidature · Exploitation",
            paragraphs=[
                "Votre entrepôt coordonne deux quais.",
                "J’ai organisé les tournées et les inventaires.",
                "Je serais disponible pour un échange.",
            ],
        )
    )
    path = tmp_path / "lettre.pdf"
    render_pdf(html, path)
    with fitz.open(path) as doc:
        assert len(doc) == 1 and "inventaires" in doc[0].get_text()


def test_refuse_pdf_tronque(tmp_path):
    cv = editorial()
    cv.experience *= 5
    html = render_cv(
        cv, dict(architecture="A", accent="#1B4332", key="logistique", motif_count=2)
    )
    with pytest.raises(HTTPException) as exc:
        render_pdf(html, tmp_path / "trop-long.pdf")
    assert exc.value.status_code == 422
    assert not (tmp_path / "trop-long.pdf").exists()
