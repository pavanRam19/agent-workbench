# Dependencies

These dependencies are specific to DocPrep. The reusable Python template has
no application runtime dependencies.

## Groups

| Group | Packages and purpose |
| --- | --- |
| Core runtime | Pydantic v2 (models), OpenAI SDK (compatible providers), Typer (future CLI) |
| Core parsing | pdfplumber/pypdfium2 (PDF), trafilatura/beautifulsoup4 (HTML), charset-normalizer/ftfy (encoding/text repair) |
| Core processing | datasketch (near duplicates), tiktoken (token counts) |
| Core configuration | PyYAML, python-dotenv; required by the source plan's settings task |
| `dashboard` extra | Streamlit; dashboard implementation is deferred |
| `samples` extra | reportlab, Pillow, python-docx; synthetic fixture generation only |
| `dev` group | pytest |

The sample extra includes python-docx to generate later-phase input fixtures.
It does not indicate Phase 1 runtime DOCX support.

Sentence-transformers, chromadb, and lingua-language-detector are not included;
add them when their respective phases begin. Pydantic Evals is also deferred
with the router/evaluation contract.

## Reproducibility

`pyproject.toml` defines compatible ranges and `uv.lock` fixes resolution.
Use `uv sync --locked` to enforce the committed resolution without updating it.
Optional extras are resolved in the lockfile but installed only when requested.

The default project interpreter is Python 3.11. A declaration of Python >=3.11
is not proof that every dependency works on every future interpreter; test
target runtimes before promising support.

## License policy

The source plan requested runtime dependencies licensed under MIT, BSD, or
Apache-2.0 and explicitly excluded PyMuPDF and YAKE. Neither is added here.

Foundation review found transitive and bundled components outside that strict
list. The approved policy is to retain the source stack with documented
transitive/bundled exceptions, subject to distribution review. This is an
explicit deviation from the original strict allowlist, not a claim that MPL
or other licenses are equivalent to MIT/BSD/Apache.

Direct package metadata, transitive dependencies, and native bundled components
must be checked against that policy. A permissive top-level package license does
not establish compliance for every bundled component. Retain required notices
when distributing binaries and document any concrete exception before adopting
the affected dependency.

See the resolution review below for the verified scope; do not interpret this
policy statement as a blanket certification of future dependency versions.

## Resolution review

The lockfile resolves 85 packages across supported Python versions and optional
groups. Packaging, installed-package import, and all-extra installation were
validated on Windows with Python 3.13.5. The Python 3.11 environment could not
be executed after sandbox restrictions changed; that runtime remains unverified
in this validation.

Installed package metadata identified these exceptions:

| Package/component | Reported license or obligation |
| --- | --- |
| certifi | MPL-2.0 |
| regex | Apache-2.0 AND CNRI-Python |
| tqdm | MPL-2.0 AND MIT |
| typing-extensions | PSF-2.0 |
| shellingham | ISC |
| NumPy | BSD-3-Clause AND 0BSD AND MIT AND Zlib AND CC0-1.0 |
| SciPy and PDFium native components | Additional bundled notices/licenses require platform-specific review |

The installed pypdfium2 distribution includes its own licenses and a
`BUILD_LICENSES` collection covering PDFium and native dependencies. Some notice
files cover build variants that are not necessarily present in the installed
binary; assess the actual distribution rather than assuming every listed
component ships on every platform.

This is a metadata/notices review, not a complete legal audit or a certification
of redistributed binaries. Retain applicable notices and review obligations
before distributing a bundled application. See
[pypdfium2 documentation](https://pypdfium2.readthedocs.io/en/stable/readme.html)
for its packaging context.
