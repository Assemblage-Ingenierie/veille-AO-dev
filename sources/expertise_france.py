"""Expertise France — scraping plateforme gestmax (recherche à facettes HTML)."""
import logging
import re
import time

from filters import classify
from config import EF_SEARCH_URL, EF_PAGE_URL, EF_MAX_PAGES

log = logging.getLogger(__name__)

_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "fr-FR,fr;q=0.9,en;q=0.8",
}

_ID_RE   = re.compile(r"gestmax\.fr/(\d+)/")
_DATE_RE = re.compile(r"(\d{2})/(\d{2})/(\d{4})")


def _parse_item(item) -> "dict | None":
    a = item.find("a", href=True)
    if not a:
        return None
    href = a["href"]
    m = _ID_RE.search(href)
    if not m:
        return None
    vac_id = m.group(1)

    h2 = item.find("h2")
    if not h2:
        return None
    sr = h2.find("span", class_="sr-only")  # « (Nouvelle fenêtre) »
    if sr:
        sr.extract()
    titre = h2.get_text(" ", strip=True)
    if not titre:
        return None

    # Pays : span.country dont l'icône est ico_pays ; sinon 1re zone géographique.
    pays = ""
    countries = item.find_all("span", class_="country")
    for sp in countries:
        img = sp.find("img")
        if img and "ico_pays" in (img.get("src") or ""):
            st = sp.find("strong")
            pays = (st.get_text(strip=True) if st else sp.get_text(strip=True))
            break
    if not pays and countries:
        st = countries[0].find("strong")
        pays = st.get_text(strip=True) if st else countries[0].get_text(strip=True)

    # Type de contrat (CDI, CDD, Contrat de prestation de services, …)
    ct = item.find("div", class_="text-blue-light")
    type_contrat = ct.get_text(strip=True) if ct else ""

    # Date limite de candidature : "JJ/MM/AAAA HH:MM"
    date_lim = ""
    dl = item.find("div", class_="text-grey")
    if dl:
        md = _DATE_RE.search(dl.get_text())
        if md:
            date_lim = f"{md.group(3)}-{md.group(2)}-{md.group(1)}"

    secteur, pertinence = classify(titre, f"{titre} {pays}", pays)

    return {
        "id":               f"EF-{vac_id}",
        "bailleur":         "Expertise France",
        "titre":            titre,
        "projet":           "",
        "secteur":          secteur,
        "type_avis":        type_contrat,
        "mode_selection":   "",
        "langue":           "Français",
        "date_publication": "",
        "date_limite":      date_lim,
        "pays":             pays,
        "lien":             href.split("?")[0],
        "pertinence":       pertinence,
        "texte_complet":    f"{titre} {pays}",
    }


# Liens de pagination : /search/list/page-15 (format actuel) ou /search/index/page/15 (ancien).
_PAGE_LINK_RE = re.compile(r"/search/(?:list/page-|index/page/)(\d+)")
RETRIES = 3            # le serveur gestmax renvoie souvent une erreur 500 passagère
RETRY_WAIT = 1.0       # secondes, doublées à chaque nouvel essai
# Une page saine répond en < 1 s ; une page en erreur met ~20 s à renvoyer son 500.
# On abandonne l'essai au bout de PAGE_TIMEOUT, et toute la lecture au bout de
# TIME_BUDGET, pour rester loin de la limite d'exécution Vercel (300 s).
PAGE_TIMEOUT = 8
TIME_BUDGET = 120


def _get_soup(session, url: str):
    """Page HTML, avec nouvel essai sur erreur passagère (500, coupure réseau)."""
    from bs4 import BeautifulSoup
    last = None
    for attempt in range(RETRIES):
        if attempt:
            time.sleep(RETRY_WAIT * 2 ** (attempt - 1))
        try:
            r = session.get(url, timeout=PAGE_TIMEOUT)
            r.raise_for_status()
            try:
                return BeautifulSoup(r.content, "lxml")
            except Exception:
                return BeautifulSoup(r.content, "html.parser")
        except Exception as e:
            last = e
    raise last


def _items(soup) -> list:
    return soup.find_all("div", class_="list-group-item")


def _last_page(soup) -> int:
    """Numéro de la dernière page d'après les liens de pagination (1 si absents)."""
    nums = [int(n) for a in soup.find_all("a", href=True) for n in _PAGE_LINK_RE.findall(a["href"])]
    return min(max(nums, default=1), EF_MAX_PAGES)


def fetch_expertise_france() -> list:
    import requests

    session = requests.Session()
    session.headers.update(_HEADERS)

    all_notices: list = []
    seen: set = set()

    def keep(items):
        for it in items:
            n = _parse_item(it)
            if n and n["id"] not in seen:
                seen.add(n["id"])
                all_notices.append(n)

    first = _get_soup(session, EF_SEARCH_URL)   # page 1 indispensable : l'erreur remonte
    keep(_items(first))
    last_page = _last_page(first)

    # Une page en échec ne doit plus interrompre la lecture des suivantes.
    failed = []
    started = time.monotonic()
    for page in range(2, last_page + 1):
        if time.monotonic() - started > TIME_BUDGET:
            failed.extend(range(page, last_page + 1))
            log.warning(f"Expertise France : temps imparti dépassé, pages {page} à {last_page} non lues")
            break
        time.sleep(0.6)
        try:
            keep(_items(_get_soup(session, EF_PAGE_URL.format(page=page))))
        except Exception as e:
            failed.append(page)
            log.warning(f"Expertise France page {page} échouée après {RETRIES} essais : {e}")

    log.info(f"Expertise France : {len(all_notices)} AO retenus sur {last_page} pages"
             + (f" ({len(failed)} page(s) illisible(s) : {failed})" if failed else ""))
    # Trop de pages manquantes : on signale une erreur (visible dans le suivi de
    # collecte) plutôt que d'enregistrer une lecture incomplète comme réussie.
    if failed and len(failed) * 3 > last_page:
        raise RuntimeError(f"Expertise France : {len(failed)} page(s) sur {last_page} illisibles "
                           f"(serveur en erreur), lecture incomplète")
    return all_notices


# ── Test manuel : python -m sources.expertise_france ──────────────────────────
if __name__ == "__main__":
    import json
    from collections import Counter

    logging.basicConfig(level=logging.INFO)
    notices = fetch_expertise_france()
    print(f"\n{len(notices)} offres")
    print("types de contrat :", dict(Counter(n["type_avis"] for n in notices)))
    if notices:
        print("\n=== 1re offre normalisée ===")
        print(json.dumps(notices[0], indent=2, ensure_ascii=False))
