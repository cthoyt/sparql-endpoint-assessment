# /// script
# requires-python = ">=3.14"
# dependencies = [
#     "pandas>=3.1.2",
#     "requests>=2.34.2",
#     "tabulate>=0.10.0",
#     "curies",
#     "pystow",
# ]
# ///

import itertools as itt
from pathlib import Path

import click
import pandas as pd
import requests
from curies import Reference
from curies.validate.sources import get_sparql_shacl_prefix_map, get_virtuoso_prefix_map

HERE = Path(__file__).parent.resolve()
PREFIX = "nfdi.kgi"  # see https://semantic.farm/nfdi.kgi
REGISTRY_PATH = HERE / "registry.tsv"
README_PATH = HERE / "README.md"
RESULTS_PATH = HERE / "results.tsv"
REGISTRY_ENDPOINT = "https://sparql.kgi.services.base4nfdi.de/api/"
REGISTRY_QUERY = """\
PREFIX dcat:    <http://www.w3.org/ns/dcat#>
PREFIX dcterms: <http://purl.org/dc/terms/>
SELECT ?service ?title ?endpoint
WHERE {
  ?service dcat:endpointURL ?endpoint ;
           dcat:servesDataset/dcterms:title ?title .  
  FILTER(?endpoint != "not available anymore")
  FILTER(?endpoint != "work in progress")
}
"""
TEST = "SELECT ?s ?p ?o WHERE {?s ?p ?o} LIMIT 5"
FIXES = {
    "KGR10": "https://www.govdata.de/sparql",  # address was for user-facing frontend
    "KGR15": "https://sparql.dblp.org/sparql",  # missing /sparql
    "KGR44": "https://orkg.org/triplestore",  # broken entry, has two parts in it...
    "KGR84": "https://database.factgrid.de/sparql",  # address was for front-end
    "KGR17": "https://database.factgrid.de/sparql",  # address was for front-end
    "KGR26": "https://lod.b3kat.de/sparql",  # address was for frontend
    "KGR29": "https://query.portal.mardi4nfdi.de/sparql",  # address was for frontend
    "KGR52": "https://query.semantic-kompakkt.de/sparql",  # address was for frontend
    "KGR73": "https://query.semantic-kompakkt.de/sparql",  # address was for frontend
    "KGR78": "https://kg.nfdi4bioimage.de/rdf/N4BIKG/query",
    "KGR39": "https://graph.nfdi4objects.net/api/sparql",  # address was for frontend
    "KGR70": "https://query.wikidata.org/sparql",  # address was for frontend
    "KGR41": "https://nomisma.org/sparql",  # remove trailing slash, needs longer timeout
    "KGR35": "https://nfdi.fiz-karlsruhe.de/matwerk/query",
}
SKIPS = {
    # "KGR84": "same as KGR17",
    # "KGR73": "same as KGR52",
    "KGR32": "no - either down or not publicly accessible",
    "KGR2": "no - either down or not publicly accessible",
}


def get_bindings(endpoint, sparql):
    res = requests.post(
        endpoint,
        data={"query": sparql},
        headers={"Accept": "application/sparql-results+json"},
        timeout=15,
    )
    return res.json()["results"]["bindings"]


# TODO add missing from https://nfdi-de.github.io/section-metadata-wg-onto/objective/C/
MISSING_FROM_KGI = [
    ("x:1", "GESIS KG", "https://data.gesis.org/gesiskg/sparql"),
    ("x:2", "DALIA", "https://search.dalia.education/sparql"),
    (
        "x:3",
        "Platform MaterialDigital - PMD KG",
        "https://pmdkg.ise.fiz-karlsruhe.de/sparql",
    ),
    ("x:4", "NFDI4DataScience", "https://nfdi.fiz-karlsruhe.de/4ds/sparql"),
    ("x:5", "NFDI4Ing", "https://ingest.nfdi4ing.de/api/v1/sparql"),
]


def get_kgi_df(*, refresh: bool = False) -> pd.DataFrame:
    if REGISTRY_PATH.is_file() and not refresh:
        return pd.read_csv(REGISTRY_PATH, sep="\t")
    rows = [
        (
            PREFIX
            + ":"
            + record["service"]["value"].removeprefix(
                "http://kgi.services.base4nfdi.de/entity/"
            ),
            record["title"]["value"],
            record["endpoint"]["value"],
        )
        for record in get_bindings(REGISTRY_ENDPOINT, REGISTRY_QUERY)
    ]
    df = pd.DataFrame(rows, columns=["curie", "name", "endpoint"])
    df.to_csv(REGISTRY_PATH, sep="\t", index=False)
    return df


def main(*, refresh: bool = False) -> None:
    summary_rows = []
    for curie, title, endpoint in itt.chain(
        get_kgi_df(refresh=refresh).values, MISSING_FROM_KGI
    ):
        reference = Reference.from_curie(curie)
        if reference.identifier in SKIPS:
            summary_rows.append(
                (
                    curie,
                    title,
                    endpoint,
                    "no - " + SKIPS[reference.identifier],
                    None,
                    None,
                )
            )
            continue

        if reference.identifier in FIXES:
            queryable = f"after re-curation of {endpoint}"
            endpoint = FIXES[reference.identifier]
        else:
            queryable = "yes"

        try:
            get_bindings(endpoint, TEST)
        except (OSError, ValueError, KeyError):
            endpoint_retry = endpoint.removesuffix("/") + "/api/"
            try:
                get_bindings(endpoint_retry, TEST)
            except (OSError, ValueError, KeyError):
                summary_rows.append((curie, title, endpoint, "no", None, None))
                continue
            else:
                click.echo(f"saved {endpoint} by adding /api/")
                queryable = "after re-curation"

        try:
            # what about https://www.radar-service.eu/sparql/?help=nsdecl
            prefix_map = get_virtuoso_prefix_map(endpoint)
        except Exception:  # noqa:BLE001
            virtuoso_declaration = False
        else:
            virtuoso_declaration = True
            print(f"endpoint {endpoint} is virtuoso w/ {len(prefix_map)} prefixes")

        try:
            shacl_prefixes = get_sparql_shacl_prefix_map(endpoint)
        except Exception:  # noqa:BLE001
            shacl_prefixes = {}
        if shacl_prefixes:
            print(
                f"endpoint {endpoint} has SHACL definition with {len(shacl_prefixes)} prefixes"
            )

        summary_rows.append(
            (
                curie,
                title,
                endpoint,
                queryable,
                virtuoso_declaration,
                len(shacl_prefixes),
            )
        )

    df = pd.DataFrame(
        summary_rows,
        columns=["curie", "name", "endpoint", "queryable", "virtuoso", "# SHACL"],
    )
    df = df.sort_values(["queryable", "curie"], ascending=[False, True])
    df["virtuoso"] = df["virtuoso"].astype("boolean")
    df["# SHACL"] = df["# SHACL"].astype("Int64")
    df.to_csv(RESULTS_PATH, sep="\t", index=False)
    df["curie"] = df["curie"].map(
        lambda s: f"[{s}](https://semantic.farm/{s})" if s.startswith(PREFIX) else s
    )
    table_markdown = df.to_markdown(tablefmt="github", index=False)
    total: int = len(df)
    failures: int = df["queryable"].str.startswith("no").sum()
    click.echo("")

    readme_contents = f"""\
# SPARQL Endpoint Assessment

See also <https://kgi-monitor.portal.mardi4nfdi.de/endpoints>.

Failures: {failures}/{total} ({failures / total:.1%})

{table_markdown}
    """
    README_PATH.write_text(readme_contents)


if __name__ == "__main__":
    main()
