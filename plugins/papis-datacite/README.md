# papis-datacite

A [Papis](https://papis.readthedocs.io) importer for DOIs registered with
[DataCite](https://datacite.org) rather than Crossref.

## Why

Every DOI belongs to one registration agency. Papis' `doi` importer only asks
Crossref, so a DataCite DOI comes back as a Crossref 404 and an empty entry.
That covers all LIPIcs / Dagstuhl papers (`10.4230/LIPIcs.*`: CP, SAT, ICALP,
STACS, SoCG, …), Zenodo (`10.5281/zenodo.*`), figshare and many institutional
repositories.

This importer reads the record from the DataCite REST API
(`https://api.datacite.org/dois/<doi>`) and converts its JSON. It does not use
DataCite's own BibTeX rendering, which keys the entry by a URL, puts the venue
into `journal` even on an `@inproceedings`, and names a LIPIcs venue
"LIPIcs, Volume 210, CP 2021". The record's structured `relatedItems` give the
real proceedings title, series, volume, pages and editors:

```bibtex
@inproceedings{matricon-cp2021a,
  author = {Matricon, Th{\'e}o and Anastacio, Marie and ... and Hoos, Holger H.},
  booktitle = {27th International Conference on Principles and Practice of Constraint Programming (CP 2021)},
  doi = {10.4230/lipics.cp.2021.43},
  editor = {Michel, Laurent D.},
  pages = {43:1--43:21},
  publisher = {Schloss Dagstuhl \textendash  Leibniz-Zentrum f{\"u}r Informatik},
  series = {Leibniz International Proceedings in Informatics (LIPIcs)},
  title = {Statistical Comparison of Algorithm Performance Through Instance Selection},
  volume = {210},
  year = {2021},
  ...
}
```

The entry type comes from the record's `types.bibtex`, falling back to its
`resourceTypeGeneral`; anything unrecognised (software, datasets, preprints)
becomes `@misc`. The quality of the result is only as good as what the
publisher deposited: figshare, for instance, marks uploads as journal articles
without naming a journal.

## Install

Papis discovers importers through installed entry-point metadata, so install
into the same environment as `papis` (from the repository root):

```sh
pip install -e plugins/papis-datacite
```

Verify it registered:

```sh
papis exec <(echo 'import papis.plugin as p; print("datacite" in p.get_plugin_names("papis.importer"))')
```

`groupbib add`/`update` route a DOI here on their own after asking
`https://doi.org/ra/<doi>` which agency registered it. Directly with Papis:

```sh
papis add --from datacite 10.4230/LIPIcs.CP.2021.43
```
