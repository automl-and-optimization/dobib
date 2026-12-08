"""A Papis importer for DOIs registered with DataCite.

A DOI belongs to exactly one registration agency. Papis' ``doi`` importer only
asks Crossref, so a DOI minted through DataCite -- every LIPIcs / Dagstuhl
paper (``10.4230/LIPIcs.*``), Zenodo records, many institutional repositories
-- comes back as a Crossref 404 and an empty entry.

This importer reads the record from the DataCite REST API
(``https://api.datacite.org/dois/<doi>``) and converts its JSON into Papis
fields. It deliberately does *not* use DataCite's own BibTeX rendering
(content negotiation on ``doi.org``): that rendering keys the entry by a URL,
puts the venue into ``journal`` even on an ``@inproceedings``, and names a
LIPIcs paper's venue "LIPIcs, Volume 210, CP 2021" rather than the conference.
The structured ``relatedItems`` block of the JSON has the real proceedings
title, the series, volume, pages and editors.

Registered as a ``papis.importer`` entry point named ``datacite`` (see
``pyproject.toml``), so ``papis add --from datacite <doi>`` works once the
package is installed.
"""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import quote

from papis.importer import Importer

#: DataCite REST API endpoint for a single DOI record.
DATACITE_API_URL = "https://api.datacite.org/dois/{doi}"

_DOI_RE = re.compile(r"^10\.\d{4,9}/\S+$")
_DOI_URL_RE = re.compile(
    r"^https?://(?:dx\.)?doi\.org/(10\.\d{4,9}/\S+)$", re.IGNORECASE)

#: Entry types DataCite's ``types.bibtex`` may name that we pass through as-is.
_BIBTEX_TYPES = {
    "article", "book", "inbook", "incollection", "inproceedings", "manual",
    "mastersthesis", "misc", "phdthesis", "proceedings", "techreport",
    "unpublished",
}

#: Fallback from DataCite's ``resourceTypeGeneral`` when ``types.bibtex`` is
#: missing or not a BibTeX type.
_TYPE_FROM_GENERAL = {
    "Book": "book",
    "BookChapter": "incollection",
    "ConferencePaper": "inproceedings",
    "ConferenceProceeding": "proceedings",
    "Dissertation": "phdthesis",
    "JournalArticle": "article",
    "Report": "techreport",
}

#: Entry types whose container is a book-like volume (-> ``booktitle``).
_IN_BOOK_TYPES = {"inproceedings", "incollection", "inbook"}

#: A container title that is a volume label ("LIPIcs, Volume 210, CP 2021")
#: rather than a name. When such a title has a subtitle, the subtitle is the
#: name of the proceedings.
_VOLUME_LABEL_RE = re.compile(r"\b(?:vol\.?|volume)\s*\d", re.IGNORECASE)


def doi_from_uri(uri: str) -> str | None:
    """The bare DOI in ``uri`` (``10.x/...``, ``doi:10.x/...`` or a doi.org URL)."""
    s = uri.strip()
    if s.lower().startswith("doi:"):
        s = s[4:].strip()
    m = _DOI_URL_RE.match(s)
    if m:
        s = m.group(1)
    return s if _DOI_RE.match(s) else None


def get_data(doi: str) -> dict[str, Any] | None:
    """Fetch the ``attributes`` of a DataCite record, or None if there is none."""
    import logging

    from papis.utils import get_session

    logger = logging.getLogger("papis.importer.datacite")
    url = DATACITE_API_URL.format(doi=quote(doi, safe="/"))
    with get_session() as session:
        response = session.get(
            url, headers={"Accept": "application/vnd.api+json"})

    if response.status_code == 404:
        logger.error("DOI '%s' is not registered with DataCite.", doi)
        return None
    if not response.ok:
        logger.error("DataCite request for '%s' failed: HTTP %d.",
                     doi, response.status_code)
        return None

    return response.json().get("data", {}).get("attributes")


# --------------------------------------------------------------------------- #
# Conversion
# --------------------------------------------------------------------------- #

def _text(value: Any) -> str:
    # `publisher` is a string in older records and {"name": ...} in newer ones.
    if isinstance(value, dict):
        value = value.get("name")
    return str(value).strip() if value is not None else ""


def _entry_type(attrs: dict[str, Any]) -> str:
    types = attrs.get("types") or {}
    bibtex = _text(types.get("bibtex")).lower()
    if bibtex in _BIBTEX_TYPES:
        return bibtex
    return _TYPE_FROM_GENERAL.get(_text(types.get("resourceTypeGeneral")), "misc")


def _main_title(titles: list[dict[str, Any]]) -> str:
    for t in titles or []:
        if not t.get("titleType"):
            return _text(t.get("title"))
    return _text(titles[0].get("title")) if titles else ""


def _container_title(item: dict[str, Any]) -> str:
    titles = item.get("titles") or []
    main = _main_title(titles)
    sub = next((_text(t.get("title")) for t in titles
                if t.get("titleType") == "Subtitle"), "")
    if main and sub:
        return sub if _VOLUME_LABEL_RE.search(main) else f"{main}: {sub}"
    return main or sub


def _person(c: dict[str, Any]) -> dict[str, str]:
    family = _text(c.get("familyName"))
    given = _text(c.get("givenName"))
    name = _text(c.get("name"))
    if c.get("nameType") == "Organizational":
        return {"family": name, "given": "", "organization": "yes"}
    if not family:
        family, _, given = (part.strip() for part in name.partition(","))
    return {"family": family, "given": given}


def _names(people: list[dict[str, Any]]) -> tuple[list[dict[str, str]], str]:
    """Papis ``author_list`` and the matching BibTeX name string."""
    persons = [_person(p) for p in people]
    rendered = []
    for p in persons:
        if p.pop("organization", None):
            # Braces keep BibTeX from splitting a corporate name into
            # first/last parts ("Schloss Dagstuhl" -> "Dagstuhl, S.").
            rendered.append("{%s}" % p["family"])
        elif p["given"]:
            rendered.append(f"{p['family']}, {p['given']}")
        else:
            rendered.append(p["family"])
    return persons, " and ".join(rendered)


def _editors(contributors: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [c for c in contributors or [] if c.get("contributorType") == "Editor"]


def _pages(first: Any, last: Any) -> str:
    first, last = _text(first), _text(last)
    if first and last and first != last:
        return f"{first}--{last}"
    return first or last


def datacite_to_papis(attrs: dict[str, Any]) -> dict[str, Any]:
    """Convert the ``attributes`` of a DataCite record to Papis fields."""
    etype = _entry_type(attrs)
    data: dict[str, Any] = {"type": etype}

    data["title"] = _main_title(attrs.get("titles") or [])
    author_list, author = _names(attrs.get("creators") or [])
    if author_list:
        data["author_list"] = author_list
        data["author"] = author

    data["year"] = attrs.get("publicationYear")
    data["publisher"] = _text(attrs.get("publisher"))
    data["doi"] = _text(attrs.get("doi"))
    data["url"] = _text(attrs.get("url"))
    data["abstract"] = next(
        (_text(d.get("description")) for d in attrs.get("descriptions") or []
         if d.get("descriptionType") == "Abstract"), "")

    # Where the item was published. DataCite 4.4+ records describe it in
    # `relatedItems`: the host volume (proceedings, book, journal) and,
    # separately, the series it belongs to (a "Collection").
    published_in = [i for i in attrs.get("relatedItems") or []
                    if i.get("relationType") == "IsPublishedIn"]
    host = next((i for i in published_in
                 if i.get("relatedItemType") != "Collection"), None)
    series = next((i for i in published_in
                   if i.get("relatedItemType") == "Collection"), None)

    editors = _editors(attrs.get("contributors") or [])
    if host is not None:
        title = _container_title(host)
        if host.get("relatedItemType") == "Journal" or etype == "article":
            data["journal"] = title
            # `number` on a related item is an article number; the BibTeX
            # `number` of a journal article is its issue.
            data["number"] = _text(host.get("issue"))
        else:
            data["booktitle"] = title
        data["volume"] = _text(host.get("volume"))
        data["pages"] = _pages(host.get("firstPage"), host.get("lastPage"))
        editors = _editors(host.get("contributors") or []) or editors
        data["publisher"] = data["publisher"] or _text(host.get("publisher"))
    else:
        # Older records only carry the flat `container` summary.
        c = attrs.get("container") or {}
        title = _text(c.get("title"))
        if title:
            if c.get("type") == "Journal" or etype == "article":
                data["journal"] = title
                data["number"] = _text(c.get("issue"))
            elif etype in _IN_BOOK_TYPES:
                data["booktitle"] = title
            else:
                data["series"] = title
        data["volume"] = _text(c.get("volume"))
        data["pages"] = _pages(c.get("firstPage"), c.get("lastPage"))

    if series is not None:
        data["series"] = _container_title(series)
        data["volume"] = data.get("volume") or _text(series.get("volume"))

    if editors:
        _, data["editor"] = _names(editors)

    return {k: v for k, v in data.items() if v not in (None, "", [])}


class DataCiteImporter(Importer):
    """Importer for DOIs registered with `DataCite <https://datacite.org>`__."""

    def __init__(self, uri: str, doi: str) -> None:
        super().__init__(name="datacite", uri=uri)
        self.doi = doi

    @classmethod
    def match(cls, uri: str) -> DataCiteImporter | None:
        # Syntax only: whether DataCite holds the DOI is learnt by fetching.
        # A Crossref DOI matched here simply yields no data.
        doi = doi_from_uri(uri)
        return DataCiteImporter(uri=uri, doi=doi) if doi else None

    def fetch_data(self) -> None:
        attrs = get_data(self.doi)
        if attrs:
            self.ctx.data = datacite_to_papis(attrs)
