# Dependencies

These dependencies are specific to DocPrep. The reusable Python template has
no application runtime dependencies.

## Groups

| Group | Packages and purpose |
| --- | --- |
| Core runtime | Pydantic v2, OpenAI SDK/HTTPX, Typer CLI, pinned in-process LiteLLM Router |
| Core parsing | pdfplumber/pypdfium2 (PDF), trafilatura/beautifulsoup4 (HTML), charset-normalizer/ftfy (encoding/text repair) |
| Core processing | datasketch (near duplicates), tiktoken (token counts) |
| Core configuration | PyYAML for explicit settings YAML, python-dotenv for opt-in local credential lookup |
| `dashboard` extra | Streamlit queued dashboard |
| `samples` extra | reportlab, Pillow, python-docx; synthetic fixture generation only |
| `dev` group | pytest/recording/cov, ruff, basedpyright |

The sample extra includes python-docx to generate later-phase input fixtures.
It does not indicate Phase 1 runtime DOCX support.

Pydantic models and the settings loader are implemented using the existing
dependencies. Packaged `src/docprep/defaults.yaml` supplies provider defaults;
`docprep.yaml` is an explicitly selected override example. No provider or parsing
dependency is invoked by the models/configuration tests.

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

### Phase 1 routing addition (local resolution recorded)

Phase 1 pins LiteLLM 1.80.16 (MIT package) for an in-process Router, not a
proxy or agent framework. Its additional resolution includes aiohttp (Apache-2.0),
Jinja2 (BSD), tokenizers/Hugging Face tooling (Apache-2.0), and their bundled
components. The adapter requests zero Router/SDK retries, gates every actual wire send,
disables callbacks, drops unsupported response fields, and never enables remote
telemetry or downloads. PRODUCTION mode prevents LiteLLM's implicit DEV dotenv
loading before import; scoped diagnostics prevent serializer warning leakage.
Existing documented exceptions do not constitute approval of unknown bundled
components. Local installed metadata and actual lock resolution must be recorded
before claiming distribution review. Do not redistribute native binaries without
their applicable notices.

Local Phase 1 resolution was executed on Windows/Python 3.11.15: 115 resolved
packages, 111 installed/audited with both extras. Installed metadata reports
LiteLLM 1.80.16 MIT; aiohttp Apache-2.0 AND MIT; tokenizers and huggingface-hub
Apache-2.0; Jinja2 and fastuuid BSD classifiers. This updates the local resolution
record, not a complete native-bundle legal audit. The installed Router fake-HTTP
tests exercise tool-call wire shape, 429, compatibility passes, redirects and
scoped serializer diagnostics on fake HTTP. Distribution review and applicable notices remain
required before redistributing native artifacts.

The Phase 1 lockfile resolves 115 packages across supported Python versions and
optional groups. The initial foundation record used Windows/Python 3.13.5.
Current Phase 1 packaging, tests and installed commands use Python 3.11.15;
this is not a compatibility guarantee for every supported future interpreter.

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
